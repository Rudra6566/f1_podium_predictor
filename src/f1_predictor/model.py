"""Four-class race model with chronological evaluation and calibrated probabilities."""
import hashlib
import json
from collections import defaultdict, deque
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from uuid import uuid4
from importlib.metadata import version as package_version

import joblib
import numpy as np
import pandas as pd
from scipy.optimize import minimize_scalar
from scipy.special import softmax
from sklearn.compose import ColumnTransformer
from sklearn.impute import SimpleImputer
from sklearn.metrics import log_loss
from sklearn.preprocessing import OneHotEncoder
from xgboost import XGBClassifier

from f1_predictor.domain import DataValidationError
from f1_predictor.locking import update_lock
from f1_predictor.artifacts import activate_version

NUMERIC = ["qualifying_position", "qualifying_missing", "field_size", "driver_age", "driver_form", "team_form"]
CATEGORICAL = ["circuit_ref", "team_ref"]
FEATURES = NUMERIC + CATEGORICAL
CLASSES = ["P1", "P2", "P3", "outside_podium"]
POINTS = {1:25, 2:18, 3:15, 4:12, 5:10, 6:8, 7:6, 8:4, 9:2, 10:1}


def feature_frame(records):
    """Construct an entire race before updating form with that race's outcomes."""
    groups = defaultdict(list)
    for row in records:
        groups[(row["race_date"], row["season"], row["round"])].append(row)
    drivers, teams = defaultdict(lambda: deque(maxlen=3)), defaultdict(lambda: deque(maxlen=3))
    output = []
    for key, entries in sorted(groups.items()):
        team_points = defaultdict(float)
        for row in entries:
            birthday = date.fromisoformat(row["dob"]) if row.get("dob") else None
            race_day = date.fromisoformat(row["race_date"])
            age = ((race_day-birthday).days/365.2425) if birthday else np.nan
            position = row.get("qualifying_position")
            output.append({**row, "race_key": f"{key[1]}/{key[2]}", "field_size": len(entries),
                           "driver_age": age, "qualifying_position": position if position else np.nan,
                           "qualifying_missing": int(not position),
                           "driver_form": sum(drivers[row["driver_ref"]]),
                           "team_form": sum(teams[row["team_ref"]]),
                           "target": min(row["finish_order"]-1, 3) if row.get("finish_order") else None})
            if row.get("finish_order"):
                team_points[row["team_ref"]] += POINTS.get(row["finish_order"], 0)
        for row in entries:
            if row.get("finish_order"):
                drivers[row["driver_ref"]].append(POINTS.get(row["finish_order"], 0))
        for team, score in team_points.items():
            teams[team].append(score)
    return pd.DataFrame(output)


def new_estimator(depth=3):
    return XGBClassifier(objective="multi:softprob", num_class=4, eval_metric="mlogloss",
                         n_estimators=120, max_depth=depth, learning_rate=0.05,
                         subsample=0.9, colsample_bytree=0.9, tree_method="hist",
                         n_jobs=4, random_state=42)


def fit(frame, depth=3):
    prep = ColumnTransformer([
        ("numeric", SimpleImputer(strategy="median", keep_empty_features=True), NUMERIC),
        ("categorical", OneHotEncoder(handle_unknown="ignore", sparse_output=False), CATEGORICAL),
    ])
    matrix = prep.fit_transform(frame[FEATURES])
    estimator = new_estimator(depth)
    estimator.fit(matrix, frame.target)
    return prep, estimator


def probabilities(prep, estimator, frame, temperature=1.0):
    raw = estimator.predict_proba(prep.transform(frame[FEATURES]))
    return softmax(np.log(np.clip(raw, 1e-12, 1))/temperature, axis=1)


def evaluate(frame, probability):
    wins, hits = [], []
    for key in frame.race_key.unique():
        indices = np.flatnonzero((frame.race_key == key).to_numpy())
        labels = frame.iloc[indices].target.to_numpy()
        wins.append(int(labels[np.argmax(probability[indices, 0])] == 0))
        choices = np.argsort(-probability[indices, :3].sum(axis=1), kind="stable")[:3]
        hits.append(int((labels[choices] < 3).sum()))
    target = np.eye(4)[frame.target.to_numpy(dtype=int)]
    confidence = probability.max(axis=1)
    correct = probability.argmax(axis=1) == frame.target.to_numpy()
    ece = 0.0
    for lower in np.arange(0, 1, 0.1):
        mask = (confidence >= lower) & (confidence < lower+0.1 if lower < 0.9 else confidence <= 1)
        if mask.any():
            ece += mask.mean()*abs(correct[mask].mean()-confidence[mask].mean())
    return {"races": len(wins), "winner_accuracy": float(np.mean(wins)),
            "podium_hits_per_race": float(np.mean(hits)),
            "log_loss": float(log_loss(frame.target, probability, labels=[0,1,2,3])),
            "brier_score": float(np.mean(np.sum((probability-target)**2, axis=1))),
            "calibration_error": float(ece)}


