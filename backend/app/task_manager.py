"""Async sequential SCORM scoring task runner with SSE event streaming."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import suppress
from datetime import datetime, timezone
import json
import secrets
from typing import Any

from .errors import ErrorCode, WisemanError
from .models import (
    TaskConfig,
    TaskEvent,
    TaskItemState,
    TaskLessonTarget,
    TaskSummaryResponse,
)
from .scorm import resolve_delay_sec, resolve_score
from .session_store import SessionContext

FATAL_ERROR_CODES = {
    ErrorCode.SESSION_EXPIRED,
    ErrorCode.DUPLICATE_LOGIN,
    ErrorCode.SYSTEM_MAINTENANCE,
}

SSE_HEARTBEAT_SECONDS = 15.0


def _utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class ScoringTask:
    """Runs a batch of SCORM lesson submissions sequentially with retries and SSE logs."""

    def __init__(
        self,
        session: SessionContext,
        lessons: list[TaskLessonTarget],
        config: TaskConfig,
    ) -> None:
        self.task_id = secrets.token_urlsafe(12)
        self.session = session
        self.config = config
        self.status: str = "queued"
        self.items: list[TaskItemState] = [
            TaskItemState(
                lesson_id=lesson.lesson_id,
                level_id=lesson.level_id or session.active_level_id or "",
                title=lesson.title or lesson.lesson_id,
                from_param=lesson.from_param or "lesson",
                section=lesson.section or "main",
            )
            for lesson in lessons
        ]
        self.events: list[TaskEvent] = []
        self._seq = 0
        self._subscribers: set[asyncio.Queue[TaskEvent | None]] = set()
        self._cancel_event = asyncio.Event()
        self._asyncio_task: asyncio.Task[None] | None = None

    def start(self) -> None:
        if self._asyncio_task is None:
            self._asyncio_task = asyncio.create_task(self._run())

    def request_cancel(self) -> None:
        self._cancel_event.set()

    async def cancel_and_wait(self) -> None:
        self._cancel_event.set()
        if self._asyncio_task is not None and not self._asyncio_task.done():
            with suppress(asyncio.CancelledError, Exception):
                await asyncio.wait_for(self._asyncio_task, timeout=5.0)

    def _emit(
        self,
        event_type: str,
        message: str,
        *,
        lesson_id: str | None = None,
        data: dict[str, Any] | None = None,
    ) -> TaskEvent:
        self._seq += 1
        event = TaskEvent(
            seq=self._seq,
            timestamp=_utc_iso(),
            type=event_type,
            message=message,
            lesson_id=lesson_id,
            data=data or {},
        )
        self.events.append(event)
        for queue in list(self._subscribers):
            queue.put_nowait(event)
        return event

    def _close_subscribers(self) -> None:
        for queue in list(self._subscribers):
            queue.put_nowait(None)

    def summary(self) -> TaskSummaryResponse:
        succeeded = sum(1 for it in self.items if it.status == "succeeded")
        failed = sum(1 for it in self.items if it.status == "failed")
        skipped = sum(1 for it in self.items if it.status == "skipped")
        completed = succeeded + failed + skipped
        return TaskSummaryResponse(
            task_id=self.task_id,
            status=self.status,  # type: ignore[arg-type]
            total=len(self.items),
            completed=completed,
            succeeded=succeeded,
            failed=failed,
            skipped=skipped,
            items=self.items,
            events=self.events,
        )

    async def _sleep_cancellable(self, seconds: float) -> bool:
        if seconds <= 0:
            return not self._cancel_event.is_set()
        try:
            await asyncio.wait_for(self._cancel_event.wait(), timeout=seconds)
            return False
        except asyncio.TimeoutError:
            return True

    async def _run(self) -> None:
        self.status = "running"
        self._emit(
            "task_started",
            f"开始执行批量提交任务，共 {len(self.items)} 个单元",
            data={"total": len(self.items)},
        )

        fatal_abort = False

        try:
            for idx, item in enumerate(self.items):
                if self._cancel_event.is_set():
                    break

                if idx > 0:
                    delay_sec = resolve_delay_sec(self.config)
                    if delay_sec > 0:
                        item.status = "waiting"
                        self._emit(
                            "item_waiting",
                            f"等待 {delay_sec:.1f} 秒后提交：{item.title}",
                            lesson_id=item.lesson_id,
                            data={"delay_sec": delay_sec, "index": idx},
                        )
                        if not await self._sleep_cancellable(delay_sec):
                            break

                item.status = "running"
                self._emit(
                    "item_started",
                    f"[{idx + 1}/{len(self.items)}] 正在提交：{item.title}",
                    lesson_id=item.lesson_id,
                    data={"index": idx, "title": item.title},
                )

                target_score = resolve_score(self.config)
                target_status = self.config.lesson_status

                max_attempts = 1 + self.config.max_retries
                succeeded = False

                for attempt in range(1, max_attempts + 1):
                    if self._cancel_event.is_set():
                        break
                    item.attempts = attempt
                    try:
                        async with self.session.lock:
                            res = await self.session.client.submit_lesson_score(
                                lesson_id=item.lesson_id,
                                level_id=item.level_id,
                                score=target_score,
                                lesson_status=target_status,
                                from_param=item.from_param,
                            )
                        item.status = "succeeded"
                        item.submitted_score = res.score
                        item.lesson_status = res.lesson_status
                        item.error_code = None
                        item.error_message = None
                        self._emit(
                            "item_succeeded",
                            f"提交成功：{item.title} -> {res.score} 分 ({res.lesson_status})",
                            lesson_id=item.lesson_id,
                            data={
                                "score": res.score,
                                "lesson_status": res.lesson_status,
                                "http_status": res.http_status,
                            },
                        )
                        succeeded = True
                        break
                    except WisemanError as exc:
                        item.error_code = exc.code.value
                        item.error_message = exc.message

                        if exc.code in FATAL_ERROR_CODES:
                            item.status = "failed"
                            self._emit(
                                "item_failed",
                                f"致命错误 [{exc.code.value}]：{exc.message}",
                                lesson_id=item.lesson_id,
                                data={"error_code": exc.code.value, "fatal": True},
                            )
                            fatal_abort = True
                            break

                        if exc.retryable and attempt < max_attempts:
                            backoff = min(2 ** (attempt - 1), 10)
                            self._emit(
                                "item_retry",
                                f"提交异常（{exc.message}），{backoff}s 后第 {attempt + 1}/{max_attempts} 次重试：{item.title}",
                                lesson_id=item.lesson_id,
                                data={
                                    "attempt": attempt,
                                    "max_attempts": max_attempts,
                                    "backoff_sec": backoff,
                                    "error_code": exc.code.value,
                                },
                            )
                            if not await self._sleep_cancellable(backoff):
                                break
                        else:
                            item.status = "failed"
                            self._emit(
                                "item_failed",
                                f"提交失败 [{exc.code.value}]：{item.title} - {exc.message}",
                                lesson_id=item.lesson_id,
                                data={"error_code": exc.code.value, "fatal": False},
                            )
                            break

                if self._cancel_event.is_set() and not succeeded and item.status != "failed":
                    item.status = "skipped"

                if fatal_abort or self._cancel_event.is_set():
                    break

            for item in self.items:
                if item.status in ("pending", "waiting"):
                    item.status = "skipped"

            if fatal_abort:
                self.status = "failed"
                self._emit(
                    "task_failed",
                    "因会话失效、重复登录或平台维护，批量任务已中止",
                    data=self._counts_data(),
                )
            elif self._cancel_event.is_set():
                self.status = "cancelled"
                self._emit(
                    "task_cancelled",
                    "任务已被用户手动停止",
                    data=self._counts_data(),
                )
            else:
                self.status = "completed"
                self._emit(
                    "task_finished",
                    f"批量任务完成：成功 {self._counts_data()['succeeded']}，失败 {self._counts_data()['failed']}",
                    data=self._counts_data(),
                )
        finally:
            if self.session.active_task_id == self.task_id:
                self.session.active_task_id = None
            self._close_subscribers()

    def _counts_data(self) -> dict[str, int]:
        return {
            "total": len(self.items),
            "succeeded": sum(1 for it in self.items if it.status == "succeeded"),
            "failed": sum(1 for it in self.items if it.status == "failed"),
            "skipped": sum(1 for it in self.items if it.status == "skipped"),
        }

    async def subscribe(self) -> AsyncIterator[str]:
        """Yield historical events first, then live SSE chunks until task termination."""
        queue: asyncio.Queue[TaskEvent | None] = asyncio.Queue()
        self._subscribers.add(queue)
        last_seq = 0

        try:
            for event in list(self.events):
                last_seq = event.seq
                yield _format_sse(event)

            if self.status in ("completed", "cancelled", "failed"):
                return

            while True:
                try:
                    item = await asyncio.wait_for(
                        queue.get(), timeout=SSE_HEARTBEAT_SECONDS
                    )
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
                    continue

                if item is None:
                    break
                if item.seq <= last_seq:
                    continue
                last_seq = item.seq
                yield _format_sse(item)
                if item.type in ("task_finished", "task_cancelled", "task_failed"):
                    break
        finally:
            self._subscribers.discard(queue)


def _format_sse(event: TaskEvent) -> str:
    payload = json.dumps(event.model_dump(), ensure_ascii=False)
    return f"id: {event.seq}\nevent: {event.type}\ndata: {payload}\n\n"
