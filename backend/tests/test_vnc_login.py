"""Unit tests for native VNC Chromium launch, capture, and cleanup."""

from __future__ import annotations

import asyncio
import shutil
import sys
from pathlib import Path

import pytest

import app.vnc_login as vnc_mod
from app.errors import ErrorCode, WisemanError
from app.vnc_login import (
    VncLoginSession,
    build_capture_browser_args,
    build_interactive_browser_args,
    clear_stale_profile_locks,
    create_profile_dir,
    prepare_login_profile,
    request_window_close,
    terminate_process_group,
    validate_profile_dir,
)


def test_interactive_browser_args_have_no_automation_or_remote_debugging() -> None:
    profile = Path("/tmp/wiseman-vnc-login-test")
    args = build_interactive_browser_args(profile, proxy_args=["--no-proxy-server"])

    assert f"--user-data-dir={profile}" in args
    assert "--password-store=basic" in args
    assert "--no-proxy-server" in args
    for forbidden in (
        "--remote-debugging-port",
        "--remote-debugging-pipe",
        "--remote-debugging-address",
        "--disable-blink-features=AutomationControlled",
        "AutomationControlled",
        "--headless",
    ):
        assert forbidden not in " ".join(args)


def test_capture_browser_args_restore_cookies_without_challenge_flags() -> None:
    args = build_capture_browser_args(proxy_args=["--proxy-server=http://p:1"])

    assert "--restore-last-session" in args
    assert "--password-store=basic" in args
    assert "--proxy-server=http://p:1" in args
    joined = " ".join(args)
    assert "--remote-debugging-port" not in joined
    assert "--remote-debugging-pipe" not in joined
    assert "AutomationControlled" not in joined


@pytest.mark.asyncio
async def test_start_browser_uses_native_subprocess_not_playwright(monkeypatch) -> None:
    captured: dict = {}

    class FakeProc:
        pid = 4321
        returncode = None

        async def wait(self) -> int:
            return 0

    async def fake_exec(*args, **kwargs):
        captured["args"] = list(args)
        captured["kwargs"] = kwargs
        return FakeProc()

    monkeypatch.setattr(vnc_mod, "_find_chromium", lambda: "/usr/bin/chromium")
    monkeypatch.setattr(vnc_mod, "browser_proxy_args", lambda: [])
    monkeypatch.setattr(vnc_mod, "_BROWSER_START_GRACE_SEC", 0.0)
    monkeypatch.setattr(vnc_mod.asyncio, "create_subprocess_exec", fake_exec)

    session = VncLoginSession("sid", "stu", 300)
    session.display = 99
    try:
        await session._start_browser()
        assert session.profile_dir is not None
        argv = captured["args"]
        assert argv[0] == "/usr/bin/chromium"
        joined = " ".join(argv)
        assert f"--user-data-dir={session.profile_dir}" in joined
        assert "--remote-debugging-port" not in joined
        assert "--remote-debugging-pipe" not in joined
        assert "--disable-blink-features=AutomationControlled" not in joined
        assert argv[-1] == vnc_mod.PORTAL_URL
        assert captured["kwargs"]["env"]["DISPLAY"] == ":99"
        assert captured["kwargs"]["start_new_session"] is True
    finally:
        if session.profile_dir is not None:
            shutil.rmtree(session.profile_dir, ignore_errors=True)


def test_prepare_login_profile_enables_session_restore_and_preserves_prefs() -> None:
    import json

    profile = create_profile_dir()
    try:
        default_dir = profile / "Default"
        default_dir.mkdir(mode=0o700)
        (default_dir / "Preferences").write_text(
            json.dumps({"existing": {"value": 1}}), encoding="utf-8"
        )
        prepare_login_profile(profile)
        prefs = json.loads((default_dir / "Preferences").read_text(encoding="utf-8"))
        assert prefs["existing"] == {"value": 1}
        assert prefs["session"]["restore_on_startup"] == 1
    finally:
        shutil.rmtree(profile, ignore_errors=True)


@pytest.mark.asyncio
async def test_request_window_close_focuses_chromium_and_sends_close_shortcut(monkeypatch) -> None:
    calls: list[list[str]] = []

    async def fake_xdotool(args, *, display, timeout=3.0):
        calls.append(args)
        if args[:1] == ["search"]:
            return 0, "2097154\n"
        return 0, ""

    monkeypatch.setattr(vnc_mod, "_run_xdotool", fake_xdotool)
    ok, method = await request_window_close(79)

    assert ok is True
    assert method == "x11_window_close"
    assert ["search", "--onlyvisible", "--class", "chromium"] in calls
    assert ["windowfocus", "--sync", "2097154"] in calls
    assert ["key", "--clearmodifiers", "ctrl+shift+w"] in calls


