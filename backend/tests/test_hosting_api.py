"""API integration tests for account hosting endpoints and login lifecycle hooks."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone
import json
import logging
from pathlib import Path
import time
from types import SimpleNamespace

import httpx
import pytest

import app.main as main_module
from app.hosting_schedule import from_iso
from app.hosting_service import HostingService
from app.hosting_store import HostingStore
from app.main import create_app
from app.models import LessonItem, LevelInfo, ProgrammeInfo, UserInfo
from app.session_store import SessionManager
from app.wiseman_client import LoginResult

SCHEDULE = "0 0 * * 0"
TIMEZONE = "Asia/Hong_Kong"
PROGRAMME = ProgrammeInfo(
    id="p1",
    name="EB Reading",
    short_name="EB",
    slug="eb",
    launch_url="https://lms1.wiseman.com.hk/lms/user/otpLogin.do",
    source="portal",
)


class FakeApiClient:
    def __init__(self, refresh_token: str) -> None:
        self.refresh_token = refresh_token
        self.logged_out = False
        self.closed = False
        self.token_listener = None
        self.exported_programmes: list[ProgrammeInfo | None] = []

    async def login(
        self, username: str, password: str, turnstile_token: str | None = None
    ) -> LoginResult:
        return LoginResult(
            user=UserInfo(
                id="u1", username=username, name="Test Student", role="student"
            ),
            programmes=[PROGRAMME],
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
                    title="Lesson 1",
                    status="new",
                    selectable=True,
                )
            ],
        )

    def set_token_listener(self, listener) -> None:
        self.token_listener = listener

    def export_session_state(
        self, *, user_id: str, programme: ProgrammeInfo | None
    ) -> dict:
        self.exported_programmes.append(programme)
        return {
            "version": 1,
            "is_legacy": False,
            "refresh_token": self.refresh_token,
            "portal_base": "https://portal.wiseman.com.hk",
            "lms_base_url": "https://lms1.wiseman.com.hk",
            "user_id": user_id,
            "programme": programme.model_dump() if programme is not None else None,
        }

    async def logout(self) -> None:
        self.logged_out = True

    async def aclose(self) -> None:
        self.closed = True


class FakeVncLoginManager:
    def start_sweeper(self) -> None:
        pass

    async def close_all(self) -> None:
        pass


def make_factory() -> tuple[list[FakeApiClient], callable]:
    clients: list[FakeApiClient] = []

    def factory() -> FakeApiClient:
        client = FakeApiClient(refresh_token=f"rt-{len(clients) + 1}")
        clients.append(client)
        return client

    return clients, factory


def make_app(
    tmp_path: Path, factory
) -> tuple[object, HostingStore, HostingService]:
    store = HostingStore(tmp_path / "hosting.db")
    service = HostingService(
        store=store,
        client_factory=factory,
        schedule=SCHEDULE,
        timezone=TIMEZONE,
        scheduler_interval=3600,
        delay_range=(0.0, 0.0),
        retry_backoff_sec=0.0,
        max_retries=0,
    )
    app = create_app(
        session_manager=SessionManager(ttl_seconds=60),
        client_factory=factory,
        vnc_login_manager=FakeVncLoginManager(),
        hosting_service=service,
    )
    return app, store, service


async def login(client: httpx.AsyncClient, username: str) -> str:
    response = await client.post(
        "/api/auth/login", json={"username": username, "password": "secret"}
    )
    assert response.status_code == 200, response.text
    return response.json()["session_token"]


async def enable_hosting(
    client: httpx.AsyncClient,
    token: str,
    *,
    score_min: int = 70,
    score_max: int = 90,
) -> dict:
    response = await client.put(
        "/api/hosting",
        headers={"X-Session-Token": token},
        json={"enabled": True, "score_min": score_min, "score_max": score_max},
    )
    assert response.status_code == 200, response.text
    return response.json()["hosting"]


def assert_future(iso_value: str | None) -> None:
    assert iso_value is not None
    assert from_iso(iso_value) > datetime.now(timezone.utc)


@pytest.mark.asyncio
async def test_enable_update_get_and_no_credentials_or_schedule_edit(
    tmp_path: Path,
) -> None:
    clients, factory = make_factory()
    app, _, _ = make_app(tmp_path, factory)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        token = await login(client, "alice")
        headers = {"X-Session-Token": token}

        initial = await client.get("/api/hosting", headers=headers)
        assert initial.status_code == 200
        assert initial.json() == {"hosting": None}

        updated = await client.put(
            "/api/hosting",
            headers=headers,
            json={"enabled": True, "score_min": 70, "score_max": 90},
        )
        assert updated.status_code == 200
        hosting = updated.json()["hosting"]
        assert hosting["enabled"] is True
        assert hosting["status"] == "idle"
        assert hosting["reauth_required"] is False
        assert hosting["score_min"] == 70
        assert hosting["score_max"] == 90
        assert hosting["schedule"] == SCHEDULE
        assert hosting["timezone"] == TIMEZONE
        assert_future(hosting["next_run_at"])

        for score_min, score_max in ((100, 100), (0, 100)):
            boundary = await client.put(
                "/api/hosting",
                headers=headers,
                json={
                    "enabled": True,
                    "score_min": score_min,
                    "score_max": score_max,
                },
            )
            assert boundary.status_code == 200, boundary.text
            assert boundary.json()["hosting"]["score_min"] == score_min
            assert boundary.json()["hosting"]["score_max"] == score_max

        payload_text = json.dumps(updated.json(), ensure_ascii=False).lower()
        assert "refresh" not in payload_text
        assert "credential" not in payload_text

        extra = await client.put(
            "/api/hosting",
            headers=headers,
            json={
                "enabled": True,
                "score_min": 70,
                "score_max": 90,
                "interval_minutes": 60,
            },
        )
        assert extra.status_code == 422

        invalid = await client.put(
            "/api/hosting",
            headers=headers,
            json={"enabled": True, "score_min": 95, "score_max": 90},
        )
        assert invalid.status_code == 422

        fetched = await client.get("/api/hosting", headers=headers)
        assert fetched.status_code == 200
        hosting = fetched.json()["hosting"]
        assert hosting["score_min"] == 0
        assert hosting["score_max"] == 100
        assert hosting["status"] == "idle"
        text = json.dumps(fetched.json(), ensure_ascii=False).lower()
        assert "refresh" not in text
        assert "credential" not in text


@pytest.mark.asyncio
async def test_account_isolation(tmp_path: Path) -> None:
    clients, factory = make_factory()
    app, _, _ = make_app(tmp_path, factory)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        token_a = await login(client, "alice")
        await enable_hosting(client, token_a)

        token_b = await login(client, "bob")
        headers_b = {"X-Session-Token": token_b}

        fetched = await client.get("/api/hosting", headers=headers_b)
        assert fetched.status_code == 200
        assert fetched.json() == {"hosting": None}

        deleted = await client.delete("/api/hosting", headers=headers_b)
        assert deleted.status_code == 404
        assert deleted.json()["error"]["code"] == "HOSTING_NOT_FOUND"

        run_now = await client.post("/api/hosting/run-now", headers=headers_b)
        assert run_now.status_code == 404
        assert run_now.json()["error"]["code"] == "HOSTING_NOT_FOUND"

        still_there = await client.get(
            "/api/hosting", headers={"X-Session-Token": token_a}
        )
        assert still_there.json()["hosting"] is not None


@pytest.mark.asyncio
async def test_logout_keeps_upstream_credential_for_hosted_account_only(
    tmp_path: Path,
) -> None:
    clients, factory = make_factory()
    app, _, _ = make_app(tmp_path, factory)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        token_a = await login(client, "Alice")
        await enable_hosting(client, token_a)
        token_b = await login(client, "Bob")
        client_a, client_b = clients

        logout_a = await client.post(
            "/api/auth/logout", headers={"X-Session-Token": token_a}
        )
        assert logout_a.status_code == 200
        assert client_a.logged_out is False
        assert client_a.closed is True

        logout_b = await client.post(
            "/api/auth/logout", headers={"X-Session-Token": token_b}
        )
        assert logout_b.status_code == 200
        assert client_b.logged_out is True
        assert client_b.closed is True


@pytest.mark.asyncio
async def test_logout_with_expired_present_hosted_session_skips_upstream_logout(
    tmp_path: Path,
) -> None:
    clients, factory = make_factory()
    app, _, _ = make_app(tmp_path, factory)
    manager: SessionManager = app.state.session_manager
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        token = await login(client, "Alice")
        await enable_hosting(client, token)
        ctx = manager.peek_session(token)
        assert ctx is not None
        ctx.expires_at = time.monotonic() - 1

        logout = await client.post(
            "/api/auth/logout", headers={"X-Session-Token": token}
        )
        assert logout.status_code == 200
        assert clients[0].logged_out is False
        assert clients[0].closed is True
        assert manager.peek_session(token) is None


@pytest.mark.asyncio
async def test_login_succeeds_when_hosting_sync_fails(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    clients, factory = make_factory()
    app, _, service = make_app(tmp_path, factory)

    async def boom(ctx) -> None:
        raise RuntimeError("hosting store unavailable")

    service.on_login = boom  # type: ignore[method-assign]
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        with caplog.at_level(logging.ERROR, logger="app.main"):
            response = await client.post(
                "/api/auth/login", json={"username": "alice", "password": "secret"}
            )
        assert response.status_code == 200, response.text
        token = response.json()["session_token"]
        status = await client.get(
            "/api/session/status", headers={"X-Session-Token": token}
        )
        assert status.status_code == 200
        assert "Hosting login sync failed" in caplog.text


@pytest.mark.asyncio
async def test_login_overwrites_credential_clears_reauth_and_does_not_unpause(
    tmp_path: Path,
) -> None:
    clients, factory = make_factory()
    app, store, _ = make_app(tmp_path, factory)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        token = await login(client, "alice")
        await enable_hosting(client, token)

        record = store.get_account("alice")
        assert record is not None
        record.reauth_required = True
        record.next_run_at = None
        store.save_account(record)

        token = await login(client, "alice")
        fresh_client = clients[-1]
        record = store.get_account("alice")
        assert record is not None
        assert record.reauth_required is False
        assert_future(record.next_run_at)
        expected = fresh_client.export_session_state(
            user_id="u1", programme=PROGRAMME
        )
        assert store.decrypt_json(record.credential_ciphertext) == expected
        assert (
            store.decrypt_json(record.credential_ciphertext)["refresh_token"]
            == fresh_client.refresh_token
        )

        paused = await client.put(
            "/api/hosting",
            headers={"X-Session-Token": token},
            json={"enabled": False, "score_min": 70, "score_max": 90},
        )
        assert paused.status_code == 200
        assert paused.json()["hosting"]["status"] == "paused"
        assert paused.json()["hosting"]["next_run_at"] is None

        token = await login(client, "alice")
        record = store.get_account("alice")
        assert record is not None
        assert record.enabled is False
        assert record.reauth_required is False
        assert record.next_run_at is None
        fetched = await client.get(
            "/api/hosting", headers={"X-Session-Token": token}
        )
        assert fetched.json()["hosting"]["status"] == "paused"
        assert fetched.json()["hosting"]["next_run_at"] is None


@pytest.mark.asyncio
async def test_run_now_conflict_and_delete(tmp_path: Path) -> None:
    clients, factory = make_factory()
    app, store, _ = make_app(tmp_path, factory)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        token = await login(client, "alice")
        await enable_hosting(client, token)
        headers = {"X-Session-Token": token}

        record = store.get_account("alice")
        assert record is not None
        record.running_run_id = "r1"
        store.save_account(record)
        conflict = await client.post("/api/hosting/run-now", headers=headers)
        assert conflict.status_code == 409
        assert conflict.json()["error"]["code"] == "HOSTING_CONFLICT"

        record = store.get_account("alice")
        assert record is not None
        record.running_run_id = None
        record.reauth_required = True
        store.save_account(record)
        reauth = await client.post("/api/hosting/run-now", headers=headers)
        assert reauth.status_code == 409
        assert reauth.json()["error"]["code"] == "HOSTING_REAUTH_REQUIRED"

        record = store.get_account("alice")
        assert record is not None
        record.running_run_id = None
        record.reauth_required = False
        record.enabled = True
        store.save_account(record)
        started = await client.post("/api/hosting/run-now", headers=headers)
        assert started.status_code == 200
        assert started.json()["hosting"]["status"] == "idle"

        deleted = await client.delete("/api/hosting", headers=headers)
        assert deleted.status_code == 200
        assert deleted.json() == {"ok": True}

        fetched = await client.get("/api/hosting", headers=headers)
        assert fetched.status_code == 200
        assert fetched.json() == {"hosting": None}


@pytest.mark.asyncio
async def test_put_while_reauth_recaptures_current_session_credential(
    tmp_path: Path,
) -> None:
    clients, factory = make_factory()
    app, store, _ = make_app(tmp_path, factory)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        token = await login(client, "alice")
        await enable_hosting(client, token)

        record = store.get_account("alice")
        assert record is not None
        record.reauth_required = True
        record.next_run_at = None
        store.save_account(record)

        updated = await client.put(
            "/api/hosting",
            headers={"X-Session-Token": token},
            json={"enabled": True, "score_min": 60, "score_max": 80},
        )
        assert updated.status_code == 200, updated.text
        hosting = updated.json()["hosting"]
        assert hosting["reauth_required"] is False
        assert hosting["status"] == "idle"
        assert hosting["score_min"] == 60
        assert hosting["score_max"] == 80
        assert_future(hosting["next_run_at"])

        record = store.get_account("alice")
        assert record is not None
        assert record.reauth_required is False
        assert_future(record.next_run_at)
        state = store.decrypt_json(record.credential_ciphertext)
        assert state["refresh_token"] == clients[0].refresh_token


@pytest.mark.asyncio
async def test_default_endpoint_over_hosting_does_not_expose_tokens(
    tmp_path: Path,
) -> None:
    clients, factory = make_factory()
    app, _, _ = make_app(tmp_path, factory)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        login_response = await client.post(
            "/api/auth/login", json={"username": "alice", "password": "secret"}
        )
        token = login_response.json()["session_token"]
        await enable_hosting(client, token)
        fetched = await client.get(
            "/api/hosting", headers={"X-Session-Token": token}
        )
        combined = (login_response.text + fetched.text).lower()
        assert "refresh_token" not in combined
        assert "access_token" not in combined
        assert "credential" not in combined
        assert clients[0].refresh_token.lower() not in combined


def test_session_manager_has_active_task_for() -> None:
    client = FakeApiClient(refresh_token="rt")
    manager = SessionManager(ttl_seconds=60)
    ctx = manager.create_session(
        client=client,
        user=UserInfo(id="u1", username="Alice", name="Alice"),
        programmes=[],
        active_programme_id=None,
        levels=[],
        active_level_id=None,
    )
    assert manager.has_active_task_for(" alice ") is False
    assert manager.has_active_task_for("bob") is False

    ctx.active_task_id = "t1"
    ctx.tasks["t1"] = SimpleNamespace(status="queued")
    assert manager.has_active_task_for("alice") is True
    ctx.tasks["t1"] = SimpleNamespace(status="running")
    assert manager.has_active_task_for("ALICE") is True
    for status in ("completed", "cancelled", "failed"):
        ctx.tasks["t1"] = SimpleNamespace(status=status)
        assert manager.has_active_task_for("alice") is False

    ctx.tasks["t1"] = SimpleNamespace(status="running")
    ctx.active_task_id = None
    assert manager.has_active_task_for("alice") is False

    # Active tasks in expired-but-present sessions still defer hosting.
    ctx.active_task_id = "t1"
    ctx.tasks["t1"] = SimpleNamespace(status="running")
    ctx.expires_at = time.monotonic() - 1
    assert manager.has_active_task_for("alice") is True

    # peek_session returns expired contexts without touching their TTL.
    expired_at = ctx.expires_at
    assert manager.peek_session(ctx.token) is ctx
    assert ctx.expires_at == expired_at
    assert manager.peek_session("missing") is None
    assert manager.has_active_session_for("alice") is False
    ctx.expires_at = time.monotonic() + 60
    assert manager.has_active_session_for(" ALICE ") is True
    assert manager.has_active_session_for("bob") is False


def test_default_hosting_service_skips_interactive_busy_accounts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        main_module,
        "settings",
        replace(main_module.settings, hosting_db_path=tmp_path / "hosting.db"),
    )
    clients, factory = make_factory()
    manager = SessionManager(ttl_seconds=60)
    app = main_module.create_app(
        session_manager=manager,
        client_factory=factory,
        vnc_login_manager=FakeVncLoginManager(),
    )
    service = app.state.hosting_service
    ctx = manager.create_session(
        client=clients[0] if clients else factory(),
        user=UserInfo(id="u1", username="Alice", name="Alice"),
        programmes=[],
        active_programme_id=None,
        levels=[],
        active_level_id=None,
    )
    assert service._is_interactive_busy is not None
    assert service._is_interactive_busy("alice") is False
    assert service._is_interactive_logged_in is not None
    assert service._is_interactive_logged_in("alice") is True
    ctx.active_task_id = "t1"
    ctx.tasks["t1"] = SimpleNamespace(status="running")
    assert service._is_interactive_busy("alice") is True
    ctx.expires_at = time.monotonic() - 1
    assert service._is_interactive_logged_in("alice") is False


@pytest.mark.asyncio
async def test_custom_hosting_service_without_busy_callback_unaffected(
    tmp_path: Path,
) -> None:
    clients, factory = make_factory()
    app, _, _ = make_app(tmp_path, factory)
    service = app.state.hosting_service
    assert service._is_interactive_busy is None
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        token = await login(client, "alice")
        hosting = await enable_hosting(client, token)
        assert hosting["enabled"] is True
