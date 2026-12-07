"""Unit tests for SCORM 1.2 helpers."""

import pytest

from app.errors import ErrorCode, WisemanError
from app.scorm import DEFAULT_SUSPEND_DATA, build_cmi_payload, extract_scorm_token


def test_extract_scorm_token() -> None:
    base, tok = extract_scorm_token("https://lms1.wiseman.com.hk/lms/scorm/?token=abc123XYZ")
    assert base == "https://lms1.wiseman.com.hk/lms/scorm/"
    assert tok == "abc123XYZ"

    with pytest.raises(WisemanError) as exc_info:
        extract_scorm_token("https://lms1.wiseman.com.hk/lms/scorm/")
    assert exc_info.value.code == ErrorCode.UPSTREAM_ERROR


def test_build_cmi_payload_preserves_fields_and_updates_targets() -> None:
    init_cmi = {
        "wiseman_init": "true",
        "wiseman.user_id": "u1",
        "wiseman.playground_score": "50",
        "cmi.suspend_data": "1%0%0%~%...",
        "cmi.core.lesson_status": "incomplete",
        "cmi.core.score.raw": "50",
    }
    out = build_cmi_payload(init_cmi, score=96, lesson_status="completed")
    assert out["cmi.core.score.raw"] == "96"
    assert out["cmi.core.lesson_status"] == "completed"
    assert out["cmi.core.exit"] == "logout"
    assert "cmi.core.session_time" not in out
    assert out["wiseman.playground_score"] == "96"
    assert out["cmi.suspend_data"] == "1%0%0%~%..."
    assert init_cmi["cmi.core.score.raw"] == "50"

    empty_init = {
        "wiseman_init": "true",
        "cmi.suspend_data": "",
        "cmi.core.lesson_status": "incomplete",
        "cmi.core.score.raw": "0",
    }
    out2 = build_cmi_payload(empty_init, score=100, lesson_status="completed")
    assert out2["cmi.suspend_data"] == DEFAULT_SUSPEND_DATA
