"""Turn a raw LMU telemetry session into clean per-sample and per-lap dataframes.

Two outputs:
  - `SessionData.samples`: one row per high-rate sample (t, lap, lap_dist,
    speed_kph, throttle_pct, brake_pct, steering_pct, gear, rpm), built by
    reconstructing each channel's own time axis and interpolating everything
    onto a shared reference grid (the fastest core channel, normally 100Hz).
  - `SessionData.laps`: one row per completed lap (lap_number, lap_time,
    sector1/2/3, valid), built by matching "Lap" transition events against
    the "Lap Time" / "Last Sector1" / "Last Sector2" event channels on
    timestamp (these fire within the same sample tick when a lap completes).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

from . import telemetry_io as tio

# LMU channel name -> column name in the samples dataframe.
CORE_CHANNELS = {
    "Ground Speed": "speed_kph",
    "Throttle Pos": "throttle_pct",
    "Brake Pos": "brake_pct",
    "Steering Pos": "steering_pct",
    "Engine RPM": "rpm",
}
DIST_CHANNEL = "Total Dist"  # cumulative, never resets - safe to interpolate across lap boundaries
EVENT_TOLERANCE_S = 0.15  # matching window for lap/sector completion events


@dataclass
class SessionData:
    path: Path
    metadata: dict
    samples: pd.DataFrame
    laps: pd.DataFrame

    @property
    def track(self) -> str:
        return self.metadata.get("TrackName", "Unknown Track")

    @property
    def car(self) -> str:
        return self.metadata.get("CarName", "Unknown Car")

    @property
    def driver(self) -> str:
        return self.metadata.get("DriverName", "Unknown Driver")


def _asof_ffill(t_ref: np.ndarray, events: pd.DataFrame, value_col: str = "value"):
    """Forward-fill an event channel's value onto a reference time array."""
    if events.empty:
        return np.full(len(t_ref), np.nan)
    ref = pd.DataFrame({"t": t_ref}).sort_values("t")
    ev = events[["ts", value_col]].sort_values("ts").rename(columns={"ts": "t"})
    merged = pd.merge_asof(ref, ev, on="t", direction="backward")
    return merged[value_col].to_numpy()


def load_session(path: Path) -> SessionData:
    con = tio.open_session(path)
    try:
        metadata = tio.read_metadata(con)
        freq_df = tio.read_channels_list(con)
        freq_map = dict(zip(freq_df["channelName"], freq_df["frequency"]))

        if not tio.table_exists(con, "GPS Time"):
            raise ValueError(f"{path.name}: missing GPS Time channel, cannot build time axis")
        gps_time = tio.read_fixed_rate_channel(con, "GPS Time")
        t0 = float(gps_time[0])

        # Reference grid = the fastest available core channel (normally Ground Speed @ 100Hz).
        available_core = [c for c in CORE_CHANNELS if tio.table_exists(con, c) and c in freq_map]
        if not available_core:
            raise ValueError(f"{path.name}: none of the core channels are present")
        ref_channel = max(available_core, key=lambda c: freq_map[c])
        ref_freq = freq_map[ref_channel]
        ref_vals = tio.read_fixed_rate_channel(con, ref_channel)
        n_ref = len(ref_vals)
        t_ref = t0 + np.arange(n_ref) / ref_freq

        samples = pd.DataFrame({"t": t_ref})
        for channel, col in CORE_CHANNELS.items():
            if channel not in available_core:
                continue
            freq = freq_map[channel]
            vals = tio.read_fixed_rate_channel(con, channel)
            if channel == ref_channel:
                samples[col] = vals
                continue
            t_ch = t0 + np.arange(len(vals)) / freq
            samples[col] = np.interp(t_ref, t_ch, vals)

        # Interpolate the never-resetting cumulative distance (safe across lap
        # boundaries), then derive a per-lap "distance since start of this lap"
        # by subtracting each lap-group's first value - avoids interpolating
        # straight across the reset point of the game's own "Lap Dist" channel.
        if tio.table_exists(con, DIST_CHANNEL) and DIST_CHANNEL in freq_map:
            dist_vals = tio.read_fixed_rate_channel(con, DIST_CHANNEL)
            dist_freq = freq_map[DIST_CHANNEL]
            t_dist = t0 + np.arange(len(dist_vals)) / dist_freq
            samples["total_dist"] = np.interp(t_ref, t_dist, dist_vals)
        else:
            samples["total_dist"] = np.nan

        gear_ev = tio.read_event_channel(con, "Gear") if tio.table_exists(con, "Gear") else pd.DataFrame()
        samples["gear"] = _asof_ffill(t_ref, gear_ev)

        lap_ev = tio.read_event_channel(con, "Lap") if tio.table_exists(con, "Lap") else pd.DataFrame()
        samples["lap"] = _asof_ffill(t_ref, lap_ev)
        samples["lap_dist"] = samples.groupby("lap")["total_dist"].transform(lambda s: s - s.iloc[0])

        laps = _build_laps_df(con, lap_ev)
    finally:
        con.close()

    return SessionData(path=path, metadata=metadata, samples=samples, laps=laps)


