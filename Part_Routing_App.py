"""PlateRoute Streamlit web interface (ENMF 514 Term Project).

Imports the verified ILP solver directly from Part_Routing_Core.py so that the
standalone CLI and browser application always share one mathematical model.
"""

from __future__ import annotations

import hashlib
import json
from io import BytesIO

import pandas as pd
import streamlit as st

from Part_Routing_Core import (
    DATA_PATH,
    DEFAULTS,
    REQUIRED_COLUMNS,
    solve_part_routing,
    validate_machine_data,
)

st.set_page_config(
    page_title="PlateRoute | Steel Plate Routing Optimizer",
    layout="wide",
)

st.title("PlateRoute | Annual Steel Plate Routing Optimizer")
st.write(
    "Minimize total annual machining and material-waste cost across a heterogeneous "
    "waterjet and CNC mill fleet using an Integer Linear Programming (ILP) model "
    "solved to proven optimality with Google OR-Tools (CBC)."
)


def _compute_signature(frame: pd.DataFrame, params: dict) -> str:
    """Create a deterministic fingerprint of current table data and parameters."""
    payload = {
        "data": frame.to_dict(orient="records"),
        "params": params,
    }
    encoded = json.dumps(payload, sort_keys=True, default=str).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


# --- Sidebar: Data upload, template download, and scenario reference ---
with st.sidebar:
    st.header("Fleet Data & Guide")
    st.write("**Required input columns:**")
    for col in REQUIRED_COLUMNS:
        st.markdown(f"- `{col}`")

    if DATA_PATH.exists():
        with open(DATA_PATH, "rb") as sample_file:
            st.download_button(
                label="Download sample Excel workbook",
                data=sample_file.read(),
                file_name="machines.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                use_container_width=True,
            )

    uploaded_file = st.file_uploader(
        "Upload custom fleet data (.xlsx or .csv)",
        type=["xlsx", "csv"],
        help="Replaces the default 8-machine Calgary shop dataset.",
    )

    with st.expander("Case-Study Scenario Reference", expanded=False):
        st.markdown(
            """
| Scenario | Demand | Waste Cap | Hours | Share | Waste $/kg |
| :--- | :---: | :---: | :---: | :---: | :---: |
| **Base Case** | 32,000 | 25,000 | 9,000 | 0.25 | 2.50 |
| **S1: Strict Waste** | 32,000 | 20,000 | 9,000 | 0.25 | 2.50 |
| **S2: Demand Surge** | 38,000 | 25,000 | 9,000 | 0.25 | 2.50 |
| **S3: Tight Risk Cap** | 32,000 | 25,000 | 9,000 | 0.18 | 2.50 |
| **Infeasible Test** | 32,000 | 10,000 | 9,000 | 0.25 | 2.50 |
            """
        )

    st.caption(
        "How to use: Upload an Excel/CSV file (or edit the table directly), set the five "
        "operating parameters, and click **Run optimization**."
    )


# --- Step 1: Load fleet dataset and compute a unique source key ---
try:
    if uploaded_file is None:
        raw_frame = pd.read_excel(DATA_PATH, engine="openpyxl")
        source_id = "default"
        source_note = "Using the default 8-machine Calgary contract shop dataset (`data/machines.xlsx`)."
    else:
        file_bytes = uploaded_file.getvalue()
        source_id = hashlib.sha256(file_bytes).hexdigest()[:12]
        if uploaded_file.name.lower().endswith(".csv"):
            raw_frame = pd.read_csv(BytesIO(file_bytes))
            source_note = f"Loaded uploaded CSV file: `{uploaded_file.name}`."
        else:
            raw_frame = pd.read_excel(BytesIO(file_bytes), engine="openpyxl")
            source_note = f"Loaded uploaded Excel workbook: `{uploaded_file.name}`."

    # Normalize accidental leading/trailing whitespace in spreadsheet column names
    raw_frame.columns = [str(c).strip() for c in raw_frame.columns]
    base_data = validate_machine_data(raw_frame)
except (ValueError, OSError, ImportError, pd.errors.EmptyDataError) as exc:
    st.session_state.pop("last_result", None)
    st.error(f"Invalid machine dataset: {exc}")
    st.info("Fix the uploaded file (or remove it to revert to the default fleet) and try again.")
    st.stop()

# Clear cached solver results whenever the user switches to a different uploaded file
if st.session_state.get("active_source_id") != source_id:
    st.session_state["active_source_id"] = source_id
    st.session_state["editor_reset_count"] = 0
    st.session_state.pop("last_result", None)


