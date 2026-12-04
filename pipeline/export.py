"""Stage 4: write the final tables that SQL and Tableau will use.

Reads   data/interim/sessions_clean.csv, laps_clean.csv
Writes  data/processed/tracks.csv    one row per track layout
        data/processed/sessions.csv  one row per recording
        data/processed/laps.csv      one row per lap

The tables link to each other:  laps -> sessions (session_id) -> tracks (track_id)

Run from the project folder:  python -m pipeline.export
"""
from pathlib import Path

import pandas as pd

IN_DIR = Path("data/interim")
OUT_DIR = Path("data/processed")

# Columns are listed by name so that only these are ever published. A new column
# added upstream stays private until it is added here on purpose.
SESSION_COLUMNS = [
    "session_id", "track_id", "recorded_at_utc", "session_type", "car", "car_class",
    "weather", "recording_minutes", "lap_count",
]
LAP_COLUMNS = [
    "session_id", "lap_number", "lap_status", "is_valid",
    "lap_time_s", "sector1_s", "sector2_s", "sector3_s",
    "distance_m", "max_speed_kmh", "avg_throttle_pct",
    "fuel_start_l", "fuel_end_l", "fuel_used_l",
    "tyre_remaining_start_pct", "track_temp_c", "touched_pits", "impact_count",
]


def build_tracks(sessions):
    """One row per layout, with a short number to join on."""
    tracks = sessions[["track", "layout"]].drop_duplicates()
    tracks = tracks.sort_values("layout").reset_index(drop=True)
    tracks.insert(0, "track_id", range(1, len(tracks) + 1))
    return tracks


def build_sessions(sessions, tracks):
    """Swap the track and layout names for track_id, so each name is stored once."""
    sessions = sessions.merge(tracks, on=["track", "layout"], how="left")
    # plain "YYYY-MM-DD HH:MM:SS" is read as a date by Tableau and SQL databases alike
    recorded = pd.to_datetime(sessions["recorded_at_utc"], utc=True)
    sessions["recorded_at_utc"] = recorded.dt.strftime("%Y-%m-%d %H:%M:%S")
    return sessions[SESSION_COLUMNS].sort_values("recorded_at_utc")


def build_laps(laps):
    return laps[LAP_COLUMNS].sort_values(["session_id", "lap_number"])


def main():
    clean_sessions = pd.read_csv(IN_DIR / "sessions_clean.csv")
    clean_laps = pd.read_csv(IN_DIR / "laps_clean.csv")

    tracks = build_tracks(clean_sessions)
    tables = {
        "tracks": tracks,
        "sessions": build_sessions(clean_sessions, tracks),
        "laps": build_laps(clean_laps),
    }

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    for name, table in tables.items():
        table.to_csv(OUT_DIR / f"{name}.csv", index=False)
        print(f"export: {name}.csv, {len(table)} rows")


if __name__ == "__main__":
    main()
