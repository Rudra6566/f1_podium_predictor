"""Append-only pre-race forecasts, independent of later data/model updates."""
import json
from datetime import datetime

from f1_predictor.domain import DataValidationError, utc_iso


def save_forecast(db, race: dict, payload: dict, now: datetime) -> bool:
    start = datetime.fromisoformat(race["start_at"])
    generated = datetime.fromisoformat(payload["generated_at"])
    if now >= start or generated >= start:
        return False
    if generated > now or (payload["season"], payload["round"]) != (race["season"], race["round"]):
        raise DataValidationError("Forecast timestamp or race identity is invalid")
    snapshot = {**payload, "race_start_at": utc_iso(start), "circuit_ref": race["circuit_ref"],
                "kind": "forecast"}
    with db.connection() as conn:
        # Recheck the current calendar inside the write transaction.
        current = conn.execute("SELECT start_at,circuit_ref,active FROM races WHERE season=? AND round=?",
                               (race["season"], race["round"])).fetchone()
        if not current or not current["active"] or current["start_at"] != race["start_at"] or current["circuit_ref"] != race["circuit_ref"]:
            return False
        conn.execute("INSERT INTO forecasts(season,round,circuit_ref,race_start_at,generated_at,model_version,payload) "
                     "VALUES (?,?,?,?,?,?,?)", (race["season"], race["round"], race["circuit_ref"],
                     utc_iso(start), utc_iso(generated), payload["model_version"], json.dumps(snapshot, allow_nan=False)))
    return True


def latest_forecast(db, season: int, round_number: int) -> dict | None:
    with db.connection() as conn:
        row = conn.execute("SELECT f.payload FROM forecasts f JOIN races r USING(season,round) "
                           "WHERE f.season=? AND f.round=? AND f.circuit_ref=r.circuit_ref "
                           "AND f.race_start_at=r.start_at ORDER BY f.id DESC LIMIT 1",
                           (season, round_number)).fetchone()
    return json.loads(row[0]) if row else None


def history(db, limit: int = 50) -> list[dict]:
    with db.connection() as conn:
        rows = conn.execute("SELECT f.* FROM forecasts f WHERE f.id=(SELECT MAX(g.id) FROM forecasts g "
                            "WHERE g.season=f.season AND g.round=f.round AND g.circuit_ref=f.circuit_ref "
                            "AND g.race_start_at=f.race_start_at) ORDER BY f.race_start_at DESC LIMIT ?", (limit,)).fetchall()
        output = []
        for row in rows:
            forecast = json.loads(row["payload"])
            race = conn.execute("SELECT active,circuit_ref,start_at FROM races WHERE season=? AND round=?",
                                (row["season"], row["round"])).fetchone()
            matching = bool(race and race["active"] and race["circuit_ref"] == row["circuit_ref"] and race["start_at"] == row["race_start_at"])
            actual = [dict(r) for r in conn.execute("SELECT driver_ref,finish_order FROM results "
                                                   "WHERE season=? AND round=? ORDER BY finish_order",
                                                   (row["season"], row["round"]))] if matching else []
            podium = [r["driver_ref"] for r in actual if r["finish_order"] <= 3]
            winner = next((r["driver_ref"] for r in actual if r["finish_order"] == 1), None)
            output.append({"forecast": forecast, "calendar_matches": matching, "actual_results": actual,
                           "winner_correct": forecast["winner"] == winner if winner else None,
                           "podium_hits": len(set(podium) & set(forecast["podium_candidates"])) if podium else None})
    return output
