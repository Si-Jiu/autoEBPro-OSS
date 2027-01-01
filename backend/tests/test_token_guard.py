"""Unit tests for one-time Turnstile token replay protection."""

from __future__ import annotations

import pytest

from app.token_guard import TurnstileTokenGuard


@pytest.mark.asyncio
async def test_turnstile_token_can_only_be_reserved_once() -> None:
    guard = TurnstileTokenGuard(ttl_seconds=60)

    assert await guard.reserve("token-a") is True
    assert await guard.reserve("token-a") is False
    assert await guard.reserve("token-b") is True


@pytest.mark.asyncio
async def test_concurrent_reservation_of_same_token_allows_one_attempt() -> None:
    import asyncio

    guard = TurnstileTokenGuard(ttl_seconds=60)
    results = await asyncio.gather(*(guard.reserve("token-same") for _ in range(5)))

    assert results.count(True) == 1
    assert results.count(False) == 4


@pytest.mark.asyncio
async def test_turnstile_token_reservation_expires_after_ttl() -> None:
    now = [1000.0]
    guard = TurnstileTokenGuard(ttl_seconds=60, clock=lambda: now[0])

    assert await guard.reserve("token-a") is True
    now[0] += 61.0
    assert await guard.reserve("token-a") is True
