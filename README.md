# Formula 1 Podium Predictor

An F1 machine-learning project being upgraded from CSV-backed notebooks to an
updated data pipeline, one winner/podium model, a FastAPI backend, and a website.

**Current checkpoint: stage 2, the data pipeline and four-class model.** The new package imports the
existing data into SQLite and updates it through FastF1/Jolpica. Model training is implemented. Automatic scheduling, FastAPI, and the React
dashboard are the next commit-sized stages. See [the implementation stages](docs/IMPLEMENTATION.md).

## Setup

Python 3.12 is the tested version. Run these commands from this repository's root
in PowerShell; no environment activation is required:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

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
1995 import to compare all three planned training windows.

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

**Updates are manual in stage 1.** Daily and race-weekend scheduling will be
connected to the application in stage 3. The source may publish results late;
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
src/f1_predictor/   Package, CLI, data types, CSV migration, provider, SQLite, sync
tests/            Offline regression tests
docs/             Implementation stages and commit checkpoints
Datasets/         Existing CSV bootstrap source
.runtime/         Generated local data (ignored)
```

The original notebooks, Parquet files, and binary podium model are legacy research
artifacts while their reusable equivalents are introduced. Their old reported
metrics do not describe the forthcoming four-class model.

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
probabilities are not forced to sum to 100%. Archived forecast storage and scheduled
training arrive in stage 3.

The original binary model and notebook outputs are superseded for this workflow;
the new commands do not load them. Current-season data may remain incomplete if
the source throttles synchronization; inspect `status` and resume `sync` before
using a forecast. Historical tests use corrected results available locally and
are backtests, not proof of what data was published at a historical instant.
