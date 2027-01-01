"""In-memory temporary session store with sliding TTL and background cleanup."""

from __future__ import annotations

import asyncio
from contextlib import suppress
from dataclasses import dataclass, field
import secrets
import time
from typing import TYPE_CHECKING

from .config import settings
from .errors import ErrorCode, WisemanError
from .models import LevelInfo, ProgrammeInfo, UserInfo
from .wiseman_client import WisemanClient

if TYPE_CHECKING:
    from .task_manager import ScoringTask


@dataclass
class SessionContext:
    token: str
    client: WisemanClient
    user: UserInfo
    programmes: list[ProgrammeInfo]
    active_programme_id: str | None
    levels: list[LevelInfo]
    active_level_id: str | None
    created_at: float
    last_accessed_at: float
    expires_at: float
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    tasks: dict[str, "ScoringTask"] = field(default_factory=dict)
    active_task_id: str | None = None

    def touch(self, ttl_seconds: int) -> None:
        now = time.monotonic()
        self.last_accessed_at = now
        self.expires_at = now + ttl_seconds

    def remaining_seconds(self) -> int:
        return max(0, int(self.expires_at - time.monotonic()))


class SessionManager:
    """Manages ephemeral in-memory user sessions and automatic expiration cleanup."""

    def __init__(
        self,
        ttl_seconds: int = settings.session_ttl_seconds,
        cleanup_interval: int = settings.session_cleanup_interval,
    ) -> None:
        self._ttl = ttl_seconds
        self._cleanup_interval = cleanup_interval
        self._sessions: dict[str, SessionContext] = {}
        self._cleanup_task: asyncio.Task[None] | None = None

    def start_cleanup_loop(self) -> None:
        if self._cleanup_task is None or self._cleanup_task.done():
            self._cleanup_task = asyncio.create_task(self._cleanup_loop())

    async def shutdown(self) -> None:
        if self._cleanup_task is not None:
            self._cleanup_task.cancel()
            with suppress(asyncio.CancelledError):
                await self._cleanup_task
            self._cleanup_task = None

        tokens = list(self._sessions.keys())
        for token in tokens:
            await self.destroy_session(token, call_upstream_logout=False)

    async def _cleanup_loop(self) -> None:
        while True:
            await asyncio.sleep(self._cleanup_interval)
            await self.purge_expired()

    async def purge_expired(self) -> int:
        now = time.monotonic()
        expired = [
            token for token, ctx in self._sessions.items() if ctx.expires_at <= now
        ]
        for token in expired:
            await self.destroy_session(token, call_upstream_logout=False)
        return len(expired)

    def create_session(
        self,
        *,
        client: WisemanClient,
        user: UserInfo,
        programmes: list[ProgrammeInfo],
        active_programme_id: str | None,
        levels: list[LevelInfo],
        active_level_id: str | None,
    ) -> SessionContext:
        token = secrets.token_urlsafe(32)
        now = time.monotonic()
        ctx = SessionContext(
            token=token,
            client=client,
            user=user,
            programmes=programmes,
            active_programme_id=active_programme_id,
            levels=levels,
            active_level_id=active_level_id,
            created_at=now,
            last_accessed_at=now,
            expires_at=now + self._ttl,
        )
        self._sessions[token] = ctx
        return ctx

    def get_session(self, token: str | None) -> SessionContext:
        if not token:
            raise WisemanError(
                ErrorCode.SESSION_EXPIRED,
                "Missing session token",
                http_status=401,
            )
        ctx = self._sessions.get(token)
        if ctx is None:
            raise WisemanError(
                ErrorCode.SESSION_EXPIRED,
                "Session does not exist or has expired",
                http_status=401,
            )
        if ctx.expires_at <= time.monotonic():
            asyncio.create_task(
                self.destroy_session(token, call_upstream_logout=False)
            )
            raise WisemanError(
                ErrorCode.SESSION_EXPIRED,
                "Session has expired",
                http_status=401,
            )
        ctx.touch(self._ttl)
        return ctx

    def get_session_optional(self, token: str | None) -> SessionContext | None:
        if not token:
            return None
        ctx = self._sessions.get(token)
        if ctx is None:
            return None
        if ctx.expires_at <= time.monotonic():
            return None
        return ctx

    def peek_session(self, token: str | None) -> SessionContext | None:
        """Return the stored session context regardless of expiry.

        Unlike ``get_session`` this does not validate expiry or touch the
        sliding TTL, so logout can still inspect ownership of an
        expired-but-not-yet-purged token.
        """
        if not token:
            return None
        return self._sessions.get(token)

    def has_active_session_for(self, username: str) -> bool:
        key = username.strip().lower()
        if not key:
            return False
        now = time.monotonic()
        for ctx in list(self._sessions.values()):
            if ctx.expires_at <= now:
                continue
            if ctx.user.username.strip().lower() == key:
                return True
        return False

    def has_active_task_for(self, username: str) -> bool:
        key = username.strip().lower()
        if not key:
            return False
        for ctx in list(self._sessions.values()):
            if ctx.user.username.strip().lower() != key:
                continue
            if ctx.active_task_id is None:
                continue
            task = ctx.tasks.get(ctx.active_task_id)
            if task is not None and task.status in ("queued", "running"):
                return True
        return False

    async def destroy_session(
        self, token: str, *, call_upstream_logout: bool = True
    ) -> bool:
        ctx = self._sessions.pop(token, None)
        if ctx is None:
            return False

        for task in ctx.tasks.values():
            await task.cancel_and_wait()

        if call_upstream_logout:
            with suppress(Exception):
                await ctx.client.logout()
        with suppress(Exception):
            await ctx.client.aclose()
        return True
