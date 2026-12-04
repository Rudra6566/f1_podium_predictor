import csv
import tempfile
import unittest
from dataclasses import replace
from datetime import UTC, date, datetime
from pathlib import Path

from f1_predictor.bootstrap import bootstrap_csv
from f1_predictor.domain import DataValidationError, qualifying_position, session_time, utc_iso
from f1_predictor.locking import UpdateAlreadyRunning, update_lock
from f1_predictor.provider import ProviderError, ProviderRateLimited
from f1_predictor.storage import Database
from f1_predictor.sync import SyncService, default_seasons
from tests.helpers import CIRCUIT, FUTURE_RACE, NOW, QUALIFYING, RACE, RESULTS, FakeProvider, write_csv_fixture


class PipelineTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.db = Database(self.root / "f1.sqlite3")
        self.datasets = self.root / "Datasets"
        write_csv_fixture(self.datasets)

    def seed(self):
        return bootstrap_csv(self.db, self.datasets, now=NOW)

    def test_bootstrap_maps_ids_preserves_retirements_and_missing_qualifying(self):
        report = self.seed()
        self.assertEqual(report["results"], 4)
        self.assertEqual(report["races"], 2)
        records = self.db.training_records()
        rookie = next(r for r in records if r["driver_ref"] == "rookie")
        self.assertEqual(rookie["team_ref"], "mclaren")
        self.assertEqual(rookie["status"], "Engine")
        self.assertEqual(rookie["final_grid"], 0)
        self.assertIsNone(rookie["qualifying_position"])

    def test_bootstrap_is_one_time_and_does_not_overwrite_online_corrections(self):
        self.seed()
        corrected = [replace(q, position=4) if q.driver.ref == "hamilton" else q for q in QUALIFYING]
        with self.db.connection() as conn:
            self.db.replace_qualifying(conn, RACE.key, corrected, NOW)
        second = self.seed()
        self.assertTrue(second["skipped"])
        hamilton = next(r for r in self.db.training_records() if r["driver_ref"] == "hamilton")
        self.assertEqual(hamilton["qualifying_position"], 4)

    def test_bad_references_and_duplicate_sessions_do_not_partially_import(self):
        path = self.datasets / "qualifying.csv"
        with path.open("a", encoding="utf-8", newline="") as handle:
            csv.writer(handle).writerow([100, 1, 7, 2])
        with self.assertRaises(DataValidationError):
            self.seed()
        self.assertEqual(self.db.status()["counts"]["races"], 0)
        self.assertIsNone(self.db.metadata("bootstrap"))
        write_csv_fixture(self.datasets)
        with (self.datasets / "results.csv").open("a", encoding="utf-8", newline="") as handle:
            csv.writer(handle).writerow([100, 999, 7, 5, 5, 0, 1])
        with self.assertRaises(DataValidationError):
            self.seed()
        self.assertEqual(self.db.status()["counts"]["results"], 0)

    def test_unrecognized_race_references_are_not_silently_dropped(self):
        with (self.datasets / "qualifying.csv").open("a", encoding="utf-8", newline="") as handle:
            csv.writer(handle).writerow([999, 1, 7, 1])
        with self.assertRaisesRegex(DataValidationError, "missing raceId"):
            self.seed()
        self.assertEqual(self.db.status()["counts"]["races"], 0)

    def test_sync_is_idempotent_and_fetches_missed_races(self):
        provider = FakeProvider()
        service = SyncService(self.db, provider)
        first = service.run([2025], now=NOW)
        second = service.run([2025], now=NOW)
        self.assertEqual(first["changed_sessions"], 2)
        self.assertEqual(second["changed_sessions"], 0)
        self.assertEqual(self.db.status()["counts"]["results"], 4)
        self.assertNotIn(("qualifying", 2025, 2), provider.calls)
        self.assertNotIn(("results", 2025, 2), provider.calls)

    def test_empty_and_failed_responses_retain_previous_observations(self):
        self.seed()
        provider = FakeProvider()
        provider.qualifying_rows = []
        provider.result_rows = []
        report = SyncService(self.db, provider).run([2025], now=NOW)
        self.assertEqual(report["status"], "success")
        self.assertTrue(report["warnings"])
        self.assertEqual(self.db.status()["counts"]["results"], 4)
        last_success = self.db.metadata("last_successful_sync")
        provider.error = ProviderError("offline")
        report = SyncService(self.db, provider).run([2025], now=NOW)
        self.assertEqual(report["status"], "partial")
        self.assertEqual(self.db.metadata("last_successful_sync"), last_success)
        self.assertEqual(self.db.status()["counts"]["results"], 4)

    def test_rate_limit_stops_job_without_retrying_other_seasons(self):
        provider = FakeProvider()
        provider.error = ProviderRateLimited("retry later")
        report = SyncService(self.db, provider).run([2025, 2026], now=NOW)
        self.assertEqual(report["status"], "rate_limited")
        self.assertEqual(provider.calls, [("schedule", 2025)])

    def test_os_lock_prevents_overlapping_jobs_and_releases_after_failure(self):
        with update_lock(self.db.lock_path):
            with self.assertRaises(UpdateAlreadyRunning):
                SyncService(self.db, FakeProvider()).run([2025], now=NOW)
        self.assertEqual(SyncService(self.db, FakeProvider()).run([2025], now=NOW)["status"], "success")

    def test_new_job_marks_a_crashed_run_interrupted(self):
        old_id = self.db.start_run(NOW)
        SyncService(self.db, FakeProvider()).run([2025], now=NOW)
        with self.db.connection() as conn:
            status = conn.execute("SELECT status FROM sync_runs WHERE id=?", (old_id,)).fetchone()[0]
        self.assertEqual(status, "interrupted")

    def test_qualifying_corrections_do_not_change_race_outcomes(self):
        self.seed()
        provider = FakeProvider()
        provider.qualifying_rows = list(reversed([replace(q, position=4-q.position) for q in QUALIFYING]))
        report = SyncService(self.db, provider).run([2025], now=NOW)
        self.assertEqual(report["changed_sessions"], 1)
        hamilton = next(r for r in self.db.training_records() if r["driver_ref"] == "hamilton")
        self.assertEqual(hamilton["qualifying_position"], 3)
        self.assertEqual(hamilton["finish_order"], 1)

    def test_sprint_qualifying_is_not_inferred_from_the_weekday(self):
        provider = FakeProvider()
        provider.schedule_rows = [replace(RACE, qualifying_at=datetime(2025, 3, 21, 8, tzinfo=UTC),
                                          start_at=datetime(2025, 3, 23, 8, tzinfo=UTC),
                                          race_date=date(2025, 3, 23))]
        SyncService(self.db, provider).run([2025], now=NOW)
        self.assertEqual(provider.calls, [("schedule", 2025)])

    def test_removed_round_is_inactive_and_an_empty_calendar_is_not_destructive(self):
        self.seed()
        provider = FakeProvider()
        provider.schedule_rows = [RACE]
        SyncService(self.db, provider).run([2025], now=NOW)
        self.assertEqual(len(self.db.races(2025)), 1)
        provider.schedule_rows = []
        report = SyncService(self.db, provider).run([2025], now=NOW)
        self.assertTrue(report["warnings"])
        self.assertEqual(report["status"], "waiting")
        self.assertEqual(len(self.db.races(2025)), 1)

    def test_unpublished_next_season_does_not_mark_data_as_fresh(self):
        provider = FakeProvider()
        provider.schedule_rows = []
        report = SyncService(self.db, provider).run([2026], now=NOW)
        self.assertEqual(report["status"], "waiting")
        self.assertIsNone(self.db.metadata("last_successful_sync"))

    def test_changed_circuit_cannot_reuse_old_session_labels(self):
        self.seed()
        provider = FakeProvider()
        provider.schedule_rows = [replace(RACE, circuit=replace(CIRCUIT, ref="suzuka"))]
        provider.qualifying_rows = []
        provider.result_rows = []
        SyncService(self.db, provider).run([2025], now=NOW)
        self.assertEqual(self.db.training_records(), [])

    def test_invalid_replacement_rolls_back_without_erasing_good_results(self):
        self.seed()
        duplicate_positions = [replace(result, finish_order=1) for result in RESULTS]
        with self.assertRaises(DataValidationError):
            with self.db.connection() as conn:
                self.db.replace_results(conn, RACE.key, duplicate_positions, NOW)
        self.assertEqual(self.db.status()["counts"]["results"], 4)

    def test_missing_values_unknown_times_and_timezone_handling(self):
        self.assertIsNone(qualifying_position("\\N"))
        self.assertIsNone(qualifying_position("/N"))
        self.assertIsNone(qualifying_position("0"))
        self.assertIsNone(session_time("2025-01-01", "\\N"))
        self.assertEqual(utc_iso(session_time("2025-01-01", "14:00:00+05:30")), "2025-01-01T08:30:00+00:00")
        with self.assertRaises(DataValidationError):
            utc_iso(datetime(2025, 1, 1))
        self.assertEqual(default_seasons(datetime(2025, 12, 1, tzinfo=UTC)), [2024, 2025, 2026])
        self.assertEqual(default_seasons(datetime(2025, 1, 1, tzinfo=UTC)), [2024, 2025])


if __name__ == "__main__":
    unittest.main()
