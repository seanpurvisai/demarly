"""Schedules: simple presets or a five-field cron expression, evaluated in the routine's timezone.

Presets are stored as small objects and turned into cron here, so one engine (`cronsim`, DST-aware)
computes every next run time. Weekday numbers follow cron: 0 is Sunday, 6 is Saturday.
"""

from __future__ import annotations

from datetime import UTC, datetime
from itertools import pairwise
from typing import Annotated, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from cronsim import CronSim, CronSimError
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

from demarly.errors import BadRequest

MIN_INTERVAL_SECONDS = 300  # a routine may not fire more often than every five minutes
type Clock = Annotated[str, StringConstraints(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")]


class _Preset(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Hourly(_Preset):
    kind: Literal["hourly"]
    minute: int = Field(default=0, ge=0, le=59)


class Daily(_Preset):
    kind: Literal["daily"]
    time: Clock


class Weekdays(_Preset):
    kind: Literal["weekdays"]
    time: Clock


class Weekly(_Preset):
    kind: Literal["weekly"]
    time: Clock
    days: list[Annotated[int, Field(ge=0, le=6)]] = Field(min_length=1, max_length=7)

    @field_validator("days")
    @classmethod
    def _unique_sorted(cls, days: list[int]) -> list[int]:
        return sorted(set(days))


class Cron(_Preset):
    kind: Literal["cron"]
    expr: Annotated[str, StringConstraints(strip_whitespace=True, min_length=9, max_length=100)]


type Schedule = Annotated[Hourly | Daily | Weekdays | Weekly | Cron, Field(discriminator="kind")]


def to_cron(schedule: Hourly | Daily | Weekdays | Weekly | Cron) -> str:
    match schedule:
        case Hourly(minute=minute):
            return f"{minute} * * * *"
        case Daily(time=clock):
            hour, minute = _split(clock)
            return f"{minute} {hour} * * *"
        case Weekdays(time=clock):
            hour, minute = _split(clock)
            return f"{minute} {hour} * * 1-5"
        case Weekly(time=clock, days=days):
            hour, minute = _split(clock)
            return f"{minute} {hour} * * {','.join(str(d) for d in days)}"
        case Cron(expr=expr):
            return expr
    raise AssertionError(schedule)  # pragma: no cover


def _split(clock: str) -> tuple[int, int]:
    hour, minute = clock.split(":")
    return int(hour), int(minute)


def zone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError, OSError) as exc:
        raise BadRequest("Choose a valid timezone, such as America/New_York.", code="routine_timezone") from exc


def _occurrences(expr: str, tz: ZoneInfo, after: datetime):
    try:
        return CronSim(expr, after.astimezone(tz))
    except CronSimError as exc:
        raise BadRequest("Enter a valid cron expression with five fields.", code="routine_schedule") from exc


def next_after(schedule: Hourly | Daily | Weekdays | Weekly | Cron, timezone: str, after: datetime) -> datetime:
    """The first run strictly after `after`, as an aware UTC datetime."""
    stream = _occurrences(to_cron(schedule), zone(timezone), after)
    try:
        return next(stream).astimezone(UTC)
    except (StopIteration, CronSimError) as exc:
        raise BadRequest("That schedule never runs.", code="routine_schedule") from exc


def validate(schedule: Hourly | Daily | Weekdays | Weekly | Cron, timezone: str, after: datetime) -> datetime:
    """Check the timezone and expression, refuse over-frequent schedules, return the next run."""
    tz = zone(timezone)
    stream = _occurrences(to_cron(schedule), tz, after)
    runs: list[datetime] = []
    try:
        for _ in range(8):
            runs.append(next(stream))
    except StopIteration:
        pass
    except CronSimError as exc:
        raise BadRequest("Enter a valid cron expression with five fields.", code="routine_schedule") from exc
    if not runs:
        raise BadRequest("That schedule never runs.", code="routine_schedule")
    gaps = [(b - a).total_seconds() for a, b in pairwise(runs)]
    if gaps and min(gaps) < MIN_INTERVAL_SECONDS:
        raise BadRequest("A routine can run at most once every five minutes.", code="routine_too_frequent")
    return runs[0].astimezone(UTC)
