"""One background worker; API requests queue work rather than running ML."""
import logging
import threading
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from f1_predictor.artifacts import active_metadata, activate_version
from f1_predictor.bootstrap import bootstrap_csv
from f1_predictor.domain import utc_iso
from f1_predictor.forecasts import save_forecast
from f1_predictor.locking import UpdateAlreadyRunning, update_lock
from f1_predictor.provider import FastF1Provider
from f1_predictor.sync import SyncService

logger = logging.getLogger(__name__)
LOCAL_ZONE = ZoneInfo("Asia/Kolkata")


def schedule_due(now, races, last_attempt, daily_date):
    if last_attempt is None:
        return "startup"
    local = now.astimezone(LOCAL_ZONE)
    if local.hour >= 6 and daily_date != local.date().isoformat():
        return "daily"
    for race in races:
        if not race["start_at"]:
            continue
        start = datetime.fromisoformat(race["start_at"])
        weekend = datetime.fromisoformat(race["weekend_start_at"]) if race["weekend_start_at"] else start-timedelta(days=3)
        if weekend <= now <= start+timedelta(hours=12) and now-last_attempt >= timedelta(minutes=30):
            return "race_weekend"
    return None


class Maintenance:
    def __init__(self, db, settings, *, provider_factory=None, clock=None, trainer=None, predictor=None):
        self.db, self.settings = db, settings
        self.clock = clock or (lambda: datetime.now(UTC))
        self.provider_factory = provider_factory or (lambda: FastF1Provider(settings.cache_dir))
        self.trainer, self.predictor = trainer, predictor
        self.stop_event, self.pending = threading.Event(), threading.Event()
        self.ready = threading.Event()
        self.thread = None
        self.state_lock = threading.Lock()
        self.owner = False
        self.running = False
        self.last_job = db.metadata("maintenance")

    def status(self):
        with self.state_lock:
            return {"available": self.owner, "running": self.running,
                    "queued": self.pending.is_set(), "last_job": self.last_job,
                    "timezone": "Asia/Kolkata", "daily_time": "06:00", "weekend_interval_minutes": 30}

    def request(self):
        with self.state_lock:
            if not self.owner:
                raise RuntimeError("The background updater is not running in this process")
            cooldown = (self.last_job or {}).get("cooldown_until")
            if cooldown and self.clock() < datetime.fromisoformat(cooldown):
                raise RuntimeError(f"Provider cooldown lasts until {cooldown}")
            if self.running or self.pending.is_set():
                return False
            self.pending.set()
            return True

    def start(self):
        self.thread = threading.Thread(target=self._loop, name="f1-updater", daemon=True)
        self.thread.start()
        self.ready.wait(5)

    def stop(self):
        self.stop_event.set()
        if self.thread:
            self.thread.join(timeout=5)

    def _loop(self):
        try:
            with update_lock(self.settings.data_dir / "worker.lock"):
                self.owner = True
                self.ready.set()
                last_attempt = None
                daily_date = None
                while not self.stop_event.is_set():
                    now = self.clock()
                    cooldown = (self.last_job or {}).get("cooldown_until")
                    allowed = not cooldown or now >= datetime.fromisoformat(cooldown)
                    reason = schedule_due(now, self.db.races(), last_attempt, daily_date)
                    if allowed and (self.pending.is_set() or reason):
                        self.pending.clear()
                        self.run_once("manual" if not reason else reason)
                        last_attempt = self.clock()
                        if last_attempt.astimezone(LOCAL_ZONE).hour >= 6:
                            daily_date = last_attempt.astimezone(LOCAL_ZONE).date().isoformat()
                    self.stop_event.wait(1)
        except UpdateAlreadyRunning:
            logger.warning("Another process owns the background updater; use a single server worker")
        finally:
            self.owner = False
            self.ready.set()

    def run_once(self, reason="manual"):
        with self.state_lock:
            self.running = True
        report = {"reason": reason, "started_at": utc_iso(self.clock()), "status": "running",
                  "errors": [], "forecasts_saved": 0, "retrained": False}
        self._record(report)
        try:
            from pathlib import Path
            from f1_predictor.model import train, predict_race, training_frame, data_fingerprint

            if not self.db.races() and Path("Datasets/races.csv").exists():
                bootstrap_csv(self.db, Path("Datasets"))
            synced = SyncService(self.db, self.provider_factory()).run(now=self.clock())
            report["sync"] = synced
            report["status"] = synced["status"]
            if synced["status"] == "rate_limited":
                report["cooldown_until"] = utc_iso(self.clock()+timedelta(hours=1))
            metadata = active_metadata(self.settings.data_dir / "models")
            if synced["status"] == "success":
                fingerprint = data_fingerprint(training_frame(self.db, self.clock()))
                if not metadata or metadata.get("data_fingerprint") != fingerprint:
                    candidate = (self.trainer or train)(self.db, self.settings.data_dir / "models", activate=False)
                    with update_lock(self.db.lock_path):
                        activate_version(self.settings.data_dir / "models", candidate["version"])
                    report["retrained"] = True
                    metadata = candidate
            if metadata:
                with update_lock(self.db.lock_path):
                    for race in self.db.races():
                        now = self.clock()
                        if not race["start_at"] or not race["qualifying_at"] or not race["qualifying_count"]:
                            continue
                        if not datetime.fromisoformat(race["qualifying_at"])+timedelta(hours=1) <= now < datetime.fromisoformat(race["start_at"]):
                            continue
                        prediction = (self.predictor or predict_race)(self.db, self.settings.data_dir / "models", race["season"], race["round"])
                        prediction["data_as_of"] = self.db.metadata("last_successful_sync")
                        missing_results = any(r["start_at"] and not r["result_count"] and
                                              now > datetime.fromisoformat(r["start_at"])+timedelta(hours=12)
                                              for r in self.db.races())
                        prediction["data_stale"] = synced["status"] != "success" or bool(missing_results)
                        report["forecasts_saved"] += int(save_forecast(self.db, race, prediction, self.clock()))
        except Exception as exc:
            logger.exception("Background update failed")
            report["status"] = "failed"
            report["errors"].append(f"{type(exc).__name__}: {exc}")
        finally:
            report["finished_at"] = utc_iso(self.clock())
            self._record(report)
            with self.state_lock:
                self.running = False
        return report

    def _record(self, report):
        with self.db.connection() as conn:
            self.db.set_metadata(conn, "maintenance", report)
        with self.state_lock:
            self.last_job = dict(report)
