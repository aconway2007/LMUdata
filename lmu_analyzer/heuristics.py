"""Simple threshold/derivative-based driving-mistake flags for a pair of laps.

No ML — just: braking-point comparison, throttle lift-and-coast detection,
and sudden-input (derivative spike) detection. Everything works on a
lap trace already resampled to a uniform distance grid (see laps.resample_to_distance).
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from .laps import SessionData, lap_trace, resample_to_distance

BRAKE_ON_THRESHOLD = 5.0  # % brake position that counts as "braking"
BRAKE_ZONE_MERGE_GAP_M = 50.0  # merge braking zones separated by less than this
BRAKING_POINT_MATCH_WINDOW_M = 250.0  # max distance to consider two zones "the same corner"
BRAKING_POINT_FLAG_THRESHOLD_M = 3.0  # minimum offset worth flagging

COAST_THROTTLE_MAX = 10.0
COAST_BRAKE_MAX = 5.0
COAST_MIN_SPEED_KPH = 60.0
COAST_MIN_LENGTH_M = 15.0

SUDDEN_INPUT_MIN_GAP_M = 30.0
SUDDEN_BRAKE_JUMP_PCT = 40.0  # % change within one distance step
SUDDEN_STEERING_JUMP_PCT = 30.0


@dataclass
class Flag:
    lap_label: str
    distance_m: float
    kind: str
    message: str


@dataclass
class CompareResult:
    trace_a: pd.DataFrame
    trace_b: pd.DataFrame
    delta: pd.DataFrame  # lap_dist, delta_s (positive = B slower than A up to that point)
    flags: list[Flag]


def _braking_zones(trace: pd.DataFrame) -> list[float]:
    """Return the start distance of each distinct braking zone."""
    if trace.empty or "brake_pct" not in trace:
        return []
    on = trace["brake_pct"].to_numpy() > BRAKE_ON_THRESHOLD
    dist = trace["lap_dist"].to_numpy()

    raw_zones: list[tuple[float, float]] = []
    start_idx = None
    for i, is_on in enumerate(on):
        if is_on and start_idx is None:
            start_idx = i
        elif not is_on and start_idx is not None:
            raw_zones.append((dist[start_idx], dist[i - 1]))
            start_idx = None
    if start_idx is not None:
        raw_zones.append((dist[start_idx], dist[-1]))

    merged: list[tuple[float, float]] = []
    for s, e in raw_zones:
        if merged and s - merged[-1][1] <= BRAKE_ZONE_MERGE_GAP_M:
            merged[-1] = (merged[-1][0], e)
        else:
            merged.append((s, e))
    return [s for s, _ in merged]


def _coasting_zones(trace: pd.DataFrame) -> list[tuple[float, float]]:
    if trace.empty:
        return []
    coasting = (
        (trace["throttle_pct"].to_numpy() < COAST_THROTTLE_MAX)
        & (trace["brake_pct"].to_numpy() < COAST_BRAKE_MAX)
        & (trace["speed_kph"].to_numpy() > COAST_MIN_SPEED_KPH)
    )
    dist = trace["lap_dist"].to_numpy()
    zones = []
    start_idx = None
    for i, c in enumerate(coasting):
        if c and start_idx is None:
            start_idx = i
        elif not c and start_idx is not None:
            if dist[i - 1] - dist[start_idx] >= COAST_MIN_LENGTH_M:
                zones.append((dist[start_idx], dist[i - 1]))
            start_idx = None
    if start_idx is not None and dist[-1] - dist[start_idx] >= COAST_MIN_LENGTH_M:
        zones.append((dist[start_idx], dist[-1]))
    return zones


def _sudden_input_flags(trace: pd.DataFrame, col: str, jump_threshold: float, lap_label: str, kind: str) -> list[Flag]:
    if trace.empty or col not in trace:
        return []
    vals = trace[col].to_numpy()
    dist = trace["lap_dist"].to_numpy()
    diffs = np.abs(np.diff(vals))
    flags = []
    last_flag_dist = -1e18
    for i, d in enumerate(diffs):
        if d >= jump_threshold and dist[i] - last_flag_dist >= SUDDEN_INPUT_MIN_GAP_M:
            flags.append(
                Flag(
                    lap_label=lap_label,
                    distance_m=float(dist[i]),
                    kind=kind,
                    message=f"Sudden {col.replace('_pct', '')} input near {dist[i]:.0f}m "
                    f"(changed {d:.0f}% over ~{trace['lap_dist'].iloc[1] - trace['lap_dist'].iloc[0]:.0f}m)",
                )
            )
            last_flag_dist = dist[i]
    return flags


def compare_laps(session: SessionData, lap_a: int, lap_b: int, step: float = 2.0) -> CompareResult:
    """Compare lap_b against reference lap_a. Positive delta = lap_b slower at that point."""
    trace_a = resample_to_distance(lap_trace(session, lap_a), step)
    trace_b = resample_to_distance(lap_trace(session, lap_b), step)

    n = min(len(trace_a), len(trace_b))
    trace_a = trace_a.iloc[:n].reset_index(drop=True)
    trace_b = trace_b.iloc[:n].reset_index(drop=True)

    delta = pd.DataFrame(
        {
            "lap_dist": trace_a["lap_dist"],
            "delta_s": trace_b["elapsed"] - trace_a["elapsed"],
        }
    )

    label_a, label_b = f"Lap {lap_a}", f"Lap {lap_b}"
    flags: list[Flag] = []

    # Braking point comparison: match each zone in B to the nearest zone in A.
    zones_a = _braking_zones(trace_a)
    zones_b = _braking_zones(trace_b)
    for zb in zones_b:
        if not zones_a:
            break
        za = min(zones_a, key=lambda z: abs(z - zb))
        offset = zb - za
        if abs(za - zb) <= BRAKING_POINT_MATCH_WINDOW_M and abs(offset) >= BRAKING_POINT_FLAG_THRESHOLD_M:
            direction = "later" if offset > 0 else "earlier"
            flags.append(
                Flag(
                    lap_label=label_b,
                    distance_m=float(zb),
                    kind="braking_point",
                    message=f"{label_b} brakes {abs(offset):.0f}m {direction} than {label_a} for the corner near {za:.0f}m",
                )
            )

    # Lift-and-coast, per lap.
    for label, trace in ((label_a, trace_a), (label_b, trace_b)):
        for start, end in _coasting_zones(trace):
            flags.append(
                Flag(
                    lap_label=label,
                    distance_m=float(start),
                    kind="lift_and_coast",
                    message=f"{label}: throttle lift-and-coast for {end - start:.0f}m starting at {start:.0f}m",
                )
            )

    # Sudden inputs, per lap.
    for label, trace in ((label_a, trace_a), (label_b, trace_b)):
        flags.extend(_sudden_input_flags(trace, "brake_pct", SUDDEN_BRAKE_JUMP_PCT, label, "sudden_brake"))
        flags.extend(_sudden_input_flags(trace, "steering_pct", SUDDEN_STEERING_JUMP_PCT, label, "sudden_steering"))

    flags.sort(key=lambda f: f.distance_m)
    return CompareResult(trace_a=trace_a, trace_b=trace_b, delta=delta, flags=flags)
