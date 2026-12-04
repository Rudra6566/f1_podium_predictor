"""Transactional SQLite storage shared by importers and future model/API code."""

import json
import sqlite3
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Iterator, Sequence
from uuid import uuid4

from f1_predictor.domain import DataValidationError, Qualifying, Race, Result, utc_iso

SCHEMA_VERSION = 2
SCHEMA = """
CREATE TABLE IF NOT EXISTS circuits (
    ref TEXT PRIMARY KEY, name TEXT NOT NULL, country TEXT
);
CREATE TABLE IF NOT EXISTS drivers (
    ref TEXT PRIMARY KEY, name TEXT NOT NULL, dob TEXT, code TEXT
);
CREATE TABLE IF NOT EXISTS teams (
    ref TEXT PRIMARY KEY, name TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS races (
    season INTEGER NOT NULL CHECK (season >= 1995),
    round INTEGER NOT NULL CHECK (round > 0),
    name TEXT NOT NULL,
    circuit_ref TEXT NOT NULL REFERENCES circuits(ref),
    race_date TEXT NOT NULL, start_at TEXT, qualifying_at TEXT, weekend_start_at TEXT,
    source TEXT NOT NULL, observed_at TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1,
    PRIMARY KEY (season, round)
);
CREATE TABLE IF NOT EXISTS qualifying (
    season INTEGER NOT NULL, round INTEGER NOT NULL,
    driver_ref TEXT NOT NULL REFERENCES drivers(ref),
    team_ref TEXT NOT NULL REFERENCES teams(ref),
    position INTEGER CHECK (position IS NULL OR position > 0),
    source TEXT NOT NULL, observed_at TEXT NOT NULL,
    PRIMARY KEY (season, round, driver_ref),
    FOREIGN KEY (season, round) REFERENCES races(season, round)
);
CREATE TABLE IF NOT EXISTS results (
    season INTEGER NOT NULL, round INTEGER NOT NULL,
    driver_ref TEXT NOT NULL REFERENCES drivers(ref),
    team_ref TEXT NOT NULL REFERENCES teams(ref),
    finish_order INTEGER NOT NULL CHECK (finish_order > 0),
    grid INTEGER CHECK (grid IS NULL OR grid >= 0),
    points REAL, status TEXT, source TEXT NOT NULL, observed_at TEXT NOT NULL,
    PRIMARY KEY (season, round, driver_ref),
    UNIQUE (season, round, finish_order),
    FOREIGN KEY (season, round) REFERENCES races(season, round)
);
CREATE TABLE IF NOT EXISTS metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sync_runs (
    id TEXT PRIMARY KEY, started_at TEXT NOT NULL, finished_at TEXT,
    status TEXT NOT NULL, report TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS races_start_at ON races(start_at);
CREATE TABLE IF NOT EXISTS forecasts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    season INTEGER NOT NULL, round INTEGER NOT NULL,
    circuit_ref TEXT NOT NULL, race_start_at TEXT NOT NULL,
    generated_at TEXT NOT NULL, model_version TEXT NOT NULL, payload TEXT NOT NULL,
    CHECK (generated_at < race_start_at)
);
CREATE INDEX IF NOT EXISTS forecasts_race ON forecasts(season, round, id);
"""


