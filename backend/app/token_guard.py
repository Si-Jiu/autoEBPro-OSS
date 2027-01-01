"""One-time reservation guard for Cloudflare Turnstile tokens."""

from __future__ import annotations

import asyncio
from collections import OrderedDict
import hashlib
import time
from typing import Callable


class TurnstileTokenGuard:
    """Reject replayed or concurrently duplicated Turnstile tokens.

    Tokens are single-use by design, so the guard stores only a SHA-256 digest
    and never retains or logs the raw token value.
    """

    def __init__(
        self,
        ttl_seconds: float = 600.0,
        max_entries: int = 4096,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._ttl = ttl_seconds
        self._max_entries = max_entries
        self._clock = clock
        self._entries: OrderedDict[bytes, float] = OrderedDict()
        self._lock = asyncio.Lock()

    def _prune(self, now: float) -> None:
        while self._entries:
            digest, expires_at = next(iter(self._entries.items()))
            if expires_at > now:
                break
            self._entries.pop(digest, None)

    async def reserve(self, token: str) -> bool:
        """Reserve a token for one submission; return False if already used."""

        clean = token.strip()
        if not clean:
            return False
        digest = hashlib.sha256(clean.encode("utf-8")).digest()
        async with self._lock:
            now = self._clock()
            self._prune(now)
            if digest in self._entries:
                return False
            self._entries[digest] = now + self._ttl
            while len(self._entries) > self._max_entries:
                self._entries.popitem(last=False)
            return True
