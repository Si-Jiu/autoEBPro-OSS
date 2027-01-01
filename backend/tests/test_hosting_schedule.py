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


def test_schedule_across_dst_transition_in_new_york():
    # US DST starts 2026-03-08 02:00 local (EST -> EDT). Sunday midnight
    # remains 00:00 local; its UTC instant shifts by one hour afterwards.
    before = next_occurrence(
        "0 0 * * 0",
        "America/New_York",
        datetime(2026, 3, 2, 12, 0, tzinfo=timezone.utc),
    )
    assert to_iso(before) == "2026-03-08T05:00:00+00:00"
    after = next_occurrence(
        "0 0 * * 0",
        "America/New_York",
        datetime(2026, 3, 9, 12, 0, tzinfo=timezone.utc),
    )
    assert to_iso(after) == "2026-03-15T04:00:00+00:00"
