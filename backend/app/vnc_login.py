"""VNC-backed Portal login with a native, automation-free challenge browser.

Each login session starts an isolated virtual X display, a localhost-only
x11vnc server, and a plain Chromium subprocess opened on the Portal login page
with its own temporary ``--user-data-dir``. During the interactive Turnstile
challenge there is **no** Playwright/CDP/BiDi control channel and no
``--remote-debugging-*`` flag; the user manually types credentials and clicks
sign-in once inside the streamed browser.

When the user signals completion, the browser is asked to exit gracefully
(SIGTERM, SIGKILL only as a timeout fallback) so the profile is flushed. Only
then is the same profile reopened with Playwright to exchange the persisted
Portal auth cookie via ``/api/user/auth/refresh`` for a fresh access/refresh
token pair. The profile directory is validated and removed afterwards.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
from pathlib import Path
import secrets
import shutil
import signal
import socket
import stat
import tempfile
import time
from typing import Any, Sequence

import httpx
from starlette.websockets import WebSocket

from .browser_login import (
    PORTAL_BASE,
    PORTAL_URL,
    REFRESH_PATH_SUFFIX,
    _find_chromium,
    browser_proxy_args,
    handle_refresh_response,
)
from .config import settings
from .diagnostics import log_auth_event
from .errors import ErrorCode, WisemanError

_GC_INTERVAL_SEC = 60.0
_DISPLAY_MIN = 90
_DISPLAY_MAX = 190
_PROFILE_PREFIX = "wiseman-vnc-login-"
_BROWSER_START_GRACE_SEC = 0.3
_GRACEFUL_CLOSE_TIMEOUT_SEC = 10.0
_KILL_TIMEOUT_SEC = 5.0
_SINGLETON_FILES = ("SingletonLock", "SingletonCookie", "SingletonSocket")


def _pick_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _require_tools() -> None:
    missing = [
        name for name in ("Xvfb", "x11vnc", "xdotool") if shutil.which(name) is None
    ]
    if missing:
        raise WisemanError(
            ErrorCode.BROWSER_LOGIN_ERROR,
            (
                f"缺少 VNC 登录依赖：{', '.join(missing)}。"
                "请安装 xvfb、x11vnc 与 xdotool"
                "（Debian/Ubuntu: apt install xvfb x11vnc xdotool）。"
            ),
            http_status=503,
        )


def _allocate_display() -> int:
    for num in range(_DISPLAY_MIN, _DISPLAY_MAX):
        if not os.path.exists(f"/tmp/.X11-unix/X{num}") and not os.path.exists(
            f"/tmp/.X{num}-lock"
        ):
            return num
    raise WisemanError(
        ErrorCode.BROWSER_LOGIN_ERROR,
        "没有可用的虚拟显示器编号，请稍后重试",
        http_status=503,
    )


def build_interactive_browser_args(
    profile_dir: str | Path, *, proxy_args: Sequence[str] = ()
) -> list[str]:
    """Build native Chromium flags for the interactive login phase.

    No remote-debugging, CDP/BiDi, or AutomationControlled flags are allowed
    here. ``--no-sandbox`` is required because the container runs as an
    unprivileged user without SYS_ADMIN / user-namespace sandbox support;
    ``--password-store=basic`` keeps cookie encryption consistent with the
    later Playwright capture launch in the same container.
    """

    return [
        "--no-sandbox",
        "--disable-dev-shm-usage",
        f"--user-data-dir={profile_dir}",
        "--password-store=basic",
        "--window-position=0,0",
        "--window-size=1280,900",
        "--start-maximized",
        "--no-first-run",
        "--no-default-browser-check",
        *proxy_args,
    ]


def build_capture_browser_args(*, proxy_args: Sequence[str] = ()) -> list[str]:
    """Build Playwright flags for the post-login offline profile capture."""

    return [
        "--no-sandbox",
        "--disable-dev-shm-usage",
        "--password-store=basic",
        "--restore-last-session",
        "--no-first-run",
        "--no-default-browser-check",
        *proxy_args,
    ]


def _profile_base() -> Path:
    return Path(tempfile.gettempdir()).resolve()


def create_profile_dir() -> Path:
    path = Path(tempfile.mkdtemp(prefix=_PROFILE_PREFIX))
    os.chmod(path, 0o700)
    return path


def prepare_login_profile(profile_dir: Path) -> None:
    """Seed profile prefs so session cookies survive the graceful close.

    Without restore_on_startup, Chromium deletes session cookies during a normal
    window close, which would drop a session-scoped Portal refresh cookie before
    the offline capture step can read it.
    """

    default_dir = profile_dir / "Default"
    default_dir.mkdir(mode=0o700, exist_ok=True)
    prefs_path = default_dir / "Preferences"
    prefs: dict[str, Any] = {}
    if prefs_path.is_file():
        with contextlib.suppress(OSError, ValueError):
            loaded = json.loads(prefs_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                prefs = loaded
    session_prefs = prefs.get("session")
    if not isinstance(session_prefs, dict):
        session_prefs = {}
        prefs["session"] = session_prefs
    session_prefs["restore_on_startup"] = 1
    prefs_path.write_text(json.dumps(prefs), encoding="utf-8")


def validate_profile_dir(profile_dir: str | Path) -> Path:
    path = Path(profile_dir)
    try:
        st = os.lstat(path)
    except OSError as exc:
        raise WisemanError(
            ErrorCode.BROWSER_LOGIN_ERROR,
            "登录浏览器配置目录不存在或不可访问",
            http_status=502,
        ) from exc
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
        raise WisemanError(
            ErrorCode.BROWSER_LOGIN_ERROR,
            "登录浏览器配置目录类型异常",
            http_status=502,
        )
    resolved = path.resolve()
    base = _profile_base()
    if resolved.parent != base or not resolved.name.startswith(_PROFILE_PREFIX):
        raise WisemanError(
            ErrorCode.BROWSER_LOGIN_ERROR,
            "登录浏览器配置目录归属校验失败",
            http_status=502,
        )
    if st.st_uid != os.geteuid():
        raise WisemanError(
            ErrorCode.BROWSER_LOGIN_ERROR,
            "登录浏览器配置目录所有者校验失败",
            http_status=502,
        )
    return resolved


def remove_profile_dir(profile_dir: str | Path) -> bool:
    try:
        resolved = validate_profile_dir(profile_dir)
    except WisemanError:
        return False
    shutil.rmtree(resolved, ignore_errors=True)
    return True


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def _lock_owner_pid(lock_path: Path) -> int | None:
    if not lock_path.is_symlink():
        return None
    try:
        target = os.readlink(lock_path)
    except OSError:
        return None
    if "-" not in target:
        return None
    tail = target.rsplit("-", 1)[1]
    return int(tail) if tail.isdigit() else None


def clear_stale_profile_locks(profile_dir: str | Path) -> list[str]:
    """Remove only stale Singleton* files from a validated login profile."""

    path = validate_profile_dir(profile_dir)
    removed: list[str] = []
    lock = path / "SingletonLock"
    if lock.is_symlink() or lock.exists():
        owner = _lock_owner_pid(lock)
        if owner is not None and _pid_alive(owner):
            raise WisemanError(
                ErrorCode.BROWSER_LOGIN_ERROR,
                "登录浏览器配置目录仍被其他进程占用，请稍后重试",
                http_status=409,
            )
        with contextlib.suppress(OSError):
            lock.unlink()
            removed.append("SingletonLock")
    for name in _SINGLETON_FILES[1:]:
        item = path / name
        if item.is_symlink() or item.exists():
            with contextlib.suppress(OSError):
                item.unlink()
                removed.append(name)
    return removed


def _terminate_main_process(proc: Any) -> None:
    # Signal only the browser main process so Chromium can shut down its
    # network service/renderers and flush the profile (cookies/LevelDB).
    with contextlib.suppress(ProcessLookupError, OSError):
        proc.terminate()


def _kill_process_group(proc: Any) -> None:
    try:
        os.killpg(proc.pid, signal.SIGKILL)
        return
    except (ProcessLookupError, PermissionError, OSError):
        pass
    with contextlib.suppress(ProcessLookupError, OSError):
        proc.kill()


async def _cleanup_process_group(pid: int, *, timeout: float = 1.0) -> None:
    try:
        os.killpg(pid, signal.SIGTERM)
    except (ProcessLookupError, PermissionError, OSError):
        return
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while loop.time() < deadline:
        try:
            os.killpg(pid, 0)
        except ProcessLookupError:
            return
        except (PermissionError, OSError):
            return
        await asyncio.sleep(0.05)
    with contextlib.suppress(OSError):
        os.killpg(pid, signal.SIGKILL)


async def _run_xdotool(
    args: Sequence[str], *, display: int, timeout: float = 3.0
) -> tuple[int, str]:
    env = {**os.environ, "DISPLAY": f":{display}"}
    try:
        proc = await asyncio.create_subprocess_exec(
            "xdotool",
            *args,
            env=env,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
    except OSError:
        return 127, ""
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        with contextlib.suppress(Exception):
            proc.kill()
        with contextlib.suppress(Exception):
            await asyncio.wait_for(proc.wait(), timeout=1.0)
        return 124, ""
    return int(proc.returncode or 0), out.decode(errors="ignore")


async def request_window_close(display: int | None) -> tuple[bool, str]:
    """Ask Chromium to close its window via X11 so it flushes its profile.

    SIGTERM in Chromium does not reliably commit pending cookie/LevelDB writes.
    Closing the window with Chromium's own window-close shortcut triggers the
    normal shutdown path that flushes cookies and other profile state.
    """

    if display is None:
        return False, "no_display"
    rc, out = await _run_xdotool(
        ["search", "--onlyvisible", "--class", "chromium"], display=display
    )
    ids = [line.strip() for line in out.splitlines() if line.strip()] if rc == 0 else []
    if not ids:
        rc, out = await _run_xdotool(
            ["search", "--onlyvisible", "--name", "Chromium"], display=display
        )
        ids = [line.strip() for line in out.splitlines() if line.strip()] if rc == 0 else []
    if not ids:
        return False, "window_not_found"
    for wid in ids[:4]:
        rc_focus, _ = await _run_xdotool(
            ["windowfocus", "--sync", wid], display=display, timeout=2.0
        )
        if rc_focus != 0:
            continue
        rc_key, _ = await _run_xdotool(
            ["key", "--clearmodifiers", "ctrl+shift+w"], display=display
        )
        if rc_key == 0:
            return True, "x11_window_close"
    return False, "close_shortcut_failed"


async def terminate_process_group(
    proc: asyncio.subprocess.Process | None,
    *,
    grace_timeout: float = _GRACEFUL_CLOSE_TIMEOUT_SEC,
    kill_timeout: float = _KILL_TIMEOUT_SEC,
) -> bool:
    """Gracefully stop a Chromium process, escalating to SIGKILL on timeout.

    SIGTERM is sent only to the main process first; signaling the whole group
    kills the network service before it can flush the profile, losing cookies.
    Remaining children are cleaned up after the main process has exited.
    Returns True when the SIGKILL fallback was required.
    """

    if proc is None:
        return False
    if proc.returncode is not None:
        await _cleanup_process_group(proc.pid)
        return False

    _terminate_main_process(proc)
    forced = False
    try:
        await asyncio.wait_for(proc.wait(), timeout=grace_timeout)
    except asyncio.TimeoutError:
        forced = True
        _kill_process_group(proc)
        with contextlib.suppress(asyncio.TimeoutError, Exception):
            await asyncio.wait_for(proc.wait(), timeout=kill_timeout)
    await _cleanup_process_group(proc.pid)
    return forced


async def _terminate_process(
    proc: asyncio.subprocess.Process | None,
    *,
    grace_timeout: float = 3.0,
    kill_timeout: float = 2.0,
) -> None:
    await terminate_process_group(
        proc, grace_timeout=grace_timeout, kill_timeout=kill_timeout
    )


class VncLoginSession:
    """One VNC-streamed manual Chromium login attempt."""

    def __init__(
        self,
        session_id: str,
        username: str,
        timeout: float,
    ) -> None:
        self.id = session_id
        self.username = username
        self.timeout = timeout
        self.created_at = time.monotonic()
        self.display: int | None = None
        self.vnc_port: int | None = None
        self.profile_dir: Path | None = None

        self._xvfb_proc: asyncio.subprocess.Process | None = None
        self._vnc_proc: asyncio.subprocess.Process | None = None
        self._browser_proc: asyncio.subprocess.Process | None = None
        self._browser_pid: int | None = None
        self._timeout_task: asyncio.Task[None] | None = None
        self.captured_cookies: list[dict[str, str]] = []

        self._cleanup_lock = asyncio.Lock()
        self._complete_lock = asyncio.Lock()
        self._cleaned = False
        self._complete_started = False
        self._cancel_requested = False
        self.result: dict[str, Any] | None = None
        self.error: WisemanError | None = None

    @property
    def remaining_seconds(self) -> int:
        return max(0, int(self.timeout - (time.monotonic() - self.created_at)))

    async def start(self) -> None:
        started = time.monotonic()
        try:
            await self._start_xvfb()
            await self._start_x11vnc()
            await self._start_browser()
        except Exception as exc:
            await self.cleanup_resources()
            code = (
                exc.code.value
                if isinstance(exc, WisemanError)
                else ErrorCode.BROWSER_LOGIN_ERROR.value
            )
            log_auth_event(
                "login",
                mode="vnc_native",
                phase="browser_start",
                outcome="error",
                elapsed_ms=(time.monotonic() - started) * 1000,
                error_code=code,
                browser_launch_mode="native_subprocess",
                details={"error_type": type(exc).__name__},
            )
            raise
        log_auth_event(
            "login",
            mode="vnc_native",
            phase="browser_start",
            outcome="ok",
            elapsed_ms=(time.monotonic() - started) * 1000,
            browser_launch_mode="native_subprocess",
        )
        log_auth_event(
            "login",
            mode="vnc_native",
            phase="wait_manual_login",
            outcome="waiting",
            elapsed_ms=0,
            browser_launch_mode="native_subprocess",
        )
        self._timeout_task = asyncio.create_task(self._watch_timeout())

    async def _start_xvfb(self) -> None:
        with contextlib.suppress(OSError):
            os.makedirs("/tmp/.X11-unix", mode=0o1777, exist_ok=True)
        async with _display_alloc_lock:
            display = _allocate_display()
            self.display = display
            self._xvfb_proc = await asyncio.create_subprocess_exec(
                "Xvfb",
                f":{display}",
                "-screen",
                "0",
                "1280x900x24",
                "-nolisten",
                "tcp",
                "-ac",
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
                start_new_session=True,
            )
        socket_path = f"/tmp/.X11-unix/X{display}"
        for _ in range(60):
            if self._xvfb_proc.returncode is not None:
                raise WisemanError(
                    ErrorCode.BROWSER_LOGIN_ERROR,
                    f"Xvfb 启动失败（退出码 {self._xvfb_proc.returncode}）",
                    http_status=503,
                )
            if os.path.exists(socket_path):
                return
            await asyncio.sleep(0.1)
        raise WisemanError(
            ErrorCode.BROWSER_LOGIN_ERROR,
            "Xvfb 启动超时",
            http_status=503,
        )

    async def _start_x11vnc(self) -> None:
        if self.display is None:
            raise WisemanError(ErrorCode.BROWSER_LOGIN_ERROR, "Xvfb 未启动", 500)
        port = _pick_free_port()
        self.vnc_port = port
        self._vnc_proc = await asyncio.create_subprocess_exec(
            "x11vnc",
            "-display",
            f":{self.display}",
            "-rfbport",
            str(port),
            "-localhost",
            "-nopw",
            "-forever",
            "-shared",
            "-quiet",
            "-noxdamage",
            "-norc",
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
            start_new_session=True,
        )
        for _ in range(60):
            if self._vnc_proc.returncode is not None:
                raise WisemanError(
                    ErrorCode.BROWSER_LOGIN_ERROR,
                    f"x11vnc 启动失败（退出码 {self._vnc_proc.returncode}）",
                    http_status=503,
                )
            try:
                _, writer = await asyncio.open_connection("127.0.0.1", port)
            except OSError:
                await asyncio.sleep(0.1)
                continue
            writer.close()
            with contextlib.suppress(Exception):
                await writer.wait_closed()
            return
        raise WisemanError(
            ErrorCode.BROWSER_LOGIN_ERROR,
            "x11vnc 启动超时",
            http_status=503,
        )

    async def _start_browser(self) -> None:
        if self.display is None:
            raise WisemanError(ErrorCode.BROWSER_LOGIN_ERROR, "虚拟显示器未启动", 500)
        executable = _find_chromium()
        if not executable:
            raise WisemanError(
                ErrorCode.BROWSER_LOGIN_ERROR,
                "未找到 Chromium/Chrome 可执行文件，请安装浏览器或设置 CHROMIUM_PATH",
                http_status=500,
            )

        profile_dir = create_profile_dir()
        prepare_login_profile(profile_dir)
        self.profile_dir = profile_dir
        args = build_interactive_browser_args(
            profile_dir, proxy_args=browser_proxy_args()
        )
        env = {**os.environ, "DISPLAY": f":{self.display}"}
        try:
            proc = await asyncio.create_subprocess_exec(
                executable,
                *args,
                PORTAL_URL,
                env=env,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
                start_new_session=True,
            )
        except OSError as exc:
            raise WisemanError(
                ErrorCode.BROWSER_LOGIN_ERROR,
                f"无法启动登录浏览器：{exc}",
                http_status=502,
            ) from exc
        self._browser_proc = proc
        self._browser_pid = proc.pid
        if _BROWSER_START_GRACE_SEC > 0:
            await asyncio.sleep(_BROWSER_START_GRACE_SEC)
        if proc.returncode is not None:
            raise WisemanError(
                ErrorCode.BROWSER_LOGIN_ERROR,
                f"登录浏览器启动后立即退出（退出码 {proc.returncode}）",
                http_status=502,
            )

    async def _watch_timeout(self) -> None:
        try:
            await asyncio.sleep(self.timeout)
        except asyncio.CancelledError:
            raise
        if self._complete_started or self.result is not None or self.error is not None:
            return
        self.error = WisemanError(
            ErrorCode.BROWSER_LOGIN_ERROR,
            "等待浏览器完成人机验证超时，请重试",
            http_status=504,
            retryable=True,
        )
        log_auth_event(
            "login",
            mode="vnc_native",
            phase="wait_manual_login",
            outcome="timeout",
            elapsed_ms=(time.monotonic() - self.created_at) * 1000,
            error_code=ErrorCode.BROWSER_LOGIN_ERROR.value,
            browser_launch_mode="native_subprocess",
        )
        await self.cleanup_resources()

    async def _close_browser_gracefully(self) -> None:
        proc = self._browser_proc
        if proc is None:
            return
        if self._browser_pid is not None and proc.pid != self._browser_pid:
            err = WisemanError(
                ErrorCode.BROWSER_LOGIN_ERROR,
                "登录浏览器进程标识不一致",
                http_status=500,
            )
            log_auth_event(
                "login",
                mode="vnc_native",
                phase="graceful_close_flush",
                outcome="error",
                elapsed_ms=0,
                error_code=err.code.value,
                browser_launch_mode="native_subprocess",
            )
            raise err
        if proc.returncode is not None:
            await _cleanup_process_group(proc.pid)
            log_auth_event(
                "login",
                mode="vnc_native",
                phase="graceful_close_flush",
                outcome="ok",
                elapsed_ms=0,
                browser_launch_mode="native_subprocess",
                details={"already_exited": True, "exit_code": proc.returncode},
            )
            return

        started = time.monotonic()
        close_method = "x11_window_close"
        try:
            closed_via_window, close_reason = await request_window_close(self.display)
            if not closed_via_window:
                close_method = f"sigterm_fallback:{close_reason}"
                _terminate_main_process(proc)
            forced = False
            try:
                await asyncio.wait_for(
                    proc.wait(), timeout=_GRACEFUL_CLOSE_TIMEOUT_SEC
                )
            except asyncio.TimeoutError:
                forced = True
                _terminate_main_process(proc)
                try:
                    await asyncio.wait_for(proc.wait(), timeout=1.5)
                except asyncio.TimeoutError:
                    _kill_process_group(proc)
                    with contextlib.suppress(asyncio.TimeoutError, Exception):
                        await asyncio.wait_for(proc.wait(), timeout=_KILL_TIMEOUT_SEC)
            await _cleanup_process_group(proc.pid)
        except Exception as exc:
            err = WisemanError(
                ErrorCode.BROWSER_LOGIN_ERROR,
                "关闭登录浏览器失败，请重试",
                http_status=502,
            )
            log_auth_event(
                "login",
                mode="vnc_native",
                phase="graceful_close_flush",
                outcome="error",
                elapsed_ms=(time.monotonic() - started) * 1000,
                error_code=err.code.value,
                browser_launch_mode="native_subprocess",
                details={
                    "close_method": close_method,
                    "error_type": type(exc).__name__,
                },
            )
            raise err from exc

        elapsed_ms = (time.monotonic() - started) * 1000
        if proc.returncode is None:
            err = WisemanError(
                ErrorCode.BROWSER_LOGIN_ERROR,
                "登录浏览器未能退出，请重试",
                http_status=504,
                retryable=True,
            )
            log_auth_event(
                "login",
                mode="vnc_native",
                phase="graceful_close_flush",
                outcome="error",
                elapsed_ms=elapsed_ms,
                error_code=err.code.value,
                browser_launch_mode="native_subprocess",
                details={"force_killed": True, "close_method": close_method},
            )
            raise err
        log_auth_event(
            "login",
            mode="vnc_native",
            phase="graceful_close_flush",
            outcome="ok" if not forced else "forced_kill",
            elapsed_ms=elapsed_ms,
            browser_launch_mode="native_subprocess",
            details={
                "force_killed": forced,
                "exit_code": proc.returncode,
                "close_method": close_method,
            },
        )

    def _prepare_profile_for_capture(self) -> None:
        if self.profile_dir is None:
            raise WisemanError(
                ErrorCode.BROWSER_LOGIN_ERROR,
                "登录浏览器配置目录缺失",
                http_status=500,
            )
        if self._browser_proc is None:
            raise WisemanError(
                ErrorCode.BROWSER_LOGIN_ERROR,
                "登录浏览器未启动",
                http_status=500,
            )
        if self._browser_proc.returncode is None:
            raise WisemanError(
                ErrorCode.BROWSER_LOGIN_ERROR,
                "登录浏览器仍在运行，无法捕获会话",
                http_status=500,
            )
        if self._browser_pid is not None and self._browser_proc.pid != self._browser_pid:
            raise WisemanError(
                ErrorCode.BROWSER_LOGIN_ERROR,
                "登录浏览器进程标识不一致",
                http_status=500,
            )
        validate_profile_dir(self.profile_dir)
        clear_stale_profile_locks(self.profile_dir)

    async def _capture_profile_tokens(self) -> dict[str, Any]:
        started = time.monotonic()
        cookie_count = 0
        http_status: int | None = None
        pw: Any = None
        context: Any = None
        self.captured_cookies = []
        try:
            self._prepare_profile_for_capture()
            assert self.profile_dir is not None
            try:
                from playwright.async_api import async_playwright
            except ImportError as exc:
                raise WisemanError(
                    ErrorCode.BROWSER_LOGIN_ERROR,
                    "Playwright is not installed on the server; run pip install playwright",
                    http_status=500,
                ) from exc

            launch_kwargs: dict[str, Any] = {
                "headless": True,
                "args": build_capture_browser_args(
                    proxy_args=browser_proxy_args()
                ),
            }
            executable = _find_chromium()
            if executable:
                launch_kwargs["executable_path"] = executable

            pw = await async_playwright().start()
            context = await pw.chromium.launch_persistent_context(
                str(self.profile_dir), **launch_kwargs
            )
            refresh_url = f"{PORTAL_BASE}{REFRESH_PATH_SUFFIX}"
            # Query cookies for the refresh endpoint path, not the site root:
            # Portal auth cookies may be scoped to /api/... and would be
            # omitted by a root-URL cookie lookup.
            cookies = await context.cookies([refresh_url])
            cookie_count = len(cookies)
            headers = {
                "Origin": PORTAL_BASE,
                "Referer": f"{PORTAL_BASE}/",
            }
            from .wiseman_client import DEFAULT_HEADERS

            headers = {**DEFAULT_HEADERS, **headers}
            # Use httpx (same env proxy configuration as the direct-token path)
            # so the token exchange cannot silently egress via a different route.
            async with httpx.AsyncClient(
                timeout=settings.upstream_timeout,
                follow_redirects=True,
            ) as http:
                for item in cookies:
                    name = str(item.get("name") or "").strip()
                    value = item.get("value")
                    if not name or value is None:
                        continue
                    http.cookies.set(
                        name,
                        str(value),
                        domain=str(item.get("domain") or "portal.wiseman.com.hk"),
                        path=str(item.get("path") or "/"),
                    )
                response = await http.post(
                    refresh_url,
                    json={},
                    headers=headers,
                )
                # Keep both the original cookies and any Set-Cookie rotation
                # from the refresh response so Portal API calls authenticate
                # the same way the browser does (cookie mode + Bearer).
                self.captured_cookies = [
                    {
                        "name": cookie.name,
                        "value": cookie.value,
                        "domain": cookie.domain,
                        "path": cookie.path,
                    }
                    for cookie in http.cookies.jar
                    if cookie.name and cookie.value is not None
                ]
            http_status = response.status_code
            try:
                data: Any = response.json()
            except Exception:
                data = {}
            tokens = handle_refresh_response(
                response.status_code, data if isinstance(data, dict) else {}
            )
            log_auth_event(
                "login",
                mode="vnc_native",
                phase="reopen_profile_capture",
                outcome="ok",
                elapsed_ms=(time.monotonic() - started) * 1000,
                browser_launch_mode="playwright_capture",
                details={
                    "cookie_count": cookie_count,
                    "http_status": http_status,
                },
            )
            return tokens
        except WisemanError as exc:
            log_auth_event(
                "login",
                mode="vnc_native",
                phase="reopen_profile_capture",
                outcome="error",
                elapsed_ms=(time.monotonic() - started) * 1000,
                error_code=exc.code.value,
                browser_launch_mode="playwright_capture",
                details={
                    "cookie_count": cookie_count,
                    "http_status": http_status,
                    "upstream_error_code": exc.upstream_code,
                    "error_type": type(exc).__name__,
                },
            )
            raise
        except Exception as exc:
            err = WisemanError(
                ErrorCode.BROWSER_LOGIN_ERROR,
                f"重新打开登录配置捕获会话失败：{type(exc).__name__}",
                http_status=502,
                retryable=True,
            )
            log_auth_event(
                "login",
                mode="vnc_native",
                phase="reopen_profile_capture",
                outcome="error",
                elapsed_ms=(time.monotonic() - started) * 1000,
                error_code=err.code.value,
                browser_launch_mode="playwright_capture",
                details={
                    "cookie_count": cookie_count,
                    "http_status": http_status,
                    "error_type": type(exc).__name__,
                },
            )
            raise err from exc
        finally:
            if context is not None:
                with contextlib.suppress(Exception):
                    await asyncio.wait_for(context.close(), timeout=5.0)
            if pw is not None:
                with contextlib.suppress(Exception):
                    await asyncio.wait_for(pw.stop(), timeout=5.0)

    async def wait_for_tokens(self) -> dict[str, Any]:
        async with self._complete_lock:
            if self.result is not None:
                return self.result
            if self.error is not None:
                raise self.error
            self._complete_started = True

            timeout_task = self._timeout_task
            self._timeout_task = None
            if timeout_task is not None and timeout_task is not asyncio.current_task():
                timeout_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await timeout_task

            log_auth_event(
                "login",
                mode="vnc_native",
                phase="wait_manual_login",
                outcome="completed",
                elapsed_ms=(time.monotonic() - self.created_at) * 1000,
                browser_launch_mode="native_subprocess",
            )
            try:
                await self._close_browser_gracefully()
                tokens = await self._capture_profile_tokens()
                if self._cancel_requested:
                    raise WisemanError(
                        ErrorCode.VALIDATION_ERROR,
                        "登录已取消",
                        http_status=400,
                    )
                self.result = tokens
                return tokens
            except WisemanError as exc:
                self.error = exc
                raise
            except Exception as exc:
                err = WisemanError(
                    ErrorCode.BROWSER_LOGIN_ERROR,
                    f"捕获登录会话失败：{type(exc).__name__}",
                    http_status=502,
                    retryable=True,
                )
                self.error = err
                raise err from exc
            finally:
                async with self._cleanup_lock:
                    await self._cleanup_locked()

    def cancel(self) -> None:
        if self.result is not None:
            return
        self._cancel_requested = True
        if self.error is None:
            self.error = WisemanError(
                ErrorCode.VALIDATION_ERROR,
                "登录已取消",
                http_status=400,
            )
            log_auth_event(
                "login",
                mode="vnc_native",
                phase="wait_manual_login",
                outcome="cancelled",
                elapsed_ms=(time.monotonic() - self.created_at) * 1000,
                error_code=ErrorCode.VALIDATION_ERROR.value,
                browser_launch_mode="native_subprocess",
            )

    async def cleanup_resources(self) -> None:
        async with self._cleanup_lock:
            await self._cleanup_locked()

    async def _cleanup_locked(self) -> None:
        if self._cleaned:
            return
        self._cleaned = True

        timeout_task = self._timeout_task
        self._timeout_task = None
        if (
            timeout_task is not None
            and timeout_task is not asyncio.current_task()
            and not timeout_task.done()
        ):
            timeout_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await timeout_task

        if self._browser_proc is not None and self._browser_proc.returncode is None:
            try:
                await self._close_browser_gracefully()
            except Exception:
                with contextlib.suppress(Exception):
                    await terminate_process_group(
                        self._browser_proc, grace_timeout=3.0, kill_timeout=2.0
                    )
        self._browser_proc = None

        await _terminate_process(self._vnc_proc)
        self._vnc_proc = None
        await _terminate_process(self._xvfb_proc)
        self._xvfb_proc = None

        if self.profile_dir is not None:
            remove_profile_dir(self.profile_dir)
            self.profile_dir = None


_display_alloc_lock = asyncio.Lock()


class VncLoginManager:
    """Registry and cleanup for VNC login sessions."""

    def __init__(self) -> None:
        self._sessions: dict[str, VncLoginSession] = {}
        self._sweeper: asyncio.Task[None] | None = None

    def start_sweeper(self) -> None:
        if self._sweeper is None or self._sweeper.done():
            self._sweeper = asyncio.create_task(self._sweep_loop())

    async def close_all(self) -> None:
        if self._sweeper is not None:
            self._sweeper.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._sweeper
            self._sweeper = None
        sessions = list(self._sessions.values())
        self._sessions.clear()
        for session in sessions:
            session.cancel()
            await session.cleanup_resources()

    async def _sweep_loop(self) -> None:
        while True:
            await asyncio.sleep(_GC_INTERVAL_SEC)
            now = time.monotonic()
            stale = [
                sid
                for sid, session in self._sessions.items()
                if session._cleaned and now - session.created_at > session.timeout + 300
            ]
            for sid in stale:
                self._sessions.pop(sid, None)

    async def start_session(self, username: str) -> VncLoginSession:
        try:
            _require_tools()
        except WisemanError as exc:
            log_auth_event(
                "login",
                mode="vnc_native",
                phase="browser_start",
                outcome="error",
                elapsed_ms=0,
                error_code=exc.code.value,
                browser_launch_mode="native_subprocess",
            )
            raise
        session_id = secrets.token_urlsafe(24)
        session = VncLoginSession(
            session_id, username, settings.login_browser_timeout
        )
        try:
            await session.start()
        except WisemanError:
            await session.cleanup_resources()
            raise
        except Exception as exc:
            await session.cleanup_resources()
            raise WisemanError(
                ErrorCode.BROWSER_LOGIN_ERROR,
                f"启动 VNC 登录浏览器失败：{exc}",
                http_status=502,
            ) from exc
        self._sessions[session_id] = session
        return session

    def get(self, session_id: str) -> VncLoginSession | None:
        return self._sessions.get(session_id)

    async def remove(self, session_id: str) -> None:
        session = self._sessions.pop(session_id, None)
        if session is not None:
            session.cancel()
            await session.cleanup_resources()

    async def cancel(self, session_id: str) -> bool:
        session = self._sessions.pop(session_id, None)
        if session is None:
            return False
        session.cancel()
        await session.cleanup_resources()
        return True

    async def relay(self, websocket: WebSocket, session_id: str) -> None:
        session = self._sessions.get(session_id)
        if session is None or session.vnc_port is None or session._cleaned:
            await websocket.close(code=1008)
            return

        protocols = [
            p.strip()
            for p in websocket.headers.get("sec-websocket-protocol", "").split(",")
            if p.strip()
        ]
        await websocket.accept(subprotocol=protocols[0] if protocols else None)

        try:
            reader, writer = await asyncio.open_connection("127.0.0.1", session.vnc_port)
        except OSError:
            await websocket.close(code=1011)
            return

        async def ws_to_tcp() -> None:
            while True:
                message = await websocket.receive()
                if message["type"] == "websocket.disconnect":
                    return
                data = message.get("bytes")
                if data is None:
                    text = message.get("text")
                    if text is None:
                        continue
                    data = text.encode()
                writer.write(data)
                await writer.drain()

        async def tcp_to_ws() -> None:
            while True:
                data = await reader.read(65536)
                if not data:
                    return
                await websocket.send_bytes(data)

        t1 = asyncio.create_task(ws_to_tcp())
        t2 = asyncio.create_task(tcp_to_ws())
        try:
            await asyncio.wait({t1, t2}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in (t1, t2):
                task.cancel()
            await asyncio.gather(t1, t2, return_exceptions=True)
            writer.close()
            with contextlib.suppress(Exception):
                await writer.wait_closed()
            with contextlib.suppress(Exception):
                await websocket.close()
