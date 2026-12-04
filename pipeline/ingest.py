"""Stage 1: turn every raw telemetry file into rows of two plain tables.

  data/interim/sessions_raw.csv   one row per recording
  data/interim/laps_raw.csv       one row per finished lap

Values are kept as the game recorded them, including zeros and odd numbers.
Deciding what is wrong or unusable is the job of the clean stage.

Run from the project folder:  python -m pipeline.ingest
"""
from pathlib import Path

import pandas as pd

from pipeline import telemetry

OUT_DIR = Path("data/interim")

# The lap time is logged at (almost) the same instant the lap counter changes.
SAME_MOMENT_S = 0.15


def value_logged_at(events, moment):
    """The value an event channel logged at this moment, or None if it logged nothing."""
    close = events[(events["ts"] - moment).abs() <= SAME_MOMENT_S]
    if close.empty:
        return None
    return close["value"].iloc[0]


def rows_in_lap(channel_df, rate, recording_start, lap_start, lap_end):
    """Slice a fixed-rate channel to one lap.

    These channels have no timestamps, but row i happened at
    recording_start + i / rate. Turning that around gives the row numbers.
    """
    first = round((lap_start - recording_start) * rate)
    last = round((lap_end - recording_start) * rate)
    return channel_df.iloc[first:last]


def states_during_lap(events, lap_start, lap_end):
    """Every value an event channel held during the lap.

    That includes the value set *before* the lap began, because an event
    channel stays at its last value until it changes.
    """
    held_at_start = events[events["ts"] <= lap_start].tail(1)
    changed_in_lap = events[(events["ts"] > lap_start) & (events["ts"] < lap_end)]
    return pd.concat([held_at_start, changed_in_lap])["value"]


def ingest_file(path):
    """Return (session_row, lap_rows) for one recording."""
    con = telemetry.open_file(path)
    try:
        meta = telemetry.read_metadata(con)
        rates = telemetry.read_rates(con)

        # GPS Time holds the session clock, so its first value is when recording began.
        gps_time = telemetry.read_fixed(con, "GPS Time")["value"]
        recording_start = gps_time.iloc[0]

        fixed = {}
        for name in ["Ground Speed", "Throttle Pos", "Total Dist", "Fuel Level", "Tyres Wear", "Track Temperature"]:
            fixed[name] = telemetry.read_fixed(con, name)

        lap_changes = telemetry.read_events(con, "Lap")
        lap_times = telemetry.read_events(con, "Lap Time")
        split1 = telemetry.read_events(con, "Last Sector1")
        split2 = telemetry.read_events(con, "Last Sector2")
        pits = telemetry.read_events(con, "In Pits")
        impacts = telemetry.read_events(con, "LastImpactMagnitude")
    finally:
        con.close()

    session_id = path.stem  # the file name is unique per recording

    lap_rows = []
    # A lap runs from one change of the lap counter to the next. The lap still
    # in progress when recording stopped has no end, so it gets no row.
    for i in range(len(lap_changes) - 1):
        lap_start = lap_changes["ts"].iloc[i]
        lap_end = lap_changes["ts"].iloc[i + 1]

        # one-lap slice of each fixed-rate channel
        lap = {}
        for name, channel_df in fixed.items():
            lap[name] = rows_in_lap(channel_df, rates[name], recording_start, lap_start, lap_end)

        distance = lap["Total Dist"]["value"]
        fuel = lap["Fuel Level"]["value"]

        lap_rows.append({
            "session_id": session_id,
            "lap_number": int(lap_changes["value"].iloc[i]),
            # the game reports these at the moment the lap ends
            "lap_time_s": value_logged_at(lap_times, lap_end),
            "split1_s": value_logged_at(split1, lap_end),
            "split2_s": value_logged_at(split2, lap_end),
            # Total Dist never resets, so end minus start is this lap's length
            "distance_m": distance.iloc[-1] - distance.iloc[0],
            "max_speed_kmh": lap["Ground Speed"]["value"].max(),
            "avg_throttle_pct": lap["Throttle Pos"]["value"].mean(),
            "fuel_start_l": fuel.iloc[0],
            "fuel_end_l": fuel.iloc[-1],
            # four value columns, one per tyre; average the first reading of the lap.
            # The game calls it "Tyres Wear", but 100 is a new tyre and it falls
            # as you drive, so it is the amount remaining.
            "tyre_remaining_start_pct": lap["Tyres Wear"].iloc[0].mean(),
            "track_temp_c": lap["Track Temperature"]["value"].mean(),
            "touched_pits": int((states_during_lap(pits, lap_start, lap_end) > 0).any()),
            "impact_count": int(((impacts["ts"] >= lap_start) & (impacts["ts"] < lap_end) & impacts["value"]).sum()),
        })

    session_row = {
        "session_id": session_id,
        # the game writes 2026-08-15T02_43_17Z because file names cannot hold colons
        "recorded_at_utc": meta["RecordingTime"].replace("_", ":"),
        "track": meta["TrackName"],
        "layout": meta["TrackLayout"],
        "session_type": meta["SessionType"],
        "car": meta["CarName"],
        "car_class": meta["CarClass"],
        "weather": meta["WeatherConditions"],
        "recording_minutes": len(gps_time) / rates["GPS Time"] / 60,
        "lap_count": len(lap_rows),
        # DriverName is deliberately not read: these tables may be published
    }
    return session_row, lap_rows


def main():
    paths = sorted(telemetry.TELEMETRY_DIR.glob("*.duckdb"))
    if not paths:
        raise SystemExit(f"No telemetry files found in {telemetry.TELEMETRY_DIR}")

    sessions, laps, failed = [], [], []
    for path in paths:
        try:
            session_row, lap_rows = ingest_file(path)
        except Exception as error:
            # one unreadable file should not stop the run, but it must be reported
            failed.append((path.name, error))
            continue
        sessions.append(session_row)
        laps.extend(lap_rows)

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(sessions).to_csv(OUT_DIR / "sessions_raw.csv", index=False)
    pd.DataFrame(laps).to_csv(OUT_DIR / "laps_raw.csv", index=False)

    print(f"ingest: {len(paths)} files, {len(sessions)} sessions, {len(laps)} laps, {len(failed)} failed")
    for name, error in failed:
        print(f"  FAILED {name}: {error!r}")


if __name__ == "__main__":
    main()