@pytest.mark.asyncio
async def test_request_window_close_reports_missing_window(monkeypatch) -> None:
    async def fake_xdotool(args, *, display, timeout=3.0):
        return 0, ""

    monkeypatch.setattr(vnc_mod, "_run_xdotool", fake_xdotool)
    assert await request_window_close(79) == (False, "window_not_found")


@pytest.mark.asyncio
async def test_close_browser_prefers_graceful_window_close(monkeypatch) -> None:
    session = VncLoginSession("sid", "stu", 30)
    session.display = 79
    events: list[str] = []

    class FakeProc:
        pid = 777
        returncode = None

        def __init__(self) -> None:
            self.done = asyncio.Event()

        def terminate(self) -> None:
            events.append("sigterm")
            self.returncode = 0
            self.done.set()

        async def wait(self) -> int:
            await self.done.wait()
            return self.returncode or 0

    proc = FakeProc()
    session._browser_proc = proc
    session._browser_pid = proc.pid

    async def fake_window_close(display):
        events.append(f"window_close:{display}")
        proc.returncode = 0
        proc.done.set()
        return True, "x11_window_close"

    async def fake_cleanup(pid, *, timeout=1.0):
        return None

    monkeypatch.setattr(vnc_mod, "request_window_close", fake_window_close)
    monkeypatch.setattr(vnc_mod, "_cleanup_process_group", fake_cleanup)

    await session._close_browser_gracefully()

    assert events == ["window_close:79"]
    assert proc.returncode == 0


@pytest.mark.asyncio
async def test_close_browser_falls_back_to_sigterm_when_window_close_unavailable(monkeypatch) -> None:
    session = VncLoginSession("sid", "stu", 30)
    session.display = 79
    events: list[str] = []

    class FakeProc:
        pid = 778
        returncode = None

        def __init__(self) -> None:
            self.done = asyncio.Event()

        def terminate(self) -> None:
            events.append("sigterm")
            self.returncode = 0
            self.done.set()

        async def wait(self) -> int:
            await self.done.wait()
            return self.returncode or 0

    proc = FakeProc()
    session._browser_proc = proc
    session._browser_pid = proc.pid

    async def fake_window_close(display):
        events.append("window_close_failed")
        return False, "window_not_found"

    async def fake_cleanup(pid, *, timeout=1.0):
        return None

    monkeypatch.setattr(vnc_mod, "request_window_close", fake_window_close)
    monkeypatch.setattr(vnc_mod, "_cleanup_process_group", fake_cleanup)

    await session._close_browser_gracefully()

    assert events == ["window_close_failed", "sigterm"]
    assert proc.returncode == 0


@pytest.mark.asyncio
async def test_terminate_process_group_signals_main_process_before_group_cleanup(monkeypatch) -> None:
    events: list[object] = []

    class FakeProc:
        pid = 555
        returncode = None

        def __init__(self) -> None:
            self.done = asyncio.Event()

        def terminate(self) -> None:
            events.append("terminate_main")
            self.returncode = 0
            self.done.set()

        def kill(self) -> None:
            events.append("kill_main")
            self.returncode = -9
            self.done.set()

        async def wait(self) -> int:
            events.append("wait")
            await self.done.wait()
            return self.returncode

    def fake_killpg(pid: int, sig: int) -> None:
        events.append(("killpg", sig))
        raise ProcessLookupError

    monkeypatch.setattr(vnc_mod.os, "killpg", fake_killpg)
    proc = FakeProc()
    forced = await terminate_process_group(proc, grace_timeout=1.0, kill_timeout=1.0)

    assert forced is False
    assert events[0] == "terminate_main"
    assert events[1] == "wait"
    assert "kill_main" not in events
    assert ("killpg", 15) not in events[:2]


@pytest.mark.asyncio
async def test_terminate_process_group_graceful_sigterm() -> None:
    proc = await asyncio.create_subprocess_exec(
        sys.executable,
        "-c",
        (
            "import signal, sys, time; "
            "signal.signal(signal.SIGTERM, lambda *a: sys.exit(0)); "
            "print('ready', flush=True); time.sleep(30)"
        ),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        start_new_session=True,
    )
    assert proc.stdout is not None
    await proc.stdout.readline()
    forced = await terminate_process_group(proc, grace_timeout=2.0, kill_timeout=1.0)
    assert forced is False
    assert proc.returncode == 0


