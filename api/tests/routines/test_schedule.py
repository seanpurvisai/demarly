from datetime import UTC, datetime

import pytest
from pydantic import TypeAdapter

from demarly.errors import BadRequest
from demarly.features.routines import schedule

ADAPTER = TypeAdapter(schedule.Schedule)


def parse(**kwargs):
    return ADAPTER.validate_python(kwargs)


def utc(*args):
    return datetime(*args, tzinfo=UTC)


def test_presets_become_cron():
    assert schedule.to_cron(parse(kind="hourly", minute=15)) == "15 * * * *"
    assert schedule.to_cron(parse(kind="daily", time="09:30")) == "30 9 * * *"
    assert schedule.to_cron(parse(kind="weekdays", time="08:00")) == "0 8 * * 1-5"
    assert schedule.to_cron(parse(kind="weekly", time="17:05", days=[5, 1, 1])) == "5 17 * * 1,5"
    assert schedule.to_cron(parse(kind="cron", expr="*/30 * * * *")) == "*/30 * * * *"


def test_daily_runs_in_the_routines_timezone():
    daily = parse(kind="daily", time="09:00")
    # 12:00 UTC on Thu 3 Dec 2026 is 07:00 in New York (EST, UTC-5): next 09:00 is later that day.
    assert schedule.next_after(daily, "America/New_York", utc(2026, 12, 3, 12)) == utc(2026, 12, 3, 14)
    # Strictly after: asking at exactly 14:00 UTC moves to the next day.
    assert schedule.next_after(daily, "America/New_York", utc(2026, 12, 3, 14)) == utc(2026, 12, 4, 14)
    # Summer time shifts the UTC hour (EDT, UTC-4).
    assert schedule.next_after(daily, "America/New_York", utc(2026, 7, 1, 0)) == utc(2026, 7, 1, 13)


def test_daily_survives_the_spring_forward_gap():
    daily = parse(kind="daily", time="02:30")  # does not exist on 8 March 2026 in New York
    after = utc(2026, 3, 8, 0)
    first = schedule.next_after(daily, "America/New_York", after)
    assert first > after and (first - after).total_seconds() < 36 * 3600
    assert schedule.next_after(daily, "America/New_York", first) > first


def test_weekdays_skip_the_weekend():
    weekdays = parse(kind="weekdays", time="09:00")
    friday_evening = utc(2026, 12, 4, 20)  # Friday 4 Dec 2026
    assert schedule.next_after(weekdays, "UTC", friday_evening) == utc(2026, 12, 7, 9)  # Monday


def test_weekly_picks_the_listed_days():
    weekly = parse(kind="weekly", time="10:00", days=[0, 3])  # Sunday and Wednesday
    assert schedule.next_after(weekly, "UTC", utc(2026, 12, 3, 12)) == utc(2026, 12, 6, 10)  # Sunday
    assert schedule.next_after(weekly, "UTC", utc(2026, 12, 6, 10)) == utc(2026, 12, 9, 10)  # Wednesday


def test_hourly_and_cron():
    assert schedule.next_after(parse(kind="hourly", minute=20), "UTC", utc(2026, 12, 3, 12, 20)) == utc(
        2026, 12, 3, 13, 20
    )
    assert schedule.next_after(parse(kind="cron", expr="*/15 * * * *"), "UTC", utc(2026, 12, 3, 12, 1)) == utc(
        2026, 12, 3, 12, 15
    )


def test_validate_returns_the_next_run_and_refuses_bad_input():
    now = utc(2026, 12, 3, 12)
    assert schedule.validate(parse(kind="daily", time="13:00"), "UTC", now) == utc(2026, 12, 3, 13)
    with pytest.raises(BadRequest) as too_often:
        schedule.validate(parse(kind="cron", expr="* * * * *"), "UTC", now)
    assert too_often.value.code == "routine_too_frequent"
    with pytest.raises(BadRequest) as bad_cron:
        schedule.validate(parse(kind="cron", expr="not a cron expr"), "UTC", now)
    assert bad_cron.value.code == "routine_schedule"
    with pytest.raises(BadRequest) as bad_zone:
        schedule.validate(parse(kind="daily", time="09:00"), "Mars/Olympus", now)
    assert bad_zone.value.code == "routine_timezone"
    with pytest.raises(BadRequest):
        schedule.validate(parse(kind="cron", expr="0 0 31 2 *"), "UTC", now)  # 31 February never happens


def test_preset_input_is_checked():
    for bad in (
        {"kind": "daily", "time": "25:00"},
        {"kind": "weekly", "time": "09:00", "days": []},
        {"kind": "weekly", "time": "09:00", "days": [7]},
        {"kind": "hourly", "minute": 60},
        {"kind": "yearly"},
    ):
        with pytest.raises(ValueError):
            ADAPTER.validate_python(bad)
