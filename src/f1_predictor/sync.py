"""Incremental synchronization; the scheduler added in stage 3 calls this service."""

import logging
from datetime import UTC, date, datetime, timedelta

from f1_predictor.config import MIN_SEASON
from f1_predictor.domain import DataValidationError, utc_iso
from f1_predictor.locking import update_lock
from f1_predictor.provider import DataProvider, ProviderError, ProviderRateLimited
from f1_predictor.storage import Database

logger = logging.getLogger(__name__)


def default_seasons(now: datetime) -> list[int]:
    seasons = [now.year - 1, now.year]
    if now.month >= 11:
        seasons.append(now.year + 1)
    return seasons


def _results_due(race: dict, now: datetime) -> bool:
    if race["start_at"]:
        # Avoid querying incomplete results during the race itself.
        return now >= datetime.fromisoformat(race["start_at"]) + timedelta(hours=2)
    return date.fromisoformat(race["race_date"]) < now.date()


def _qualifying_due(race: dict, now: datetime) -> bool:
    if race["qualifying_at"]:
        return now >= datetime.fromisoformat(race["qualifying_at"]) + timedelta(hours=1)
    # Unknown times do not justify inventing a Saturday qualifying session.
    return date.fromisoformat(race["race_date"]) <= now.date()


class SyncService:
    def __init__(self, db: Database, provider: DataProvider):
        self.db = db
        self.provider = provider

    def run(self, seasons: list[int] | None = None, *, now: datetime | None = None) -> dict:
        now = now or datetime.now(UTC)
        utc_iso(now)  # Reject naive clocks before any records are written.
        seasons = sorted(set(default_seasons(now) if seasons is None else seasons))
        if not seasons or any(year < MIN_SEASON for year in seasons):
            raise DataValidationError(f"Choose one or more seasons from {MIN_SEASON} onwards")
        report = {"seasons": seasons, "races": 0, "qualifying_rows": 0, "result_rows": 0,
                  "changed_sessions": 0, "warnings": [], "errors": []}
        with update_lock(self.db.lock_path):
            run_id = self.db.start_run(now)
            report["run_id"] = run_id
            try:
                for season in seasons:
                    try:
                        schedule = self.provider.schedule(season)
                        if not schedule:
                            report["warnings"].append(f"{season}: schedule not published; existing calendar retained")
                            continue
                        if any(race.season != season for race in schedule):
                            raise DataValidationError("Schedule contains a different season")
                        with self.db.connection() as conn:
                            # Keep removed rounds for provenance, but exclude them
                            # from the active calendar and future training.
                            conn.execute("UPDATE races SET active=0 WHERE season=?", (season,))
                            self.db.save_races(conn, schedule, now)
                        report["races"] += len(schedule)
                    except ProviderRateLimited:
                        raise
                    except (ProviderError, DataValidationError, KeyError) as exc:
                        report["errors"].append(f"{season} schedule: {exc}")
                        continue

                    races = self.db.races(season)
                    completed = [race for race in races if _results_due(race, now)]
                    # Revisit the two most recent elapsed races even when present,
                    # so amended classifications/penalties are picked up.
                    recent = {(r["season"], r["round"]) for r in completed[-2:]}
                    for race in races:
                        key = race["season"], race["round"]
                        for kind in ("qualifying", "results"):
                            due = _qualifying_due(race, now) if kind == "qualifying" else _results_due(race, now)
                            present = race["qualifying_count"] if kind == "qualifying" else race["result_count"]
                            # Refresh published pre-race qualifying too, as its
                            # classification and participant list can be revised.
                            upcoming = bool(race["start_at"] and now < datetime.fromisoformat(race["start_at"]))
                            if not due or (present and key not in recent and not (kind == "qualifying" and upcoming)):
                                continue
                            try:
                                entries = getattr(self.provider, kind)(*key)
                                with self.db.connection() as conn:
                                    save = self.db.replace_qualifying if kind == "qualifying" else self.db.replace_results
                                    changed = save(conn, key, entries, now)
                                report["qualifying_rows" if kind == "qualifying" else "result_rows"] += len(entries)
                                report["changed_sessions"] += int(changed)
                                if not entries:
                                    report["warnings"].append(f"{season}/{race['round']} {kind}: not published")
                            except ProviderRateLimited:
                                raise
                            except (ProviderError, DataValidationError, KeyError) as exc:
                                report["errors"].append(f"{season}/{race['round']} {kind}: {exc}")
                status = "partial" if report["errors"] else ("success" if report["races"] else "waiting")
            except ProviderRateLimited as exc:
                report["errors"].append(str(exc))
                status = "rate_limited"
            except Exception as exc:
                report["errors"].append(f"Update interrupted by {type(exc).__name__}: {exc}")
                self.db.finish_run(run_id, "failed", report, datetime.now(UTC))
                raise
            self.db.finish_run(run_id, status, report, datetime.now(UTC))
            logger.info("Data update %s: %s", run_id, status)
        return {"status": status, **report}