@pytest.mark.asyncio
async def test_terminate_process_group_escalates_to_sigkill_after_timeout() -> None:
    proc = await asyncio.create_subprocess_exec(
        sys.executable,
        "-c",
        (
            "import signal, time; "
            "signal.signal(signal.SIGTERM, signal.SIG_IGN); "
            "print('ready', flush=True); time.sleep(30)"
        ),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        start_new_session=True,
    )
    assert proc.stdout is not None
    await proc.stdout.readline()
    forced = await terminate_process_group(proc, grace_timeout=0.2, kill_timeout=1.0)
    assert forced is True
    assert proc.returncode is not None


def test_profile_dir_validation_and_stale_lock_cleanup(monkeypatch) -> None:
    profile = create_profile_dir()
    try:
        assert validate_profile_dir(profile) == profile.resolve()

        bad_name = profile.parent / "not-a-login-profile"
        bad_name.mkdir(mode=0o700)
        try:
            with pytest.raises(WisemanError):
                validate_profile_dir(bad_name)
        finally:
            bad_name.rmdir()

        link = profile.parent / "wiseman-vnc-login-symlink"
        if link.exists() or link.is_symlink():
            link.unlink()
        link.symlink_to(profile, target_is_directory=True)
        try:
            with pytest.raises(WisemanError):
                validate_profile_dir(link)
        finally:
            link.unlink()

        lock = profile / "SingletonLock"
        lock.symlink_to("host-424242")
        monkeypatch.setattr(vnc_mod, "_pid_alive", lambda pid: pid == 424242)
        with pytest.raises(WisemanError):
            clear_stale_profile_locks(profile)
        assert lock.is_symlink()

        monkeypatch.setattr(vnc_mod, "_pid_alive", lambda pid: False)
        removed = clear_stale_profile_locks(profile)
        assert "SingletonLock" in removed
        assert not lock.exists() and not lock.is_symlink()
    finally:
        shutil.rmtree(profile, ignore_errors=True)


@pytest.mark.asyncio
async def test_complete_closes_browser_before_capture_and_cleans_profile(monkeypatch) -> None:
    session = VncLoginSession("sid", "stu", timeout=30)
    profile = create_profile_dir()
    session.profile_dir = profile
    order: list[str] = []

    async def fake_close() -> None:
        order.append("close")

    async def fake_capture() -> dict:
        order.append("capture")
        assert session._cleaned is False
        return {"accessToken": "at", "refreshToken": "rt"}

    monkeypatch.setattr(session, "_close_browser_gracefully", fake_close)
    monkeypatch.setattr(session, "_capture_profile_tokens", fake_capture)

    tokens = await session.wait_for_tokens()

    assert tokens == {"accessToken": "at", "refreshToken": "rt"}
    assert order == ["close", "capture"]
    assert session.result == tokens
    assert session._cleaned is True
    assert session.profile_dir is None
    assert not profile.exists()


@pytest.mark.asyncio
async def test_complete_capture_error_cleans_profile(monkeypatch) -> None:
    session = VncLoginSession("sid", "stu", timeout=30)
    profile = create_profile_dir()
    session.profile_dir = profile

    async def fake_close() -> None:
        return None

    async def fake_capture() -> dict:
        raise WisemanError(
            ErrorCode.TURNSTILE_FAILED,
            "Portal login session was not completed",
            http_status=400,
        )

    monkeypatch.setattr(session, "_close_browser_gracefully", fake_close)
    monkeypatch.setattr(session, "_capture_profile_tokens", fake_capture)

    with pytest.raises(WisemanError) as exc_info:
        await session.wait_for_tokens()

    assert exc_info.value.code == ErrorCode.TURNSTILE_FAILED
    assert session.error is exc_info.value
    assert session._cleaned is True
    assert not profile.exists()


@pytest.mark.asyncio
async def test_timeout_cleanup_terminates_browser_and_removes_profile() -> None:
    session = VncLoginSession("sid", "stu", timeout=0.05)
    session.profile_dir = create_profile_dir()
    proc = await asyncio.create_subprocess_exec(
        sys.executable,
        "-c",
        "import time; time.sleep(30)",
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
        start_new_session=True,
    )
    session._browser_proc = proc
    session._browser_pid = proc.pid
    session._timeout_task = asyncio.create_task(session._watch_timeout())

    await asyncio.sleep(0.5)

    assert session.error is not None
    assert session.error.code == ErrorCode.BROWSER_LOGIN_ERROR
    assert session.error.http_status == 504
    assert session._cleaned is True
    assert session.profile_dir is None
    assert proc.returncode is not None


