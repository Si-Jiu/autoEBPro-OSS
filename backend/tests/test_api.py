"""Integration tests for FastAPI endpoints, session management, and SSE task runner."""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from app.errors import ErrorCode, WisemanError
from app.main import create_app
from app.models import LessonItem, LevelInfo, ProgrammeInfo, UserInfo
from app.session_store import SessionManager
from app.wiseman_client import LoginResult, SubmitResult


class FakeWisemanClient:
    def __init__(self, mode: str = "ok") -> None:
        self.mode = mode
        self.active_level_id = "lvl3"
        self.calls = 0
        self.logged_out = False
        self.closed = False

    async def login(self, username: str, password: str) -> LoginResult:
        if self.mode == "bad_creds" or password == "wrong":
            raise WisemanError(ErrorCode.INVALID_CREDENTIALS, "Invalid username or password", 401)
        if self.mode == "rate_limit":
            raise WisemanError(ErrorCode.RATE_LIMITED, "Too many attempts", 429, retryable=True)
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

        r_ok = await client.post("/api/auth/login", json={"username": "stu", "password": "secret"})
        assert r_ok.status_code == 200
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