def _event_or_empty(con, name: str) -> pd.DataFrame:
    if tio.table_exists(con, name):
        return tio.read_event_channel(con, name)
    return pd.DataFrame(columns=["ts", "value"])


def _build_laps_df(con, lap_ev: pd.DataFrame) -> pd.DataFrame:
    if lap_ev.empty or len(lap_ev) < 2:
        return pd.DataFrame(
            columns=["lap_number", "start_ts", "end_ts", "lap_time", "sector1", "sector2", "sector3", "valid"]
        )

    lap_ev = lap_ev.sort_values("ts").reset_index(drop=True)
    # Row 0 is just "recording started on lap X" (not a completion). Every
    # later row means the *previous* lap number just finished at that ts.
    completed = lap_ev.iloc[1:].copy()
    completed["lap_number"] = completed["value"] - 1
    completed = completed.rename(columns={"ts": "end_ts"})[["end_ts", "lap_number"]]
    completed["start_ts"] = [lap_ev["ts"].iloc[i] for i in range(len(lap_ev) - 1)]
    completed = completed.sort_values("end_ts").reset_index(drop=True)

    # "Last Sector1"/"Last Sector2" are cumulative split times from the lap
    # start (not per-sector durations) - confirmed against real data, e.g.
    # split1=35.97, split2=74.54, lap_time=111.65 => sectors of ~36/38/37s.
    lap_time_ev = _event_or_empty(con, "Lap Time").rename(columns={"value": "lap_time"})
    s1_ev = _event_or_empty(con, "Last Sector1").rename(columns={"value": "split1"})
    s2_ev = _event_or_empty(con, "Last Sector2").rename(columns={"value": "split2"})

    laps = completed.rename(columns={"end_ts": "ts"})
    for ev, col in ((lap_time_ev, "lap_time"), (s1_ev, "split1"), (s2_ev, "split2")):
        ev_sorted = ev[["ts", col]].sort_values("ts")
        laps = pd.merge_asof(
            laps.sort_values("ts"), ev_sorted, on="ts", direction="nearest", tolerance=EVENT_TOLERANCE_S
        )
    laps = laps.rename(columns={"ts": "end_ts"})
    laps["sector1"] = laps["split1"]
    laps["sector2"] = laps["split2"] - laps["split1"]
    laps["sector3"] = laps["lap_time"] - laps["split2"]
    laps = laps.drop(columns=["split1", "split2"])
    laps["valid"] = laps["lap_time"].notna() & (laps["lap_time"] > 0)
    laps = laps.sort_values("lap_number").reset_index(drop=True)
    return laps[["lap_number", "start_ts", "end_ts", "lap_time", "sector1", "sector2", "sector3", "valid"]]


def lap_trace(session: SessionData, lap_number: int) -> pd.DataFrame:
    """Rows of `samples` belonging to one lap, with elapsed time since lap start."""
    trace = session.samples[session.samples["lap"] == lap_number].copy()
    trace = trace.sort_values("t").reset_index(drop=True)
    if trace.empty:
        return trace
    trace["elapsed"] = trace["t"] - trace["t"].iloc[0]
    return trace


def resample_to_distance(trace: pd.DataFrame, step: float = 2.0) -> pd.DataFrame:
    """Interpolate a lap trace onto a uniform lap-distance grid (meters)."""
    if trace.empty:
        return trace
    d = trace["lap_dist"].to_numpy()
    # lap_dist must be strictly increasing for np.interp; drop any backward jitter.
    keep = np.concatenate(([True], np.diff(d) > 0))
    d = d[keep]
    trace = trace[keep]
    if len(d) < 2:
        return pd.DataFrame()

    grid = np.arange(0, d[-1], step)
    out = pd.DataFrame({"lap_dist": grid})
    for col in ("elapsed", "speed_kph", "throttle_pct", "brake_pct", "steering_pct", "gear", "rpm"):
        if col in trace.columns:
            out[col] = np.interp(grid, d, trace[col].to_numpy())
    return out