# --- Step 2: Interactive table editor (resets automatically when a new file is uploaded) ---
header_col, btn_col = st.columns([4, 1])
with header_col:
    st.subheader("1. Machine Fleet Data")
with btn_col:
    if st.button("Reset table edits", use_container_width=True):
        st.session_state["editor_reset_count"] = st.session_state.get("editor_reset_count", 0) + 1
        st.session_state.pop("last_result", None)
        st.rerun()

if uploaded_file is not None:
    st.info(f"{source_note} Loaded **{len(base_data)} machines**.")
else:
    st.caption(f"{source_note} You can edit values or add/remove rows directly below before optimizing.")

editor_key = f"fleet_editor_{source_id}_{st.session_state.get('editor_reset_count', 0)}"
edited_frame = st.data_editor(
    base_data,
    num_rows="dynamic",
    use_container_width=True,
    hide_index=True,
    key=editor_key,
)

try:
    data = validate_machine_data(edited_frame)
except ValueError as exc:
    st.session_state.pop("last_result", None)
    st.error(f"Fleet table validation error: {exc}")
    st.stop()


# --- Step 3: Five harmonized scenario inputs (identical to Part_Routing_Core.py) ---
st.subheader("2. Operating Parameters")
with st.form("routing_parameters"):
    col1, col2 = st.columns(2)
    with col1:
        demand = st.number_input(
            "Annual demand (parts/yr)",
            min_value=1,
            value=int(DEFAULTS["demand"]),
            step=1000,
            help="Total steel mounting plates required over the planning year.",
        )
        max_waste = st.number_input(
            "Annual steel waste cap (kg/yr)",
            min_value=0.0,
            value=float(DEFAULTS["max_waste"]),
            step=500.0,
            format="%.1f",
            help="Maximum combined kerf, chip, and scrap mass allowed across the shop.",
        )
        max_shop_hours = st.number_input(
            "Shop operator-hour budget (hr/yr)",
            min_value=1.0,
            value=float(DEFAULTS["max_shop_hours"]),
            step=250.0,
            format="%.1f",
            help="Combined annual machining hours available across all operators.",
        )
    with col2:
        max_share = st.number_input(
            "Maximum share per machine (fraction, 0.01 to 1.00)",
            min_value=0.01,
            max_value=1.00,
            value=float(DEFAULTS["max_share"]),
            step=0.01,
            format="%.2f",
            help="Limits single-machine breakdown exposure (e.g., 0.25 = max 25% of annual demand).",
        )
        waste_cost_per_kg = st.number_input(
            "Net steel waste cost ($/kg)",
            min_value=0.0,
            value=float(DEFAULTS["waste_cost_per_kg"]),
            step=0.25,
            format="%.2f",
            help="Raw steel plate cost minus scrap-recycling credit per kilogram of waste.",
        )
        st.caption(
            f"Current single-machine ceiling: **{int(max_share * demand):,} parts/yr** "
            f"({max_share * 100:.0f}% of {int(demand):,} parts)."
        )

    submitted = st.form_submit_button("Run optimization", type="primary", use_container_width=True)

current_params = {
    "demand": int(demand),
    "max_waste": float(max_waste),
    "max_shop_hours": float(max_shop_hours),
    "max_share": float(max_share),
    "waste_cost_per_kg": float(waste_cost_per_kg),
}
current_sig = _compute_signature(data, current_params)


# --- Step 4: Execute shared CBC solver ---
if submitted:
    with st.spinner("Solving ILP model with Google OR-Tools (CBC)..."):
        try:
            answer = solve_part_routing(data, **current_params)
            st.session_state["last_result"] = {
                "signature": current_sig,
                "params": current_params,
                "answer": answer,
                "error": None,
            }
        except (ValueError, RuntimeError) as exc:
            st.session_state["last_result"] = {
                "signature": current_sig,
                "params": current_params,
                "answer": None,
                "error": str(exc),
            }


# --- Step 5: Display results, status, and diagnostics ---
st.subheader("3. Optimization Results")

saved = st.session_state.get("last_result")
if saved is None:
    st.info("Configure the fleet data and operating parameters above, then click **Run optimization**.")
    st.stop()

if saved["signature"] != current_sig:
    st.warning(
        "Inputs have been modified since the last run. Click **Run optimization** "
        "to solve the updated scenario (previous results shown below for reference)."
    )

if saved["error"] is not None:
    st.error(f"Optimization failed — {saved['error']}")
    st.stop()

answer = saved["answer"]
used_params = saved["params"]

