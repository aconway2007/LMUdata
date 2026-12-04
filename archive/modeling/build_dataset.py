"""Build lap- and session-level Parquet tables from every LMU telemetry session.

    python build_dataset.py [--telemetry-dir PATH] [--out data]

Outputs (in --out):
  laps.parquet            one row per lap, all laps kept; filtering is left to analysis
  sessions.parquet        one row per recording
  data_dictionary.csv     column descriptions for laps.parquet
  build_failures.csv      files that could not be processed (if any)
"""
from __future__ import annotations

import argparse
import time
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd

from lmu_analyzer import telemetry_io as tio
from lmu_analyzer.features import COLUMNS, ChannelReader, lap_features, setup_summary
from lmu_analyzer.laps import load_session

ID_COLS = ["session_id", "track", "layout", "session_type", "car", "car_class", "weather", "recorded_at_utc"]


def process_session(sf: tio.SessionFile) -> tuple[pd.DataFrame, dict]:
    s = load_session(sf.path)
    meta = s.metadata
    session_id = sf.path.stem

    reader = ChannelReader(sf.path, t0=float(s.samples["t"].iloc[0]))
    try:
        feats = lap_features(reader, s.laps, s.samples) if len(s.laps) else pd.DataFrame()
    finally:
        reader.close()

    recorded_at = pd.to_datetime(meta.get("RecordingTime", "").replace("_", ":"), utc=True, errors="coerce")
    clock = pd.to_timedelta(meta.get("SessionTime", "")) if meta.get("SessionTime") else pd.NaT
    t_first = float(s.samples["t"].iloc[0])

    laps = s.laps.reset_index(drop=True).copy()
    laps["lap_index"] = np.arange(len(laps))
    if "lap_number" in feats:
        laps = laps.merge(feats, on="lap_number", how="left")
    laps["valid_time"] = laps.pop("valid")
    start_clock_h = clock.total_seconds() / 3600 if pd.notna(clock) else np.nan
    laps["clock_hour"] = (start_clock_h + (laps["start_ts"] - t_first) / 3600) % 24

    ctx = {
        "session_id": session_id,
        "track": meta.get("TrackName"),
        "layout": meta.get("TrackLayout"),
        "session_type": sf.session_type_name,
        "car": meta.get("CarName"),
        "car_class": meta.get("CarClass"),
        "weather": meta.get("WeatherConditions"),
        "recorded_at_utc": recorded_at,
    }
    for k, v in ctx.items():
        laps[k] = v

    session_row = {
        **ctx,
        "driver": meta.get("DriverName"),
        "file_mb": round(sf.path.stat().st_size / 1e6, 1),
        "recording_minutes": round((s.samples["t"].iloc[-1] - t_first) / 60, 1),
        "n_laps": len(laps),
        "n_valid_laps": int(laps["valid_time"].sum()) if len(laps) else 0,
        **setup_summary(meta),
    }
    return laps, session_row


def write_parquet(df: pd.DataFrame, path: Path):
    con = duckdb.connect()
    con.register("df", df)
    con.execute(f"COPY df TO '{path.as_posix()}' (FORMAT PARQUET)")
    con.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--telemetry-dir", type=Path, default=tio.DEFAULT_TELEMETRY_DIR)
    ap.add_argument("--out", type=Path, default=Path("data"))
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)

    sessions = tio.list_sessions(args.telemetry_dir)
    lap_frames, session_rows, failures = [], [], []
    t_start = time.time()
    for n, sf in enumerate(sessions, 1):
        try:
            laps, row = process_session(sf)
            session_rows.append(row)
            if len(laps):
                lap_frames.append(laps)
        except Exception as e:
            failures.append({"file": sf.path.name, "error": repr(e)[:200]})
        if n % 25 == 0 or n == len(sessions):
            print(f"  {n}/{len(sessions)} sessions ({time.time() - t_start:.0f}s)")

    laps = pd.concat(lap_frames, ignore_index=True)

    valid = laps[laps["valid_time"]]
    median_dist = valid.groupby("layout")["lap_distance_m"].median()
    laps["distance_ratio"] = laps["lap_distance_m"] / laps["layout"].map(median_dist)

    front = ID_COLS + [c for c in ("lap_number", "lap_index", "start_ts", "end_ts", "lap_time", "sector1", "sector2", "sector3", "valid_time", "clock_hour") if c in laps]
    laps = laps[front + [c for c in laps.columns if c not in front]]

    write_parquet(laps, args.out / "laps.parquet")
    write_parquet(pd.DataFrame(session_rows), args.out / "sessions.parquet")
    desc = pd.DataFrame({"column": laps.columns, "description": [COLUMNS.get(c, "") for c in laps.columns]})
    desc.to_csv(args.out / "data_dictionary.csv", index=False)
    failures_path = args.out / "build_failures.csv"
    failures_path.unlink(missing_ok=True)
    if failures:
        pd.DataFrame(failures).to_csv(failures_path, index=False)

    print(f"\nlaps.parquet: {len(laps)} rows x {laps.shape[1]} cols | valid timed laps: {int(laps['valid_time'].sum())}")
    print(f"sessions.parquet: {len(session_rows)} rows | failures: {len(failures)}")
    print(f"done in {time.time() - t_start:.0f}s -> {args.out.resolve()}")


if __name__ == "__main__":
    main()
