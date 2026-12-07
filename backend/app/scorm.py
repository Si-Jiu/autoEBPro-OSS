"""SCORM 1.2 helpers: token extraction, payload building, and value resolution."""

from __future__ import annotations

import random
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

from .errors import ErrorCode, WisemanError
from .models import TaskConfig


def extract_scorm_token(url: str) -> tuple[str, str]:
    """Extract (scorm_base_url, token) from the redirected SCORM player URL."""
    parsed = urlparse(url)
    qs = parse_qs(parsed.query, keep_blank_values=False)
    tokens = qs.get("token")
    if not tokens or not tokens[0]:
        raise WisemanError(
            ErrorCode.UPSTREAM_ERROR,
            "SCORM launch URL did not contain a token",
            http_status=502,
            retryable=True,
        )
    token = unquote(tokens[0])
    path = parsed.path or "/lms/scorm/"
    if not path.endswith("/"):
        path = path.rsplit("/", 1)[0] + "/"
    scorm_base = f"{parsed.scheme}://{parsed.netloc}{path}"
    return scorm_base, token


DEFAULT_SUSPEND_DATA = "1%0%0%~%0%$"


def build_cmi_payload(
    init_cmi: dict[str, Any],
    score: int,
    lesson_status: str,
) -> dict[str, Any]:
    """Return a copy of init_cmi updated with target score, status, and exit."""
    cmi = dict(init_cmi)
    cmi["cmi.core.score.raw"] = str(score)
    cmi["cmi.core.lesson_status"] = lesson_status
    # Wiseman commit.do ignores completed transitions when cmi.suspend_data is empty.
    if not str(cmi.get("cmi.suspend_data") or "").strip():
        cmi["cmi.suspend_data"] = DEFAULT_SUSPEND_DATA
    cmi["cmi.core.exit"] = "logout"
    if "wiseman.playground_score" in cmi:
        cmi["wiseman.playground_score"] = str(score)
    return cmi


def resolve_score(cfg: TaskConfig) -> int:
    if cfg.score_mode == "fixed":
        return cfg.score_fixed
    return random.randint(cfg.score_min, cfg.score_max)


def resolve_delay_sec(cfg: TaskConfig) -> float:
    if cfg.delay_max_sec <= 0:
        return 0.0
    if cfg.delay_min_sec == cfg.delay_max_sec:
        return round(cfg.delay_min_sec, 2)
    return round(random.uniform(cfg.delay_min_sec, cfg.delay_max_sec), 2)