def training_frame(db, now=None):
    frame = feature_frame(db.training_records())
    if frame.empty:
        raise DataValidationError("Bootstrap or synchronize data before training")
    now = now or datetime.now(UTC)
    eligible = frame.apply(lambda row: (datetime.fromisoformat(row.start_at)+timedelta(hours=2) < now)
                           if pd.notna(row.start_at) else date.fromisoformat(row.race_date) < now.date(), axis=1)
    return frame[eligible].reset_index(drop=True)


def data_fingerprint(frame):
    return hashlib.sha256(frame[FEATURES+["target","race_key","driver_ref"]].to_json(orient="records").encode()).hexdigest()


def train(db, model_dir: Path, *, activate=True):
    model_dir.mkdir(parents=True, exist_ok=True)
    with update_lock(db.lock_path):
        frame = training_frame(db)
        keys = frame.race_key.unique().tolist()
        # Three ten-race tuning folds, ten calibration races, twenty final test races.
        if len(keys) < 85:
            raise DataValidationError("At least 85 completed races are required")
        development, calibration, holdout = keys[:-30], keys[-30:-20], keys[-20:]
        candidates = []
        for year in (1995, 2014, 2022):
            for depth in (3, 4):
                losses = []
                for offset in (30, 20, 10):
                    boundary = len(development)-offset
                    training = frame[(frame.season >= year) & frame.race_key.isin(development[:boundary])]
                    validation = frame[frame.race_key.isin(development[boundary:boundary+10])]
                    if training.race_key.nunique() < 20:
                        break
                    prep, estimator = fit(training, depth)
                    losses.append(evaluate(validation, probabilities(prep, estimator, validation))["log_loss"])
                if len(losses) == 3:
                    candidates.append({"start_year":year, "depth":depth, "validation_log_loss":float(np.mean(losses))})
        if not candidates:
            raise DataValidationError("Not enough races for chronological model selection")
        chosen = min(candidates, key=lambda item: item["validation_log_loss"])
        training = frame[(frame.season >= chosen["start_year"]) & frame.race_key.isin(development)]
        cal = frame[frame.race_key.isin(calibration)]
        test = frame[frame.race_key.isin(holdout)]
        prep, estimator = fit(training, chosen["depth"])
        cal_raw = probabilities(prep, estimator, cal)
        objective = lambda t: log_loss(cal.target, softmax(np.log(np.clip(cal_raw,1e-12,1))/t, axis=1), labels=[0,1,2,3])
        optimized = minimize_scalar(objective, bounds=(0.25,4.0), method="bounded")
        temperature = float(optimized.x) if optimized.success and optimized.fun <= objective(1.0) else 1.0
        test_prob = probabilities(prep, estimator, test, temperature)
        # Qualifying-order baseline with small smoothing for finite log loss.
        baseline = np.full((len(test),4), 0.01)
        baseline_class = np.minimum(test.qualifying_position.fillna(999).to_numpy(dtype=int)-1, 3)
        baseline[np.arange(len(test)), baseline_class] = 0.97
        version = datetime.now(UTC).strftime("%Y%m%dT%H%M%S")+"-"+uuid4().hex[:8]
        evaluation = evaluate(test, test_prob)
        evaluation_temperature = temperature
        # Refit for future use only after final evaluation. Keep the newest ten
        # completed races out of the production fit for temperature calibration.
        production_train = frame[(frame.season >= chosen["start_year"]) & frame.race_key.isin(keys[:-10])]
        production_cal = frame[frame.race_key.isin(keys[-10:])]
        prep, estimator = fit(production_train, chosen["depth"])
        raw = probabilities(prep, estimator, production_cal)
        objective = lambda t: log_loss(production_cal.target, softmax(np.log(np.clip(raw,1e-12,1))/t,axis=1), labels=[0,1,2,3])
        optimized = minimize_scalar(objective, bounds=(0.25,4.0), method="bounded")
        temperature = float(optimized.x) if optimized.success and optimized.fun <= objective(1.0) else 1.0
        metadata = {"version":version, "classes":CLASSES, "features":FEATURES,
                    "software_versions":{name:package_version(name) for name in ("xgboost","scikit-learn","numpy","pandas","joblib")},
                    "latest_completed_race":keys[-1], "data_cutoff":str(frame.race_date.max()),
                    "created_at":datetime.now(UTC).isoformat(), "selection":chosen,
                    "candidates":candidates, "temperature":temperature,
                    "training_last_race":keys[-11], "calibration_races":keys[-10:],
                    "evaluation_training_last_race":development[-1],
                    "evaluation_calibration_races":calibration,
                    "evaluation_temperature":evaluation_temperature,
                    "holdout_races":holdout, "evaluation":evaluation,
                    "qualifying_baseline":evaluate(test,baseline),
                    "data_fingerprint":data_fingerprint(frame),
                    "notes":"Retrospective fixed-model holdout evaluation precedes production refit. Production uses newer data and separate calibration."}
        destination = model_dir/version
        destination.mkdir()
        joblib.dump(prep, destination/"preprocessor.joblib")
        estimator.save_model(destination/"model.ubj")
        (destination/"metadata.json").write_text(json.dumps(metadata,indent=2,allow_nan=False),encoding="utf-8")
        reloaded = XGBClassifier()
        reloaded.load_model(destination/"model.ubj")
        check = probabilities(joblib.load(destination/"preprocessor.joblib"), reloaded,
                              production_cal.iloc[:4], temperature)
        if not np.isfinite(check).all() or not np.allclose(check.sum(axis=1), 1):
            raise DataValidationError("Saved model failed probability validation")
        if activate:
            activate_version(model_dir, version)
        return metadata


