# Implementation stages

Each stage is a separate review and commit checkpoint. Commits are left to the
repository owner. Runtime databases, caches, environments, and future generated
models live in ignored directories.

## Stage 1: Data pipeline and SQLite storage

Implemented:

- Installable `src/f1_predictor` package and pinned Python dependencies.
- One-time, transactional migration from the existing CSV files.
- FastF1/Jolpica calendar, main qualifying, and race-result synchronization.
- Canonical driver/team/circuit references, UTC timestamps, source provenance,
  active calendars, and update reports.
- Incremental catch-up, classification corrections, bounded retries, rate-limit
  handling, and process-safe exclusion of overlapping updates.
- Offline regression tests, including provider pagination and source failures.

The import retains the original 1995 cutoff. Earlier shared-drive race records
cannot be represented as one driver entry per race without additional modelling;
they remain in the source CSVs and are outside this prediction dataset.

Stage 1 supplied the single-run `sync` service. Stage 3 connects it to the server
and background scheduler.

Validated at this checkpoint:

- Pinned dependency installation and `pip check`.
- 25 offline regression tests passing on Python 3.12 / Windows.
- Real CSV bootstrap: 607 races, 12,613 results, and 10,798 qualifying records.
- Live 2026 synchronization: fetched 23 calendar events, 218 qualifying records,
  and 198 results before the provider throttled requests. The remaining backfill
  must resume after the provider's limit clears. Its wrapped throttling response
  is covered by a regression test so subsequent jobs stop immediately.

Suggested commit:

```text
feat(data): add FastF1 synchronization and SQLite storage
```

## Stage 2: One model for winner and podium probabilities

Implemented with `train` and `predict` CLI commands. The final 20-race evaluation
is reported separately from the production refit, which reserves the newest ten
completed races for calibration. Generated artifacts remain outside Git.

Validation: 30 offline tests pass, including current-outcome leakage prevention,
three-race form windows, unfamiliar categories, missing inputs, probability
consistency, and native model/preprocessing serialization. Real-data training and
a saved-model forecast on a synthetic future race pass locally.

The latest 20-race holdout achieved 65% winner accuracy and 1.90 podium hits per
race, versus 70% and 1.85 for qualifying order. The model improves podium selection
slightly on this sample but does not beat the baseline for picking winners.
The available synchronized results currently end at 2026 round 19; refresh data
before using real forecasts.

- Move feature engineering and model training out of the notebooks.
- Use main qualifying position consistently for historical and future inputs;
  do not substitute the final race grid.
- Add age, field size, circuit/team identity, and trailing three-race driver/team
  form using only prior completed Grands Prix.
- Train one four-class XGBoost classifier: P1, P2, P3, outside podium.
- Fit temperature calibration on a separate chronological calibration block.
  Winning probability is P1; podium probability is P1 + P2 + P3.
- Select the winner candidate by P1 and podium candidates by podium probability;
  the latter is not an exact predicted finishing order.
- Compare 1995+, 2014+, and 2022+ training windows using expanding, race-grouped
  validation, reserving the latest 20 completed races for final evaluation.
- Report winner accuracy, podium hits per race, multiclass log loss, and calibration
  against qualifying-order baselines. Version preprocessing and model metadata.
- Replace obsolete notebook/artifact workflows as their equivalents become ready.

Suggested commit:

```text
feat(model): train and evaluate a calibrated four-class race model
```

## Stage 3: FastAPI and automatic updates

Implemented via `python -m f1_predictor serve`; interactive docs are available at
http://127.0.0.1:8000/docs. Stage 4 adds the dashboard at the root URL.

Validation: 42 regression tests pass, covering API routes, request deduplication,
worker lifecycle, Kolkata scheduling, automatic promotion, unchanged-data skipping,
failed-training retention, rate-limit cooldown, schema migration, immutable
forecasts, and calendar changes. Real local-data API and model checks are also run.

- Add calendar, next-race, predictions, history, model metrics, status, and refresh APIs.
- Run one background updater on startup, daily at 06:00 Asia/Kolkata, and every
  30 minutes during race weekends. Reuse stage 1's synchronization service.
- Retrain on changed completed-race data, promote successful models atomically,
  and retain the previous model after failures.
- Generate forecasts only after published main qualifying; freeze snapshots at
  race start, retaining their model version and data cutoff.
- Expose pending qualifying, stale data, unavailable sources, and job status.

Suggested commit:

```text
feat(api): add prediction endpoints and scheduled background updates
```

## Stage 4: Dashboard and full-flow verification

Implemented as the Gridline React/TypeScript dashboard in `frontend/`. Start the
complete application with `python -m f1_predictor launch` and open
http://127.0.0.1:8000. The launcher builds frontend assets, then starts FastAPI and
the updater in one process. `serve` can reuse an existing build.

Validation: 44 Python tests, 9 frontend tests, and 3 headless Chrome checks pass.
Desktop and mobile screenshots were reviewed. The browser checks cover the real
local API and SQLite connection as well as isolated forecast fixtures. Model
holdout results and actual saved forecasts are presented separately. The frontend
production build passes and the patched dependency lock has no known npm audit
findings. Build outputs, runtime data, and test screenshots remain ignored.


- Build a responsive React/TypeScript/Vite dashboard with race countdown,
  winner/podium candidates, driver probabilities, two-driver comparisons,
  update status, metrics, and forecast-versus-result history.
- Distinguish real saved forecasts from historical backtests.
- Serve the built frontend through FastAPI at one local URL; provide one launcher
  for the API, website, and updater.
- Verify the complete update, training, prediction, API, and dashboard flow.

Suggested commit:

```text
feat(web): add the race prediction dashboard and local launcher
```

Practice pace, weather forecasts, detailed explanations, and online hosting are
deferred. Automated local jobs require the application and computer to be running.
