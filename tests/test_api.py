import json
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path

from fastapi.testclient import TestClient

from f1_predictor.api import create_app
from f1_predictor.artifacts import activate_version
from f1_predictor.bootstrap import bootstrap_csv
from f1_predictor.config import Settings
from f1_predictor.domain import DataValidationError
from f1_predictor.forecasts import history, latest_forecast, save_forecast
from f1_predictor.maintenance import Maintenance, schedule_due
from f1_predictor.storage import Database
from tests.helpers import NOW, QUALIFYING, FakeProvider, write_csv_fixture


def payload():
    return {"season": 2025, "round": 1, "race_name": "Australian Grand Prix",
            "generated_at": "2025-03-15T06:00:00+00:00", "model_version": "test-v1",
            "winner": "hamilton", "podium_candidates": ["hamilton", "norris", "piastri"],
            "drivers": [{"driver_ref": q.driver.ref, "driver_name": q.driver.name,
                         "team_ref": q.team.ref, "team_name": q.team.name,
                         "qualifying_position": q.position, "win_probability": .4,
                         "podium_probability": .7,
                         "position_probabilities": {"P1": .4, "P2": .2, "P3": .1, "outside_podium": .3}}
                        for q in QUALIFYING]}


class FakeWorker:
    def __init__(self):
        self.queued = False

    def status(self):
        return {"available": True, "queued": self.queued, "running": False}

    def request(self):
        new = not self.queued
        self.queued = True
        return new


class ApiTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.settings = Settings(Path(temporary.name))
        self.db = Database(self.settings.database_path)
        write_csv_fixture(self.settings.data_dir / "Datasets")
        bootstrap_csv(self.db, self.settings.data_dir / "Datasets", now=NOW)
        self.worker = FakeWorker()
        self.client = TestClient(create_app(self.settings, db=self.db, worker=self.worker,
                                            start_worker=False, clock=lambda: NOW))
        self.race = self.db.races(2025)[0]

    def save(self):
        return save_forecast(self.db, self.race, payload(), datetime(2025, 3, 15, 6, tzinfo=UTC))

    def test_calendar_model_status_and_pending_predictions(self):
        self.assertEqual(self.client.get("/api/health").json(), {"status": "ok"})
        self.assertEqual(len(self.client.get("/api/races?season=2025").json()["races"]), 2)
        self.assertEqual(self.client.get("/api/races/next").json()["race"]["round"], 2)
        self.assertEqual(self.client.get("/api/model").json()["status"], "unavailable")
        self.assertTrue(self.client.get("/api/status").json()["data_stale"])
        self.assertEqual(self.client.get("/api/races/2025/2/predictions").json()["status"], "awaiting_qualifying")
        self.assertEqual(self.client.get("/api/races/2025/1/predictions").json()["status"], "no_forecast")
        self.assertEqual(self.client.get("/api/races/2025/99/predictions").status_code, 404)
        self.assertEqual(self.client.get("/api/history?limit=0").status_code, 422)

    def test_built_dashboard_is_served_without_hiding_api_errors(self):
        frontend = self.settings.data_dir / "website"
        (frontend / "assets").mkdir(parents=True)
        (frontend / "index.html").write_text("<!doctype html><title>Gridline</title>")
        (frontend / "assets" / "main.js").write_text("console.log('dashboard')")
        client = TestClient(create_app(self.settings, db=self.db, start_worker=False, frontend_dir=frontend))
        self.assertEqual(client.get("/").status_code, 200)
        self.assertIn("text/html", client.get("/").headers["content-type"])
        self.assertEqual(client.get("/assets/main.js").status_code, 200)
        self.assertEqual(client.get("/api/unknown").status_code, 404)
        self.assertEqual(client.get("/api/health").json()["status"], "ok")

    def test_unbuilt_dashboard_explains_launch_command(self):
        client = TestClient(create_app(self.settings, db=self.db, start_worker=False,
                                       frontend_dir=self.settings.data_dir / "not-built"))
        self.assertEqual(client.get("/").status_code, 503)
        self.assertIn("launch", client.get("/").json()["detail"])

    def test_refresh_queues_work_and_deduplicates(self):
        first = self.client.post("/api/refresh")
        self.assertEqual(first.status_code, 202)
        self.assertEqual(first.json()["status"], "queued")
        self.assertEqual(self.client.post("/api/refresh").json()["status"], "already_pending")

    def test_saved_forecast_remains_frozen_after_results_and_model_changes(self):
        self.assertTrue(self.save())
        before = latest_forecast(self.db, 2025, 1)
        self.assertFalse(save_forecast(self.db, self.race, {**payload(), "model_version": "new"}, NOW))
        response = self.client.get("/api/races/2025/1/predictions").json()
        self.assertTrue(response["frozen"])
        self.assertEqual(response["forecast"]["model_version"], "test-v1")
        self.assertEqual(before, latest_forecast(self.db, 2025, 1))
        item = self.client.get("/api/history").json()["items"][0]
        self.assertTrue(item["winner_correct"])
        self.assertEqual(item["podium_hits"], 3)
        self.assertEqual(item["forecast"]["kind"], "forecast")

    def test_calendar_changes_do_not_attach_old_forecast_to_new_event(self):
        self.save()
        with self.db.connection() as conn:
            conn.execute("UPDATE races SET start_at='2025-03-17T04:00:00+00:00' WHERE season=2025 AND round=1")
        self.assertIsNone(latest_forecast(self.db, 2025, 1))
        self.assertFalse(history(self.db)[0]["calendar_matches"])
        self.assertEqual(history(self.db)[0]["actual_results"], [])

    def test_version_one_database_upgrades_without_losing_results(self):
        with self.db.connection() as conn:
            conn.execute("PRAGMA user_version=1")
        upgraded = Database(self.settings.database_path)
        self.assertEqual(upgraded.status()["schema_version"], 2)
        self.assertEqual(len(upgraded.training_records()), 4)

    def test_incomplete_candidate_does_not_replace_active_pointer(self):
        directory = self.settings.data_dir / "models"
        directory.mkdir()
        (directory / "active").write_text("previous", encoding="utf-8")
        (directory / "candidate").mkdir()
        with self.assertRaises(DataValidationError):
            activate_version(directory, "candidate")
        self.assertEqual((directory / "active").read_text(), "previous")

    def test_failure_keeps_existing_forecasts_and_surfaces_job_error(self):
        self.save()
        from f1_predictor.provider import ProviderError
        provider = FakeProvider()
        provider.error = ProviderError("offline")
        service = Maintenance(self.db, self.settings, provider_factory=lambda: provider, clock=lambda: NOW)
        report = service.run_once()
        self.assertEqual(report["status"], "partial")
        self.assertIsNotNone(latest_forecast(self.db, 2025, 1))
        self.assertEqual(service.status()["last_job"]["status"], "partial")

    def test_rate_limit_sets_persisted_cooldown(self):
        from f1_predictor.provider import ProviderRateLimited
        provider = FakeProvider()
        provider.error = ProviderRateLimited("quota")
        service = Maintenance(self.db, self.settings, provider_factory=lambda: provider, clock=lambda: NOW)
        report = service.run_once()
        self.assertEqual(report["status"], "rate_limited")
        self.assertEqual(datetime.fromisoformat(report["cooldown_until"]), NOW+timedelta(hours=1))
        service.owner = True
        with self.assertRaisesRegex(RuntimeError, "cooldown"):
            service.request()

    def test_daily_schedule_uses_kolkata_and_weekend_interval(self):
        before = datetime(2025, 3, 20, 0, 29, tzinfo=UTC)
        after = before+timedelta(minutes=1)
        self.assertIsNone(schedule_due(before, [], before, "2025-03-19"))
        self.assertEqual(schedule_due(after, [], before, "2025-03-19"), "daily")
        race = {"start_at": (NOW+timedelta(days=1)).isoformat(), "weekend_start_at": None}
        self.assertEqual(schedule_due(NOW, [race], NOW-timedelta(minutes=30), "2025-03-20"), "race_weekend")
        self.assertIsNone(schedule_due(NOW, [race], NOW-timedelta(minutes=29), "2025-03-20"))

    def test_update_cycle_promotes_once_and_saves_forecasts(self):
        from f1_predictor.model import training_frame, data_fingerprint
        provider = FakeProvider()
        from dataclasses import replace
        provider.schedule_rows[1] = replace(provider.schedule_rows[1], qualifying_at=NOW-timedelta(hours=2))
        with self.db.connection() as conn:
            self.db.replace_qualifying(conn, (2025, 2), QUALIFYING, NOW)
        calls = []

        def trainer(db, directory, *, activate):
            self.assertFalse(activate)
            calls.append("train")
            version = "candidate"
            folder = directory / version
            folder.mkdir(parents=True)
            metadata = {"version": version, "data_fingerprint": data_fingerprint(training_frame(db, NOW))}
            (folder / "metadata.json").write_text(json.dumps(metadata))
            (folder / "model.ubj").write_bytes(b"test")
            (folder / "preprocessor.joblib").write_bytes(b"test")
            return metadata

        def predictor(db, directory, season, round_number):
            return {**payload(), "season": season, "round": round_number,
                    "generated_at": NOW.isoformat(), "model_version": "candidate"}

        service = Maintenance(self.db, self.settings, provider_factory=lambda: provider,
                              clock=lambda: NOW, trainer=trainer, predictor=predictor)
        first = service.run_once()
        self.assertEqual(first["status"], "success")
        self.assertTrue(first["retrained"])
        self.assertEqual(first["forecasts_saved"], 1)
        self.assertEqual(latest_forecast(self.db, 2025, 2)["model_version"], "candidate")
        second = service.run_once()
        self.assertFalse(second["retrained"])
        self.assertEqual(calls, ["train"])

    def test_failed_training_preserves_active_model(self):
        directory = self.settings.data_dir / "models"
        previous = directory / "previous"
        previous.mkdir(parents=True)
        (directory / "active").write_text("previous")
        (previous / "metadata.json").write_text(json.dumps({"version": "previous", "data_fingerprint": "old"}))

        def fail(*args, **kwargs):
            raise RuntimeError("candidate failed")

        service = Maintenance(self.db, self.settings, provider_factory=FakeProvider,
                              clock=lambda: NOW, trainer=fail)
        with self.assertLogs("f1_predictor.maintenance", level="ERROR"):
            report = service.run_once()
        self.assertEqual(report["status"], "failed")
        self.assertEqual((directory / "active").read_text(), "previous")

    def test_worker_starts_and_stops_with_app_lifespan(self):
        import threading
        from unittest.mock import patch
        service = Maintenance(self.db, self.settings, provider_factory=FakeProvider, clock=lambda: NOW)
        ran = threading.Event()
        with patch.object(service, "run_once", side_effect=lambda *args: ran.set()):
            with TestClient(create_app(self.settings, db=self.db, worker=service)) as client:
                self.assertEqual(client.get("/api/health").status_code, 200)
                self.assertTrue(ran.wait(3))
                self.assertTrue(service.status()["available"])
            self.assertFalse(service.thread.is_alive())


if __name__ == "__main__":
    unittest.main()