if not answer["is_optimal"] or answer["table"] is None:
    st.error(
        f"**Solver Status: {answer['status']}** ({answer['solve_time_ms']:.2f} ms) — "
        f"{answer['message']}"
    )
    st.caption(
        "No valid routing plan exists for the selected limits. Adjust one or more constraints "
        "(or edit machine capacities) and click **Run optimization** again."
    )
    st.stop()

st.success(
    f"**Solver Status: {answer['status']}** — proven globally optimal routing found in "
    f"**{answer['solve_time_ms']:.2f} ms**."
)

# Summary KPI metrics
m1, m2, m3, m4 = st.columns(4)
savings_delta = (
    f"-${answer['savings_vs_baseline_dollars']:,.0f} "
    f"(-{answer['savings_vs_baseline_pct']:.1f}%) vs baseline"
    if answer["savings_vs_baseline_dollars"] >= 0
    else f"+${abs(answer['savings_vs_baseline_dollars']):,.0f} vs baseline"
)
m1.metric(
    "Total Annual Cost",
    f"${answer['total_cost']:,.2f}",
    delta=savings_delta,
    delta_color="inverse",
)
m2.metric(
    "Total Steel Waste",
    f"{answer['total_waste']:,.1f} kg",
    delta=f"Cap: {used_params['max_waste']:,.0f} kg",
    delta_color="off",
)
m3.metric(
    "Shop Operator Hours",
    f"{answer['total_hours']:,.1f} hr",
    delta=f"Budget: {used_params['max_shop_hours']:,.0f} hr",
    delta_color="off",
)
m4.metric(
    "Peak Machine Share",
    f"{answer['max_machine_share_pct']:.1f}%",
    delta=f"Limit: {used_params['max_share'] * 100:.0f}%",
    delta_color="off",
)

# Baseline comparison table
base = answer["baseline"]
st.markdown("#### Optimized ILP vs. Proportional-Capacity Baseline")
comparison_df = pd.DataFrame(
    [
        {
            "Plan": "Optimized Routing (ILP)",
            "Constraint Status": "Feasible & Proven Optimal",
            "Machining Cost ($/yr)": f"${answer['machining_cost']:,.2f}",
            "Waste Cost ($/yr)": f"${answer['waste_cost']:,.2f}",
            "Total Cost ($/yr)": f"${answer['total_cost']:,.2f}",
            "Shop Hours (hr/yr)": f"{answer['total_hours']:,.2f}",
            "Steel Waste (kg/yr)": f"{answer['total_waste']:,.2f}",
        },
        {
            "Plan": "Proportional Baseline",
            "Constraint Status": "Feasible" if base["feasible"] else "Infeasible under current caps",
            "Machining Cost ($/yr)": f"${base['machining_cost']:,.2f}",
            "Waste Cost ($/yr)": f"${base['waste_cost']:,.2f}",
            "Total Cost ($/yr)": f"${base['total_cost']:,.2f}",
            "Shop Hours (hr/yr)": f"{base['total_hours']:,.2f}",
            "Steel Waste (kg/yr)": f"{base['total_waste']:,.2f}",
        },
    ]
)
st.dataframe(comparison_df, hide_index=True, use_container_width=True)

# Detailed routing decision table
st.markdown("#### Optimal Machine-Level Part Routing")
results_table = answer["table"]
st.dataframe(
    results_table.style.format(
        {
            "Parts Routed": "{:,}",
            "Share (%)": "{:.1f}%",
            "Hours Used": "{:,.2f}",
            "Utilization (%)": "{:.1f}%",
            "Waste (kg)": "{:,.2f}",
            "Machining Cost ($)": "${:,.2f}",
            "Waste Cost ($)": "${:,.2f}",
            "Total Cost ($)": "${:,.2f}",
        }
    ),
    hide_index=True,
    use_container_width=True,
)

# Side-by-side visual charts
chart_col1, chart_col2 = st.columns(2)
with chart_col1:
    st.markdown("#### Parts Routed: Optimized vs. Baseline")
    parts_chart_df = pd.DataFrame(
        {
            "Optimized (ILP)": results_table["Parts Routed"].values,
            "Proportional Baseline": base["table"]["Parts Routed"].values,
        },
        index=results_table["Machine Name"],
    )
    st.bar_chart(parts_chart_df)

with chart_col2:
    st.markdown("#### Machine Capacity Utilization (%)")
    util_chart_df = results_table.set_index("Machine Name")[["Utilization (%)"]]
    st.bar_chart(util_chart_df)

# Export results to CSV
st.download_button(
    label="Download optimal routing table (CSV)",
    data=results_table.to_csv(index=False).encode("utf-8"),
    file_name="optimal_plate_routing.csv",
    mime="text/csv",
)
