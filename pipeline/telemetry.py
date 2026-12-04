"""Read one raw LMU telemetry file. Nothing here ever writes to the raw file.

The file has one table per channel, stored in two ways:
  - fixed-rate channels (speed, fuel, ...): only value columns, no timestamps
  - event channels (lap number, pit state, ...): (ts, value), one row per change
"""
from pathlib import Path

import duckdb

TELEMETRY_DIR = Path(r"D:\SteamLibrary\steamapps\common\Le Mans Ultimate\UserData\Telemetry")


def open_file(path):
    # read_only so the pipeline can never change the original recording
    return duckdb.connect(str(path), read_only=True)


def read_metadata(con):
    """Session facts (track, car, weather...) as a dictionary."""
    return dict(con.execute("SELECT key, value FROM metadata").fetchall())


def read_rates(con):
    """How many rows per second each fixed-rate channel records."""
    return dict(con.execute("SELECT channelName, frequency FROM channelsList").fetchall())


def read_fixed(con, channel):
    """All rows of a fixed-rate channel, in recording order."""
    return con.execute(f'SELECT * FROM "{channel}"').df()


def read_events(con, channel):
    """All changes of an event channel, oldest first."""
    return con.execute(f'SELECT * FROM "{channel}" ORDER BY ts').df()
