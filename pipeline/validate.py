"""Stage 3: check the cleaned tables before anything is built on them.

Reads   data/interim/sessions_clean.csv, laps_clean.csv
Writes  nothing

A FAIL means the data is broken, and the program stops with an error.
A WARN means something is worth knowing, but the data can still be used.
This stage never changes data. Fixing things is the job of the clean stage.

Run from the project folder:  python -m pipeline.validate
"""
from pathlib import Path

import pandas as pd

from pipeline import telemetry

DATA_DIR = Path("data/interim")

KNOWN_STATUSES = ["valid", "no_time", "pit_lap", "race_start", "partial_lap", "slow_lap"]

# The fastest and slowest a *valid* lap could believably be on any track I drive.
# My valid laps run from about 76 s (Laguna Seca) to 240 s (Le Mans).
LAP_TIME_MIN_S = 60
LAP_TIME_MAX_S = 300


def failure_checks(sessions, laps):
    """Problems that must stop the pipeline, as (description, how many) pairs."""
    valid = laps[laps["lap_status"] == "valid"]
    time_columns = ["lap_time_s", "sector1_s", "sector2_s", "sector3_s"]

    # how many lap rows each session has, to compare with the count ingest recorded
    rows_found = sessions["session_id"].map(laps["session_id"].value_counts()).fillna(0)

    # min_count=3 leaves the sum blank when a sector is missing, so those laps are skipped
    sector_sum = valid[["sector1_s", "sector2_s", "sector3_s"]].sum(axis=1, min_count=3)

    return [
        ("a table is empty", int(sessions.empty or laps.empty)),
        ("blank values in the sessions table", sessions.isna().sum().sum()),
        ("duplicate sessions", sessions["session_id"].duplicated().sum()),
        ("duplicate laps", laps.duplicated(["session_id", "lap_number"]).sum()),
        ("laps with no matching session", (~laps["session_id"].isin(sessions["session_id"])).sum()),
        ("sessions with lap rows lost or added", (rows_found != sessions["lap_count"]).sum()),
        ("zero or negative times", (laps[time_columns] <= 0).sum().sum()),
        ("unknown lap_status", (~laps["lap_status"].isin(KNOWN_STATUSES)).sum()),
        ("is_valid disagrees with lap_status", (laps["is_valid"] != (laps["lap_status"] == "valid")).sum()),
        # between() is False for a blank, so this also catches a valid lap with no time
        ("valid laps with a missing or implausible time",
         (~valid["lap_time_s"].between(LAP_TIME_MIN_S, LAP_TIME_MAX_S)).sum()),
        ("valid laps whose sectors do not add up to the lap time",
         ((sector_sum - valid["lap_time_s"]).abs() > 0.01).sum()),
        # limits of what is physically possible, not of what is normal
        ("top speed outside 0-400 km/h", (~laps["max_speed_kmh"].between(0, 400)).sum()),
        ("throttle outside 0-100 %", (~laps["avg_throttle_pct"].between(0, 100)).sum()),
        ("tyre remaining outside 0-100 %", (~laps["tyre_remaining_start_pct"].between(0, 100)).sum()),
        ("track temperature outside -10 to 70 C", (~laps["track_temp_c"].between(-10, 70)).sum()),
        ("negative fuel level", ((laps["fuel_start_l"] < 0) | (laps["fuel_end_l"] < 0)).sum()),
    ]


def warning_checks(sessions, laps):
    """Things to know about, as (description, how many) pairs."""
    valid = laps[laps["lap_status"] == "valid"]
    raw_files = len(list(telemetry.TELEMETRY_DIR.glob("*.duckdb")))
    valid_per_session = valid["session_id"].value_counts()

    return [
        # ingest skips a file it cannot read; this makes that visible
        ("raw files that did not become a session", max(raw_files - len(sessions), 0)),
        ("valid laps missing a sector time",
         valid[["sector1_s", "sector2_s", "sector3_s"]].isna().any(axis=1).sum()),
        ("sessions with only one valid lap (no consistency figure possible)",
         (valid_per_session == 1).sum()),
    ]


def main():
    sessions = pd.read_csv(DATA_DIR / "sessions_clean.csv")
    laps = pd.read_csv(DATA_DIR / "laps_clean.csv")

    print(f"validate: {len(sessions)} sessions, {len(laps)} laps, {int(laps['is_valid'].sum())} valid")

    # run every check before stopping, so one run shows every problem
    failed = 0
    for description, count in failure_checks(sessions, laps):
        result = "PASS" if count == 0 else "FAIL"
        print(f"  {result}  {description}: {count}")
        if count > 0:
            failed += 1

    for description, count in warning_checks(sessions, laps):
        if count > 0:
            print(f"  WARN  {description}: {count}")

    if failed:
        # SystemExit ends the program with an error, so later stages do not run
        raise SystemExit(f"validate: {failed} check(s) FAILED, fix the data before using it")
    print("validate: all checks passed")


if __name__ == "__main__":
    main()
