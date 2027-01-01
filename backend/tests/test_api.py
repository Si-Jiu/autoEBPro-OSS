"""Integration tests for FastAPI endpoints, session management, and SSE task runner."""

from __future__ import annotations

import asyncio
import json
import logging

import httpx
import pytest

from app.errors import ErrorCode, WisemanError
from app.main import create_app
from app.models import LessonItem, LevelInfo, ProgrammeInfo, UserInfo
from app.session_store import SessionManager
from app.token_guard import TurnstileTokenGuard
from app.wiseman_client import LoginResult, SubmitResult


class FakeWisemanClient:
    def __init__(self, mode: str = "ok") -> None:
        self.mode = mode
        self.active_level_id = "lvl3"
        self.calls = 0
        self.logged_out = False
        self.closed = False

    async def get_turnstile_config(self):
        return {
            "siteKey": "test-key",
            "login": {"show": True, "required": True},
            "form": {"show": True, "required": True},
        }

    async def login(
        self, username: str, password: str, turnstile_token: str | None = None
    ) -> LoginResult:
        self.last_turnstile_token = turnstile_token
        self.turnstile_tokens = getattr(self, "turnstile_tokens", [])
        self.turnstile_tokens.append(turnstile_token)
        if self.mode == "turnstile_fail":
            raise WisemanError(
                ErrorCode.TURNSTILE_FAILED,
                "Human verification failed; please try again",
                400,
                upstream_code="AUTH_TURNSTILE_FAILED",
            )
        if self.mode == "bad_creds" or password == "wrong":
            raise WisemanError(ErrorCode.INVALID_CREDENTIALS, "Invalid username or password", 401)
        if self.mode == "rate_limit":
            raise WisemanError(ErrorCode.RATE_LIMITED, "Too many attempts", 429, retryable=True)
        return self._build_login_result(username)

    async def login_with_tokens(
        self, username: str, tokens: dict, *, cookies=None
    ) -> LoginResult:
        self.last_tokens = tokens
        self.last_cookies = cookies
        return self._build_login_result(username)

    def _build_login_result(self, username: str) -> LoginResult:
        return LoginResult(
            user=UserInfo(id="u1", username=username, name="Test Student", role="student"),
            programmes=[
                ProgrammeInfo(
                    id="p1",
                    name="EB Reading",
                    short_name="EB",
                    slug="eb",
                    launch_url="https://lms1.wiseman.com.hk/lms/user/otpLogin.do",
                    source="portal",
                )
            ],
            active_programme_id="p1",
            levels=[
                LevelInfo(id="lvl3", name="EB Level 3", active=True),
                LevelInfo(id="lvl4", name="EB Level 4", active=False),
            ],
            active_level_id="lvl3",
            lessons=[
                LessonItem(
                    lesson_id="les1",
                    level_id="lvl3",
                    section="main",
                    category="teachers_pick",
                    theme="Social Issues",
                    module="Module 1",
                    title="Lesson 1",
                    status="new",
                    status_detail="New",
                    score=None,
                    score_text="-",
                    selectable=True,
                ),
                LessonItem(
                    lesson_id="les2",
                    level_id="lvl3",
                    section="main",
                    category="students_pick",
                    theme="Social Issues",
                    module="Module 1",
                    title="Lesson 2",
                    status="new",
                    status_detail="New",
                    score=None,
                    score_text="-",
                    selectable=True,
                ),
            ],
        )

    async def select_level(self, level_id: str) -> None:
        self.active_level_id = level_id

    async def fetch_levels(self):
        return [LevelInfo(id=self.active_level_id, name="Level", active=True)], self.active_level_id

    async def fetch_lessons(self, level_id: str | None = None):
        lvl = level_id or self.active_level_id
        return [
            LessonItem(
                lesson_id=f"{lvl}_l1",
                level_id=lvl,
                section="main",
                title=f"Lesson for {lvl}",
                status="new",
                selectable=True,
            )
        ]

    async def submit_lesson_score(
        self,
        lesson_id: str,
        level_id: str,
        score: int,
        lesson_status: str,
        from_param: str = "lesson",
    ) -> SubmitResult:
        self.calls += 1
        if self.mode == "retry_once" and self.calls == 1:
            raise WisemanError(ErrorCode.UPSTREAM_ERROR, "Transient 502", 502, retryable=True)
        if self.mode == "duplicate_login":
            raise WisemanError(ErrorCode.DUPLICATE_LOGIN, "Duplicate login", 409, retryable=False)
        if self.mode == "slow":
            await asyncio.sleep(0.3)
        return SubmitResult(
            score=score,
            lesson_status=lesson_status,
            http_status=200,
        )

    async def logout(self) -> None:
        self.logged_out = True

    async def aclose(self) -> None:
        self.closed = True


