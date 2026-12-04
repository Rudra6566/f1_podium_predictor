"""Local FastAPI interface. Downloads and ML run in the maintenance worker."""
import asyncio
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Literal
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from f1_predictor.artifacts import active_metadata
from f1_predictor.config import Settings
from f1_predictor.forecasts import history, latest_forecast
from f1_predictor.maintenance import Maintenance
from f1_predictor.storage import Database


class DriverPrediction(BaseModel):
    driver_ref: str
    driver_name: str
    team_ref: str
    team_name: str
    qualifying_position: int | None
    win_probability: float = Field(ge=0, le=1)
    podium_probability: float = Field(ge=0, le=1)
    position_probabilities: dict[str, float]


class Forecast(BaseModel):
    model_config = ConfigDict(extra="allow")
    season: int
    round: int
    race_name: str
    generated_at: datetime
    model_version: str
    winner: str
    podium_candidates: list[str]
    drivers: list[DriverPrediction]


class ForecastResponse(BaseModel):
    status: Literal["ready", "awaiting_qualifying", "awaiting_update", "model_unavailable", "no_forecast", "schedule_unconfirmed"]
    frozen: bool = False
    forecast: Forecast | None = None


def create_app(settings: Settings | None = None, *, db=None, worker=None, start_worker=True, clock=None, frontend_dir=None):
    settings = settings or Settings.from_environment()
    db = db or Database(settings.database_path)
    clock = clock or (lambda: datetime.now(UTC))
    worker = worker or Maintenance(db, settings, clock=clock)

    @asynccontextmanager
    async def lifespan(app):
        if start_worker:
            worker.start()
        try:
            yield
        finally:
            if start_worker:
                await asyncio.to_thread(worker.stop)

    app = FastAPI(title="F1 Podium Predictor", version="0.4.0", lifespan=lifespan)
    app.state.db, app.state.worker = db, worker

    @app.get("/api/health")
    def health():
        return {"status": "ok"}

    @app.get("/api/status")
    def status():
        stored = db.status()
        last = stored["last_successful_sync"]
        stale = not last or clock()-datetime.fromisoformat(last) > timedelta(hours=26)
        last_run = stored["last_run"]
        stale = stale or bool(last_run and last_run["status"] in {"partial", "failed", "rate_limited"})
        updater = worker.status()
        stale = stale or (updater.get("last_job") or {}).get("status") in {"partial", "failed", "rate_limited"}
        missing_results = any(r["start_at"] and not r["result_count"] and
                              clock() > datetime.fromisoformat(r["start_at"])+timedelta(hours=12)
                              for r in db.races())
        return {**stored, "data_stale": bool(stale or missing_results), "missing_results": bool(missing_results),
                "server_time": clock().isoformat(), "updater": updater}

    @app.get("/api/races")
    def races(season: int = Query(default=datetime.now(UTC).year, ge=1995, le=2200)):
        return {"races": db.races(season)}

    @app.get("/api/races/next")
    def next_race():
        now = clock()
        upcoming = [r for r in db.races() if (datetime.fromisoformat(r["start_at"]) > now
                    if r["start_at"] else r["race_date"] >= now.date().isoformat())]
        return {"race": upcoming[0] if upcoming else None}

    @app.get("/api/races/{season}/{round_number}/predictions", response_model=ForecastResponse)
    def predictions(season: int, round_number: int):
        race = next((r for r in db.races(season) if r["round"] == round_number), None)
        if not race:
            raise HTTPException(404, "Race not found in the active calendar")
        now = clock()
        snapshot = latest_forecast(db, season, round_number)
        frozen = bool(race["start_at"] and now >= datetime.fromisoformat(race["start_at"]))
        if snapshot:
            return ForecastResponse(status="ready", frozen=frozen, forecast=Forecast.model_validate(snapshot))
        if frozen:
            return ForecastResponse(status="no_forecast", frozen=True)
        if not race["start_at"] or not race["qualifying_at"]:
            return ForecastResponse(status="schedule_unconfirmed")
        if now < datetime.fromisoformat(race["qualifying_at"])+timedelta(hours=1) or not race["qualifying_count"]:
            return ForecastResponse(status="awaiting_qualifying")
        if active_metadata(settings.data_dir / "models") is None:
            return ForecastResponse(status="model_unavailable")
        return ForecastResponse(status="awaiting_update")

    @app.get("/api/history")
    def forecast_history(limit: int = Query(default=50, ge=1, le=200)):
        return {"items": history(db, limit)}

    @app.get("/api/model")
    def model():
        metadata = active_metadata(settings.data_dir / "models")
        return {"status": "ready" if metadata else "unavailable", "model": metadata}

    @app.post("/api/refresh", status_code=202)
    def refresh():
        try:
            queued = worker.request()
        except RuntimeError as exc:
            raise HTTPException(503, str(exc)) from exc
        return {"status": "queued" if queued else "already_pending", "updater": worker.status()}

    frontend_dir = Path(frontend_dir) if frontend_dir else Path(__file__).resolve().parents[2] / "frontend" / "dist"
    app.mount("/assets", StaticFiles(directory=frontend_dir / "assets", check_dir=False), name="dashboard-assets")

    @app.get("/", include_in_schema=False)
    def dashboard():
        if not (frontend_dir / "index.html").is_file():
            raise HTTPException(503, "Dashboard not built. Run: python -m f1_predictor launch")
        return FileResponse(frontend_dir / "index.html", headers={"Cache-Control": "no-cache"})

    @app.get("/favicon.svg", include_in_schema=False)
    def favicon():
        if not (frontend_dir / "favicon.svg").is_file():
            raise HTTPException(404, "Icon unavailable")
        return FileResponse(frontend_dir / "favicon.svg", media_type="image/svg+xml")

    return app
