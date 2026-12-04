"""Commit-sized stage 1 CLI; model/API commands will extend this entry point."""

import argparse
import json
import logging
import sqlite3
import sys
import subprocess
from datetime import UTC, datetime
from pathlib import Path

from f1_predictor.bootstrap import bootstrap_csv
from f1_predictor.config import MIN_SEASON, Settings
from f1_predictor.domain import DataValidationError
from f1_predictor.locking import UpdateAlreadyRunning
from f1_predictor.provider import FastF1Provider, ProviderError
from f1_predictor.storage import Database
from f1_predictor.sync import SyncService


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="F1 prediction data pipeline")
    parser.add_argument("--data-dir", type=Path, help="Runtime storage (default: F1_DATA_DIR or .runtime)")
    parser.add_argument("--verbose", action="store_true")
    commands = parser.add_subparsers(dest="command", required=True)
    bootstrap = commands.add_parser("bootstrap", help="Import the existing CSVs once, without network access")
    bootstrap.add_argument("--datasets", type=Path, default=Path("Datasets"))
    bootstrap.add_argument("--start-year", type=int, default=MIN_SEASON)
    sync = commands.add_parser("sync", help="Fetch published calendar, qualifying, and results through FastF1")
    sync.add_argument("--season", type=int, action="append", help="Repeat to update multiple seasons")
    commands.add_parser("status", help="Inspect stored data and the last online update")
    commands.add_parser("train", help="Train and evaluate the four-class race model")
    for name, help_text in (("serve", "Start the API, built website, and automatic updater"),
                            ("launch", "Build the website and start the complete local application")):
        serve = commands.add_parser(name, help=help_text)
        serve.add_argument("--host", default="127.0.0.1")
        serve.add_argument("--port", type=int, default=8000)
        serve.add_argument("--no-updates", action="store_true", help="Read-only app without automatic jobs")
    predict = commands.add_parser("predict", help="Predict a future race after main qualifying")
    predict.add_argument("--season", type=int, required=True)
    predict.add_argument("--round", type=int, required=True)
    races = commands.add_parser("races", help="Inspect the active race calendar")
    races.add_argument("--season", type=int, default=datetime.now(UTC).year)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.WARNING,
                        format="%(levelname)s %(name)s: %(message)s")
    settings = Settings(args.data_dir.resolve()) if args.data_dir else Settings.from_environment()
    try:
        db = Database(settings.database_path)
        if args.command in {"serve", "launch"}:
            if args.command == "launch":
                from f1_predictor.web import build_dashboard
                build_dashboard()
            import uvicorn
            from f1_predictor.api import create_app
            uvicorn.run(create_app(settings, db=db, start_worker=not args.no_updates),
                        host=args.host, port=args.port, workers=1)
            return 0
        elif args.command == "bootstrap":
            result = bootstrap_csv(db, args.datasets, start_year=args.start_year)
        elif args.command == "train":
            from f1_predictor.model import train
            result = train(db, settings.data_dir / "models")
        elif args.command == "predict":
            from f1_predictor.model import predict_race
            result = predict_race(db, settings.data_dir / "models", args.season, args.round)
        elif args.command == "sync":
            result = SyncService(db, FastF1Provider(settings.cache_dir)).run(args.season)
        elif args.command == "races":
            result = db.races(args.season)
        else:
            result = db.status()
        print(json.dumps(result, indent=2, allow_nan=False))
        return 1 if isinstance(result, dict) and result.get("status") in {"partial", "failed", "rate_limited"} else 0
    except (DataValidationError, ProviderError, UpdateAlreadyRunning, OSError, sqlite3.Error, subprocess.CalledProcessError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
