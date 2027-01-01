"""Unit tests for shared Portal login helpers."""

from __future__ import annotations

import pytest

from app import browser_login
from app.errors import ErrorCode, WisemanError


def test_browser_proxy_args_match_env_proxy_for_consistent_egress() -> None:
    assert browser_login.browser_proxy_args({}) == ["--no-proxy-server"]
    assert browser_login.browser_proxy_args({"HTTPS_PROXY": "http://proxy:8080"}) == [
        "--proxy-server=http://proxy:8080"
    ]
    assert browser_login.browser_proxy_args({"https_proxy": "http://p:3128"}) == [
        "--proxy-server=http://p:3128"
    ]


def test_handle_refresh_response_returns_tokens() -> None:
    data = {"accessToken": "new-at", "refreshToken": "new-rt"}
    assert browser_login.handle_refresh_response(200, data) == data


def test_handle_refresh_response_rejects_missing_login_session() -> None:
    with pytest.raises(WisemanError) as exc_info:
        browser_login.handle_refresh_response(401, {"message": "Refresh token required"})
    assert exc_info.value.code == ErrorCode.TURNSTILE_FAILED
    assert exc_info.value.http_status == 400


def test_handle_refresh_response_maps_rate_limit_and_upstream_errors() -> None:
    with pytest.raises(WisemanError) as rate:
        browser_login.handle_refresh_response(429, {})
    assert rate.value.code == ErrorCode.RATE_LIMITED

    with pytest.raises(WisemanError) as upstream:
        browser_login.handle_refresh_response(503, {})
    assert upstream.value.code == ErrorCode.UPSTREAM_ERROR
    assert upstream.value.retryable is True


def test_interactive_fallback_does_not_expose_automated_challenge_login() -> None:
    # The legacy Playwright auto-fill/auto-submit fallback was removed entirely.
    assert not hasattr(browser_login, "browser_portal_login")
