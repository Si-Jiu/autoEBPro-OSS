"""Unit tests for structured auth diagnostics and secret redaction."""

from __future__ import annotations

import json
import logging

from app.diagnostics import log_auth_event, sanitize_details, sanitize_log_text


def test_sanitize_log_text_redacts_secret_values() -> None:
    text = (
        "Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJ1MSJ9.signature "
        "password=hunter2 accessToken=at-secret refresh_token=rt-secret "
        "Cookie: session=abc123; other=def456 "
        "turnstileToken=0.turnstile-secret"
    )
    cleaned = sanitize_log_text(text)
    for secret in (
        "eyJhbGciOiJIUzI1NiJ9",
        "hunter2",
        "at-secret",
        "rt-secret",
        "abc123",
        "def456",
        "turnstile-secret",
    ):
        assert secret not in cleaned
    assert "REDACTED" in cleaned


def test_sanitize_details_drops_sensitive_keys_and_keeps_safe_metadata() -> None:
    cleaned = sanitize_details(
        {
            "password": "hunter2",
            "accessToken": "at-secret",
            "refresh_token": "rt-secret",
            "Cookie": "session=abc123",
            "Authorization": "Bearer xyz",
            "http_status": 400,
            "upstream_error_code": "AUTH_TURNSTILE_FAILED",
            "cookie_count": 2,
            "detail": "token=turnstile-secret",
        }
    )
    serialized = json.dumps(cleaned)
    assert "hunter2" not in serialized
    assert "at-secret" not in serialized
    assert "rt-secret" not in serialized
    assert "abc123" not in serialized
    assert "Bearer xyz" not in serialized
    assert "turnstile-secret" not in serialized
    assert cleaned["password"] == "[REDACTED]"
    assert cleaned["accessToken"] == "[REDACTED]"
    assert cleaned["http_status"] == 400
    assert cleaned["upstream_error_code"] == "AUTH_TURNSTILE_FAILED"
    assert cleaned["cookie_count"] == 2


def test_log_auth_event_emits_structured_sanitized_record(caplog) -> None:
    caplog.set_level(logging.INFO, logger="wiseman.auth")
    record = log_auth_event(
        "login",
        mode="direct_token",
        phase="submit_upstream",
        outcome="error",
        elapsed_ms=123.45,
        error_code="TURNSTILE_FAILED",
        browser_launch_mode="none",
        duplicate_submission=False,
        turnstile_state="error",
        details={
            "upstream_error_code": "AUTH_TURNSTILE_FAILED",
            "turnstileToken": "turnstile-secret",
            "cookie": "session=secret",
            "detail": "password=hunter2",
        },
    )

    assert record["mode"] == "direct_token"
    assert record["phase"] == "submit_upstream"
    assert record["outcome"] == "error"
    assert record["error_code"] == "TURNSTILE_FAILED"
    assert record["turnstile_state"] == "error"
    assert record["elapsed_ms"] == 123.5
    assert record["browser_launch_mode"] == "none"
    assert record["duplicate_submission"] is False
    assert record["timestamp"]
    assert record["tz"]

    logged = "\n".join(r.getMessage() for r in caplog.records)
    assert "auth_event" in logged
    assert "AUTH_TURNSTILE_FAILED" in logged
    for secret in ("turnstile-secret", "session=secret", "hunter2"):
        assert secret not in logged
    payload = json.loads(logged.split("auth_event ", 1)[1])
    assert payload["details"]["turnstileToken"] == "[REDACTED]"
