# Formula 1 Podium Predictor

A local Formula 1 prediction application with automatically refreshed data, one
winner/podium model, a FastAPI backend, and the Gridline React dashboard.

**Current checkpoint: stage 4, the complete local application.** See
[the implementation stages](docs/IMPLEMENTATION.md) for the commit checkpoints.

## Setup

Python 3.12 and Node.js 24 are the tested versions. Install Node.js 22.12+
(including npm) for the dashboard. Run these commands from this repository's root
in PowerShell; no environment activation is required:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m f1_predictor launch
```

Open **http://127.0.0.1:8000**. The launch command installs locked frontend
dependencies when missing, builds the website, and starts the API and updater.
The first launch requires internet for npm dependencies; subsequent builds can
use installed packages. The updater bootstraps the included CSVs on an empty
database.

On Linux/macOS, use `.venv/bin/python` instead of
`.\.venv\Scripts\python.exe`. Dependencies are declared in `pyproject.toml`
and pinned in `requirements.txt`. For dependency development, install with
`python -m pip install -e .` inside your virtual environment.

## Import the existing data once

This step needs no network access:

```powershell
.\.venv\Scripts\python.exe -m f1_predictor bootstrap
.\.venv\Scripts\python.exe -m f1_predictor status
```

The default import starts at **1995**, matching the existing wrangling cutoff.
Use `bootstrap --start-year 2014` for a smaller initial dataset. Stage 2 needs a
1995 import to compare all three training windows.

The importer joins numeric CSV IDs to provider references such as `hamilton`,
`mclaren`, and `albert_park`. It keeps legitimate retirement results and pit-lane
starts, treats `\N`, `/N`, and empty fields as missing, and does not substitute
position 20 for unknown qualifying positions. Missing start times remain unknown.
Invalid references or duplicate session entries roll back the whole import.

Bootstrap is a one-time migration. Repeating it leaves online corrections intact.
After bootstrapping, normal updates do not read the CSV files.

## Fetch updated data

```powershell
.\.venv\Scripts\python.exe -m f1_predictor sync
.\.venv\Scripts\python.exe -m f1_predictor races --season 2026
.\.venv\Scripts\python.exe -m f1_predictor status
```

By default, synchronization checks the previous and current seasons, plus the next
season from November onward when its calendar may be published. To update or
backfill specific seasons:

```powershell
.\.venv\Scripts\python.exe -m f1_predictor sync --season 2025 --season 2026
```

The service imports published main-race qualifying, not sprint qualifying. It
fetches missing sessions, revisits the two most recent elapsed races per season
for corrections, and refreshes qualifying between its publication and race start.
It waits at least one hour after scheduled qualifying start and two hours after
race start before requesting their respective results; provider publication may
be later. Empty responses never delete stored sessions.

Successful updates are committed per session, so an interrupted backfill can
resume. Provider errors retain previous observations, are recorded in the update
report, and produce a nonzero exit code. Rate limits stop the job; retry later.
The FastF1 request limiter remains active. Explicit updates bypass its HTTP cache
to avoid waiting 12 hours for newly published results. SQLite is the persistent
local copy, and online updates require an internet connection.

Removed calendar rounds are marked inactive. If a round changes circuit, cached
sessions for the old event are invalidated before fresh sessions are imported.

The `sync` command performs a single update. Running `serve` enables daily and
race-weekend scheduling as described below. The source may publish results late;
this project does not promise real-time data.

## Storage and configuration

The default runtime directory is `.runtime/`, containing `f1.sqlite3`, the job lock,
and FastF1 cache. It is excluded from Git. Change it per command:

```powershell
.\.venv\Scripts\python.exe -m f1_predictor --data-dir .runtime-test status
```

Or set `F1_DATA_DIR` in your environment. Global options such as `--data-dir` and
`--verbose` precede the command. `bootstrap --datasets <directory>` selects a
different CSV source.

SQLite stores circuits, drivers, teams, races, qualifying, results, import metadata,
and online update reports. Session writes are atomic; an OS file lock prevents
multiple CLI processes or future background workers from updating the same
database simultaneously. A crashed process releases the lock automatically, and
the next online job marks an unfinished job as interrupted.

Timestamps are stored in UTC. Source observation timestamps describe when data
was imported, not when a historical forecast was made. Historical evaluations
must be labelled as backtests.

## Tests

The regression suite runs offline, using temporary databases and a fake provider:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe -m pip check
```

