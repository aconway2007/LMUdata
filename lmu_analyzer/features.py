"""Per-lap feature extraction for the modeling dataset.

One row per lap. Every aggregate is computed over the lap's own time window
[start_ts, end_ts), using each channel's reconstructed time axis. Channels a
given car doesn't record (e.g. SoC on a non-hybrid) come back as NaN rather
than failing.

Wheel order for multi-value channels (value1..value4) is ASSUMED to be
FL, FR, RL, RR (rFactor 2 convention); front/rear splits rely on it.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd

from . import telemetry_io as tio

# column -> description; also written out as data_dictionary.csv
COLUMNS: dict[str, str] = {
    "session_id": "Telemetry file stem; unique per recording",
    "lap_number": "Game lap counter. Resets per race but NOT per recording; gaps mean unrecorded laps",
    "lap_index": "0-based order of the lap within its recording",
    "start_ts": "Session-clock seconds at lap start",
    "end_ts": "Session-clock seconds at lap end",
    "lap_time": "Game-reported lap time (s); NaN if the game did not time it",
    "sector1": "Sector 1 duration (s)",
    "sector2": "Sector 2 duration (s), derived from cumulative split",
    "sector3": "Sector 3 duration (s), derived from cumulative split",
    "valid_time": "True if the game reported a positive lap time",
    "clock_hour": "In-game time of day (0-24) at lap start; assumes 1x time scale",
    "lap_distance_m": "Distance driven during the lap (m)",
    "distance_ratio": "lap_distance_m / median valid-lap distance for that track layout; far from 1 = partial or shortcut lap",
    "in_pits_start": "Pit state at lap start (0 = on track; nonzero = pit lane/box, codes not fully decoded)",
    "pit_state_max": "Max pit state seen during the lap; >0 means any pit-lane involvement",
    "yellow_flag_max": "Max Yellow Flag State during the lap (0 = none)",
    "speed_mean": "Mean ground speed (km/h)",
    "speed_max": "Top ground speed (km/h)",
    "throttle_mean": "Mean throttle position (%)",
    "throttle_full_pct": "Fraction of lap with throttle >= 95%",
    "throttle_zero_pct": "Fraction of lap with throttle <= 5%",
    "brake_mean": "Mean brake position (%)",
    "brake_max": "Peak brake position (%)",
    "brake_on_pct": "Fraction of lap with brake > 5%",
    "brake_zone_count": "Number of distinct braking zones (rising edges above 10%, debounced 1s)",
    "steering_abs_mean": "Mean absolute steering position (%)",
    "steering_rate_p95": "95th percentile steering rate (%/s); higher = busier / less smooth hands",
    "rpm_mean": "Mean engine RPM",
    "gear_changes": "Number of gear engagements during the lap",
    "g_lat_abs_max": "Peak lateral G",
    "g_long_min": "Most negative longitudinal G (peak braking G)",
    "tc_active_pct": "Fraction of lap with traction control intervening",
    "surface_nonzero_pct": "Fraction of lap with any wheel on a non-zero surface type (kerbs/off-track; codes not fully decoded)",
    "impact_count": "Number of impact events during the lap",
    "wheels_detached_max": "Max wheels-detached flag during the lap",
    "fuel_start": "Fuel level at lap start (L)",
    "fuel_end": "Fuel level at lap end (L)",
    "fuel_used": "fuel_start - fuel_end (negative if refuelled)",
    "ve_start": "Virtual energy at lap start (%); NaN where the car has none",
    "ve_end": "Virtual energy at lap end (%)",
    "soc_start": "Hybrid state of charge at lap start (%); NaN on non-hybrid",
    "soc_end": "Hybrid state of charge at lap end (%)",
    "wear_mean_start": "Mean tyre wear remaining across 4 tyres at lap start (100 = new)",
    "wear_mean_end": "Mean tyre wear remaining at lap end",
    "wear_min_end": "Most worn single tyre at lap end",
    "wear_loss": "wear_mean_start - wear_mean_end (percentage points lost this lap)",
    "tyre_compound_code": "Raw tyre compound code at lap start (mapping not decoded)",
    "tyre_temp_front_mean": "Mean front tyre centre temperature (C)",
    "tyre_temp_rear_mean": "Mean rear tyre centre temperature (C)",
    "tyre_pressure_front_mean": "Mean front tyre pressure (kPa)",
    "tyre_pressure_rear_mean": "Mean rear tyre pressure (kPa)",
    "brake_temp_front_mean": "Mean front brake disc temperature (C)",
    "brake_temp_rear_mean": "Mean rear brake disc temperature (C)",
    "water_temp_mean": "Mean engine water temperature (C)",
    "oil_temp_mean": "Mean engine oil temperature (C)",
    "track_temp_mean": "Mean track temperature (C)",
    "ambient_temp_mean": "Mean ambient temperature (C)",
    "wind_speed_mean": "Mean wind speed (m/s)",
    "gap_next_median": "Median 'Time Behind Next' (s); sign convention unverified. Rough traffic proxy",
    "gap_next_min": "Minimum 'Time Behind Next' over the lap (s)",
}


class ChannelReader:
    """Lazy, cached access to one session file's channels on their own time axes."""

    def __init__(self, path: Path, t0: float):
        self.con = tio.open_session(path)
        self.t0 = t0
        cl = tio.read_channels_list(self.con)
        self.freq = dict(zip(cl["channelName"], cl["frequency"]))
        self.tables = {r[0] for r in self.con.execute("SHOW TABLES").fetchall()}
        self._fixed: dict[str, tuple | None] = {}
        self._events: dict[str, tuple | None] = {}

    def close(self):
        self.con.close()

    def fixed(self, name: str):
        if name not in self._fixed:
            if name not in self.tables or name not in self.freq:
                self._fixed[name] = None
            else:
                df = self.con.execute(f'SELECT * FROM "{name}"').fetchdf()
                cols = [c for c in df.columns if c.startswith("value")]
                X = df[cols].to_numpy(dtype=float)
                t = self.t0 + np.arange(len(X)) / self.freq[name]
                self._fixed[name] = (t, X)
        return self._fixed[name]

    def window(self, name: str, a: float, b: float):
        got = self.fixed(name)
        if got is None:
            return None
        t, X = got
        i, j = np.searchsorted(t, a, side="left"), np.searchsorted(t, b, side="left")
        return X[i:j] if j > i else None

    def events(self, name: str):
        if name not in self._events:
            if name not in self.tables:
                self._events[name] = None
            else:
                df = self.con.execute(f'SELECT * FROM "{name}" ORDER BY ts').fetchdf()
                if df.empty:
                    self._events[name] = None
                else:
                    self._events[name] = (
                        df["ts"].to_numpy(dtype=float),
                        df.drop(columns="ts").to_numpy(dtype=float),
                    )
        return self._events[name]

    def state_at(self, name: str, t: float):
        """Value row of an event channel in force at time t (last event <= t)."""
        got = self.events(name)
        if got is None:
            return None
        ts, V = got
        i = np.searchsorted(ts, t, side="right") - 1
        return V[i] if i >= 0 else None

    def window_max(self, name: str, a: float, b: float):
        """Max of an event channel's first value over [a, b), including the state in force at a."""
        got = self.events(name)
        if got is None:
            return np.nan
        ts, V = got
        i0, j0 = np.searchsorted(ts, a, side="right"), np.searchsorted(ts, b, side="left")
        vals = list(V[i0:j0].max(axis=1))
        if i0 > 0:
            vals.append(V[i0 - 1].max())
        return float(max(vals)) if vals else np.nan

    def duty(self, name: str, a: float, b: float, any_columns: bool = False):
        """Time-weighted fraction of [a, b) during which the event channel is 'on'."""
        got = self.events(name)
        if got is None or b <= a:
            return np.nan
        ts, V = got
        flag = (V > 0.5).any(axis=1) if any_columns else V[:, 0] > 0.5
        i0, j0 = np.searchsorted(ts, a, side="right"), np.searchsorted(ts, b, side="left")
        bounds = np.concatenate(([a], ts[i0:j0], [b]))
        states = np.concatenate(([flag[i0 - 1] if i0 > 0 else False], flag[i0:j0]))
        return float((np.diff(bounds) * states).sum() / (b - a))

    def count_events(self, name: str, a: float, b: float, cond=lambda V: V[:, 0] > 0.5):
        got = self.events(name)
        if got is None:
            return np.nan
        ts, V = got
        i0, j0 = np.searchsorted(ts, a, side="left"), np.searchsorted(ts, b, side="left")
        return float(cond(V[i0:j0]).sum()) if j0 > i0 else 0.0


