# LMU Sim Racing Telemetry: a Business Intelligence project

Turns telemetry from my own Le Mans Ultimate sim racing sessions into clean
tables, SQL analysis and a Tableau Public dashboard.

## Status: in progress

| Stage | State |
|---|---|
| Reading the raw telemetry files | Working |
| Cleaning and validation | Working |
| CSV export | Working |
| SQL analysis | In progress |
| Tableau dashboard | Not started |
| Data catalog and documentation | Not started |

This project was first planned around Power BI. No Power BI report was built;
it moved to Tableau to focus on SQL and Tableau skills.

## Running the pipeline

From the project folder, with Python and the `duckdb` and `pandas` packages
installed:

```
python run_pipeline.py
```

It reads the game's telemetry folder (set `TELEMETRY_DIR` in
`pipeline/telemetry.py`) and never changes those files. The raw files are not
in this repo, so the finished tables in `data/processed/` are included.

| Stage | What it does |
|---|---|
| `ingest` | Reads every raw file into one row per session and per lap |
| `clean` | Blanks impossible values, works out sector times, labels every lap |
| `validate` | Checks the result and stops the pipeline if the data is broken |
| `export` | Writes `tracks.csv`, `sessions.csv` and `laps.csv` |

Laps are labelled, not deleted. `lap_status` is `valid`, `no_time`, `pit_lap`,
`race_start`, `partial_lap` or `slow_lap`.

## Running the SQL

```
python run_sql.py
```

Each file in `sql/` states its business question in a comment at the top. The
script loads the three tables into DuckDB, runs every query and saves each
result to `data/tableau/`.

## What is in the repo

| Path | Contents |
|---|---|
| `run_pipeline.py` | Runs the four pipeline stages in order |
| `pipeline/` | One file per stage |
| `data/processed/` | The final tables, used by SQL and Tableau |
| `run_sql.py` | Runs every query in `sql/` |
| `sql/` | The analysis queries |
| `data/tableau/` | One CSV per query result, for Tableau |
| `data/` (Parquet files) | Tables from an earlier extraction, to be removed |
| `archive/streamlit_app/` | The first version, a lap-comparison app (reference only, does not run from here) |
| `archive/modeling/` | An earlier lap-time modeling exploration: feature extraction and notebooks (reference only) |

## Notes on the telemetry format

Each channel is its own DuckDB table. Fixed-rate channels (Ground Speed,
Throttle Pos, etc.; see the `channelsList` table for each one's rate) store
a bare `value` per row with no timestamp column, so row `i`'s session time is
`t0 + i / frequency`. Event-driven channels (Gear, Lap, sector and lap times,
flags) store `(ts, value)` rows only when the value changes.

Two format quirks the code works around:

- `Lap Dist` resets to 0 every lap, which makes it unreliable at lap
  boundaries. Lap length is measured from the never-resetting `Total Dist`
  channel instead: its value at the end of the lap minus its value at the start.
- `Last Sector1` and `Last Sector2` are cumulative split times from the lap
  start, not sector durations, so sectors 2 and 3 are found by subtraction.
