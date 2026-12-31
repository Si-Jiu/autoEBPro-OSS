"""Tests for the hosting scheduler and execution service."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import inspect
import logging
import time
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.errors import ErrorCode, WisemanError
from app.hosting_schedule import next_occurrence, to_iso
from app.hosting_service import HostingService, select_hosted_programme
from app.hosting_store import HostedAccountRecord, HostedRunRecord, HostingStore
from app.models import (
    HostingUpdateRequest,
    HostingAccountView,
    LessonItem,
    LevelInfo,
    ProgrammeInfo,
    UserInfo,
)
from app.session_store import SessionContext
from app.wiseman_client import SubmitResult

FIXED_NOW = datetime(2026, 1, 1, 10, 0, tzinfo=timezone.utc)
PROGRAMME = ProgrammeInfo(
    id="p-eb",
    name="English Builder",
    short_name="EB",
    slug="eb",
    launch_url="https://lms1.wiseman.com.hk/lms/user/otpLogin.do",
    source="portal",
)


def portal_state(
    *,
    refresh_token: str = "rt-1",
    user_id: str = "u1",
    programme: ProgrammeInfo | None = PROGRAMME,
) -> dict:
    return {
        "version": 1,
        "is_legacy": False,
        "refresh_token": refresh_token,
        "portal_base": "https://portal.wiseman.com.hk",
        "lms_base_url": "https://lms1.wiseman.com.hk",
        "user_id": user_id,
        "programme": programme.model_dump() if programme is not None else None,
    }


def legacy_state() -> dict:
    return {
        "version": 1,
        "is_legacy": True,
        "cookies": [
            {
                "name": "JSESSIONID",
                "value": "cookie-1",
                "domain": "2021-lms1.wiseman.com.hk",
                "path": "/lms",
                "secure": False,
            }
        ],
        "portal_base": "https://portal.wiseman.com.hk",
        "lms_base_url": "https://2021-lms1.wiseman.com.hk",
        "user_id": "",
        "programme": None,
    }


class FakeHostingClient:
    def __init__(
        self,
        *,
        refresh_token: str = "rt-1",
        is_legacy: bool = False,
        levels: list[LevelInfo] | None = None,
        lessons_by_level: dict[str, list[LessonItem]] | None = None,
        on_submit=None,
    ) -> None:
        self.refresh_token = refresh_token
        self.is_legacy = is_legacy
        self.levels = levels if levels is not None else [
            LevelInfo(id="lvl3", name="Level 3", active=True),
            LevelInfo(id="lvl4", name="Level 4", active=False),
        ]
        self.lessons_by_level = lessons_by_level or {}
        self.on_submit = on_submit
        self.token_listener = None
        self.restored_state = None
        self.refresh_calls = 0
        self.refresh_error: BaseException | None = None
        self.rotate_refresh_to: str | None = None
        self.launch_calls: list[tuple[ProgrammeInfo, str]] = []
        self.select_calls: list[str] = []
        self.fetch_lessons_calls: list[str | None] = []
        self.submits: list[dict] = []
        self.call_count = 0
        self.closed = False
        self.logged_out = False
        self.logout_error: BaseException | None = None
        self.export_error: BaseException | None = None
        self.exported_programmes: list[ProgrammeInfo | None] = []
        self.active_level_id: str | None = None

    def restore_session_state(self, state: dict) -> None:
        self.restored_state = dict(state)
        self.is_legacy = bool(state.get("is_legacy"))
        if state.get("refresh_token"):
            self.refresh_token = str(state["refresh_token"])

    def set_token_listener(self, listener) -> None:
        self.token_listener = listener

    async def refresh_access_token(self) -> None:
        self.refresh_calls += 1
        if self.refresh_error is not None:
            raise self.refresh_error
        if self.rotate_refresh_to is not None:
            self.refresh_token = self.rotate_refresh_to
            if self.token_listener is not None:
                self.token_listener()

    async def launch_programme(self, programme: ProgrammeInfo, user_id: str) -> None:
        self.launch_calls.append((programme, user_id))

    async def fetch_levels(self):
        active = next(
            (lvl.id for lvl in self.levels if lvl.active),
            self.levels[0].id if self.levels else None,
        )
        return list(self.levels), active

    async def select_level(self, level_id: str) -> None:
        self.select_calls.append(level_id)
        self.active_level_id = level_id

    async def fetch_lessons(self, level_id: str | None = None) -> list[LessonItem]:
        target = level_id or self.active_level_id
        self.fetch_lessons_calls.append(target)
        return list(self.lessons_by_level.get(target or "", []))

    async def submit_lesson_score(
        self,
        lesson_id: str,
        level_id: str,
        score: int,
        lesson_status: str,
        from_param: str = "lesson",
    ) -> SubmitResult:
        self.submits.append(
            {
                "lesson_id": lesson_id,
                "level_id": level_id,
                "score": score,
                "lesson_status": lesson_status,
                "from_param": from_param,
            }
        )
        self.call_count += 1
        if self.on_submit is not None:
            result = self.on_submit(self, self.call_count, lesson_id, level_id)
            if inspect.isawaitable(result):
                result = await result
            if isinstance(result, BaseException):
                raise result
        return SubmitResult(score=score, lesson_status=lesson_status, http_status=200)

    def export_session_state(
        self, *, user_id: str, programme: ProgrammeInfo | None
    ) -> dict:
        self.exported_programmes.append(programme)
        if self.export_error is not None:
            raise self.export_error
        if self.is_legacy:
            state = legacy_state()
            state["user_id"] = user_id
            state["programme"] = programme.model_dump() if programme is not None else None
            return state
        return portal_state(
            refresh_token=self.refresh_token, user_id=user_id, programme=programme
        )

    async def logout(self) -> None:
        if self.logout_error is not None:
            raise self.logout_error
        self.logged_out = True

    async def aclose(self) -> None:
        self.closed = True


def make_ctx(
    client: FakeHostingClient,
    *,
    username: str = "alice",
    user_id: str = "u1",
    programmes: list[ProgrammeInfo] | None = None,
    active_programme_id: str | None = "p-eb",
    levels: list[LevelInfo] | None = None,
) -> SessionContext:
    mono = time.monotonic()
    return SessionContext(
        token="session-token",
        client=client,  # type: ignore[arg-type]
        user=UserInfo(id=user_id, username=username, name=username.title()),
        programmes=programmes
        if programmes is not None
        else [PROGRAMME],
        active_programme_id=active_programme_id,
        levels=levels
        if levels is not None
        else [
            LevelInfo(id="lvl3", name="Level 3", active=True),
            LevelInfo(id="lvl4", name="Level 4", active=False),
        ],
        active_level_id="lvl3",
        created_at=mono,
        last_accessed_at=mono,
        expires_at=mono + 3600,
    )


def seed_account(
    store: HostingStore,
    account_key: str = "alice",
    *,
    enabled: bool = True,
    reauth_required: bool = False,
    score_min: int = 70,
    score_max: int = 90,
    next_run_at: str | None = "2026-01-03T16:00:00+00:00",
    credential_state: dict | None = None,
    running_run_id: str | None = None,
    account_id: str | None = None,
) -> HostedAccountRecord:
    state = credential_state if credential_state is not None else portal_state()
    record = HostedAccountRecord(
        id=account_id or f"acct-{account_key}",
        account_key=account_key,
        username=account_key,
        display_name=account_key.title(),
        enabled=enabled,
        reauth_required=reauth_required,
        score_min=score_min,
        score_max=score_max,
        next_run_at=next_run_at,
        credential_ciphertext=store.encrypt_json(state),
        running_run_id=running_run_id,
        created_at="2025-12-31T00:00:00+00:00",
        updated_at="2025-12-31T00:00:00+00:00",
    )
    store.save_account(record)
    return record


def make_service(
    store: HostingStore,
    factory,
    *,
    clock=None,
    **kwargs,
) -> HostingService:
    kwargs.setdefault("delay_range", (0.0, 0.0))
    kwargs.setdefault("retry_backoff_sec", 0.0)
    return HostingService(
        store=store,
        client_factory=factory,
        now=clock or (lambda: FIXED_NOW),
        **kwargs,
    )


def lesson(lesson_id: str, level_id: str, *, status="new", selectable=True, section="main") -> LessonItem:
    return LessonItem(
        lesson_id=lesson_id,
        level_id=level_id,
        section=section,
        title=f"Lesson {lesson_id}",
        status=status,
        selectable=selectable,
    )


def test_select_hosted_programme_prefers_eb_then_active_then_first() -> None:
    no_launch = ProgrammeInfo(id="p-none", name="No Launch", slug="eb")
    other = ProgrammeInfo(
        id="p-other",
        name="Other",
        slug="other",
        launch_url="https://lms1.wiseman.com.hk/other",
    )
    eb = ProgrammeInfo(
        id="p-eb",
        name="EB",
        slug="EB",
        launch_url="https://lms1.wiseman.com.hk/eb",
    )
    assert select_hosted_programme([no_launch, other, eb], "p-other") is eb
    assert select_hosted_programme([no_launch, other], "p-other") is other
    assert select_hosted_programme([no_launch, other], "missing") is other
    assert select_hosted_programme([no_launch], None) is None


@pytest.mark.asyncio
async def test_round_submits_only_incomplete_lessons_across_all_levels_and_sections(
    tmp_path: Path,
) -> None:
    store = HostingStore(tmp_path / "h.db")
    seed_account(store, score_min=70, score_max=90)
    lessons = {
        "lvl3": [
            lesson("l1", "lvl3", status="new"),
            lesson("l2", "lvl3", status="incomplete", section="extended_speaking"),
            lesson("l3", "lvl3", status="completed"),
            lesson("l4", "lvl3", status="locked"),
            lesson("l5", "lvl3", status="new", selectable=False),
            lesson("l1", "lvl3", status="new"),
        ],
        "lvl4": [
            lesson("l6", "lvl4", status="incomplete", section="extended_writing"),
            lesson("l7", "lvl4", status="new"),
        ],
    }
    clients: list[FakeHostingClient] = []

    def factory() -> FakeHostingClient:
        client = FakeHostingClient(lessons_by_level=lessons)
        clients.append(client)
        return client

    service = make_service(store, factory)
    run = await service.run_account("alice")

    assert run is not None
    assert run.status == "completed"
    assert run.total == 4
    assert run.succeeded == 4
    assert run.failed == 0
    assert run.skipped == 0
    assert run.message == "本轮完成：成功 4，失败 0，跳过 0"
    assert run.finished_at is not None

    client = clients[0]
    assert client.closed is True
    assert client.refresh_calls == 1
    assert client.launch_calls == [(PROGRAMME, "u1")]
    assert sorted(client.select_calls) == ["lvl3", "lvl4"]
    submitted = [(s["level_id"], s["lesson_id"]) for s in client.submits]
    assert submitted == [
        ("lvl3", "l1"),
        ("lvl3", "l2"),
        ("lvl4", "l6"),
        ("lvl4", "l7"),
    ]
    assert len(submitted) == len(set(submitted))
    for submit in client.submits:
        assert 70 <= submit["score"] <= 90
        assert submit["lesson_status"] == "completed"
        assert submit["from_param"] == "lesson"

    record = store.get_account("alice")
    assert record is not None
    assert record.running_run_id is None
    assert record.last_run_status == "completed"
    assert record.last_run_message == run.message
    assert record.last_run_total == 4
    assert record.last_run_succeeded == 4
    assert record.last_run_failed == 0
    assert record.last_run_skipped == 0
    assert record.last_run_at is not None

    view = service.get_hosting(make_ctx(FakeHostingClient(), username="alice"))
    assert view is not None
    assert view.status == "idle"
    assert view.last_run_counts is not None
    assert view.last_run_counts.total == 4
    assert view.runs[0].id == run.id


@pytest.mark.asyncio
async def test_round_marks_needs_reauth_on_session_expired_and_stops(
    tmp_path: Path,
) -> None:
    store = HostingStore(tmp_path / "h.db")
    original_state = portal_state(refresh_token="rt-original")
    seed_account(store, credential_state=original_state)
    lessons = {
        "lvl3": [lesson("l1", "lvl3"), lesson("l2", "lvl3")],
        "lvl4": [lesson("l3", "lvl4")],
    }

    def handler(client: FakeHostingClient, call_index: int, lesson_id: str, level_id: str):
        if call_index == 1:
            return None
        client.export_error = WisemanError(
            ErrorCode.SESSION_EXPIRED, "expired", 401
        )
        return WisemanError(ErrorCode.SESSION_EXPIRED, "expired", 401)

    clients: list[FakeHostingClient] = []

    def factory() -> FakeHostingClient:
        client = FakeHostingClient(
            lessons_by_level=lessons, on_submit=handler
        )
        clients.append(client)
        return client

    service = make_service(store, factory)
    run = await service.run_account("alice")

    assert run is not None
    assert run.status == "needs_reauth"
    assert run.message == "登录凭证已失效，需要重新验证"
    assert run.total == 3
    assert run.succeeded == 1
    assert run.failed == 1
    assert run.skipped == 1
    assert [s["lesson_id"] for s in clients[0].submits] == ["l1", "l2"]
    assert clients[0].closed is True

    record = store.get_account("alice")
    assert record is not None
    assert record.reauth_required is True
    assert record.next_run_at is None
    assert record.last_run_status == "needs_reauth"
    assert store.decrypt_json(record.credential_ciphertext) == original_state
    view = service.get_hosting(make_ctx(FakeHostingClient()))
    assert view is not None
    assert view.status == "needs_reauth"
    assert view.reauth_required is True


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("code", "expected_message"),
    [
        (ErrorCode.DUPLICATE_LOGIN, "账号在其他设备登录，本轮已中止"),
        (ErrorCode.SYSTEM_MAINTENANCE, "平台维护中，本轮已中止"),
    ],
)
async def test_round_keeps_credential_on_duplicate_login_and_system_maintenance(
    tmp_path: Path, code: ErrorCode, expected_message: str
) -> None:
    store = HostingStore(tmp_path / "h.db")
    seed_account(store, credential_state=portal_state(refresh_token="rt-original"))
    lessons = {
        "lvl3": [lesson("l1", "lvl3"), lesson("l2", "lvl3")],
        "lvl4": [lesson("l3", "lvl4")],
    }

    def handler(client: FakeHostingClient, call_index: int, lesson_id: str, level_id: str):
        return WisemanError(code, "abort", 409)

    def factory() -> FakeHostingClient:
        return FakeHostingClient(lessons_by_level=lessons, on_submit=handler)

    service = make_service(store, factory)
    run = await service.run_account("alice")

    assert run is not None
    assert run.status == "failed"
    assert run.message == expected_message
    assert run.total == 3
    assert run.succeeded == 0
    assert run.failed == 1
    assert run.skipped == 2

    record = store.get_account("alice")
    assert record is not None
    assert record.reauth_required is False
    assert record.next_run_at == to_iso(
        next_occurrence(service.schedule, service.timezone, FIXED_NOW)
    )
    assert store.decrypt_json(record.credential_ciphertext)["refresh_token"] == "rt-original"
    assert record.last_run_status == "failed"


@pytest.mark.asyncio
async def test_round_retries_retryable_error_then_succeeds(tmp_path: Path) -> None:
    store = HostingStore(tmp_path / "h.db")
    seed_account(store)
    lessons = {"lvl3": [lesson("l1", "lvl3")]}

    def handler(client: FakeHostingClient, call_index: int, lesson_id: str, level_id: str):
        if call_index == 1:
            return WisemanError(ErrorCode.UPSTREAM_ERROR, "transient", 502, retryable=True)
        return None

    clients: list[FakeHostingClient] = []

    def factory() -> FakeHostingClient:
        client = FakeHostingClient(lessons_by_level=lessons, on_submit=handler)
        clients.append(client)
        return client

    service = make_service(store, factory, max_retries=2)
    run = await service.run_account("alice")

    assert run is not None
    assert run.status == "completed"
    assert run.total == 1
    assert run.succeeded == 1
    assert run.failed == 0
    assert run.skipped == 0
    assert len(clients[0].submits) == 2
    assert clients[0].submits[0]["lesson_id"] == "l1"
    assert clients[0].submits[1]["lesson_id"] == "l1"


@pytest.mark.asyncio
async def test_round_persistent_failure_counts_failed_and_continues_next_target(
    tmp_path: Path,
) -> None:
    store = HostingStore(tmp_path / "h.db")
    seed_account(store)
    lessons = {"lvl3": [lesson("l1", "lvl3"), lesson("l2", "lvl3")]}

    def handler(client: FakeHostingClient, call_index: int, lesson_id: str, level_id: str):
        if lesson_id == "l1":
            return WisemanError(ErrorCode.UPSTREAM_ERROR, "persistent", 502, retryable=True)
        return None

    clients: list[FakeHostingClient] = []

    def factory() -> FakeHostingClient:
        client = FakeHostingClient(lessons_by_level=lessons, on_submit=handler)
        clients.append(client)
        return client

    service = make_service(store, factory, max_retries=2)
    run = await service.run_account("alice")

    assert run is not None
    assert run.status == "completed"
    assert run.total == 2
    assert run.succeeded == 1
    assert run.failed == 1
    assert run.skipped == 0
    assert run.message == "本轮完成：成功 1，失败 1，跳过 0"
    assert [s["lesson_id"] for s in clients[0].submits] == ["l1", "l1", "l1", "l2"]


@pytest.mark.asyncio
async def test_first_enable_schedules_next_sunday_and_only_range_update_keeps_next_run(
    tmp_path: Path,
) -> None:
    store = HostingStore(tmp_path / "h.db")
    clock = [FIXED_NOW]
    client = FakeHostingClient(refresh_token="rt-first")
    programs = [
        ProgrammeInfo(id="p-other", name="Other", slug="other", launch_url="https://x/other"),
        ProgrammeInfo(id="p-eb-none", name="EB empty", slug="eb"),
        PROGRAMME,
    ]
    ctx = make_ctx(
        client,
        programmes=programs,
        active_programme_id="p-other",
    )
    service = make_service(store, lambda: FakeHostingClient(), clock=lambda: clock[0])

    view = await service.update_hosting(
        ctx, HostingUpdateRequest(enabled=True, score_min=70, score_max=90)
    )
    expected_next = to_iso(next_occurrence(service.schedule, service.timezone, FIXED_NOW))
    assert view.enabled is True
    assert view.status == "idle"
    assert view.reauth_required is False
    assert view.score_min == 70
    assert view.score_max == 90
    assert view.schedule == "0 0 * * 0"
    assert view.timezone == "Asia/Hong_Kong"
    assert view.next_run_at == expected_next
    assert view.last_run_at is None
    assert view.last_run_counts is None
    assert view.runs == []

    record = store.get_account("alice")
    assert record is not None
    assert store.decrypt_json(record.credential_ciphertext)["refresh_token"] == "rt-first"
    assert client.exported_programmes[-1] is PROGRAMME
    assert client.token_listener is not None
    assert ctx.lock is service.lock_for("alice")

    clock[0] = FIXED_NOW + timedelta(days=5)
    updated = await service.update_hosting(
        ctx, HostingUpdateRequest(enabled=True, score_min=50, score_max=60)
    )
    assert updated.score_min == 50
    assert updated.score_max == 60
    assert updated.next_run_at == expected_next

    with pytest.raises(ValidationError):
        HostingUpdateRequest(enabled=True, score_min=95, score_max=90)
    with pytest.raises(ValidationError):
        HostingUpdateRequest(enabled=True, score_min=0, score_max=101)
    with pytest.raises(ValidationError):
        HostingUpdateRequest(
            enabled=True, score_min=1, score_max=2, interval_minutes=5
        )


@pytest.mark.asyncio
async def test_reauth_cleared_by_login_does_not_resume_paused_but_resumes_enabled(
    tmp_path: Path,
) -> None:
    store = HostingStore(tmp_path / "h.db")
    service = make_service(store, lambda: FakeHostingClient())
    expected_next = to_iso(next_occurrence(service.schedule, service.timezone, FIXED_NOW))

    seed_account(
        store,
        enabled=False,
        reauth_required=True,
        next_run_at=None,
        credential_state=portal_state(refresh_token="rt-old"),
    )
    paused_ctx = make_ctx(
        FakeHostingClient(refresh_token="rt-paused-new"), username="Alice"
    )
    await service.on_login(paused_ctx)
    record = store.get_account("alice")
    assert record is not None
    assert record.enabled is False
    assert record.reauth_required is False
    assert record.next_run_at is None
    assert store.decrypt_json(record.credential_ciphertext)["refresh_token"] == "rt-paused-new"
    view = service.get_hosting(paused_ctx)
    assert view is not None and view.status == "paused"
    assert paused_ctx.lock is service.lock_for("alice")

    seed_account(
        store,
        enabled=True,
        reauth_required=True,
        next_run_at=None,
        credential_state=portal_state(refresh_token="rt-old"),
    )
    enabled_ctx = make_ctx(
        FakeHostingClient(refresh_token="rt-enabled-new"), username="Alice"
    )
    await service.on_login(enabled_ctx)
    record = store.get_account("alice")
    assert record is not None
    assert record.enabled is True
    assert record.reauth_required is False
    assert record.next_run_at == expected_next
    assert store.decrypt_json(record.credential_ciphertext)["refresh_token"] == "rt-enabled-new"
    view = service.get_hosting(enabled_ctx)
    assert view is not None and view.status == "idle"

    existing_next = "2026-01-10T16:00:00+00:00"
    seed_account(
        store,
        enabled=True,
        reauth_required=False,
        next_run_at=existing_next,
        credential_state=portal_state(refresh_token="rt-old"),
    )
    healthy_ctx = make_ctx(
        FakeHostingClient(refresh_token="rt-healthy-new"), username="Alice"
    )
    await service.on_login(healthy_ctx)
    record = store.get_account("alice")
    assert record is not None
    assert record.reauth_required is False
    assert record.next_run_at == existing_next
    assert store.decrypt_json(record.credential_ciphertext)["refresh_token"] == "rt-healthy-new"

    # Unhosted logins must not touch a client lacking hosting hooks.
    class MinimalClient:
        pass

    unhosted_ctx = make_ctx(MinimalClient(), username="bob")  # type: ignore[arg-type]
    await service.on_login(unhosted_ctx)
    assert store.get_account("bob") is None
    assert store.get_account("alice") is not None


@pytest.mark.asyncio
async def test_token_rotation_from_interactive_session_syncs_stored_credential(
    tmp_path: Path,
) -> None:
    store = HostingStore(tmp_path / "h.db")
    service = make_service(store, lambda: FakeHostingClient())
    client = FakeHostingClient(refresh_token="rt-old")
    ctx = make_ctx(client)

    await service.update_hosting(
        ctx, HostingUpdateRequest(enabled=True, score_min=80, score_max=90)
    )
    assert client.token_listener is not None
    record = store.get_account("alice")
    assert record is not None
    assert store.decrypt_json(record.credential_ciphertext)["refresh_token"] == "rt-old"

    client.refresh_token = "rt-new"
    client.token_listener()
    record = store.get_account("alice")
    assert record is not None
    assert store.decrypt_json(record.credential_ciphertext)["refresh_token"] == "rt-new"

    await service.update_hosting(
        ctx, HostingUpdateRequest(enabled=False, score_min=80, score_max=90)
    )
    client.refresh_token = "rt-paused-new"
    client.token_listener()
    record = store.get_account("alice")
    assert record is not None
    assert record.enabled is False
    assert store.decrypt_json(record.credential_ciphertext)["refresh_token"] == "rt-paused-new"

    await service.delete_hosting(ctx)
    client.refresh_token = "rt-after-delete"
    client.token_listener()
    assert store.get_account("alice") is None


@pytest.mark.asyncio
async def test_token_listener_stays_live_after_hosted_round_rotates_credential(
    tmp_path: Path,
) -> None:
    store = HostingStore(tmp_path / "h.db")
    round_clients: list[FakeHostingClient] = []

    def factory() -> FakeHostingClient:
        client = FakeHostingClient(refresh_token="rt-round-old")
        client.rotate_refresh_to = "rt-rotated"
        round_clients.append(client)
        return client

    service = make_service(store, factory)
    interactive = FakeHostingClient(refresh_token="rt-interactive-old")
    ctx = make_ctx(interactive)

    await service.update_hosting(
        ctx, HostingUpdateRequest(enabled=True, score_min=70, score_max=90)
    )
    assert interactive.token_listener is not None
    before = store.get_account("alice")
    assert before is not None
    assert (
        store.decrypt_json(before.credential_ciphertext)["refresh_token"]
        == "rt-interactive-old"
    )

    run = await service.run_account("alice")
    assert run is not None
    assert run.status == "completed"
    assert round_clients[0].closed is True
    rotated = store.get_account("alice")
    assert rotated is not None
    assert (
        store.decrypt_json(rotated.credential_ciphertext)["refresh_token"]
        == "rt-rotated"
    )
    assert rotated.credential_ciphertext != before.credential_ciphertext

    # The interactive listener must remain bound to the rotated ciphertext.
    interactive.refresh_token = "rt-interactive-new"
    interactive.token_listener()
    record = store.get_account("alice")
    assert record is not None
    assert (
        store.decrypt_json(record.credential_ciphertext)["refresh_token"]
        == "rt-interactive-new"
    )

    # A listener bound to an older login epoch stays inert after a new login.
    old_listener = interactive.token_listener
    await service.on_login(make_ctx(FakeHostingClient(refresh_token="rt-other")))
    interactive.refresh_token = "rt-stale-write"
    old_listener()
    record = store.get_account("alice")
    assert record is not None
    assert (
        store.decrypt_json(record.credential_ciphertext)["refresh_token"]
        == "rt-other"
    )


@pytest.mark.asyncio
async def test_delete_logs_out_upstream_when_no_interactive_session(
    tmp_path: Path,
) -> None:
    store = HostingStore(tmp_path / "h.db")
    seed_account(store)
    created: list[FakeHostingClient] = []

    def factory() -> FakeHostingClient:
        client = FakeHostingClient()
        created.append(client)
        return client

    service = make_service(store, factory)
    await service.delete_hosting(make_ctx(FakeHostingClient()))

    assert store.get_account("alice") is None
    assert len(created) == 1
    assert created[0].logged_out is True
    assert created[0].closed is True
    assert created[0].restored_state is not None


@pytest.mark.asyncio
async def test_delete_logs_out_upstream_when_callback_reports_not_logged_in(
    tmp_path: Path,
) -> None:
    store = HostingStore(tmp_path / "h.db")
    seed_account(store)
    created: list[FakeHostingClient] = []

    def factory() -> FakeHostingClient:
        client = FakeHostingClient()
        created.append(client)
        return client

    service = make_service(
        store, factory, is_interactive_logged_in=lambda key: False
    )
    await service.delete_hosting(make_ctx(FakeHostingClient()))

    assert store.get_account("alice") is None
    assert len(created) == 1
    assert created[0].logged_out is True
    assert created[0].closed is True


@pytest.mark.asyncio
async def test_delete_skips_upstream_logout_when_interactive_session_exists(
    tmp_path: Path,
) -> None:
    store = HostingStore(tmp_path / "h.db")
    seed_account(store)
    created: list[FakeHostingClient] = []
    seen: list[str] = []

    def factory() -> FakeHostingClient:
        client = FakeHostingClient()
        created.append(client)
        return client

    def logged_in(account_key: str) -> bool:
        seen.append(account_key)
        return account_key == "alice"

    service = make_service(store, factory, is_interactive_logged_in=logged_in)
    await service.delete_hosting(make_ctx(FakeHostingClient(), username="Alice"))

    assert store.get_account("alice") is None
    assert seen == ["alice"]
    assert created == []


@pytest.mark.asyncio
async def test_delete_suppresses_upstream_logout_errors(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    store = HostingStore(tmp_path / "h.db")
    seed_account(store)
    created: list[FakeHostingClient] = []

    def factory() -> FakeHostingClient:
        client = FakeHostingClient()
        client.logout_error = RuntimeError("upstream down")
        created.append(client)
        return client

    service = make_service(store, factory)
    with caplog.at_level(logging.WARNING, logger="app.hosting_service"):
        await service.delete_hosting(make_ctx(FakeHostingClient()))

    assert store.get_account("alice") is None
    assert len(created) == 1
    assert created[0].logged_out is False
    assert created[0].closed is True
    assert "Hosting upstream logout failed" in caplog.text


@pytest.mark.asyncio
async def test_run_now_conflicts_and_delete_cancels_active_round(
    tmp_path: Path,
) -> None:
    store = HostingStore(tmp_path / "h.db")
    started = asyncio.Event()
    clients: list[FakeHostingClient] = []

    async def slow_submit(client, call_index, lesson_id, level_id):
        started.set()
        await asyncio.Event().wait()

    def factory() -> FakeHostingClient:
        client = FakeHostingClient(
            refresh_token="secret-refresh-token",
            levels=[LevelInfo(id="lvl3", name="Level 3", active=True)],
            lessons_by_level={
                "lvl3": [lesson("l1", "lvl3"), lesson("l2", "lvl3")]
            },
            on_submit=slow_submit,
        )
        clients.append(client)
        return client

    service = make_service(
        store,
        factory,
        scheduler_interval=0.05,
        max_concurrency=1,
    )
    ctx = make_ctx(FakeHostingClient(refresh_token="secret-refresh-token"))
    await service.start()
    try:
        await service.update_hosting(
            ctx, HostingUpdateRequest(enabled=True, score_min=70, score_max=90)
        )
        await service.run_now(ctx)
        await asyncio.wait_for(started.wait(), timeout=2.0)

        with pytest.raises(WisemanError) as exc_info:
            await service.run_now(ctx)
        assert exc_info.value.code == ErrorCode.HOSTING_CONFLICT
        assert exc_info.value.http_status == 409

        view = service.get_hosting(ctx)
        assert view is not None
        dumped = HostingAccountView.model_validate(view.model_dump()).model_dump_json()
        record = store.get_account("alice")
        assert record is not None
        assert record.running_run_id is not None
        assert "secret-refresh-token" not in dumped
        assert "credential" not in dumped
        assert record.credential_ciphertext not in dumped
        runs = store.list_runs(record.id)
        assert len(runs) == 1
        assert runs[0].status == "running"
        account_id = record.id
        run_id = runs[0].id

        await service.delete_hosting(ctx)
        assert store.get_account("alice") is None
        assert store.list_runs(account_id) == []
        assert store.get_run(run_id) is None
        assert clients[0].closed is True
    finally:
        await service.shutdown()


@pytest.mark.asyncio
async def test_run_now_rejects_disabled_and_reauth_and_missing(tmp_path: Path) -> None:
    store = HostingStore(tmp_path / "h.db")
    service = make_service(store, lambda: FakeHostingClient())
    ctx = make_ctx(FakeHostingClient())

    with pytest.raises(WisemanError) as missing:
        await service.run_now(ctx)
    assert missing.value.code == ErrorCode.HOSTING_NOT_FOUND
    assert missing.value.http_status == 404

    seed_account(store, enabled=False, next_run_at=None)
    with pytest.raises(WisemanError) as disabled:
        await service.run_now(ctx)
    assert disabled.value.code == ErrorCode.HOSTING_DISABLED
    assert disabled.value.http_status == 400

    seed_account(store, enabled=True, reauth_required=True, next_run_at=None)
    with pytest.raises(WisemanError) as reauth:
        await service.run_now(ctx)
    assert reauth.value.code == ErrorCode.HOSTING_REAUTH_REQUIRED
    assert reauth.value.http_status == 409

    with pytest.raises(WisemanError) as delete_missing:
        await service.delete_hosting(make_ctx(FakeHostingClient(), username="nobody"))
    assert delete_missing.value.code == ErrorCode.HOSTING_NOT_FOUND
    assert delete_missing.value.http_status == 404


@pytest.mark.asyncio
async def test_start_rejects_invalid_schedule_config(tmp_path: Path) -> None:
    store = HostingStore(tmp_path / "h.db")
    service = make_service(
        store, lambda: FakeHostingClient(), schedule="bad"
    )
    with pytest.raises(ValueError):
        await service.start()
    assert service._scheduler_task is None
    assert service._tasks == {}

    bad_tz = make_service(
        store, lambda: FakeHostingClient(), timezone="Not/A_Zone"
    )
    with pytest.raises(ValueError):
        await bad_tz.start()
    assert bad_tz._scheduler_task is None


@pytest.mark.asyncio
async def test_start_reconciles_interrupted_run_and_reschedules(tmp_path: Path) -> None:
    store = HostingStore(tmp_path / "h.db")
    expected_next = to_iso(
        next_occurrence("0 0 * * 0", "Asia/Hong_Kong", FIXED_NOW)
    )
    interrupted = seed_account(
        store,
        "interrupted",
        account_id="acct-int",
        running_run_id="run-int",
        next_run_at="2026-01-10T16:00:00+00:00",
    )
    store.create_run(
        HostedRunRecord(
            id="run-int",
            account_id=interrupted.id,
            started_at="2026-01-01T09:00:00+00:00",
            status="running",
            message="",
        )
    )
    future = seed_account(
        store,
        "future",
        next_run_at="2026-01-20T00:00:00+00:00",
    )
    due_past = "2025-12-20T00:00:00+00:00"
    due = seed_account(store, "due", next_run_at=due_past)
    seed_account(store, "disabled", enabled=False, next_run_at=None)

    service = make_service(store, lambda: FakeHostingClient())
    await service.start()
    try:
        run = store.get_run("run-int")
        assert run is not None
        assert run.status == "failed"
        assert run.message == "服务重启中断"
        assert run.finished_at is not None

        rec_int = store.get_account("interrupted")
        assert rec_int is not None
        assert rec_int.running_run_id is None
        assert rec_int.next_run_at == expected_next

        rec_future = store.get_account("future")
        assert rec_future is not None
        assert rec_future.next_run_at == expected_next

        rec_due = store.get_account("due")
        assert rec_due is not None
        assert rec_due.next_run_at == due_past

        rec_disabled = store.get_account("disabled")
        assert rec_disabled is not None
        assert rec_disabled.next_run_at is None
    finally:
        await service.shutdown()
    assert service._scheduler_task is None


@pytest.mark.asyncio
async def test_start_marks_orphan_running_runs_failed(tmp_path: Path) -> None:
    store = HostingStore(tmp_path / "h.db")
    account = seed_account(
        store,
        "orphan",
        account_id="acct-orphan",
        next_run_at="2026-01-20T00:00:00+00:00",
    )
    store.create_run(
        HostedRunRecord(
            id="run-orphan",
            account_id=account.id,
            started_at="2026-01-01T09:00:00+00:00",
            status="running",
            message="",
        )
    )

    service = make_service(store, lambda: FakeHostingClient())
    await service.start()
    try:
        run = store.get_run("run-orphan")
        assert run is not None
        assert run.status == "failed"
        assert run.message == "服务重启中断"
        assert run.finished_at is not None
        assert store.list_running_runs() == []
        record = store.get_account("orphan")
        assert record is not None
        assert record.running_run_id is None
    finally:
        await service.shutdown()


@pytest.mark.asyncio
async def test_legacy_round_skips_refresh_and_launch(tmp_path: Path) -> None:
    store = HostingStore(tmp_path / "h.db")
    seed_account(
        store,
        "hkcnp123",
        credential_state=legacy_state(),
        next_run_at=None,
    )
    clients: list[FakeHostingClient] = []

    def factory() -> FakeHostingClient:
        client = FakeHostingClient(
            is_legacy=True,
            levels=[LevelInfo(id="lvl3", name="Level 3", active=True)],
            lessons_by_level={"lvl3": [lesson("l1", "lvl3")]},
        )
        clients.append(client)
        return client

    service = make_service(store, factory)
    run = await service.run_account("hkcnp123")

    assert run is not None
    assert run.status == "completed"
    assert run.succeeded == 1
    assert clients[0].refresh_calls == 0
    assert clients[0].launch_calls == []
    assert len(clients[0].submits) == 1
    assert clients[0].closed is True


@pytest.mark.asyncio
async def test_relogin_during_active_round_retains_new_credential_and_no_reauth(
    tmp_path: Path,
) -> None:
    store = HostingStore(tmp_path / "h.db")
    seed_account(store, credential_state=portal_state(refresh_token="rt-old"))
    started = asyncio.Event()
    release = asyncio.Event()

    async def handler(client, call_index, lesson_id, level_id):
        started.set()
        await release.wait()
        return WisemanError(ErrorCode.SESSION_EXPIRED, "expired", 401)

    round_clients: list[FakeHostingClient] = []

    def factory() -> FakeHostingClient:
        client = FakeHostingClient(
            lessons_by_level={"lvl3": [lesson("l1", "lvl3")]},
            on_submit=handler,
        )
        round_clients.append(client)
        return client

    service = make_service(store, factory)
    run_task = asyncio.create_task(service.run_account("alice"))
    await asyncio.wait_for(started.wait(), timeout=2.0)

    login_ctx = make_ctx(
        FakeHostingClient(refresh_token="rt-new-login"), username="alice"
    )
    await service.on_login(login_ctx)
    relogged = store.get_account("alice")
    assert relogged is not None
    assert (
        store.decrypt_json(relogged.credential_ciphertext)["refresh_token"]
        == "rt-new-login"
    )

    release.set()
    run = await run_task
    assert run is not None
    assert run.status == "needs_reauth"
    assert round_clients[0].closed is True

    record = store.get_account("alice")
    assert record is not None
    assert (
        store.decrypt_json(record.credential_ciphertext)["refresh_token"]
        == "rt-new-login"
    )
    assert record.reauth_required is False
    assert record.next_run_at == to_iso(
        next_occurrence(service.schedule, service.timezone, FIXED_NOW)
    )
    assert record.last_run_status == "needs_reauth"
    assert record.last_run_total == 1
    assert record.last_run_failed == 1

    view = service.get_hosting(make_ctx(FakeHostingClient(), username="alice"))
    assert view is not None
    assert view.status == "idle"
    assert view.reauth_required is False


@pytest.mark.asyncio
async def test_stale_listener_callback_does_not_overwrite_newer_credential(
    tmp_path: Path,
) -> None:
    store = HostingStore(tmp_path / "h.db")
    service = make_service(store, lambda: FakeHostingClient())
    old_client = FakeHostingClient(refresh_token="rt-old")
    old_ctx = make_ctx(old_client)
    await service.update_hosting(
        old_ctx, HostingUpdateRequest(enabled=True, score_min=70, score_max=90)
    )
    old_listener = old_client.token_listener
    assert old_listener is not None

    new_client = FakeHostingClient(refresh_token="rt-login-new")
    new_ctx = make_ctx(new_client, username="alice")
    await service.on_login(new_ctx)

    old_client.refresh_token = "rt-stale"
    old_listener()
    record = store.get_account("alice")
    assert record is not None
    assert (
        store.decrypt_json(record.credential_ciphertext)["refresh_token"]
        == "rt-login-new"
    )

    new_client.refresh_token = "rt-refresh-1"
    assert new_client.token_listener is not None
    new_client.token_listener()
    assert (
        store.decrypt_json(store.get_account("alice").credential_ciphertext)[
            "refresh_token"
        ]
        == "rt-refresh-1"
    )
    new_client.refresh_token = "rt-refresh-2"
    new_client.token_listener()
    assert (
        store.decrypt_json(store.get_account("alice").credential_ciphertext)[
            "refresh_token"
        ]
        == "rt-refresh-2"
    )

    old_listener()
    assert (
        store.decrypt_json(store.get_account("alice").credential_ciphertext)[
            "refresh_token"
        ]
        == "rt-refresh-2"
    )


@pytest.mark.asyncio
async def test_scheduler_skips_due_account_while_interactive_busy(
    tmp_path: Path,
) -> None:
    store = HostingStore(tmp_path / "h.db")
    due_at = to_iso(FIXED_NOW)
    seed_account(store, next_run_at=due_at)
    busy = {"alice": True}
    clients: list[FakeHostingClient] = []

    def factory() -> FakeHostingClient:
        client = FakeHostingClient(
            lessons_by_level={"lvl3": [lesson("l1", "lvl3")]}
        )
        clients.append(client)
        return client

    service = make_service(
        store,
        factory,
        scheduler_interval=0.01,
        is_interactive_busy=lambda key: busy.get(key, False),
    )
    await service.start()
    try:
        await asyncio.sleep(0.05)
        record = store.get_account("alice")
        assert record is not None
        assert record.next_run_at == due_at
        assert record.running_run_id is None
        assert store.list_runs(record.id) == []
        assert clients == []

        busy["alice"] = False
        service.wake()
        loop = asyncio.get_running_loop()
        deadline = loop.time() + 2.0
        while loop.time() < deadline:
            record = store.get_account("alice")
            if record is not None and record.last_run_status == "completed":
                break
            await asyncio.sleep(0.01)
        record = store.get_account("alice")
        assert record is not None
        assert record.last_run_status == "completed"
        assert record.last_run_succeeded == 1
        assert record.next_run_at == to_iso(
            next_occurrence(service.schedule, service.timezone, FIXED_NOW)
        )
        assert len(clients) == 1
    finally:
        await service.shutdown()


@pytest.mark.asyncio
async def test_unexpected_submission_exception_counts_failed_and_aborts(
    tmp_path: Path,
) -> None:
    store = HostingStore(tmp_path / "h.db")
    seed_account(store)
    lessons = {"lvl3": [lesson("l1", "lvl3"), lesson("l2", "lvl3")]}

    def handler(client, call_index, lesson_id, level_id):
        if call_index == 1:
            return RuntimeError("boom")
        return None

    clients: list[FakeHostingClient] = []

    def factory() -> FakeHostingClient:
        client = FakeHostingClient(lessons_by_level=lessons, on_submit=handler)
        clients.append(client)
        return client

    service = make_service(store, factory)
    run = await service.run_account("alice")

    assert run is not None
    assert run.status == "failed"
    assert run.message == "本轮执行异常：RuntimeError"
    assert run.total == 2
    assert run.succeeded == 0
    assert run.failed == 1
    assert run.skipped == 1
    assert len(clients[0].submits) == 1
    assert clients[0].closed is True
    record = store.get_account("alice")
    assert record is not None
    assert record.reauth_required is False
    assert record.next_run_at == to_iso(
        next_occurrence(service.schedule, service.timezone, FIXED_NOW)
    )


@pytest.mark.asyncio
async def test_scheduler_logs_tick_exceptions_and_keeps_running(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    store = HostingStore(tmp_path / "h.db")
    calls = {"count": 0}
    original = store.list_due_accounts

    def flaky(now_iso: str):
        calls["count"] += 1
        if calls["count"] == 1:
            raise RuntimeError("db glitch")
        return original(now_iso)

    store.list_due_accounts = flaky  # type: ignore[method-assign]
    service = make_service(
        store, lambda: FakeHostingClient(), scheduler_interval=0.01
    )
    with caplog.at_level(logging.ERROR, logger="app.hosting_service"):
        await service.start()
        try:
            loop = asyncio.get_running_loop()
            deadline = loop.time() + 2.0
            while loop.time() < deadline and calls["count"] < 2:
                await asyncio.sleep(0.01)
            assert calls["count"] >= 2
            assert "Hosting scheduler tick failed" in caplog.text
        finally:
            await service.shutdown()


@pytest.mark.asyncio
async def test_default_clock_without_injected_now_uses_utc(tmp_path: Path) -> None:
    store = HostingStore(tmp_path / "h.db")
    service = HostingService(
        store=store,
        client_factory=lambda: FakeHostingClient(),
        scheduler_interval=60.0,
    )
    now = service._now()
    assert isinstance(now, datetime)
    assert now.tzinfo is not None
    assert now.utcoffset() == timedelta(0)

    await service.start()
    await service.shutdown()
