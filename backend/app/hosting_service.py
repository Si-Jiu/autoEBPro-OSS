"""Hosting scheduler, account lifecycle, and independent round execution."""

from __future__ import annotations

import asyncio
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime, timezone as dt_timezone
import logging
import random
from typing import Any, Callable
import uuid

from .config import settings
from .errors import ErrorCode, WisemanError
from .hosting_schedule import (
    from_iso,
    next_occurrence,
    to_iso,
    validate_schedule,
)
from .hosting_store import (
    HostedAccountRecord,
    HostedRunRecord,
    HostingStore,
    normalize_account_key,
)
from .models import (
    HostingAccountView,
    HostingRunCounts,
    HostingRunView,
    HostingUpdateRequest,
    LessonItem,
    ProgrammeInfo,
)
from .session_store import SessionContext
from .wiseman_client import WisemanClient

logger = logging.getLogger(__name__)


def select_hosted_programme(
    programmes: list[ProgrammeInfo], active_programme_id: str | None
) -> ProgrammeInfo | None:
    """Pick the EB programme when available, else the active or first launchable one."""
    for programme in programmes:
        if programme.slug.lower() == "eb" and programme.launch_url:
            return programme
    for programme in programmes:
        if programme.id == active_programme_id and programme.launch_url:
            return programme
    for programme in programmes:
        if programme.launch_url:
            return programme
    return None


def _programme_from_state(state: dict[str, Any]) -> ProgrammeInfo | None:
    raw = state.get("programme")
    if isinstance(raw, dict):
        try:
            return ProgrammeInfo(**raw)
        except Exception:
            return None
    return None


def _abort_reason_for_code(code: ErrorCode) -> str | None:
    if code == ErrorCode.SESSION_EXPIRED:
        return "reauth"
    if code == ErrorCode.SYSTEM_MAINTENANCE:
        return "maintenance"
    if code == ErrorCode.DUPLICATE_LOGIN:
        return "duplicate"
    return None


def _error_code_value(exc: BaseException) -> str:
    code = getattr(exc, "code", None)
    if isinstance(code, ErrorCode):
        return code.value
    if isinstance(code, str) and code:
        return code
    return type(exc).__name__


@dataclass
class _SessionBinding:
    """Snapshot of the hosted ciphertext expected by one interactive session."""

    epoch: int
    expected_ciphertext: str | None