@pytest.mark.asyncio
async def test_capture_reopens_profile_and_exchanges_refresh_cookie(monkeypatch, caplog) -> None:
    profile = create_profile_dir()
    session = VncLoginSession("sid", "stu", timeout=30)
    session.profile_dir = profile
    session._browser_pid = 1234

    class FakeProc:
        pid = 1234
        returncode = 0

    session._browser_proc = FakeProc()

    calls: dict = {}

    class FakeResponse:
        status_code = 200

        def json(self):
            return {"accessToken": "captured-at", "refreshToken": "captured-rt"}

    class FakeHttpClient:
        def __init__(self, **kwargs):
            import httpx

            calls["http_kwargs"] = kwargs
            self.cookies = httpx.Cookies()

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, **kwargs):
            calls["url"] = url
            calls["post_kwargs"] = kwargs
            calls["jar_before_post"] = [
                (c.name, c.domain, c.path) for c in self.cookies.jar
            ]
            self.cookies.set(
                "rotated", "new-cookie", domain="portal.wiseman.com.hk", path="/api"
            )
            return FakeResponse()

    class FakeContext:
        async def cookies(self, urls=None):
            calls["cookie_urls"] = urls
            return [
                {
                    "name": "refresh",
                    "value": "secret-cookie-value",
                    "domain": "portal.wiseman.com.hk",
                    "path": "/api/user/auth/refresh",
                }
            ]

        async def close(self):
            calls["closed"] = True

    class FakeBrowserType:
        async def launch_persistent_context(self, user_data_dir, **kwargs):
            calls["user_data_dir"] = user_data_dir
            calls["launch_kwargs"] = kwargs
            return FakeContext()

    class FakePW:
        chromium = FakeBrowserType()

        async def stop(self):
            calls["stopped"] = True

    class Starter:
        async def start(self):
            return FakePW()

    import playwright.async_api as pw_api

    monkeypatch.setattr(pw_api, "async_playwright", lambda: Starter())
    monkeypatch.setattr(vnc_mod, "_find_chromium", lambda: "/usr/bin/chromium")
    monkeypatch.setattr(vnc_mod, "browser_proxy_args", lambda: ["--no-proxy-server"])
    monkeypatch.setattr(vnc_mod.httpx, "AsyncClient", FakeHttpClient)

    try:
        tokens = await session._capture_profile_tokens()
    finally:
        session.profile_dir = None
        shutil.rmtree(profile, ignore_errors=True)

    assert tokens == {"accessToken": "captured-at", "refreshToken": "captured-rt"}
    assert calls["user_data_dir"] == str(profile)
    refresh_url = f"{vnc_mod.PORTAL_BASE}/api/user/auth/refresh"
    assert calls["cookie_urls"] == [refresh_url]
    assert calls["url"] == refresh_url
    assert calls["post_kwargs"]["json"] == {}
    assert "Cookie" not in calls["post_kwargs"]["headers"]
    assert calls["jar_before_post"] == [
        ("refresh", "portal.wiseman.com.hk", "/api/user/auth/refresh")
    ]
    assert session.captured_cookies == [
        {
            "name": "refresh",
            "value": "secret-cookie-value",
            "domain": "portal.wiseman.com.hk",
            "path": "/api/user/auth/refresh",
        },
        {
            "name": "rotated",
            "value": "new-cookie",
            "domain": "portal.wiseman.com.hk",
            "path": "/api",
        },
    ]
    from app.wiseman_client import DEFAULT_HEADERS

    assert calls["post_kwargs"]["headers"]["User-Agent"] == DEFAULT_HEADERS["User-Agent"]
    assert calls["user_data_dir"] == str(profile)
    assert calls["launch_kwargs"]["headless"] is True
    args = calls["launch_kwargs"]["args"]
    assert "--restore-last-session" in args
    assert "--password-store=basic" in args
    assert "--no-proxy-server" in args
    assert calls["closed"] is True
    assert calls["stopped"] is True

    logged = "\n".join(r.getMessage() for r in caplog.records)
    assert "reopen_profile_capture" in logged
    assert "secret-cookie-value" not in logged
    assert "captured-at" not in logged
    assert "captured-rt" not in logged