class FakeVncSession:
    def __init__(self, session_id: str, username: str) -> None:
        self.id = session_id
        self.username = username
        self.remaining_seconds = 300
        self.captured_cookies = [
            {
                "name": "portal_sess",
                "value": "cookie-value",
                "domain": "portal.wiseman.com.hk",
                "path": "/",
            }
        ]

    async def wait_for_tokens(self) -> dict:
        return {
            "accessToken": "vnc-at",
            "refreshToken": "vnc-rt",
            "user": {"id": "u1", "username": self.username, "name": "Test Student"},
        }


class FakeVncLoginManager:
    def __init__(self) -> None:
        self.sessions: dict[str, FakeVncSession] = {}
        self.removed: list[str] = []
        self.cancelled: list[str] = []

    def start_sweeper(self) -> None:
        pass

    async def close_all(self) -> None:
        pass

    async def start_session(self, username: str) -> FakeVncSession:
        self.start_usernames = getattr(self, "start_usernames", [])
        self.start_usernames.append(username)
        session = FakeVncSession(f"vnc-{len(self.sessions) + 1}", username)
        self.sessions[session.id] = session
        return session

    def get(self, session_id: str):
        return self.sessions.get(session_id)

    async def remove(self, session_id: str) -> None:
        self.removed.append(session_id)
        self.sessions.pop(session_id, None)

    async def cancel(self, session_id: str) -> bool:
        self.cancelled.append(session_id)
        return self.sessions.pop(session_id, None) is not None


