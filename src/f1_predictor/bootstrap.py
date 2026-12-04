"""One-time, offline migration of the existing CSV dataset into SQLite."""

import csv
import hashlib
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path

from f1_predictor.config import MIN_SEASON
from f1_predictor.domain import (
    Circuit, DataValidationError, Driver, Qualifying, Race, Result, Team,
    calendar_date, integer, points, qualifying_position, required_text, session_time, text, utc_iso,
)
from f1_predictor.locking import update_lock
from f1_predictor.storage import Database


def _read(directory: Path, name: str, required: set[str]) -> list[dict]:
    path = directory / f"{name}.csv"
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        missing = required.difference(reader.fieldnames or [])
        if missing:
            raise DataValidationError(f"{path.name}: missing columns {sorted(missing)}")
        return list(reader)


def _index(rows: list[dict], key: str, table: str) -> dict[str, dict]:
    indexed = {}
    for row in rows:
        value = required_text(row.get(key), key)
        if value in indexed:
            raise DataValidationError(f"{table}: duplicate {key} {value!r}")
        indexed[value] = row
    return indexed


def bootstrap_csv(
    db: Database, directory: Path, *, start_year: int = MIN_SEASON, now: datetime | None = None,
) -> dict:
    if start_year < MIN_SEASON:
        raise DataValidationError(f"The prediction dataset starts at {MIN_SEASON}")
    now = now or datetime.now(UTC)
    directory = Path(directory)
    with update_lock(db.lock_path):
        existing = db.metadata("bootstrap")
        if existing:
            return {"skipped": True, "reason": "CSV bootstrap already completed", **existing}
        if db.races():
            raise DataValidationError("CSV bootstrap requires an empty database; use sync to update it")

        driver_rows = _index(_read(directory, "drivers", {
            "driverId", "driverRef", "forename", "surname", "dob",
        }), "driverId", "drivers")
        team_rows = _index(_read(directory, "constructors", {
            "constructorId", "constructorRef", "name",
        }), "constructorId", "constructors")
        circuit_rows = _index(_read(directory, "circuits", {
            "circuitId", "circuitRef", "name",
        }), "circuitId", "circuits")
        all_races = _read(directory, "races", {"raceId", "year", "round", "circuitId", "name", "date"})
        all_race_ids = _index(all_races, "raceId", "races")
        result_rows = _read(directory, "results", {
            "raceId", "driverId", "constructorId", "positionOrder", "grid", "points", "statusId",
        })
        qualifying_rows = _read(directory, "qualifying", {"raceId", "driverId", "constructorId", "position"})
        status_rows = _index(_read(directory, "status", {"statusId", "status"}), "statusId", "status")

        def participant(row: dict) -> tuple[Driver, Team]:
            driver = driver_rows[row["driverId"]]
            team = team_rows[row["constructorId"]]
            return (
                Driver(required_text(driver["driverRef"], "driverRef"),
                       required_text(" ".join(filter(None, [text(driver['forename']),
                                                             text(driver['surname'])])), "driver name"),
                       calendar_date(driver["dob"], optional=True), text(driver.get("code"))),
                Team(required_text(team["constructorRef"], "constructorRef"),
                     required_text(team["name"], "team name")),
            )

        races_by_id = {}
        qualifying_by_race = defaultdict(list)
        results_by_race = defaultdict(list)
        keys = set()
        try:
            for row in all_races:
                season = integer(row["year"], "season", minimum=1950)
                if season < start_year:
                    continue
                circuit = circuit_rows[row["circuitId"]]
                race = Race(
                    season, integer(row["round"], "round"), required_text(row["name"], "race name"),
                    Circuit(required_text(circuit["circuitRef"], "circuitRef"),
                            required_text(circuit["name"], "circuit name"), text(circuit.get("country"))),
                    calendar_date(row["date"]), session_time(row["date"], row.get("time")),
                    session_time(row.get("quali_date"), row.get("quali_time")),
                    session_time(row.get("fp1_date"), row.get("fp1_time")), "csv-bootstrap",
                )
                if row["raceId"] in races_by_id or race.key in keys:
                    raise DataValidationError(f"Duplicate race {race.key}")
                keys.add(race.key)
                races_by_id[row["raceId"]] = race
            if not races_by_id:
                raise DataValidationError(f"No races found from {start_year} onwards")

            for row in qualifying_rows:
                if row["raceId"] not in all_race_ids:
                    raise DataValidationError(f"Qualifying references missing raceId {row['raceId']!r}")
                if row["raceId"] not in races_by_id:
                    continue
                driver, team = participant(row)
                qualifying_by_race[races_by_id[row["raceId"]].key].append(
                    Qualifying(driver, team, qualifying_position(row["position"])))
            for row in result_rows:
                if row["raceId"] not in all_race_ids:
                    raise DataValidationError(f"Result references missing raceId {row['raceId']!r}")
                if row["raceId"] not in races_by_id:
                    continue
                driver, team = participant(row)
                results_by_race[races_by_id[row["raceId"]].key].append(Result(
                    driver, team, integer(row["positionOrder"], "finish order"),
                    integer(row["grid"], "grid", minimum=0, optional=True), points(row["points"]),
                    required_text(status_rows[row["statusId"]]["status"], "finishing status"),
                ))
        except KeyError as exc:
            raise DataValidationError(f"CSV data contains a missing referenced identifier: {exc}") from exc

        report = {
            "imported_at": utc_iso(now), "start_year": start_year,
            "races": len(races_by_id),
            "qualifying": sum(map(len, qualifying_by_race.values())),
            "results": sum(map(len, results_by_race.values())),
            "source_hashes": {name: hashlib.sha256((directory / f"{name}.csv").read_bytes()).hexdigest()
                              for name in ("races", "results", "qualifying", "drivers", "constructors", "circuits", "status")},
        }
        # Nothing is committed unless every referenced entity and session is valid.
        with db.connection() as conn:
            db.save_races(conn, list(races_by_id.values()), now)
            for key, entries in qualifying_by_race.items():
                db.replace_qualifying(conn, key, entries, now, "csv-bootstrap")
            for key, entries in results_by_race.items():
                db.replace_results(conn, key, entries, now, "csv-bootstrap")
            db.set_metadata(conn, "bootstrap", report)
        return {"skipped": False, **report}
