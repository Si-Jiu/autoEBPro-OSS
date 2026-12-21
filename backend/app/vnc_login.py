"""VNC-backed Portal login: Xvfb + x11vnc + Playwright Chromium streamed to the frontend.

Each login session starts an isolated virtual X display, a localhost-only x11vnc
server, and a headed Chromium window opened on the Portal login page. The
frontend embeds the VNC stream via noVNC over a WebSocket relay; the user clicks
the Turnstile challenge inside that streamed browser, and the backend captures
the login response tokens.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import secrets
import shutil
import socket
import time
from typing import Any

from starlette.websockets import WebSocket

from .browser_login import (
    LOGIN_PATH_SUFFIX,
    PORTAL_URL,
    _find_chromium,
    handle_login_response,
)
from .config import settings
from .errors import ErrorCode, WisemanError

_GC_INTERVAL_SEC = 60.0
_TURNSTILE_POLL_SEC = 0.4
_DISPLAY_MIN = 90
_DISPLAY_MAX = 190


def _pick_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _require_tools() -> None:
    missing = [name for name in ("Xvfb", "x11vnc") if shutil.which(name) is None]
    if missing:
        raise WisemanError(
            ErrorCode.BROWSER_LOGIN_ERROR,
            (
                f"缺少 VNC 登录依赖：{', '.join(missing)}。"
                "请安装 xvfb 与 x11vnc（Debian/Ubuntu: apt install xvfb x11vnc）。"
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


async def _terminate_process(proc: asyncio.subprocess.Process | None) -> None:
    if proc is None or proc.returncode is not None:
        return
    with contextlib.suppress(ProcessLookupError):
        proc.terminate()
    try:
        await asyncio.wait_for(proc.wait(), timeout=3.0)
    except asyncio.TimeoutError:
        with contextlib.suppress(ProcessLookupError):
            proc.kill()
        with contextlib.suppress(Exception):
            await proc.wait()


class VncLoginSession:
    """One VNC-streamed Chromium login attempt."""

    def __init__(
        self,
        session_id: str,
        username: str,
        password: str,
        timeout: float,
    ) -> None:
        self.id = session_id
        self.username = username
        self.password = password
        self.timeout = timeout
        self.created_at = time.monotonic()
        self.display: int | None = None
        self.vnc_port: int | None = None

        self._xvfb_proc: asyncio.subprocess.Process | None = None
        self._vnc_proc: asyncio.subprocess.Process | None = None
        self._pw: Any = None
        self._browser: Any = None
        self._context: Any = None
        self._page: Any = None
        self._login_future: asyncio.Future[tuple[int, Any]] | None = None
        self._watch_task: asyncio.Task[None] | None = None

        self._done_event = asyncio.Event()
        self._cleanup_lock = asyncio.Lock()
        self._cleaned = False
        self.result: dict[str, Any] | None = None
        self.error: WisemanError | None = None

    @property
    def remaining_seconds(self) -> int:
        return max(0, int(self.timeout - (time.monotonic() - self.created_at)))

    async def start(self) -> None:
        try:
            await self._start_xvfb()
            await self._start_x11vnc()
            await self._start_browser_and_page()
        except Exception:
            await self.cleanup_resources()
            raise
        self._watch_task = asyncio.create_task(self._watch_login())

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

    async def _start_browser_and_page(self) -> None:
        if self.display is None:
            raise WisemanError(ErrorCode.BROWSER_LOGIN_ERROR, "虚拟显示器未启动", 500)
        try:
            from playwright.async_api import async_playwright
        except ImportError as exc:
            raise WisemanError(
                ErrorCode.BROWSER_LOGIN_ERROR,
                "Playwright is not installed on the server; run pip install playwright",
                http_status=500,
            ) from exc

        self._pw = await async_playwright().start()
        launch_kwargs: dict[str, Any] = {
            "headless": False,
            "args": [
                "--no-sandbox",
                "--disable-dev-shm-usage",
                "--window-position=0,0",
                "--window-size=1280,900",
                "--start-maximized",
                "--disable-blink-features=AutomationControlled",
                "--no-first-run",
                "--no-default-browser-check",
            ],
            "env": {**os.environ, "DISPLAY": f":{self.display}"},
        }
        executable = _find_chromium()
        if executable:
            launch_kwargs["executable_path"] = executable
        self._browser = await self._pw.chromium.launch(**launch_kwargs)
        self._context = await self._browser.new_context(viewport=None)
        self._page = await self._context.new_page()

        loop = asyncio.get_running_loop()
        login_future: asyncio.Future[tuple[int, Any]] = loop.create_future()
        self._login_future = login_future
        page = self._page

        async def _on_response(resp: Any) -> None:
            try:
                path = resp.url.split("?", 1)[0]
                if resp.request.method != "POST" or not path.endswith(LOGIN_PATH_SUFFIX):
                    return
                try:
                    data: Any = await resp.json()
                except Exception:
                    try:
                        data = {"message": await resp.text()}
                    except Exception:
                        data = {}
                if not login_future.done():
                    login_future.set_result((resp.status, data))
            except Exception as exc:  # pragma: no cover - defensive
                if not login_future.done():
                    login_future.set_exception(exc)

        page.on("response", lambda resp: asyncio.create_task(_on_response(resp)))

        await page.goto(PORTAL_URL, wait_until="domcontentloaded", timeout=30000)
        try:
            await page.bring_to_front()
        except Exception:
            pass
        username_input = page.locator('input[name="username"]')
        password_input = page.locator('input[name="password"]')
        await username_input.wait_for(state="visible", timeout=15000)
        await password_input.wait_for(state="visible", timeout=15000)
        await username_input.fill(self.username)
        await password_input.fill(self.password)

    async def _watch_login(self) -> None:
        loop = asyncio.get_running_loop()
        try:
            assert self._login_future is not None
            deadline = loop.time() + self.timeout
            submitted = False
            while not self._login_future.done():
                if self._page is None or self._page.is_closed():
                    raise WisemanError(
                        ErrorCode.VALIDATION_ERROR,
                        "登录浏览器窗口已关闭，登录已取消",
                        http_status=400,
                    )
                if loop.time() >= deadline:
                    raise WisemanError(
                        ErrorCode.BROWSER_LOGIN_ERROR,
                        "等待浏览器完成人机验证超时，请重试",
                        http_status=504,
                        retryable=True,
                    )
                if not submitted:
                    try:
                        token_ready = await self._page.evaluate(
                            """() => Array.from(
                                document.querySelectorAll('input[name="cf-turnstile-response"]')
                            ).some((el) => typeof el.value === 'string' && el.value.length > 20)"""
                        )
                    except Exception:
                        token_ready = False
                    if token_ready:
                        try:
                            submit_btn = self._page.locator(
                                'form button[type="submit"]'
                            ).first
                            if await submit_btn.count() == 0:
                                submit_btn = self._page.get_by_role(
                                    "button", name="Sign in"
                                ).first
                            await submit_btn.click(timeout=3000)
                            submitted = True
                        except Exception:
                            pass
                await asyncio.sleep(_TURNSTILE_POLL_SEC)

            status, data = self._login_future.result()
            self.result = handle_login_response(status, data)
        except WisemanError as exc:
            self.error = exc
        except Exception as exc:
            self.error = WisemanError(
                ErrorCode.BROWSER_LOGIN_ERROR,
                f"浏览器登录流程异常：{exc}",
                http_status=502,
            )
        finally:
            await self.cleanup_resources()
            self._done_event.set()

    async def wait_for_tokens(self) -> dict[str, Any]:
        try:
            await asyncio.wait_for(self._done_event.wait(), timeout=self.timeout + 30)
        except asyncio.TimeoutError as exc:
            raise WisemanError(
                ErrorCode.BROWSER_LOGIN_ERROR,
                "等待浏览器登录超时，请重试",
                http_status=504,
                retryable=True,
            ) from exc
        if self.error is not None:
            raise self.error
        if self.result is None:
            raise WisemanError(
                ErrorCode.BROWSER_LOGIN_ERROR,
                "浏览器登录未返回有效结果",
                http_status=502,
            )
        return self.result

    def cancel(self) -> None:
        future = self._login_future
        if future is not None and not future.done():
            future.set_exception(
                WisemanError(
                    ErrorCode.VALIDATION_ERROR,
                    "登录已取消",
                    http_status=400,
                )
            )

    async def cleanup_resources(self) -> None:
        async with self._cleanup_lock:
            if self._cleaned:
                return
            self._cleaned = True
            for closer in (
                self._context.close if self._context is not None else None,
                self._browser.close if self._browser is not None else None,
            ):
                if closer is not None:
                    with contextlib.suppress(Exception):
                        await asyncio.wait_for(closer(), timeout=5.0)
            self._context = None
            self._browser = None
            if self._pw is not None:
                with contextlib.suppress(Exception):
                    await asyncio.wait_for(self._pw.stop(), timeout=5.0)
            self._pw = None
            self._page = None
            await _terminate_process(self._vnc_proc)
            self._vnc_proc = None
            await _terminate_process(self._xvfb_proc)
            self._xvfb_proc = None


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

    async def start_session(
        self, username: str, password: str
    ) -> VncLoginSession:
        _require_tools()
        session_id = secrets.token_urlsafe(24)
        session = VncLoginSession(
            session_id, username, password, settings.login_browser_timeout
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
