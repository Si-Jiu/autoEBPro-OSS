"""Shared Portal login helpers.

The Portal login endpoint requires a Cloudflare Turnstile token whose siteKey is
domain-locked to portal.wiseman.com.hk. Interactive login must therefore happen
in a browser the user controls through the VNC stream, with zero automation
attached during the challenge (see ``vnc_login.py``). This module only holds
shared constants, Chromium discovery, and response handling helpers; it never
launches or controls an interactive browser.
"""

from __future__ import annotations

import os
import shutil
from typing import Any, Mapping

from .config import settings
from .errors import ErrorCode, WisemanError

PORTAL_BASE = "https://portal.wiseman.com.hk"
PORTAL_URL = f"{PORTAL_BASE}/"
LOGIN_PATH_SUFFIX = "/api/user/auth/login"
REFRESH_PATH_SUFFIX = "/api/user/auth/refresh"
_CHROMIUM_CANDIDATES = (
    "/usr/bin/chromium",
    "/usr/bin/chromium-browser",
    "/usr/sbin/chromium",
    "/usr/bin/google-chrome",
    "/usr/bin/google-chrome-stable",
    "/snap/bin/chromium",
)


def _find_chromium() -> str | None:
    if settings.chromium_path:
        return settings.chromium_path
    for candidate in _CHROMIUM_CANDIDATES:
        if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
    for name in ("chromium", "chromium-browser", "google-chrome", "google-chrome-stable"):
        found = shutil.which(name)
        if found:
            return found
    return None


def browser_proxy_args(env: Mapping[str, str] | None = None) -> list[str]:
    """Use the same outbound network for Chromium and the backend HTTP client.

    ``httpx`` respects proxy environment variables by default. Passing the same
    proxy explicitly to Chromium prevents the browser login and the follow-up
    API requests from silently using different egress routes.
    """

    environ = os.environ if env is None else env
    for key in ("HTTPS_PROXY", "https_proxy", "ALL_PROXY", "all_proxy", "HTTP_PROXY", "http_proxy"):
        proxy = environ.get(key)
        if proxy:
            return [f"--proxy-server={proxy}"]
    return ["--no-proxy-server"]


def _extract_upstream_code(data: Any) -> str | None:
    if not isinstance(data, dict):
        return None
    for key in ("errorCode", "code", "error"):
        value = data.get(key)
        if isinstance(value, str) and value:
            return value
    return None


def handle_login_response(status: int, data: Any) -> dict[str, Any]:
    if status == 200 and isinstance(data, dict):
        if data.get("accessToken") and data.get("refreshToken"):
            return data
        raise WisemanError(
            ErrorCode.UPSTREAM_ERROR,
            "Portal login response is missing accessToken/refreshToken",
            http_status=502,
            retryable=True,
        )

    upstream_code = _extract_upstream_code(data)
    err_code = data.get("errorCode") if isinstance(data, dict) else None
    message = data.get("message") if isinstance(data, dict) else None

    if err_code == "AUTH_TURNSTILE_FAILED":
        raise WisemanError(
            ErrorCode.TURNSTILE_FAILED,
            str(message or "Human verification failed; please try again"),
            http_status=400,
            upstream_code=upstream_code,
        )
    if status == 401 or err_code in (
        "AUTH_INVALID_CREDENTIALS",
        "INVALID_CREDENTIALS",
    ):
        raise WisemanError(
            ErrorCode.INVALID_CREDENTIALS,
            "Invalid username or password",
            http_status=401,
            upstream_code=upstream_code,
        )
    if status == 429:
        raise WisemanError(
            ErrorCode.RATE_LIMITED,
            "Too many requests to Wiseman; please retry later",
            http_status=429,
            retryable=True,
            upstream_code=upstream_code,
        )
    if status >= 500:
        raise WisemanError(
            ErrorCode.UPSTREAM_ERROR,
            f"Wiseman server returned HTTP {status}",
            http_status=502,
            retryable=True,
            upstream_code=upstream_code,
        )
    detail = message or f"HTTP {status}"
    raise WisemanError(
        ErrorCode.VALIDATION_ERROR,
        f"Portal login failed: {detail}",
        http_status=400,
        upstream_code=upstream_code,
    )


def handle_refresh_response(status: int, data: Any) -> dict[str, Any]:
    """Exchange persisted Portal auth cookies for fresh tokens.

    Called only after the challenge browser has been closed and its profile
    reopened offline. A missing/expired session means the user did not finish
    login (or the Turnstile step failed), so callers surface TURNSTILE_FAILED
    rather than misreporting it as bad credentials.
    """

    if status == 200 and isinstance(data, dict):
        if data.get("accessToken") and data.get("refreshToken"):
            return data
        raise WisemanError(
            ErrorCode.UPSTREAM_ERROR,
            "Portal refresh response is missing accessToken/refreshToken",
            http_status=502,
            retryable=True,
            upstream_code=_extract_upstream_code(data),
        )

    upstream_code = _extract_upstream_code(data)
    if status == 429:
        raise WisemanError(
            ErrorCode.RATE_LIMITED,
            "Too many requests to Wiseman; please retry later",
            http_status=429,
            retryable=True,
            upstream_code=upstream_code,
        )
    if status >= 500:
        raise WisemanError(
            ErrorCode.UPSTREAM_ERROR,
            f"Wiseman server returned HTTP {status}",
            http_status=502,
            retryable=True,
            upstream_code=upstream_code,
        )
    raise WisemanError(
        ErrorCode.TURNSTILE_FAILED,
        "Portal login session was not completed; please finish verification and try again",
        http_status=400,
        upstream_code=upstream_code,
    )
