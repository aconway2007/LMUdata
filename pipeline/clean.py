"""Stage 2: fix types and impossible values, and label every lap.

Reads   data/interim/sessions_raw.csv, laps_raw.csv
Writes  data/interim/sessions_clean.csv, laps_clean.csv

No lap is deleted. Each gets a lap_status, so a query can keep only 'valid'
laps and can also count how many laps were not valid, and why.

Run from the project folder:  python -m pipeline.clean
"""
from pathlib import Path

import pandas as pd

DATA_DIR = Path("data/interim")

# A lap whose length differs more than this from the layout's normal lap is not a full lap.
DISTANCE_TOLERANCE = 0.02

# A lap this much slower than the session's median is not representative.
# 3% is about 3 seconds at Daytona, more than my usual small mistake costs there.
SLOW_LAP_LIMIT = 1.03

# Backup rule: this much slower than the usual lap for the same layout and car class.
# A session with one timed lap is its own median, so the 3% rule can never catch it.
# Looser than 3% because it compares across days and conditions.
CLASS_SLOW_LAP_LIMIT = 1.10


def clean_sessions(sessions):
    sessions = sessions.copy()
    sessions["recorded_at_utc"] = pd.to_datetime(sessions["recorded_at_utc"], utc=True)
    # the game writes "Qualify"; use the normal word
    sessions["session_type"] = sessions["session_type"].replace({"Qualify": "Qualifying"})
    sessions["recording_minutes"] = sessions["recording_minutes"].round(1)
    return sessions


def add_sector_times(laps):
    """Turn the game's split times into three sector times."""
    # The game uses 0 for "not timed". Blank these *before* subtracting, or a
    # zero split would produce a sector that looks believable but is wrong.
    for column in ["lap_time_s", "split1_s", "split2_s"]:
        laps[column] = laps[column].where(laps[column] > 0)

    laps["sector1_s"] = laps["split1_s"]
    laps["sector2_s"] = laps["split2_s"] - laps["split1_s"]
    laps["sector3_s"] = laps["lap_time_s"] - laps["split2_s"]

    # a sector cannot take zero or negative time
    for column in ["sector1_s", "sector2_s", "sector3_s"]:
        laps[column] = laps[column].where(laps[column] > 0)

    return laps.drop(columns=["split1_s", "split2_s"])


def label_laps(laps, sessions):
    """Give each lap a lap_status. The first rule that applies wins."""
    # the rules need to know each lap's session type, track layout and car class
    session_info = sessions[["session_id", "session_type", "layout", "car_class"]]
    laps = laps.merge(session_info, on="session_id", how="left")
    laps["lap_status"] = "valid"

    def label(rule_applies, name):
        # only laps still marked valid can receive a label, so order matters
        laps.loc[rule_applies & (laps["lap_status"] == "valid"), "lap_status"] = name

    label(laps["lap_time_s"].isna(), "no_time")
    label(laps["touched_pits"] == 1, "pit_lap")
    label((laps["session_type"] == "Race") & (laps["lap_number"] == 0), "race_start")

    # "Normal length" is the median of the still-valid laps on the same layout.
    still_valid = laps[laps["lap_status"] == "valid"]
    normal_distance = still_valid.groupby("layout")["distance_m"].median()
    difference = (laps["distance_m"] / laps["layout"].map(normal_distance) - 1).abs()
    label(difference > DISTANCE_TOLERANCE, "partial_lap")

    # Compare each lap with the median of its own session, because pace depends
    # on track, car and conditions. The median ignores a few very slow laps.
    still_valid = laps[laps["lap_status"] == "valid"]
    session_median = still_valid.groupby("session_id")["lap_time_s"].median()
    label(laps["lap_time_s"] > laps["session_id"].map(session_median) * SLOW_LAP_LIMIT, "slow_lap")

    # Backup rule: compare with every valid lap on the same layout in the same car class.
    # transform gives each lap its group's median, lined up row by row.
    still_valid = laps[laps["lap_status"] == "valid"]
    class_median = still_valid.groupby(["layout", "car_class"])["lap_time_s"].transform("median")
    label(laps["lap_time_s"] > class_median.reindex(laps.index) * CLASS_SLOW_LAP_LIMIT, "slow_lap")

    # these belong to the sessions table, so do not store them twice
    return laps.drop(columns=["session_type", "layout", "car_class"])


def clean_laps(laps, sessions):
    laps = add_sector_times(laps.copy())
    laps = label_laps(laps, sessions)

    laps["fuel_used_l"] = laps["fuel_start_l"] - laps["fuel_end_l"]  # negative means refuelled
    laps["is_valid"] = (laps["lap_status"] == "valid").astype(int)  # 1/0 works in any SQL database

    # three decimals is the precision lap times are normally quoted in
    return laps.round(3)


def main():
    sessions = clean_sessions(pd.read_csv(DATA_DIR / "sessions_raw.csv"))
    laps = clean_laps(pd.read_csv(DATA_DIR / "laps_raw.csv"), sessions)

    sessions.to_csv(DATA_DIR / "sessions_clean.csv", index=False)
    laps.to_csv(DATA_DIR / "laps_clean.csv", index=False)

    print(f"clean: {len(sessions)} sessions, {len(laps)} laps")
    print(laps["lap_status"].value_counts().to_string())


if __name__ == "__main__":
    main()
