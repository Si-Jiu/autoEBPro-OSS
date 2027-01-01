"""Structured, secret-safe diagnostics for login flows.

Only allowlisted metadata and sanitized text are written to the log. Credentials,
Turnstile tokens, access/refresh tokens, cookie values, and authorization headers
must never appear in log output.
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
from datetime import datetime
from typing import Any, Mapping

logger = logging.getLogger("wiseman.auth")
logger.setLevel(logging.INFO)
if not any(getattr(handler, "_wiseman_auth_handler", False) for handler in logger.handlers):
    _handler = logging.StreamHandler()
    _handler.setFormatter(logging.Formatter("%(message)s"))
    _handler._wiseman_auth_handler = True  # type: ignore[attr-defined]
    logger.addHandler(_handler)

_SENSITIVE_KEY_RE = re.compile(
    r"(?i)(pass(word|wd)?|token|secret|cookie|set-cookie|authorization|"
    r"credential|credentials|session)"
)
_SAFE_KEY_ALLOWLIST = frozenset(
    {
        "cookie_count",
        "http_status",
        "upstream_error_code",
        "turnstile_error_code",
        "turnstile_state",
        "turnstile_status",
        "force_killed",
        "exit_code",
        "error_type",
        "detail",
        "portal_cookie_count",
    }
)

_BEARER_RE = re.compile(r"(?i)\b(bearer\s+)[A-Za-z0-9._~+/=-]+")
_JWT_RE = re.compile(r"\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\b")
_COOKIE_HEADER_RE = re.compile(
    r"(?i)((?:set-cookie|cookie)\s*[:=]\s*)([^\n]+)"
)
_KV_SECRET_RE = re.compile(
    r"(?i)((?:access[_-]?token|refresh[_-]?token|turnstile[_-]?token|token|"
    r"password|passwd|authorization)\s*[:=]\s*)"
    r"(\"[^\"]*\"|'[^']*'|[^\s,;}\]]+)"
)


def sanitize_log_text(value: object, *, max_length: int = 300) -> str:
    """Redact common secret patterns from arbitrary text before logging."""

    text = str(value)
    text = _BEARER_RE.sub(r"\1[REDACTED]", text)
    text = _JWT_RE.sub("[REDACTED]", text)
    text = _COOKIE_HEADER_RE.sub(r"\1[REDACTED]", text)
    text = _KV_SECRET_RE.sub(r"\1[REDACTED]", text)
    if len(text) > max_length:
        text = text[:max_length] + "..."
    return text


def _sanitize_value(value: Any) -> Any:
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return sanitize_log_text(value)
    if isinstance(value, (list, tuple)):
        return [_sanitize_value(item) for item in value[:20]]
    if isinstance(value, Mapping):
        return sanitize_details(value)
    return sanitize_log_text(repr(value))


def sanitize_details(details: Mapping[str, Any] | None) -> dict[str, Any]:
    """Return a log-safe copy of an arbitrary metadata mapping."""

    if not details:
        return {}
    cleaned: dict[str, Any] = {}
    for key, value in details.items():
        key_str = str(key)
        if key_str not in _SAFE_KEY_ALLOWLIST and _SENSITIVE_KEY_RE.search(key_str):
            cleaned[key_str] = "[REDACTED]"
        else:
            if key_str in ("detail", "upstream_error_code", "turnstile_error_code"):
                cleaned[key_str] = sanitize_log_text(value) if value is not None else None
            else:
                cleaned[key_str] = _sanitize_value(value)
    return cleaned


def log_auth_event(
    event: str,
    *,
    mode: str,
    phase: str,
    outcome: str = "ok",
    elapsed_ms: float | None = None,
    error_code: str | None = None,
    browser_launch_mode: str | None = None,
    duplicate_submission: bool = False,
    turnstile_state: str | None = None,
    details: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Emit one structured auth diagnostic record and return it for tests."""

    record: dict[str, Any] = {
        "event": event,
        "mode": mode,
        "phase": phase,
        "outcome": outcome,
        "timestamp": datetime.now().astimezone().isoformat(timespec="seconds"),
        "tz": os.environ.get("TZ") or time.tzname[0],
    }
    if elapsed_ms is not None:
        record["elapsed_ms"] = round(elapsed_ms, 1)
    if error_code is not None:
        record["error_code"] = error_code
    if browser_launch_mode is not None:
        record["browser_launch_mode"] = browser_launch_mode
    record["duplicate_submission"] = duplicate_submission
    if turnstile_state is not None:
        record["turnstile_state"] = turnstile_state
    cleaned_details = sanitize_details(details)
    if cleaned_details:
        record["details"] = cleaned_details

    logger.info("auth_event %s", json.dumps(record, ensure_ascii=False, sort_keys=True))
    return record