def _stat(X, fn, cols=None):
    if X is None:
        return np.nan
    if cols is not None:
        X = X[:, cols]
    return float(fn(X))


def _core_inputs(samples: pd.DataFrame) -> pd.DataFrame:
    """Driver-input aggregates per lap from the shared 100Hz sample grid."""
    s = samples.dropna(subset=["lap"])
    rows = []
    for lap, g in s.groupby("lap"):
        if len(g) < 3:
            continue
        dt = float(np.median(np.diff(g["t"].to_numpy())))
        hz = int(round(1 / dt)) if dt > 0 else 100
        thr, brk, steer = g["throttle_pct"].to_numpy(), g["brake_pct"].to_numpy(), g["steering_pct"].to_numpy()

        on = brk > 10
        edges = np.flatnonzero(on[1:] & ~on[:-1]) + 1
        zones = int((np.concatenate(([True], np.diff(edges) > hz)) if len(edges) else np.array([])).sum())

        rows.append(
            {
                "lap_number": int(lap),
                "lap_distance_m": float(g["lap_dist"].max()),
                "speed_mean": float(g["speed_kph"].mean()),
                "speed_max": float(g["speed_kph"].max()),
                "throttle_mean": float(thr.mean()),
                "throttle_full_pct": float((thr >= 95).mean()),
                "throttle_zero_pct": float((thr <= 5).mean()),
                "brake_mean": float(brk.mean()),
                "brake_max": float(brk.max()),
                "brake_on_pct": float((brk > 5).mean()),
                "brake_zone_count": zones,
                "steering_abs_mean": float(np.abs(steer).mean()),
                "steering_rate_p95": float(np.percentile(np.abs(np.diff(steer)) / dt, 95)),
                "rpm_mean": float(g["rpm"].mean()) if "rpm" in g else np.nan,
            }
        )
    return pd.DataFrame(rows)


