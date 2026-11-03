"""Streamlit UI: pick a session, list laps, overlay two laps' traces + delta."""
from __future__ import annotations

from pathlib import Path

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from plotly.subplots import make_subplots

from lmu_analyzer import telemetry_io as tio
from lmu_analyzer.heuristics import compare_laps
from lmu_analyzer.laps import load_session

st.set_page_config(page_title="LMU Telemetry Analyzer", layout="wide")

FLAG_COLORS = {
    "braking_point": "#e67e22",
    "lift_and_coast": "#3498db",
    "sudden_brake": "#e74c3c",
    "sudden_steering": "#9b59b6",
}


def fmt_time(seconds) -> str:
    if pd.isna(seconds):
        return "—"
    minutes = int(seconds // 60)
    rest = seconds - minutes * 60
    return f"{minutes}:{rest:06.3f}"


@st.cache_data(show_spinner=False)
def cached_list_sessions(dir_str: str):
    return tio.list_sessions(Path(dir_str))


@st.cache_data(show_spinner=False)
def cached_session_meta(path_str: str, mtime: float):
    con = tio.open_session(Path(path_str))
    try:
        return tio.read_metadata(con)
    finally:
        con.close()


@st.cache_data(show_spinner="Loading telemetry…")
def cached_load_session(path_str: str, mtime: float):
    return load_session(Path(path_str))


def main():
    st.title("🏁 LMU Telemetry Analyzer")

    with st.sidebar:
        st.header("Session")
        default_dir = tio.find_telemetry_dir()
        dir_str = st.text_input(
            "Telemetry folder",
            value=str(default_dir) if default_dir else "",
            help="Folder containing your .duckdb session files.",
        )
        if not dir_str or not Path(dir_str).is_dir():
            st.warning("Set a valid telemetry folder to get started.")
            st.stop()

        sessions = cached_list_sessions(dir_str)
        if not sessions:
            st.warning("No .duckdb session files found in that folder.")
            st.stop()

        tracks = sorted({s.track for s in sessions})
        track_filter = st.selectbox("Track", ["All"] + tracks)
        filtered = [s for s in sessions if track_filter == "All" or s.track == track_filter]

        options = {f"{s.label}": s for s in filtered}
        chosen_label = st.selectbox("Session", list(options.keys()))
        session_file = options[chosen_label]

    meta = cached_session_meta(str(session_file.path), session_file.path.stat().st_mtime)
    st.caption(
        f"**{meta.get('TrackName', session_file.track)}** · "
        f"{meta.get('CarName', '?')} ({meta.get('CarClass', '?')}) · "
        f"{session_file.session_type_name} · {meta.get('WeatherConditions', '?')} · "
        f"Driver: {meta.get('DriverName', '?')}"
    )

    sess = cached_load_session(str(session_file.path), session_file.path.stat().st_mtime)
    laps = sess.laps

    if laps.empty:
        st.info("No completed laps found in this session (session may be too short).")
        return

    display = laps.copy()
    for col in ("lap_time", "sector1", "sector2", "sector3"):
        display[col] = display[col].apply(fmt_time)
    display["valid"] = display["valid"].map({True: "✅", False: "—"})
    st.subheader("Laps")
    st.dataframe(
        display[["lap_number", "lap_time", "sector1", "sector2", "sector3", "valid"]],
        hide_index=True,
        width="stretch",
    )

    valid_laps = laps[laps["valid"]]["lap_number"].tolist()
    if len(valid_laps) < 2:
        st.info("Need at least two valid laps in this session to compare traces.")
        return

    col1, col2 = st.columns(2)
    with col1:
        lap_a = st.selectbox("Reference lap (A)", valid_laps, index=0)
    with col2:
        remaining = [l for l in valid_laps if l != lap_a]
        lap_b = st.selectbox("Compare lap (B)", remaining, index=0)

    result = compare_laps(sess, lap_a, lap_b)
    ta, tb, delta = result.trace_a, result.trace_b, result.delta

    fig = make_subplots(
        rows=5,
        cols=1,
        shared_xaxes=True,
        vertical_spacing=0.03,
        row_heights=[0.22, 0.17, 0.17, 0.17, 0.27],
        subplot_titles=("Speed (km/h)", "Throttle (%)", "Brake (%)", "Steering (%)", "Delta to Lap A (s)"),
    )
    color_a, color_b = "#2ecc71", "#e74c3c"

    def add_pair(row, col_name):
        fig.add_trace(
            go.Scatter(x=ta["lap_dist"], y=ta[col_name], name=f"Lap {lap_a}", line=dict(color=color_a), legendgroup="A", showlegend=row == 1),
            row=row, col=1,
        )
        fig.add_trace(
            go.Scatter(x=tb["lap_dist"], y=tb[col_name], name=f"Lap {lap_b}", line=dict(color=color_b), legendgroup="B", showlegend=row == 1),
            row=row, col=1,
        )

    add_pair(1, "speed_kph")
    add_pair(2, "throttle_pct")
    add_pair(3, "brake_pct")
    add_pair(4, "steering_pct")

    fig.add_trace(
        go.Scatter(
            x=delta["lap_dist"], y=delta["delta_s"], name="Delta (B - A)",
            line=dict(color="#f1c40f"), fill="tozeroy", showlegend=False,
        ),
        row=5, col=1,
    )
    fig.add_hline(y=0, line=dict(color="gray", width=1, dash="dot"), row=5, col=1)

    for f in result.flags:
        fig.add_vline(
            x=f.distance_m,
            line=dict(color=FLAG_COLORS.get(f.kind, "gray"), width=1, dash="dash"),
            opacity=0.4,
            row=5, col=1,
        )

    fig.update_layout(height=900, hovermode="x unified", margin=dict(t=40, b=10))
    fig.update_xaxes(title_text="Lap distance (m)", row=5, col=1)

    st.subheader(f"Lap {lap_a} vs Lap {lap_b}")
    total_delta = delta["delta_s"].iloc[-1] if not delta.empty else float("nan")
    sign = "slower" if total_delta > 0 else "faster"
    st.metric(f"Lap {lap_b} vs Lap {lap_a}", f"{abs(total_delta):.3f}s {sign}")
    st.plotly_chart(fig, width="stretch")

    st.subheader("Flags")
    if not result.flags:
        st.write("No threshold-based issues flagged for this pair.")
    else:
        flag_df = pd.DataFrame(
            [{"Distance (m)": f"{f.distance_m:.0f}", "Type": f.kind.replace("_", " "), "Note": f.message} for f in result.flags]
        )
        st.dataframe(flag_df, hide_index=True, width="stretch")


if __name__ == "__main__":
    main()
