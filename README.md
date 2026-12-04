# LMU Sim Racing Telemetry: a Business Intelligence project

Turns telemetry from my own Le Mans Ultimate sim racing sessions into clean
tables, SQL analysis and a Tableau Public dashboard.

## Status: in progress

| Stage | State |
|---|---|
| Reading the raw telemetry files | Working |
| Cleaning and validation | Working |
| CSV export | Not started |
| SQL analysis | Not started |
| Tableau dashboard | Not started |
| Data catalog and documentation | Not started |

This project was first planned around Power BI. No Power BI report was built;
it moved to Tableau to focus on SQL and Tableau skills.

## What is in the repo

| Path | Contents |
|---|---|
| `pipeline/` | Data pipeline. `python -m pipeline.ingest` turns raw files into lap and session tables; `python -m pipeline.clean` then fixes values and labels every lap; `python -m pipeline.validate` checks the result and stops with an error if it is broken |
| `data/` | Lap and session tables from an earlier extraction (Parquet) |
| `archive/streamlit_app/` | The first version, a lap-comparison app (reference only, does not run from here) |
| `archive/modeling/` | An earlier lap-time modeling exploration: feature extraction and notebooks (reference only) |

## Notes on the telemetry format

Each channel is its own DuckDB table. Fixed-rate channels (Ground Speed,
Throttle Pos, etc.; see the `channelsList` table for each one's rate) store
a bare `value` per row with no timestamp column, so row `i`'s session time is
`t0 + i / frequency`. Event-driven channels (Gear, Lap, sector and lap times,
flags) store `(ts, value)` rows only when the value changes.

Two format quirks the code works around:

- `Lap Dist` resets to 0 every lap, so interpolating it across a lap boundary
  corrupts the samples around the reset. The code interpolates the
  never-resetting `Total Dist` channel and subtracts each lap's starting value.
- `Last Sector1` and `Last Sector2` are cumulative split times from the lap
  start, not sector durations, so sectors 2 and 3 are found by subtraction.
