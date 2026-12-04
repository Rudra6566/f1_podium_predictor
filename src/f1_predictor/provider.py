"""FastF1/Jolpica adapter. No network requests happen at import time."""

import logging
import time
from collections.abc import Callable
from contextlib import nullcontext
from pathlib import Path
from typing import Protocol

from f1_predictor import __version__
from f1_predictor.config import MIN_SEASON
from f1_predictor.domain import (
    Circuit, DataValidationError, Driver, Qualifying, Race, Result, Team,
    calendar_date, integer, points, qualifying_position, required_text, session_time, text,
)

logger = logging.getLogger(__name__)


class ProviderError(RuntimeError):
    """A source is unavailable; already stored observations remain usable."""


class ProviderRateLimited(ProviderError):
    """Stop this job rather than repeatedly retrying a provider's rate limit."""


class DataProvider(Protocol):
    def schedule(self, season: int) -> list[Race]: ...
    def qualifying(self, season: int, round_number: int) -> list[Qualifying]: ...
    def results(self, season: int, round_number: int) -> list[Result]: ...


def _participant(row: dict) -> tuple[Driver, Team]:
    driver = row["Driver"]
    team = row["Constructor"]
    return (
        Driver(required_text(driver.get("driverId"), "driverId"),
               required_text(" ".join(filter(None, [text(driver.get("givenName")),
                                                     text(driver.get("familyName"))])), "driver name"),
               calendar_date(driver.get("dateOfBirth"), optional=True), text(driver.get("code"))),
        Team(required_text(team.get("constructorId"), "constructorId"),
             required_text(team.get("name"), "team name")),
    )


class FastF1Provider:
    def __init__(self, cache_dir: Path, *, client=None, attempts: int = 3,
                 sleeper: Callable[[float], None] = time.sleep):
        if attempts < 1:
            raise ValueError("attempts must be positive")
        self.attempts = attempts
        self.sleeper = sleeper
        self._fresh_context = nullcontext
        # Client injection keeps tests offline and independent of provider internals.
        if client is None:
            import fastf1
            from fastf1.ergast import Ergast, interface

            Path(cache_dir).mkdir(parents=True, exist_ok=True)
            fastf1.Cache.configure(cache_dir=str(cache_dir))
            interface.HEADERS["User-Agent"] = f"F1PodiumPredictor/{__version__} FastF1/{fastf1.__version__}"
            client = Ergast(result_type="raw", auto_cast=False, limit=100)
            # FastF1's HTTP cache normally lives for 12 hours. Explicit refreshes
            # must see newly published qualifying/results sooner than that.
            # Its built-in request rate limiter still applies in this context.
            self._fresh_context = fastf1.Cache.disabled
        self.client = client

    def _request(self, call: Callable, **kwargs):
        for attempt in range(self.attempts):
            try:
                return call(**kwargs)
            except Exception as exc:
                # FastF1 wraps some HTTP failures in ErgastError; inspect both
                # the response and exception name to preserve rate-limit behavior.
                response = getattr(exc, "response", None)
                status = getattr(response, "status_code", None)
                message = str(exc)
                rate_limited = (status == 429 or "429" in message
                                or "RateLimit" in type(exc).__name__
                                or "too many requests" in message.casefold()
                                or "rate limit" in message.casefold())
                if rate_limited:
                    raise ProviderRateLimited(f"Provider rate limit reached: {message}") from exc
                if isinstance(exc, (TypeError, AttributeError, ImportError)):
                    raise  # Programming/configuration errors are not transient failures.
                if attempt + 1 == self.attempts:
                    raise ProviderError(f"Provider request failed: {message}") from exc
                logger.warning("Provider request failed; retrying (%s/%s)", attempt + 1, self.attempts)
                self.sleeper(2 ** attempt)
        raise AssertionError("unreachable")

    def _fetch(self, method: str, season: int, round_number: int | None = None,
               child: str | None = None) -> list[dict]:
        call = getattr(self.client, method)
        records = []
        offset = 0
        expected_total = None
        kwargs = {"season": season, "result_type": "raw", "auto_cast": False, "limit": 100}
        if round_number is not None:
            kwargs["round"] = round_number
        with self._fresh_context():
            while True:
                response = self._request(call, **kwargs, offset=offset)
                total = response.total_results
                if expected_total is not None and expected_total != total:
                    raise ProviderError("Provider data changed during pagination; retry the update")
                expected_total = total
                page = list(response)
                count = sum(len(row.get(child, [])) for row in page) if child else len(page)
                if total < 0 or offset + count > total:
                    raise ProviderError("Provider returned inconsistent pagination totals")
                if count == 0 and offset < total:
                    raise ProviderError("Provider returned a truncated response; existing data retained")
                records.extend(page)
                offset += count
                if offset >= total:
                    break
        return records

    def schedule(self, season: int) -> list[Race]:
        records = self._fetch("get_race_schedule", season)
        races = []
        seen = set()
        for row in records:
            circuit = row["Circuit"]
            actual_season = integer(row["season"], "season", minimum=MIN_SEASON)
            round_number = integer(row["round"], "round")
            if actual_season != season or (season, round_number) in seen:
                raise DataValidationError("Provider returned an unexpected or duplicate race")
            seen.add((season, round_number))
            qualifying = row.get("Qualifying", {})
            practice = row.get("FirstPractice", {})
            races.append(Race(
                actual_season, round_number, required_text(row.get("raceName"), "race name"),
                Circuit(required_text(circuit.get("circuitId"), "circuitId"),
                        required_text(circuit.get("circuitName"), "circuit name"),
                        text(circuit.get("Location", {}).get("country"))),
                calendar_date(row.get("date")), session_time(row.get("date"), row.get("time")),
                session_time(qualifying.get("date"), qualifying.get("time")),
                session_time(practice.get("date"), practice.get("time")),
            ))
        return races

    def _session(self, method: str, season: int, round_number: int, child: str) -> list[dict]:
        races = self._fetch(method, season, round_number, child)
        entries = []
        for race in races:
            if integer(race.get("season"), "season") != season or integer(race.get("round"), "round") != round_number:
                raise DataValidationError("Provider returned data for the wrong race")
            entries.extend(race.get(child, []))
        return entries

    def qualifying(self, season: int, round_number: int) -> list[Qualifying]:
        return [Qualifying(*_participant(row), qualifying_position(row.get("position")))
                for row in self._session("get_qualifying_results", season, round_number, "QualifyingResults")]

    def results(self, season: int, round_number: int) -> list[Result]:
        return [Result(*_participant(row), integer(row.get("position"), "finish order"),
                       integer(row.get("grid"), "grid", minimum=0, optional=True),
                       points(row.get("points")), text(row.get("status")))
                for row in self._session("get_race_results", season, round_number, "Results")]
