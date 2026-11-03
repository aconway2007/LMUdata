# LMU Telemetry Analyzer

Local tool for analyzing Le Mans Ultimate session telemetry: per-lap
speed/throttle/brake/steering traces, lap/sector times, two-lap overlay
comparison with a delta-time graph, and simple threshold-based flags
(late/early braking, throttle lift-and-coast, sudden inputs).

Reads the game's own `.duckdb` telemetry files directly — no upload, no
cloud service. Everything runs on your machine.

## Setup

```bash
pip install -r requirements.txt
```

## Run

```bash
python -m streamlit run run_app.py
```

Then open the URL Streamlit prints (usually http://localhost:8501).

The sidebar defaults to your LMU telemetry folder
(`...\Le Mans Ultimate\UserData\Telemetry`) if found at the standard Steam
install location; otherwise paste your own path.

## Build the modeling dataset

```bash
python build_dataset.py
```

Writes `data/laps.parquet` (one row per lap, ~65 features, nothing filtered
out), `data/sessions.parquet`, and `data/data_dictionary.csv`. Takes about 30s
for ~300 sessions.

## Project layout

- `lmu_analyzer/telemetry_io.py` — session discovery + raw DuckDB channel reading
- `lmu_analyzer/laps.py` — reconstructs the time axis, builds per-sample and
  per-lap dataframes (lap/sector times pulled from the game's event channels)
- `lmu_analyzer/heuristics.py` — braking-point, lift-and-coast, and
  sudden-input flags between two laps
- `lmu_analyzer/app.py` — the Streamlit UI
- `run_app.py` — entry point (run this, not `app.py` directly, so the
  package imports resolve)

## Notes on the telemetry format

Each channel is its own DuckDB table. Fixed-rate channels (Ground Speed,
Throttle Pos, etc. — see the `channelsList` table for each one's Hz) store
a bare `value` per row with no timestamp column; row `i`'s session time is
`t0 + i / frequency`. Event-driven channels (Gear, Lap, sector/lap times,
flags) store explicit `(ts, value)` rows only when the value changes.

Two format quirks this code works around:
- `Lap Dist` resets to 0 every lap, so interpolating it directly across a
  lap boundary corrupts the last ~0.1s of samples. This code interpolates
  the never-resetting `Total Dist` channel instead and derives a clean
  per-lap distance by subtracting each lap's starting offset.
- `Last Sector1` / `Last Sector2` are cumulative split times from the lap
  start, not per-sector durations — sector 2/3 durations are derived by
  differencing.

## What's not built (yet)

Global/leaderboard comparison (Phase 2) was scoped out for now — no LMU
leaderboard site (LapLegends, TrackTitan, LMU-Stats, MyLMU) exposes a
public API, only LMU Trace does real telemetry-level ghost comparison and
it requires uploading your data to their cloud service. If you want a
"gap to best known time" view later, the simplest path is a manual-entry
field where you paste in a time/splits you looked up yourself.
