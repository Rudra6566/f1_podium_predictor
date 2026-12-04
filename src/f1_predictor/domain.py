"""Provider-independent records and parsing shared by CSV and online imports."""

from dataclasses import dataclass
from datetime import UTC, date, datetime
from math import isfinite
from typing import Any

MISSING = {"", "\\N", "/N", "nan", "NaN", "NaT", "None"}


class DataValidationError(ValueError):
    """A source record cannot be represented safely in the database."""


def text(value: Any) -> str | None:
    if value is None:
        return None
    cleaned = str(value).strip()
    return None if cleaned in MISSING else cleaned


def required_text(value: Any, field: str) -> str:
    cleaned = text(value)
    if cleaned is None:
        raise DataValidationError(f"Missing {field}")
    return cleaned


def integer(value: Any, field: str, *, minimum: int = 1, optional: bool = False) -> int | None:
    cleaned = text(value)
    if cleaned is None:
        if optional:
            return None
        raise DataValidationError(f"Missing {field}")
    try:
        parsed = int(cleaned)
    except (TypeError, ValueError) as exc:
        raise DataValidationError(f"Invalid {field}: {value!r}") from exc
    if parsed < minimum:
        raise DataValidationError(f"{field} must be at least {minimum}: {value!r}")
    return parsed


def qualifying_position(value: Any) -> int | None:
    # Some sources encode an unclassified qualifying position as zero.
    return None if text(value) in (None, "0") else integer(value, "qualifying position")


def points(value: Any) -> float | None:
    if text(value) is None:
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError) as exc:
        raise DataValidationError(f"Invalid points: {value!r}") from exc
    if not isfinite(parsed):
        raise DataValidationError("Points must be finite")
    return parsed


def calendar_date(value: Any, *, optional: bool = False) -> date | None:
    if text(value) is None and optional:
        return None
    try:
        return date.fromisoformat(str(value))
    except ValueError as exc:
        raise DataValidationError(f"Invalid date: {value!r}") from exc


def session_time(day: Any, clock: Any) -> datetime | None:
    # Missing start times stay unknown; a fabricated midnight is unsafe when
    # deciding whether a race has started or a forecast must be frozen.
    if text(day) is None or text(clock) is None:
        return None
    try:
        parsed = datetime.fromisoformat(f"{day}T{clock}".replace("Z", "+00:00"))
    except ValueError as exc:
        raise DataValidationError(f"Invalid session time: {day!r} {clock!r}") from exc
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)


def utc_iso(value: datetime) -> str:
    if value.tzinfo is None:
        raise DataValidationError("A timezone-aware datetime is required")
    return value.astimezone(UTC).isoformat(timespec="seconds")


@dataclass(frozen=True)
class Circuit:
    ref: str
    name: str
    country: str | None = None


@dataclass(frozen=True)
class Driver:
    ref: str
    name: str
    dob: date | None = None
    code: str | None = None


@dataclass(frozen=True)
class Team:
    ref: str
    name: str


@dataclass(frozen=True)
class Race:
    season: int
    round: int
    name: str
    circuit: Circuit
    race_date: date
    start_at: datetime | None = None
    qualifying_at: datetime | None = None
    weekend_start_at: datetime | None = None
    source: str = "fastf1-jolpica"

    @property
    def key(self) -> tuple[int, int]:
        return self.season, self.round


@dataclass(frozen=True)
class Qualifying:
    driver: Driver
    team: Team
    position: int | None


@dataclass(frozen=True)
class Result:
    driver: Driver
    team: Team
    finish_order: int
    grid: int | None
    points: float | None
    status: str | None