class Database:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as conn:
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            if version not in (0, 1, SCHEMA_VERSION):
                raise RuntimeError(f"Unsupported database schema {version}")
            conn.execute("PRAGMA journal_mode=WAL")
            conn.executescript(SCHEMA)
            conn.execute(f"PRAGMA user_version={SCHEMA_VERSION}")

    @property
    def lock_path(self) -> Path:
        return self.path.with_suffix(".update.lock")

    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.path, timeout=30)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def metadata(self, key: str):
        with self.connection() as conn:
            row = conn.execute("SELECT value FROM metadata WHERE key=?", (key,)).fetchone()
        return json.loads(row[0]) if row else None

    @staticmethod
    def set_metadata(conn: sqlite3.Connection, key: str, value) -> None:
        conn.execute(
            "INSERT INTO metadata VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, json.dumps(value, allow_nan=False)),
        )

    @staticmethod
    def save_races(conn: sqlite3.Connection, races: Sequence[Race], observed_at: datetime) -> None:
        for race in races:
            previous = conn.execute("SELECT circuit_ref FROM races WHERE season=? AND round=?",
                                    race.key).fetchone()
            if previous and previous[0] != race.circuit.ref:
                # A revised calendar can reuse a round for another circuit.
                # Old session rows must not become labels for the new event.
                conn.execute("DELETE FROM qualifying WHERE season=? AND round=?", race.key)
                conn.execute("DELETE FROM results WHERE season=? AND round=?", race.key)
            conn.execute(
                "INSERT INTO circuits VALUES (?, ?, ?) ON CONFLICT(ref) DO UPDATE SET "
                "name=excluded.name, country=COALESCE(excluded.country, circuits.country)",
                (race.circuit.ref, race.circuit.name, race.circuit.country),
            )
            conn.execute(
                "INSERT INTO races VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1) "
                "ON CONFLICT(season, round) DO UPDATE SET name=excluded.name, "
                "circuit_ref=excluded.circuit_ref, race_date=excluded.race_date, "
                "start_at=excluded.start_at, qualifying_at=excluded.qualifying_at, "
                "weekend_start_at=excluded.weekend_start_at, source=excluded.source, "
                "observed_at=excluded.observed_at, active=1",
                (*race.key, race.name, race.circuit.ref, race.race_date.isoformat(),
                 utc_iso(race.start_at) if race.start_at else None,
                 utc_iso(race.qualifying_at) if race.qualifying_at else None,
                 utc_iso(race.weekend_start_at) if race.weekend_start_at else None,
                 race.source, utc_iso(observed_at)),
            )

    @staticmethod
    def _save_participant(conn: sqlite3.Connection, entry: Qualifying | Result) -> None:
        driver, team = entry.driver, entry.team
        conn.execute(
            "INSERT INTO drivers VALUES (?, ?, ?, ?) ON CONFLICT(ref) DO UPDATE SET "
            "name=excluded.name, dob=COALESCE(excluded.dob, drivers.dob), "
            "code=COALESCE(excluded.code, drivers.code)",
            (driver.ref, driver.name, driver.dob.isoformat() if driver.dob else None, driver.code),
        )
        conn.execute(
            "INSERT INTO teams VALUES (?, ?) ON CONFLICT(ref) DO UPDATE SET name=excluded.name",
            (team.ref, team.name),
        )

    @staticmethod
    def _validate_participants(entries: Sequence[Qualifying | Result]) -> None:
        refs = [entry.driver.ref for entry in entries]
        if len(set(refs)) != len(refs):
            raise DataValidationError("A session contains duplicate driver identifiers")

    @classmethod
    def replace_qualifying(
        cls, conn: sqlite3.Connection, key: tuple[int, int], entries: Sequence[Qualifying],
        observed_at: datetime, source: str = "fastf1-jolpica",
    ) -> bool:
        # An empty provider response means 'not published', never 'erase data'.
        if not entries:
            return False
        cls._validate_participants(entries)
        existing = [tuple(row) for row in conn.execute(
            "SELECT driver_ref, team_ref, position FROM qualifying "
            "WHERE season=? AND round=? ORDER BY driver_ref", key,
        )]
        incoming = sorted((e.driver.ref, e.team.ref, e.position) for e in entries)
        conn.execute("DELETE FROM qualifying WHERE season=? AND round=?", key)
        for entry in entries:
            cls._save_participant(conn, entry)
            conn.execute("INSERT INTO qualifying VALUES (?, ?, ?, ?, ?, ?, ?)",
                         (*key, entry.driver.ref, entry.team.ref, entry.position, source,
                          utc_iso(observed_at)))
        return existing != incoming

    @classmethod
    def replace_results(
        cls, conn: sqlite3.Connection, key: tuple[int, int], entries: Sequence[Result],
        observed_at: datetime, source: str = "fastf1-jolpica",
    ) -> bool:
        if not entries:
            return False
        cls._validate_participants(entries)
        orders = [entry.finish_order for entry in entries]
        if len(set(orders)) != len(orders):
            raise DataValidationError("A race contains duplicate finishing positions")
        existing = [tuple(row) for row in conn.execute(
            "SELECT driver_ref, team_ref, finish_order, grid, points, status FROM results "
            "WHERE season=? AND round=? ORDER BY driver_ref", key,
        )]
        incoming = sorted((e.driver.ref, e.team.ref, e.finish_order, e.grid, e.points, e.status)
                          for e in entries)
        conn.execute("DELETE FROM results WHERE season=? AND round=?", key)
        for entry in entries:
            cls._save_participant(conn, entry)
            conn.execute("INSERT INTO results VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                         (*key, entry.driver.ref, entry.team.ref, entry.finish_order, entry.grid,
                          entry.points, entry.status, source, utc_iso(observed_at)))
        return existing != incoming

    def races(self, season: int | None = None) -> list[dict]:
        query = """
            SELECT r.*, c.name AS circuit_name, c.country,
              (SELECT COUNT(*) FROM qualifying q WHERE q.season=r.season AND q.round=r.round)
                AS qualifying_count,
              (SELECT COUNT(*) FROM results t WHERE t.season=r.season AND t.round=r.round)
                AS result_count
            FROM races r JOIN circuits c ON c.ref=r.circuit_ref
        """
        params = () if season is None else (season,)
        query += " WHERE r.active=1"
        if season is not None:
            query += " AND r.season=?"
        with self.connection() as conn:
            return [dict(row) for row in conn.execute(query + " ORDER BY r.race_date, r.round", params)]

    def training_records(self, start_year: int = 1995) -> list[dict]:
        """Raw historical records, including labels; feature selection belongs to stage 2.

        Qualifying is deliberately joined independently of the final grid.
        Missing qualifying stays NULL, including drivers who did not set a time.
        """
        with self.connection() as conn:
            return [dict(row) for row in conn.execute("""
                SELECT r.season, r.round, r.race_date, r.start_at, r.circuit_ref,
                  t.driver_ref, t.team_ref, d.dob, q.position AS qualifying_position,
                  t.finish_order, t.grid AS final_grid, t.points, t.status,
                  t.observed_at AS result_observed_at
                FROM results t JOIN races r USING (season, round)
                JOIN drivers d ON d.ref=t.driver_ref
                LEFT JOIN qualifying q ON q.season=t.season AND q.round=t.round
                  AND q.driver_ref=t.driver_ref
                WHERE r.active=1 AND r.season >= ? ORDER BY r.race_date, r.round, t.driver_ref
            """, (start_year,))]

    def start_run(self, now: datetime) -> str:
        run_id = uuid4().hex
        with self.connection() as conn:
            # The caller owns the OS lock, so any previous running job has died.
            conn.execute("UPDATE sync_runs SET status='interrupted', finished_at=? "
                         "WHERE status='running'", (utc_iso(now),))
            conn.execute("INSERT INTO sync_runs(id, started_at, status) VALUES (?, ?, 'running')",
                         (run_id, utc_iso(now)))
        return run_id

    def finish_run(self, run_id: str, status: str, report: dict, now: datetime) -> None:
        with self.connection() as conn:
            conn.execute("UPDATE sync_runs SET finished_at=?, status=?, report=? WHERE id=?",
                         (utc_iso(now), status, json.dumps(report, allow_nan=False), run_id))
            if status == "success":
                self.set_metadata(conn, "last_successful_sync", utc_iso(now))

    def status(self) -> dict:
        with self.connection() as conn:
            counts = {name: conn.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0]
                      for name in ("races", "drivers", "teams", "qualifying", "results")}
            latest = conn.execute("SELECT * FROM sync_runs ORDER BY rowid DESC LIMIT 1").fetchone()
            latest_result = conn.execute("""
                SELECT r.season, r.round, r.name, r.race_date FROM races r
                WHERE r.active=1 AND EXISTS (SELECT 1 FROM results t WHERE t.season=r.season AND t.round=r.round)
                ORDER BY r.race_date DESC, r.round DESC LIMIT 1
            """).fetchone()
        last_run = dict(latest) if latest else None
        if last_run:
            last_run["report"] = json.loads(last_run["report"])
        return {
            "database": str(self.path.resolve()), "schema_version": SCHEMA_VERSION,
            "counts": counts, "bootstrap": self.metadata("bootstrap"),
            "last_successful_sync": self.metadata("last_successful_sync"),
            "latest_result": dict(latest_result) if latest_result else None,
            "last_run": last_run,
        }
