"""Discovery and low-level reading of Le Mans Ultimate .duckdb telemetry files.

Each session file has one DuckDB table per channel. Fixed-rate channels
(catalogued in `channelsList`, e.g. 100Hz "Ground Speed") store a bare
`value` per row; the row's session time is `t0 + row_index / frequency`,
where t0 is the first value of the "GPS Time" channel. Event-driven
channels (catalogued in `eventsList`, e.g. "Gear", "Lap") store explicit
`(ts, value[, value2, value3, value4])` rows only when the value changes.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import duckdb
import pandas as pd

DEFAULT_TELEMETRY_DIR = Path(
    r"D:\SteamLibrary\steamapps\common\Le Mans Ultimate\UserData\Telemetry"
)

SESSION_TYPE_NAMES = {"P": "Practice", "Q": "Qualifying", "R": "Race"}

_FILENAME_RE = re.compile(
    r"^(?P<track>.+)_(?P<session_type>[PQR])_(?P<timestamp>[\d\-T_]+Z)\.duckdb$"
)


@dataclass
class SessionFile:
    path: Path
    track: str
    session_type: str  # P / Q / R
    timestamp: str

    @property
    def session_type_name(self) -> str:
        return SESSION_TYPE_NAMES.get(self.session_type, self.session_type)

    @property
    def label(self) -> str:
        ts = self.timestamp.replace("_", ":").rstrip("Z")
        return f"{self.track} — {self.session_type_name} — {ts}"


def find_telemetry_dir() -> Path | None:
    """Return the LMU telemetry directory if it exists at the known default location."""
    if DEFAULT_TELEMETRY_DIR.is_dir():
        return DEFAULT_TELEMETRY_DIR
    return None


def list_sessions(telemetry_dir: Path) -> list[SessionFile]:
    """List all .duckdb session files in a telemetry directory, newest first."""
    sessions = []
    for p in sorted(telemetry_dir.glob("*.duckdb"), key=lambda f: f.stat().st_mtime, reverse=True):
        m = _FILENAME_RE.match(p.name)
        if not m:
            continue
        sessions.append(
            SessionFile(
                path=p,
                track=m.group("track"),
                session_type=m.group("session_type"),
                timestamp=m.group("timestamp"),
            )
        )
    return sessions


def open_session(path: Path) -> duckdb.DuckDBPyConnection:
    return duckdb.connect(str(path), read_only=True)


def read_metadata(con: duckdb.DuckDBPyConnection) -> dict:
    rows = con.execute("SELECT key, value FROM metadata").fetchall()
    return dict(rows)


def read_channels_list(con: duckdb.DuckDBPyConnection) -> pd.DataFrame:
    """channelName -> frequency (Hz), unit for every fixed-rate channel."""
    return con.execute("SELECT * FROM channelsList").fetchdf()


def table_exists(con: duckdb.DuckDBPyConnection, name: str) -> bool:
    row = con.execute(
        "SELECT count(*) FROM information_schema.tables WHERE table_name = ?", [name]
    ).fetchone()
    return bool(row and row[0])


def read_fixed_rate_channel(con: duckdb.DuckDBPyConnection, name: str, value_col: str = "value"):
    """Return the raw `value` array for a fixed-rate channel table, in row order."""
    return con.execute(f'SELECT "{value_col}" FROM "{name}"').fetchdf()[value_col].to_numpy()


def read_event_channel(con: duckdb.DuckDBPyConnection, name: str) -> pd.DataFrame:
    """Return the (ts, value, ...) rows for an event-driven channel table."""
    return con.execute(f'SELECT * FROM "{name}" ORDER BY ts').fetchdf()