class HostingService:
    """Runs scheduled hosting rounds and synchronizes hosted credentials."""

    def __init__(
        self,
        *,
        store: HostingStore,
        client_factory: Callable[[], WisemanClient],
        schedule: str = settings.hosting_schedule,
        timezone: str = settings.hosting_timezone,
        scheduler_interval: float = settings.hosting_scheduler_interval,
        max_concurrency: int = settings.hosting_max_concurrency,
        delay_range: tuple[float, float] = (1.0, 3.0),
        retry_backoff_sec: float = 2.0,
        max_retries: int = 2,
        now: Callable[[], datetime] | None = None,
        is_interactive_busy: Callable[[str], bool] | None = None,
        is_interactive_logged_in: Callable[[str], bool] | None = None,
    ) -> None:
        self.store = store
        self.client_factory = client_factory
        self.schedule = schedule
        self.timezone = timezone
        self.scheduler_interval = scheduler_interval
        self.max_concurrency = max(1, int(max_concurrency))
        self.delay_range = delay_range
        self.retry_backoff_sec = retry_backoff_sec
        self.max_retries = max(0, int(max_retries))
        self._is_interactive_busy = is_interactive_busy
        self._is_interactive_logged_in = is_interactive_logged_in
        self._now = now or (lambda: datetime.now(dt_timezone.utc))
        self._locks: dict[str, asyncio.Lock] = {}
        self._tasks: dict[str, asyncio.Task[None]] = {}
        self._scheduler_task: asyncio.Task[None] | None = None
        self._wake_event = asyncio.Event()
        self._binding_seq = 0
        self._current_binding_epoch: dict[str, int] = {}
        self._bindings: dict[str, list[_SessionBinding]] = {}

    # ------------------------------------------------------------------
    # Lifecycle / scheduling
    # ------------------------------------------------------------------
    async def start(self) -> None:
        validate_schedule(self.schedule, self.timezone)
        now = self._now()
        now_iso = to_iso(now)
        for record in self.store.list_accounts():
            changed = False
            if record.running_run_id is not None:
                run = self.store.get_run(record.running_run_id)
                if run is not None:
                    run.finished_at = now_iso
                    run.status = "failed"
                    run.message = "服务重启中断"
                    self.store.finish_run(run)
                record.running_run_id = None
                changed = True
            if record.enabled and not record.reauth_required:
                try:
                    needs_schedule = (
                        record.next_run_at is None
                        or from_iso(record.next_run_at) > now
                    )
                except ValueError:
                    needs_schedule = True
                if needs_schedule:
                    record.next_run_at = to_iso(
                        next_occurrence(self.schedule, self.timezone, now)
                    )
                    changed = True
            if changed:
                record.updated_at = now_iso
                self.store.save_account(record)

        for run in self.store.list_running_runs():
            run.finished_at = now_iso
            run.status = "failed"
            run.message = "服务重启中断"
            self.store.finish_run(run)

        if self._scheduler_task is None or self._scheduler_task.done():
            self._scheduler_task = asyncio.create_task(self._scheduler_loop())

    async def shutdown(self) -> None:
        scheduler = self._scheduler_task
        self._scheduler_task = None
        if scheduler is not None:
            scheduler.cancel()
            with suppress(asyncio.CancelledError, Exception):
                await scheduler

        tasks = list(self._tasks.values())
        self._tasks.clear()
        for task in tasks:
            if not task.done():
                task.cancel()
        for task in tasks:
            with suppress(asyncio.CancelledError, Exception):
                await task

    def wake(self) -> None:
        self._wake_event.set()

    def has_account(self, username: str) -> bool:
        return self.store.get_account(normalize_account_key(username)) is not None

    def lock_for(self, account_key: str) -> asyncio.Lock:
        key = normalize_account_key(account_key)
        lock = self._locks.get(key)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[key] = lock
        return lock

    async def _scheduler_loop(self) -> None:
        while True:
            self._wake_event.clear()
            try:
                await self._tick()
            except Exception:
                logger.exception("Hosting scheduler tick failed")
            try:
                await asyncio.wait_for(
                    self._wake_event.wait(), timeout=self.scheduler_interval
                )
            except asyncio.TimeoutError:
                continue

    def _prune_tasks(self) -> None:
        for key, task in list(self._tasks.items()):
            if task.done() and self._tasks.get(key) is task:
                self._tasks.pop(key, None)
                if not task.cancelled():
                    with suppress(Exception):
                        task.exception()

    def _on_task_done(self, account_key: str, task: asyncio.Task[None]) -> None:
        if self._tasks.get(account_key) is task:
            self._tasks.pop(account_key, None)
        if not task.cancelled():
            with suppress(Exception):
                task.exception()

    async def _tick(self) -> None:
        self._prune_tasks()
        due = self.store.list_due_accounts(to_iso(self._now()))
        for record in due:
            if len(self._tasks) >= self.max_concurrency:
                break
            key = record.account_key
            if key in self._tasks and not self._tasks[key].done():
                continue
            if self._is_interactive_busy is not None:
                try:
                    busy = bool(self._is_interactive_busy(key))
                except Exception:
                    logger.exception("Hosting interactive busy check failed")
                    busy = True
                if busy:
                    continue
            task = asyncio.create_task(self.run_account(key))
            self._tasks[key] = task
            task.add_done_callback(
                lambda done, k=key: self._on_task_done(k, done)
            )

    async def _cancel_active(self, account_key: str) -> None:
        task = self._tasks.get(account_key)
        if (
            task is not None
            and not task.done()
            and task is not asyncio.current_task()
        ):
            task.cancel()
            with suppress(asyncio.CancelledError, Exception):
                await task
        self._tasks.pop(account_key, None)

    # ------------------------------------------------------------------
    # Interactive session integration
    # ------------------------------------------------------------------
    def _bind_session(
        self,
        ctx: SessionContext,
        account_key: str,
        expected_ciphertext: str | None = None,
    ) -> None:
        ctx.lock = self.lock_for(account_key)
        if expected_ciphertext is None:
            existing = self.store.get_account(account_key)
            expected_ciphertext = (
                existing.credential_ciphertext if existing is not None else None
            )
        self._binding_seq += 1
        epoch = self._binding_seq
        binding = _SessionBinding(
            epoch=epoch, expected_ciphertext=expected_ciphertext
        )
        self._current_binding_epoch[account_key] = epoch
        self._bindings[account_key] = [binding]

        def listener() -> None:
            try:
                if self._current_binding_epoch.get(account_key) != epoch:
                    return
                record = self.store.get_account(account_key)
                if record is None:
                    return
                if record.credential_ciphertext != binding.expected_ciphertext:
                    return
                programme = select_hosted_programme(
                    ctx.programmes, ctx.active_programme_id
                )
                state = ctx.client.export_session_state(
                    user_id=ctx.user.id, programme=programme
                )
                ciphertext = self.store.encrypt_json(state)
                record.credential_ciphertext = ciphertext
                record.updated_at = to_iso(self._now())
                self.store.save_account(record)
                binding.expected_ciphertext = ciphertext
            except Exception:
                return

        setter = getattr(ctx.client, "set_token_listener", None)
        if callable(setter):
            setter(listener)

    def _sync_current_binding_snapshots(
        self, account_key: str, ciphertext: str
    ) -> None:
        current_epoch = self._current_binding_epoch.get(account_key)
        if current_epoch is None:
            return
        for binding in self._bindings.get(account_key, []):
            if binding.epoch == current_epoch:
                binding.expected_ciphertext = ciphertext

    def get_hosting(self, ctx: SessionContext) -> HostingAccountView | None:
        key = normalize_account_key(ctx.user.username)
        record = self.store.get_account(key)
        if record is None:
            return None
        if not record.enabled:
            status = "paused"
        elif record.reauth_required:
            status = "needs_reauth"
        elif record.running_run_id is not None:
            status = "running"
        else:
            status = "idle"
        runs = [
            HostingRunView(
                id=run.id,
                started_at=run.started_at,
                finished_at=run.finished_at,
                status=run.status,
                total=run.total,
                succeeded=run.succeeded,
                failed=run.failed,
                skipped=run.skipped,
                message=run.message,
            )
            for run in self.store.list_runs(record.id, 20)
        ]
        counts = None
        if record.last_run_at is not None:
            counts = HostingRunCounts(
                total=record.last_run_total,
                succeeded=record.last_run_succeeded,
                failed=record.last_run_failed,
                skipped=record.last_run_skipped,
            )
        return HostingAccountView(
            enabled=record.enabled,
            status=status,  # type: ignore[arg-type]
            reauth_required=record.reauth_required,
            score_min=record.score_min,
            score_max=record.score_max,
            schedule=self.schedule,
            timezone=self.timezone,
            next_run_at=record.next_run_at,
            last_run_at=record.last_run_at,
            last_run_status=record.last_run_status,
            last_run_message=record.last_run_message,
            last_run_counts=counts,
            runs=runs,
        )

    async def update_hosting(
        self, ctx: SessionContext, payload: HostingUpdateRequest
    ) -> HostingAccountView:
        key = normalize_account_key(ctx.user.username)
        now = self._now()
        now_iso = to_iso(now)
        record = self.store.get_account(key)
        programme = select_hosted_programme(ctx.programmes, ctx.active_programme_id)

        if record is None:
            state = ctx.client.export_session_state(
                user_id=ctx.user.id, programme=programme
            )
            record = HostedAccountRecord(
                id=uuid.uuid4().hex,
                account_key=key,
                username=ctx.user.username,
                display_name=ctx.user.name or ctx.user.username,
                enabled=payload.enabled,
                reauth_required=False,
                score_min=payload.score_min,
                score_max=payload.score_max,
                next_run_at=(
                    to_iso(next_occurrence(self.schedule, self.timezone, now))
                    if payload.enabled
                    else None
                ),
                credential_ciphertext=self.store.encrypt_json(state),
                created_at=now_iso,
                updated_at=now_iso,
            )
        else:
            was_enabled = record.enabled
            was_reauth = record.reauth_required
            record.score_min = payload.score_min
            record.score_max = payload.score_max
            record.username = ctx.user.username or record.username
            record.display_name = ctx.user.name or record.display_name
            if was_reauth:
                state = ctx.client.export_session_state(
                    user_id=ctx.user.id, programme=programme
                )
                record.credential_ciphertext = self.store.encrypt_json(state)
                record.reauth_required = False
            record.enabled = payload.enabled
            if payload.enabled:
                if (
                    not was_enabled
                    or was_reauth
                    or record.next_run_at is None
                ):
                    record.next_run_at = to_iso(
                        next_occurrence(self.schedule, self.timezone, now)
                    )
            else:
                record.next_run_at = None
            record.updated_at = now_iso

        self.store.save_account(record)
        if not payload.enabled:
            await self._cancel_active(key)
        latest = self.store.get_account(key)
        self._bind_session(
            ctx,
            key,
            latest.credential_ciphertext
            if latest is not None
            else record.credential_ciphertext,
        )
        return self.get_hosting(ctx)  # type: ignore[return-value]

    async def on_login(self, ctx: SessionContext) -> None:
        key = normalize_account_key(ctx.user.username)
        record = self.store.get_account(key)
        if record is None:
            return
        now = self._now()
        now_iso = to_iso(now)
        programme = select_hosted_programme(ctx.programmes, ctx.active_programme_id)
        state = ctx.client.export_session_state(
            user_id=ctx.user.id, programme=programme
        )
        was_reauth = record.reauth_required
        record.credential_ciphertext = self.store.encrypt_json(state)
        record.reauth_required = False
        record.username = ctx.user.username or record.username
        record.display_name = ctx.user.name or record.display_name
        if record.enabled:
            if was_reauth or record.next_run_at is None:
                record.next_run_at = to_iso(
                    next_occurrence(self.schedule, self.timezone, now)
                )
        else:
            record.next_run_at = None
        record.updated_at = now_iso
        self.store.save_account(record)
        self._bind_session(ctx, key, record.credential_ciphertext)
        if record.enabled and was_reauth:
            self.wake()

    async def run_now(self, ctx: SessionContext) -> HostingAccountView:
        key = normalize_account_key(ctx.user.username)
        record = self.store.get_account(key)
        if record is None:
            raise WisemanError(
                ErrorCode.HOSTING_NOT_FOUND,
                "No hosting record for this account",
                http_status=404,
            )
        if not record.enabled:
            raise WisemanError(
                ErrorCode.HOSTING_DISABLED,
                "Hosting is disabled for this account",
                http_status=400,
            )
        if record.reauth_required:
            raise WisemanError(
                ErrorCode.HOSTING_REAUTH_REQUIRED,
                "Hosting credentials expired; please log in again",
                http_status=409,
            )
        active_task = self._tasks.get(key)
        if record.running_run_id is not None or (
            active_task is not None and not active_task.done()
        ):
            raise WisemanError(
                ErrorCode.HOSTING_CONFLICT,
                "A hosting round is already running for this account",
                http_status=409,
            )
        now_iso = to_iso(self._now())
        record.next_run_at = now_iso
        record.updated_at = now_iso
        self.store.save_account(record)
        self.wake()
        return self.get_hosting(ctx)  # type: ignore[return-value]

    async def delete_hosting(self, ctx: SessionContext) -> None:
        key = normalize_account_key(ctx.user.username)
        record = self.store.get_account(key)
        if record is None:
            raise WisemanError(
                ErrorCode.HOSTING_NOT_FOUND,
                "No hosting record for this account",
                http_status=404,
            )
        await self._cancel_active(key)
        self._current_binding_epoch.pop(key, None)
        self._bindings.pop(key, None)
        if not self._has_interactive_login(key):
            await self._best_effort_upstream_logout(record.credential_ciphertext)
        self.store.delete_runs(record.id)
        self.store.delete_account(key)

    def _has_interactive_login(self, account_key: str) -> bool:
        callback = self._is_interactive_logged_in
        if callback is None:
            return False
        try:
            return bool(callback(account_key))
        except Exception:
            logger.exception("Hosting interactive login check failed")
            # Be conservative: skip upstream logout when the check errors.
            return True

    async def _best_effort_upstream_logout(self, ciphertext: str) -> None:
        client: Any = None
        try:
            state = self.store.decrypt_json(ciphertext)
            client = self.client_factory()
            client.restore_session_state(state)
            await client.logout()
        except Exception:
            logger.warning("Hosting upstream logout failed", exc_info=True)
        finally:
            if client is not None:
                with suppress(Exception):
                    await client.aclose()

    # ------------------------------------------------------------------
    # Round execution
    # ------------------------------------------------------------------
    def _try_export_credential(
        self,
        client: Any,
        state: dict[str, Any] | None,
        programme: ProgrammeInfo | None,
    ) -> str | None:
        if client is None or state is None:
            return None
        try:
            exported = client.export_session_state(
                user_id=str(state.get("user_id") or ""),
                programme=programme,
            )
            return self.store.encrypt_json(exported)
        except Exception:
            return None

    def _finalize_run(
        self,
        account_key: str,
        run: HostedRunRecord,
        *,
        status: str,
        message: str,
        total: int,
        succeeded: int,
        failed: int,
        skipped: int,
        credential_ciphertext: str | None,
        credential_snapshot: str,
        now: datetime,
    ) -> HostedRunRecord:
        finished_iso = to_iso(now)
        run.finished_at = finished_iso
        run.status = status
        run.total = total
        run.succeeded = succeeded
        run.failed = failed
        run.skipped = skipped
        run.message = message
        self.store.finish_run(run)

        record = self.store.get_account(account_key)
        if record is not None:
            credential_matches = (
                record.credential_ciphertext == credential_snapshot
            )
            record.running_run_id = None
            record.last_run_at = finished_iso
            record.last_run_status = status
            record.last_run_message = message
            record.last_run_total = total
            record.last_run_succeeded = succeeded
            record.last_run_failed = failed
            record.last_run_skipped = skipped
            if credential_matches:
                if credential_ciphertext is not None:
                    record.credential_ciphertext = credential_ciphertext
                if status == "needs_reauth":
                    record.reauth_required = True
            if record.reauth_required:
                record.next_run_at = None
            elif record.enabled:
                record.next_run_at = to_iso(
                    next_occurrence(self.schedule, self.timezone, now)
                )
            else:
                record.next_run_at = None
            record.updated_at = finished_iso
            self.store.save_account(record)
            if credential_matches and credential_ciphertext is not None:
                self._sync_current_binding_snapshots(
                    account_key, credential_ciphertext
                )
        return run

    def _resolve_outcome(
        self,
        abort_reason: str | None,
        unexpected_code: str | None,
        *,
        total: int,
        succeeded: int,
        failed: int,
    ) -> tuple[str, str, int]:
        skipped = max(0, total - succeeded - failed)
        if unexpected_code is not None:
            return "failed", f"本轮执行异常：{unexpected_code}", skipped
        if abort_reason == "reauth":
            return "needs_reauth", "登录凭证已失效，需要重新验证", skipped
        if abort_reason == "maintenance":
            return "failed", "平台维护中，本轮已中止", skipped
        if abort_reason == "duplicate":
            return "failed", "账号在其他设备登录，本轮已中止", skipped
        return (
            "completed",
            f"本轮完成：成功 {succeeded}，失败 {failed}，跳过 {skipped}",
            skipped,
        )

    async def run_account(self, account_key: str) -> HostedRunRecord | None:
        account_key = normalize_account_key(account_key)
        record = self.store.get_account(account_key)
        if (
            record is None
            or not record.enabled
            or record.reauth_required
            or record.running_run_id is not None
        ):
            return None

        now = self._now()
        started_iso = to_iso(now)
        credential_snapshot = record.credential_ciphertext
        run = HostedRunRecord(
            id=uuid.uuid4().hex,
            account_id=record.id,
            started_at=started_iso,
            finished_at=None,
            status="running",
            total=0,
            succeeded=0,
            failed=0,
            skipped=0,
            message="",
        )
        self.store.create_run(run)
        record.running_run_id = run.id
        record.updated_at = started_iso
        self.store.save_account(record)

        client: Any = None
        state: dict[str, Any] | None = None
        programme: ProgrammeInfo | None = None
        total = 0
        succeeded = 0
        failed = 0
        abort_reason: str | None = None
        unexpected_code: str | None = None
        lock = self.lock_for(account_key)

        try:
            try:
                state = self.store.decrypt_json(record.credential_ciphertext)
                client = self.client_factory()
                client.restore_session_state(state)
                programme = _programme_from_state(state)
                user_id = str(state.get("user_id") or "")
                is_legacy = bool(state.get("is_legacy"))

                if not is_legacy:
                    async with lock:
                        await client.refresh_access_token()
                    if programme is not None:
                        async with lock:
                            await client.launch_programme(programme, user_id)

                async with lock:
                    levels_result = await client.fetch_levels()
                levels = (
                    levels_result[0]
                    if isinstance(levels_result, tuple)
                    else levels_result
                )

                targets: list[tuple[str, LessonItem]] = []
                seen: set[tuple[str, str]] = set()
                for level in levels:
                    async with lock:
                        await client.select_level(level.id)
                        lessons = await client.fetch_lessons(level.id)
                    for lesson in lessons:
                        lesson_id = lesson.lesson_id
                        if not lesson_id or not lesson.selectable:
                            continue
                        status = (lesson.status or "").strip().lower()
                        if status not in ("new", "incomplete"):
                            continue
                        level_id = lesson.level_id or level.id
                        dedupe_key = (level_id, lesson_id)
                        if dedupe_key in seen:
                            continue
                        seen.add(dedupe_key)
                        targets.append((level_id, lesson))

                total = len(targets)
                run.total = total
                max_attempts = 1 + self.max_retries

                for index, (level_id, lesson) in enumerate(targets):
                    if index > 0:
                        delay = random.uniform(*self.delay_range)
                        if delay > 0:
                            await asyncio.sleep(delay)
                    score = random.randint(record.score_min, record.score_max)
                    for attempt in range(1, max_attempts + 1):
                        try:
                            async with lock:
                                await client.submit_lesson_score(
                                    lesson_id=lesson.lesson_id or "",
                                    level_id=level_id,
                                    score=score,
                                    lesson_status="completed",
                                    from_param=lesson.from_param or "lesson",
                                )
                        except WisemanError as exc:
                            reason = _abort_reason_for_code(exc.code)
                            if reason is not None:
                                failed += 1
                                abort_reason = reason
                                break
                            if exc.retryable and attempt < max_attempts:
                                backoff = self.retry_backoff_sec * (
                                    2 ** (attempt - 1)
                                )
                                if backoff > 0:
                                    await asyncio.sleep(backoff)
                                continue
                            failed += 1
                            break
                        except Exception as exc:
                            failed += 1
                            unexpected_code = _error_code_value(exc)
                            break
                        else:
                            succeeded += 1
                            break
                    if abort_reason is not None or unexpected_code is not None:
                        break
            except WisemanError as exc:
                reason = _abort_reason_for_code(exc.code)
                if reason is not None:
                    abort_reason = reason
                else:
                    unexpected_code = exc.code.value
            except Exception as exc:
                unexpected_code = _error_code_value(exc)

            status, message, skipped = self._resolve_outcome(
                abort_reason,
                unexpected_code,
                total=total,
                succeeded=succeeded,
                failed=failed,
            )
            credential_ciphertext = self._try_export_credential(
                client, state, programme
            )
            return self._finalize_run(
                account_key,
                run,
                status=status,
                message=message,
                total=total,
                succeeded=succeeded,
                failed=failed,
                skipped=skipped,
                credential_ciphertext=credential_ciphertext,
                credential_snapshot=credential_snapshot,
                now=self._now(),
            )
        except asyncio.CancelledError:
            skipped = max(0, total - succeeded - failed)
            credential_ciphertext = self._try_export_credential(
                client, state, programme
            )
            with suppress(Exception):
                self._finalize_run(
                    account_key,
                    run,
                    status="cancelled",
                    message="托管轮次已取消",
                    total=total,
                    succeeded=succeeded,
                    failed=failed,
                    skipped=skipped,
                    credential_ciphertext=credential_ciphertext,
                    credential_snapshot=credential_snapshot,
                    now=self._now(),
                )
            raise
        finally:
            if client is not None:
                try:
                    await client.aclose()
                except Exception:
                    pass