def lap_features(reader: ChannelReader, laps: pd.DataFrame, samples: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for r in laps.itertuples(index=False):
        a, b = float(r.start_ts), float(r.end_ts)
        f: dict = {"lap_number": int(r.lap_number)}

        st = reader.state_at("In Pits", a)
        f["in_pits_start"] = float(st[0]) if st is not None else np.nan
        f["pit_state_max"] = reader.window_max("In Pits", a, b)
        f["yellow_flag_max"] = reader.window_max("Yellow Flag State", a, b)

        gear = reader.count_events("Gear", a, b, cond=lambda V: V[:, 0] != 0)
        f["gear_changes"] = gear
        f["tc_active_pct"] = reader.duty("TC", a, b)
        f["surface_nonzero_pct"] = reader.duty("SurfaceTypes", a, b, any_columns=True)
        f["impact_count"] = reader.count_events("LastImpactMagnitude", a, b)
        f["wheels_detached_max"] = reader.window_max("WheelsDetached", a, b)

        comp = reader.state_at("TyresCompound", a)
        f["tyre_compound_code"] = float(comp[0]) if comp is not None else np.nan

        g_lat, g_long = reader.window("G Force Lat", a, b), reader.window("G Force Long", a, b)
        f["g_lat_abs_max"] = _stat(g_lat, lambda X: np.abs(X).max())
        f["g_long_min"] = _stat(g_long, np.min)

        for prefix, ch in (("fuel", "Fuel Level"), ("ve", "Virtual Energy"), ("soc", "SoC")):
            X = reader.window(ch, a, b)
            f[f"{prefix}_start"] = float(X[0, 0]) if X is not None else np.nan
            f[f"{prefix}_end"] = float(X[-1, 0]) if X is not None else np.nan
        f["fuel_used"] = f["fuel_start"] - f["fuel_end"]

        W = reader.window("Tyres Wear", a, b)
        if W is not None:
            f["wear_mean_start"], f["wear_mean_end"] = float(W[0].mean()), float(W[-1].mean())
            f["wear_min_end"] = float(W[-1].min())
            f["wear_loss"] = f["wear_mean_start"] - f["wear_mean_end"]
        else:
            f["wear_mean_start"] = f["wear_mean_end"] = f["wear_min_end"] = f["wear_loss"] = np.nan

        T = reader.window("TyresTempCentre", a, b)
        f["tyre_temp_front_mean"], f["tyre_temp_rear_mean"] = _stat(T, np.mean, [0, 1]), _stat(T, np.mean, [2, 3])
        P = reader.window("TyresPressure", a, b)
        f["tyre_pressure_front_mean"], f["tyre_pressure_rear_mean"] = _stat(P, np.mean, [0, 1]), _stat(P, np.mean, [2, 3])
        B = reader.window("Brakes Temp", a, b)
        f["brake_temp_front_mean"], f["brake_temp_rear_mean"] = _stat(B, np.mean, [0, 1]), _stat(B, np.mean, [2, 3])

        for col, ch in (
            ("water_temp_mean", "Engine Water Temp"),
            ("oil_temp_mean", "Engine Oil Temp"),
            ("track_temp_mean", "Track Temperature"),
            ("ambient_temp_mean", "Ambient Temperature"),
            ("wind_speed_mean", "Wind Speed"),
        ):
            f[col] = _stat(reader.window(ch, a, b), np.mean)

        gap = reader.window("Time Behind Next", a, b)
        f["gap_next_median"], f["gap_next_min"] = _stat(gap, np.median), _stat(gap, np.min)

        rows.append(f)

    core = _core_inputs(samples)
    out = pd.DataFrame(rows)
    return out.merge(core, on="lap_number", how="left") if "lap_number" in core else out


_SETUP_VOLATILE = ("VM_FUEL_LEVEL", "VM_PITSTOP", "VM_NUM_PITSTOPS", "VM_VIRTUAL_ENERGY")


def setup_summary(metadata: dict) -> dict:
    """Stable fingerprint of the car setup plus a few headline settings."""
    try:
        setup = json.loads(metadata.get("CarSetup", ""))
    except (TypeError, ValueError):
        return {"setup_id": None}
    items = {k: v.get("stringValue") for k, v in setup.items() if isinstance(v, dict) and "stringValue" in v}
    stable = {k: v for k, v in sorted(items.items()) if not k.startswith(_SETUP_VOLATILE)}
    return {
        "setup_id": hashlib.md5(json.dumps(stable).encode()).hexdigest()[:10],
        "front_wing": items.get("VM_FRONT_WING"),
        "rear_wing": items.get("VM_REAR_WING"),
        "brake_bias": items.get("VM_BRAKE_BALANCE"),
        "tc_map": items.get("VM_TRACTIONCONTROLMAP"),
        "fuel_setup": items.get("VM_FUEL_LEVEL"),
    }
