from datetime import datetime, timezone

import pytest

from app.hosting_schedule import (
    from_iso, next_occurrence, to_iso, validate_schedule,
)


def test_default_sunday_midnight_hong_kong_is_saturday_16_utc():
    after = datetime(2026, 12, 30, 4, 0, tzinfo=timezone.utc)
    nxt = next_occurrence("0 0 * * 0", "Asia/Hong_Kong", after)
    assert to_iso(nxt) == "2027-01-02T16:00:00+00:00"


def test_custom_weekday_morning_schedule():
    after = datetime(2027, 1, 4, 0, 0, tzinfo=timezone.utc)
    nxt = next_occurrence("30 9 * * 1", "Asia/Hong_Kong", after)
    assert to_iso(nxt) == "2027-01-04T01:30:00+00:00"


def test_invalid_cron_or_timezone_rejected():
    with pytest.raises(ValueError):
        validate_schedule("not a cron", "Asia/Hong_Kong")
    with pytest.raises(ValueError):
        validate_schedule("0 0 * * 0", "Not/AZone")


def test_iso_round_trip():
    value = "2027-01-02T16:00:00+00:00"
    assert to_iso(from_iso(value)) == value