@pytest.mark.asyncio
async def test_vnc_browser_login_flow() -> None:
    vnc = FakeVncLoginManager()
    clients: list[FakeWisemanClient] = []

    def factory() -> FakeWisemanClient:
        c = FakeWisemanClient()
        clients.append(c)
        return c

    app = create_app(
        session_manager=SessionManager(ttl_seconds=60),
        client_factory=factory,
        vnc_login_manager=vnc,
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        legacy = await client.post(
            "/api/auth/browser/start",
            json={"username": "hkcnp12345", "password": "pw"},
        )
        assert legacy.status_code == 200
        assert legacy.json() == {"mode": "legacy"}

        started = await client.post(
            "/api/auth/browser/start",
            json={"username": "stu"},
        )
        assert started.status_code == 200
        data = started.json()
        assert data["mode"] == "vnc"
        assert data["ws_path"] == f"/api/auth/browser/{data['session_id']}/vnc"
        assert data["expires_in"] == 300
        assert vnc.start_usernames == ["stu"]

        completed = await client.post(
            f"/api/auth/browser/{data['session_id']}/complete"
        )
        assert completed.status_code == 200
        body = completed.json()
        assert body["session_token"]
        assert body["user"]["name"] == "Test Student"
        assert clients[-1].last_tokens["accessToken"] == "vnc-at"
        assert clients[-1].last_cookies == [
            {
                "name": "portal_sess",
                "value": "cookie-value",
                "domain": "portal.wiseman.com.hk",
                "path": "/",
            }
        ]
        assert data["session_id"] in vnc.removed

        missing = await client.post("/api/auth/browser/unknown/complete")
        assert missing.status_code == 404

        cancel_res = await client.post(
            "/api/auth/browser/unknown/cancel"
        )
        assert cancel_res.status_code == 200
        assert cancel_res.json() == {"ok": True}


@pytest.mark.asyncio
async def test_direct_login_rejects_reused_turnstile_token() -> None:
    clients: list[FakeWisemanClient] = []

    def factory() -> FakeWisemanClient:
        c = FakeWisemanClient()
        clients.append(c)
        return c

    app = create_app(
        session_manager=SessionManager(ttl_seconds=60),
        client_factory=factory,
        turnstile_guard=TurnstileTokenGuard(ttl_seconds=60),
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        first = await client.post(
            "/api/auth/login",
            json={
                "username": "stu",
                "password": "secret",
                "turnstile_token": "one-time-token",
            },
        )
        assert first.status_code == 200

        second = await client.post(
            "/api/auth/login",
            json={
                "username": "stu",
                "password": "secret",
                "turnstile_token": "one-time-token",
            },
        )
        assert second.status_code == 400
        assert second.json()["error"]["code"] == "TURNSTILE_FAILED"

    assert len(clients) == 1
    assert clients[0].turnstile_tokens == ["one-time-token"]


@pytest.mark.asyncio
async def test_turnstile_failure_logs_safe_diagnostics(caplog) -> None:
    caplog.set_level(logging.INFO, logger="wiseman.auth")
    app = create_app(
        session_manager=SessionManager(ttl_seconds=60),
        client_factory=lambda: FakeWisemanClient(mode="turnstile_fail"),
        turnstile_guard=TurnstileTokenGuard(ttl_seconds=60),
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        resp = await client.post(
            "/api/auth/login",
            json={
                "username": "stu",
                "password": "super-secret-password",
                "turnstile_token": "super-secret-turnstile-token",
                "turnstile_status": "expired",
                "turnstile_error_code": "timeout-or-duplicate",
            },
        )
        assert resp.status_code == 400
        assert resp.json()["error"]["code"] == "TURNSTILE_FAILED"

    logged = "\n".join(r.getMessage() for r in caplog.records)
    assert "direct_token" in logged
    assert "submit_upstream" in logged
    assert "AUTH_TURNSTILE_FAILED" in logged
    assert "expired" in logged
    assert "super-secret-password" not in logged
    assert "super-secret-turnstile-token" not in logged


@pytest.mark.asyncio
async def test_login_errors_and_success_lifecycle() -> None:
    holder: list[FakeWisemanClient] = []

    def factory() -> FakeWisemanClient:
        c = FakeWisemanClient()
        holder.append(c)
        return c

    app = create_app(session_manager=SessionManager(ttl_seconds=60), client_factory=factory)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        r_bad = await client.post("/api/auth/login", json={"username": "stu", "password": "wrong"})
        assert r_bad.status_code == 401
        assert r_bad.json()["error"]["code"] == "INVALID_CREDENTIALS"
        assert holder[-1].closed is True

        r_ts = await client.get("/api/auth/turnstile")
        assert r_ts.status_code == 200
        assert r_ts.json()["siteKey"] == "test-key"

        r_ok = await client.post(
            "/api/auth/login",
            json={"username": "stu", "password": "secret", "turnstile_token": "ts-test"},
        )
        assert r_ok.status_code == 200
        assert holder[-1].last_turnstile_token == "ts-test"
        data = r_ok.json()
        token = data["session_token"]
        assert data["user"]["name"] == "Test Student"
        assert len(data["lessons"]) == 2

        r_status = await client.get("/api/session/status", headers={"X-Session-Token": token})
        assert r_status.status_code == 200
        assert r_status.json()["authenticated"] is True

        r_lvl = await client.get(
            "/api/courses/lessons?level_id=lvl4", headers={"X-Session-Token": token}
        )
        assert r_lvl.status_code == 200
        assert r_lvl.json()["active_level_id"] == "lvl4"
        assert r_lvl.json()["lessons"][0]["lesson_id"] == "lvl4_l1"

        r_out = await client.post("/api/auth/logout", headers={"X-Session-Token": token})
        assert r_out.status_code == 200
        assert holder[-1].logged_out is True
        assert holder[-1].closed is True

        r_after = await client.get("/api/session/status", headers={"X-Session-Token": token})
        assert r_after.status_code == 401
        assert r_after.json()["error"]["code"] == "SESSION_EXPIRED"


@pytest.mark.asyncio
async def test_task_sse_streaming_and_retry() -> None:
    app = create_app(
        session_manager=SessionManager(ttl_seconds=60),
        client_factory=lambda: FakeWisemanClient(mode="retry_once"),
    )
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        login_res = await client.post("/api/auth/login", json={"username": "stu", "password": "pw"})
        token = login_res.json()["session_token"]

        task_res = await client.post(
            "/api/tasks",
            headers={"X-Session-Token": token},
            json={
                "lessons": [
                    {"lesson_id": "les1", "level_id": "lvl3", "title": "Lesson 1"},
                    {"lesson_id": "les2", "level_id": "lvl3", "title": "Lesson 2"},
                ],
                "config": {
                    "score_mode": "fixed",
                    "score_fixed": 98,
                    "lesson_status": "completed",
                    "delay_min_sec": 0,
                    "delay_max_sec": 0,
                    "max_retries": 2,
                },
            },
        )
        assert task_res.status_code == 200
        task_id = task_res.json()["task_id"]

        events: list[dict] = []
        async with client.stream(
            "GET",
            f"/api/tasks/{task_id}/events",
            headers={"X-Session-Token": token},
        ) as sse:
            assert sse.status_code == 200
            async for line in sse.aiter_lines():
                if line.startswith("data: "):
                    events.append(json.loads(line[6:]))

        event_types = [e["type"] for e in events]
        assert "task_started" in event_types
        assert "item_retry" in event_types
        assert event_types.count("item_succeeded") == 2
        assert event_types[-1] == "task_finished"

        summary = (
            await client.get(f"/api/tasks/{task_id}", headers={"X-Session-Token": token})
        ).json()
        assert summary["status"] == "completed"
        assert summary["succeeded"] == 2
        assert summary["items"][0]["attempts"] == 2
        assert summary["items"][0]["submitted_score"] == 98


@pytest.mark.asyncio
async def test_fatal_duplicate_login_aborts_remaining_items() -> None:
    app = create_app(
        session_manager=SessionManager(ttl_seconds=60),
        client_factory=lambda: FakeWisemanClient(mode="duplicate_login"),
    )
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        token = (
            await client.post("/api/auth/login", json={"username": "stu", "password": "pw"})
        ).json()["session_token"]

        task_id = (
            await client.post(
                "/api/tasks",
                headers={"X-Session-Token": token},
                json={
                    "lessons": [
                        {"lesson_id": "les1", "level_id": "lvl3", "title": "Lesson 1"},
                        {"lesson_id": "les2", "level_id": "lvl3", "title": "Lesson 2"},
                    ],
                    "config": {"delay_min_sec": 0, "delay_max_sec": 0, "max_retries": 3},
                },
            )
        ).json()["task_id"]

        await asyncio.sleep(0.1)
        summary = (
            await client.get(f"/api/tasks/{task_id}", headers={"X-Session-Token": token})
        ).json()
        assert summary["status"] == "failed"
        assert summary["failed"] == 1
        assert summary["skipped"] == 1
        assert summary["items"][0]["error_code"] == "DUPLICATE_LOGIN"
        assert summary["items"][1]["status"] == "skipped"


@pytest.mark.asyncio
async def test_task_cancellation() -> None:
    app = create_app(
        session_manager=SessionManager(ttl_seconds=60),
        client_factory=lambda: FakeWisemanClient(mode="slow"),
    )
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        token = (
            await client.post("/api/auth/login", json={"username": "stu", "password": "pw"})
        ).json()["session_token"]

        task_id = (
            await client.post(
                "/api/tasks",
                headers={"X-Session-Token": token},
                json={
                    "lessons": [
                        {"lesson_id": "les1", "level_id": "lvl3", "title": "Lesson 1"},
                        {"lesson_id": "les2", "level_id": "lvl3", "title": "Lesson 2"},
                    ],
                    "config": {"delay_min_sec": 5, "delay_max_sec": 5},
                },
            )
        ).json()["task_id"]

        await asyncio.sleep(0.05)
        cancel_res = await client.post(
            f"/api/tasks/{task_id}/cancel", headers={"X-Session-Token": token}
        )
        assert cancel_res.status_code == 200

        await asyncio.sleep(0.35)
        summary = (
            await client.get(f"/api/tasks/{task_id}", headers={"X-Session-Token": token})
        ).json()
        assert summary["status"] == "cancelled"
        assert summary["items"][1]["status"] == "skipped"