def load_model(model_dir: Path):
    version = (model_dir/"active").read_text(encoding="utf-8").strip()
    if Path(version).name != version or version in {".",".."}:
        raise DataValidationError("Invalid model version")
    folder = model_dir/version
    metadata = json.loads((folder/"metadata.json").read_text(encoding="utf-8"))
    estimator = XGBClassifier()
    estimator.load_model(folder/"model.ubj")
    return joblib.load(folder/"preprocessor.joblib"), estimator, metadata


def predict_race(db, model_dir: Path, season: int, round_number: int):
    now = datetime.now(UTC)
    race = next((r for r in db.races(season) if r["round"] == round_number), None)
    if not race or not race["start_at"]:
        raise DataValidationError("Race or confirmed start time unavailable")
    start = datetime.fromisoformat(race["start_at"])
    if now >= start:
        raise DataValidationError("This race has started; use historical backtests rather than a new forecast")
    if not race["qualifying_at"] or now < datetime.fromisoformat(race["qualifying_at"])+timedelta(hours=1):
        raise DataValidationError("Main qualifying has not finished")
    with db.connection() as conn:
        entrants = [dict(row) for row in conn.execute("""
            SELECT q.driver_ref,q.team_ref,q.position AS qualifying_position,d.name AS driver_name,
                   d.dob,t.name AS team_name,q.observed_at
            FROM qualifying q JOIN drivers d ON d.ref=q.driver_ref JOIN teams t ON t.ref=q.team_ref
            WHERE q.season=? AND q.round=? ORDER BY q.driver_ref
        """, (season, round_number))]
    if not entrants:
        raise DataValidationError("Qualifying results are not published")
    history = [row for row in db.training_records() if row["race_date"] < race["race_date"]]
    future = [{**entry,"season":season,"round":round_number,"race_date":race["race_date"],
               "start_at":race["start_at"],"circuit_ref":race["circuit_ref"],"finish_order":None}
              for entry in entrants]
    frame = feature_frame(history+future)
    frame = frame[frame.race_key == f"{season}/{round_number}"]
    prep, estimator, metadata = load_model(model_dir)
    predicted = probabilities(prep, estimator, frame, metadata["temperature"])
    drivers = [{"driver_ref":row.driver_ref,"driver_name":row.driver_name,"team_ref":row.team_ref,
                "team_name":row.team_name,"qualifying_position":None if pd.isna(row.qualifying_position) else int(row.qualifying_position),
                "win_probability":float(prob[0]),"podium_probability":float(prob[:3].sum()),
                "position_probabilities":dict(zip(CLASSES,map(float,prob)))}
               for (_,row),prob in zip(frame.iterrows(),predicted)]
    return {"season":season,"round":round_number,"race_name":race["name"],
            "generated_at":now.isoformat(),"model_version":metadata["version"],
            "training_data_cutoff":metadata.get("data_cutoff"),
            "winner":max(drivers,key=lambda d:d["win_probability"])["driver_ref"],
            "podium_candidates":[d["driver_ref"] for d in sorted(drivers,key=lambda d:-d["podium_probability"])[:3]],
            "drivers":drivers}