Tests cover CSV migration, canonical identifiers, missing values, retirement and
pit-lane records, idempotence, corrections, rollback, removed/rescheduled events,
pagination, retries, rate limits, concurrent jobs, and crash recovery.

## Project structure

```text
src/f1_predictor/   Data pipeline, model, API, scheduler, and website launcher
frontend/          React/TypeScript dashboard and browser tests
tests/            Offline regression tests
docs/             Implementation stages and commit checkpoints
Datasets/         Existing CSV bootstrap source
.runtime/         Generated local data (ignored)
```

The original notebooks, Parquet files, and binary podium model are legacy research
artifacts while their reusable equivalents are introduced. Their old reported
metrics do not describe the current four-class model.

## Prediction model

One XGBoost classifier learns four classes: **P1, P2, P3, outside the podium**.
Winning probability is `P(P1)`; podium probability is
`P(P1) + P(P2) + P(P3)`. The winner candidate and podium candidates use their
respective probabilities. Sorting podium probabilities alone does not establish
an exact finishing order or a winning probability.

The model uses qualifying position consistently in both training and
pre-race prediction. Qualifying order can differ from the final grid after
penalties. Probabilities and accuracy are evaluated through chronological,
race-grouped backtests before being presented in the dashboard.

Data source: [FastF1's Jolpica interface](https://github.com/theOehrly/Fast-F1/blob/main/docs/api_reference/jolpica.rst).

## Train and evaluate the single model

Install the updated requirements, then run:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m f1_predictor train
```

Training compares 1995+, 2014+, and 2022+ windows and tree depths 3 and 4 on three
successive ten-race validation folds. Preprocessing is fitted separately inside
each training fold. Ten later races calibrate temperature; the final 20 races
provide an untouched retrospective evaluation. Earlier results within an evaluation
period may update recent form for subsequent races, as they would in real use.

After evaluation, a production model is refitted using the selected window,
reserving the latest ten completed races for fresh calibration. Reported holdout
scores belong to the earlier evaluation fit, not this production refit.

Versioned artifacts live under `.runtime/models/`: a native XGBoost UBJ file,
a fitted preprocessing artifact, and JSON metadata containing splits, temperature,
selection results, evaluation, and a data fingerprint. The active-version pointer
is replaced only after all files have been written. Load preprocessing artifacts
only from this project's own training runs.

For an upcoming race whose main qualifying results have been published:

```powershell
.\.venv\Scripts\python.exe -m f1_predictor predict --season 2026 --round 23
```

The command refuses to generate a new forecast after race start or without
published qualifying and known session times. It outputs one winning probability
and one podium probability per driver, both derived from the same four-class
probabilities. Driver estimates are independent across the field: their winning
probabilities are not forced to sum to 100%. The background updater stores forecasts and schedules training as described below.

The original binary model and notebook outputs are superseded for this workflow;
the new commands do not load them. Current-season data may remain incomplete if
the source throttles synchronization; inspect `status` and resume `sync` before
using a forecast. Historical tests use corrected results available locally and
are backtests, not proof of what data was published at a historical instant.

## Run the website, API, and automatic updates

Install the updated dependencies and start the API from the repository root:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m f1_predictor serve
```

Open **http://127.0.0.1:8000** for the dashboard after building it with `launch`.
The interactive API is at **http://127.0.0.1:8000/docs**. The `serve` command uses
the existing frontend build; `launch` rebuilds it first. The CLI binds to your
computer's loopback address and runs one server
worker. Stop it with Ctrl+C. `serve --port 8001` changes the port;
`serve --no-updates` serves stored data without background downloads or training.

The background worker catches up on launch, checks daily at **06:00 Asia/Kolkata**,
and polls every 30 minutes during race weekends (first practice through 12 hours
after race start). When first-practice timing is unavailable, only the polling
window defaults to three days before the race; qualifying time is never invented.
Updates require the server and computer to remain running. A separate worker lock
prevents another server process from starting duplicate scheduled jobs.

A successful synchronization triggers training only when the actual model inputs
or completed-race labels have changed. Merely re-fetching identical data does not
retrain. Candidates are saved and checked before their active pointer is replaced;
failed training retains the existing model. A provider rate limit ends that update
and persists a one-hour cooldown, including across restarts. Partial or failed
updates retain stored forecasts and expose stale-data status.

After main qualifying is published, the updater saves a pre-race forecast with
its generation time, model version, training cutoff, and data freshness. Snapshots
are append-only. No snapshot can be written at or after race start. Results and
model replacements cannot rewrite a saved forecast. The history endpoint compares
the last saved forecast with actual results once available. Removed or rescheduled
events remain in history but are not matched to a replacement event's results.
If the application was off throughout the prediction window, history remains empty
for that race; it does not invent a retrospective pre-race forecast.

| Method | Endpoint | Purpose |
| --- | --- | --- |
| GET | `/api/health` | API health |
| GET | `/api/status` | Data freshness, missing results, updater status, last job |
| GET | `/api/races?season=2026` | Active season calendar |
| GET | `/api/races/next` | Next scheduled race, or null in the offseason |
| GET | `/api/races/2026/23/predictions` | Saved forecast or its pending/unavailable state |
| GET | `/api/history?limit=50` | Saved forecasts and outcomes |
| GET | `/api/model` | Active model metadata and retrospective evaluation |
| POST | `/api/refresh` | Queue an update and return HTTP 202 immediately |

Repeated refresh requests while an update is queued/running are deduplicated.
Refresh returns HTTP 503 if the worker is disabled/unavailable or a provider
cooldown is active. Prediction states include `awaiting_qualifying`,
`awaiting_update`, `model_unavailable`, `schedule_unconfirmed`, and `no_forecast`;
`ready` includes the saved forecast and whether it is frozen.

The existing SQLite database upgrades automatically from schema 1 to schema 2
without discarding historical data. Generated database/model files remain ignored
by Git. Accounts, public hosting, and a multi-worker deployment are outside this
local version.

## The Gridline dashboard

The responsive dashboard shows the selected race, a countdown, and session times
in your browser's timezone. It provides:

- A winner pick by P1 probability and three candidates by podium probability.
- A searchable driver table, sortable by winning or podium probability.
- Two-driver comparisons for the same race.
- Saved pre-race forecasts compared with actual results.
- A separate model page with holdout metrics and the qualifying-order baseline.
- Pending qualifying, missing forecasts, stale data, source cooldown, and connection
  states, plus a refresh button that queues background work.

The dashboard never fills missing forecasts with sample predictions. Frontend test
fixtures are used only in tests. Browser polling checks for new data every 30 seconds,
or every five seconds while an update is queued or running. Backend scheduling
continues while the website is closed, provided the local server remains running.

### Frontend development and checks

For development, run the API in one terminal and Vite in another:

```powershell
.\.venv\Scripts\python.exe -m f1_predictor serve
```

```powershell
cd frontend
npm.cmd ci
npm.cmd run dev
```

Open Vite's printed local URL. Its `/api` proxy targets `127.0.0.1:8000`, so no
separate CORS configuration is required. Run `npm.cmd ci` again after frontend
package or lockfile changes. Use `npm` instead of `npm.cmd` on Linux/macOS.

```powershell
cd frontend
npm.cmd run build
npm.cmd test
npm.cmd run test:e2e
```

The end-to-end command builds the website, starts a temporary read-only API on port
8765, and checks desktop and mobile behavior. On Windows it uses installed Google
Chrome. On Linux/macOS install Playwright's Chromium once with
`npx playwright install chromium`. Browser tests include a real local API/SQLite
check and isolated forecast fixtures for interaction tests. They do not contact F1
providers or write fake forecasts into the real database. Test screenshots are
written under ignored `.runtime/`.

The frontend build (`frontend/dist`), node modules, screenshots, SQLite database,
and model versions are generated locally and excluded from Git. Commit frontend
source and `package-lock.json`; a fresh checkout rebuilds its assets with `launch`.

### Stage 4 verification

- 44 Python regression tests pass, including dashboard/static-asset serving.
- 9 frontend interaction tests pass.
- 3 headless browser checks pass: real API/SQLite integration, forecast/history/
  comparison controls, and a mobile layout without page overflow.
- Production TypeScript/Vite build passes; npm reports zero known vulnerabilities.
- Saved forecast fixtures are kept separate from actual race/model data.

After committing and pushing this checkpoint on `update-model`, review the full
application and open one pull request into `main`. Do not commit generated runtime
or build artifacts.
