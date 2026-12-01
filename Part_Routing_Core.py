"""Core optimization engine for PlateRoute: Annual Steel Plate Routing (ENMF 514).

Standalone Integer Linear Programming (ILP) solver using Google OR-Tools (CBC).
Designed to be run directly from the terminal or imported by the Streamlit web app
without duplicating the mathematical model.
"""

from __future__ import annotations

import math
import time
from pathlib import Path
from typing import Any

import pandas as pd
from ortools.linear_solver import pywraplp

REQUIRED_COLUMNS = [
    "Machine Name",
    "Machine Type",
    "Cycle Time (hr/part)",
    "Operating Cost ($/hr)",
    "Waste (kg/part)",
    "Available Hours (hr/yr)",
]

DATA_PATH = Path(__file__).resolve().parent / "data" / "machines.xlsx"

DEFAULTS: dict[str, Any] = {
    "demand": 32000,
    "max_waste": 25000.0,
    "max_shop_hours": 9000.0,
    "max_share": 0.25,
    "waste_cost_per_kg": 2.50,
}

STATUS_LABELS = {
    pywraplp.Solver.OPTIMAL: "Optimal",
    pywraplp.Solver.FEASIBLE: "Feasible (not proven optimal)",
    pywraplp.Solver.INFEASIBLE: "Infeasible",
    pywraplp.Solver.UNBOUNDED: "Unbounded",
    pywraplp.Solver.ABNORMAL: "Abnormal termination",
    pywraplp.Solver.NOT_SOLVED: "Not solved",
}


def validate_machine_data(frame: pd.DataFrame) -> pd.DataFrame:
    """Validate and clean the machine fleet DataFrame."""
    if not isinstance(frame, pd.DataFrame):
        raise ValueError("Input data must be a pandas DataFrame.")

    missing = [col for col in REQUIRED_COLUMNS if col not in frame.columns]
    if missing:
        raise ValueError(f"Missing required columns: {', '.join(missing)}")

    data = frame[REQUIRED_COLUMNS].copy().dropna(how="all")
    if data.empty or data.isna().any().any():
        raise ValueError("Machine data cannot be empty or contain blank cells.")

    for text_col in ("Machine Name", "Machine Type"):
        data[text_col] = data[text_col].astype(str).str.strip()
        if (data[text_col] == "").any():
            raise ValueError(f"Column '{text_col}' cannot contain blank values.")

    if data["Machine Name"].duplicated().any():
        raise ValueError("Machine names must be unique.")

    for col in REQUIRED_COLUMNS[2:]:
        data[col] = pd.to_numeric(data[col], errors="coerce")
        if data[col].isna().any() or not all(math.isfinite(v) for v in data[col]):
            raise ValueError(f"Invalid or non-finite numeric values in '{col}'.")

    if (data["Cycle Time (hr/part)"] <= 0).any():
        raise ValueError("Cycle Time (hr/part) must be strictly positive (> 0).")
    if (data["Available Hours (hr/yr)"] <= 0).any():
        raise ValueError("Available Hours (hr/yr) must be strictly positive (> 0).")
    if (data["Operating Cost ($/hr)"] < 0).any():
        raise ValueError("Operating Cost ($/hr) cannot be negative.")
    if (data["Waste (kg/part)"] < 0).any():
        raise ValueError("Waste (kg/part) cannot be negative.")

    return data.reset_index(drop=True)


def validate_parameters(
    demand: int,
    max_waste: float,
    max_shop_hours: float,
    max_share: float,
    waste_cost_per_kg: float,
) -> tuple[int, float, float, float, float]:
    """Validate scenario parameters and enforce type and domain bounds."""
    if isinstance(demand, bool) or not isinstance(demand, (int, float)):
        raise ValueError("Annual demand must be a positive whole number.")
    if not math.isfinite(demand) or int(demand) != demand or int(demand) <= 0:
        raise ValueError("Annual demand must be a positive integer (> 0).")
    demand_int = int(demand)

    floats = {
        "Annual waste cap (kg/yr)": max_waste,
        "Shop operator-hour budget (hr/yr)": max_shop_hours,
        "Single-machine max share": max_share,
        "Net steel waste cost ($/kg)": waste_cost_per_kg,
    }
    for label, val in floats.items():
        if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(val):
            raise ValueError(f"{label} must be a finite number.")

    if max_waste < 0:
        raise ValueError("Annual waste cap (kg/yr) cannot be negative.")
    if max_shop_hours <= 0:
        raise ValueError("Shop operator-hour budget (hr/yr) must be strictly positive.")
    if not (0.0 < max_share <= 1.0):
        raise ValueError("Single-machine max share must be between 0 (exclusive) and 1.0 (inclusive).")
    if waste_cost_per_kg < 0:
        raise ValueError("Net steel waste cost ($/kg) cannot be negative.")

    return (
        demand_int,
        float(max_waste),
        float(max_shop_hours),
        float(max_share),
        float(waste_cost_per_kg),
    )


def compute_proportional_baseline(
    frame: pd.DataFrame,
    demand: int,
    max_waste: float,
    max_shop_hours: float,
    max_share: float,
    waste_cost_per_kg: float,
) -> dict[str, Any]:
    """Compute a proportional-capacity baseline (equal utilization across machines).

    Allocates annual demand in proportion to each machine's maximum annual part
    capacity (H_i / t_i), using largest-remainder integer rounding so total parts
    equal demand exactly. Also checks whether the baseline satisfies all limits.
    """
    data = validate_machine_data(frame)
    demand, max_waste, max_shop_hours, max_share, waste_cost_per_kg = validate_parameters(
        demand, max_waste, max_shop_hours, max_share, waste_cost_per_kg
    )

    n = len(data)
    t = data["Cycle Time (hr/part)"].tolist()
    r = data["Operating Cost ($/hr)"].tolist()
    w = data["Waste (kg/part)"].tolist()
    H = data["Available Hours (hr/yr)"].tolist()

    raw_caps = [H[i] / t[i] for i in range(n)]
    total_cap = sum(raw_caps)
    raw_alloc = [demand * c / total_cap for c in raw_caps]
    alloc = [math.floor(v) for v in raw_alloc]
    remainder = demand - sum(alloc)
    order = sorted(range(n), key=lambda i: raw_alloc[i] - alloc[i], reverse=True)
    for idx in order[:remainder]:
        alloc[idx] += 1

    hours = [alloc[i] * t[i] for i in range(n)]
    waste = [alloc[i] * w[i] for i in range(n)]
    mach_cost = [hours[i] * r[i] for i in range(n)]
    waste_cost = [waste[i] * waste_cost_per_kg for i in range(n)]
    total_cost = [mach_cost[i] + waste_cost[i] for i in range(n)]

    share_cap = math.floor(max_share * demand + 1e-9)
    feasible = (
        all(hours[i] <= H[i] + 1e-6 for i in range(n))
        and all(alloc[i] <= share_cap for i in range(n))
        and sum(hours) <= max_shop_hours + 1e-6
        and sum(waste) <= max_waste + 1e-6
    )

    table = data[["Machine Name", "Machine Type"]].copy()
    table["Parts Routed"] = alloc
    table["Hours Used"] = [round(v, 2) for v in hours]
    table["Utilization (%)"] = [round(100.0 * hours[i] / H[i], 1) for i in range(n)]
    table["Waste (kg)"] = [round(v, 2) for v in waste]
    table["Total Cost ($)"] = [round(v, 2) for v in total_cost]

    return {
        "feasible": feasible,
        "table": table,
        "total_parts": int(sum(alloc)),
        "total_hours": round(float(sum(hours)), 2),
        "total_waste": round(float(sum(waste)), 2),
        "machining_cost": round(float(sum(mach_cost)), 2),
        "waste_cost": round(float(sum(waste_cost)), 2),
        "total_cost": round(float(sum(total_cost)), 2),
    }


def solve_part_routing(
    frame: pd.DataFrame,
    demand: int,
    max_waste: float,
    max_shop_hours: float,
    max_share: float,
    waste_cost_per_kg: float,
) -> dict[str, Any]:
    """Formulate and solve the steel-plate part-routing ILP using OR-Tools CBC."""
    data = validate_machine_data(frame)
    demand, max_waste, max_shop_hours, max_share, waste_cost_per_kg = validate_parameters(
        demand, max_waste, max_shop_hours, max_share, waste_cost_per_kg
    )

    n = len(data)
    t = data["Cycle Time (hr/part)"].tolist()
    r = data["Operating Cost ($/hr)"].tolist()
    w = data["Waste (kg/part)"].tolist()
    H = data["Available Hours (hr/yr)"].tolist()

    # Per-machine integer upper bounds from individual capacity and risk share cap
    share_cap = math.floor(max_share * demand + 1e-9)
    max_parts_cap = [math.floor(H[i] / t[i] + 1e-9) for i in range(n)]
    upper_bounds = [min(max_parts_cap[i], share_cap) for i in range(n)]

    baseline = compute_proportional_baseline(
        data, demand, max_waste, max_shop_hours, max_share, waste_cost_per_kg
    )

    solver = pywraplp.Solver.CreateSolver("CBC")
    if solver is None:
        raise RuntimeError("OR-Tools CBC solver is unavailable in this environment.")

    # Decision variables: whole-number parts routed to machine i
    x = [solver.IntVar(0, upper_bounds[i], f"x_{i+1}") for i in range(n)]

    # Constraint 1: Meet annual demand exactly
    solver.Add(solver.Sum(x) == demand)

    # Constraint 2: Per-machine capacity (redundant with floor bound, kept explicit for exactness)
    for i in range(n):
        solver.Add(t[i] * x[i] <= H[i])

    # Constraint 3: Shop-wide operator-hour budget
    solver.Add(solver.Sum(t[i] * x[i] for i in range(n)) <= max_shop_hours)

    # Constraint 4: Annual plant waste cap
    solver.Add(solver.Sum(w[i] * x[i] for i in range(n)) <= max_waste)

    # Constraint 5: Single-machine risk cap (enforced via share_cap upper bound and explicit constraint)
    for i in range(n):
        solver.Add(x[i] <= max_share * demand)

    # Objective: Minimize total annual machining cost + net waste cost
    objective = solver.Objective()
    unit_costs = [r[i] * t[i] + waste_cost_per_kg * w[i] for i in range(n)]
    for i in range(n):
        objective.SetCoefficient(x[i], unit_costs[i])
    objective.SetMinimization()

    start_time = time.perf_counter()
    status = solver.Solve()
    solve_time_ms = round((time.perf_counter() - start_time) * 1000.0, 2)
    status_label = STATUS_LABELS.get(status, f"Unknown status ({status})")

    if status != pywraplp.Solver.OPTIMAL:
        reason = _diagnose_infeasibility(
            demand, max_waste, max_shop_hours, max_share, max_parts_cap, upper_bounds, t, w
        )
        return {
            "status": status_label,
            "is_optimal": False,
            "message": reason,
            "solve_time_ms": solve_time_ms,
            "table": None,
            "baseline": baseline,
        }

    alloc = [int(round(v.solution_value())) for v in x]
    hours = [alloc[i] * t[i] for i in range(n)]
    waste = [alloc[i] * w[i] for i in range(n)]
    mach_cost = [hours[i] * r[i] for i in range(n)]
    waste_cost = [waste[i] * waste_cost_per_kg for i in range(n)]
    total_cost = [mach_cost[i] + waste_cost[i] for i in range(n)]

    results = data[["Machine Name", "Machine Type"]].copy()
    results["Parts Routed"] = alloc
    results["Share (%)"] = [round(100.0 * alloc[i] / demand, 1) for i in range(n)]
    results["Hours Used"] = [round(v, 2) for v in hours]
    results["Utilization (%)"] = [round(100.0 * hours[i] / H[i], 1) for i in range(n)]
    results["Waste (kg)"] = [round(v, 2) for v in waste]
    results["Machining Cost ($)"] = [round(v, 2) for v in mach_cost]
    results["Waste Cost ($)"] = [round(v, 2) for v in waste_cost]
    results["Total Cost ($)"] = [round(v, 2) for v in total_cost]

    opt_total_cost = round(float(sum(total_cost)), 2)
    savings_dollars = round(baseline["total_cost"] - opt_total_cost, 2)
    savings_pct = (
        round(100.0 * savings_dollars / baseline["total_cost"], 2)
        if baseline["total_cost"] > 0
        else 0.0
    )

    return {
        "status": status_label,
        "is_optimal": True,
        "message": "Proven globally optimal routing found.",
        "solve_time_ms": solve_time_ms,
        "table": results,
        "total_parts": int(sum(alloc)),
        "total_hours": round(float(sum(hours)), 2),
        "total_waste": round(float(sum(waste)), 2),
        "machining_cost": round(float(sum(mach_cost)), 2),
        "waste_cost": round(float(sum(waste_cost)), 2),
        "total_cost": opt_total_cost,
        "max_machine_share_pct": round(100.0 * max(alloc) / demand, 1),
        "baseline": baseline,
        "savings_vs_baseline_dollars": savings_dollars,
        "savings_vs_baseline_pct": savings_pct,
    }


def _diagnose_infeasibility(
    demand: int,
    max_waste: float,
    max_shop_hours: float,
    max_share: float,
    max_parts_cap: list[int],
    upper_bounds: list[int],
    t: list[float],
    w: list[float],
) -> str:
    """Return a clear, manufacturing-focused explanation for an infeasible scenario."""
    if sum(max_parts_cap) < demand:
        return (
            f"Fleet machine-hour capacity ({sum(max_parts_cap):,} parts/yr) is lower than "
            f"annual demand ({demand:,} parts/yr)."
        )
    if sum(upper_bounds) < demand:
        return (
            f"Combined single-machine share cap ({max_share * 100:.1f}%) and machine capacities "
            f"allow at most {sum(upper_bounds):,} parts/yr, below demand ({demand:,} parts/yr)."
        )
    min_possible_waste = demand * min(w)
    if max_waste < min_possible_waste:
        return (
            f"Annual waste cap ({max_waste:,.1f} kg) is below the theoretical minimum "
            f"({min_possible_waste:,.1f} kg) even if every part ran on the cleanest machine."
        )
    min_possible_hours = demand * min(t)
    if max_shop_hours < min_possible_hours:
        return (
            f"Shop operator-hour budget ({max_shop_hours:,.1f} hr) is below the theoretical "
            f"minimum ({min_possible_hours:,.1f} hr) even at the fastest cycle time."
        )
    return (
        "No feasible routing satisfies demand, machine capacities, operator-hour budget, "
        "waste cap, and single-machine risk cap simultaneously. Try relaxing the waste cap, "
        "operator-hour budget, or risk cap."
    )


def prompt_value(label: str, default: Any, cast: type) -> Any:
    """Prompt the terminal user for a parameter, accepting default on Enter."""
    raw = input(f"{label} [{default}]: ").strip()
    return cast(raw) if raw else default


def main() -> None:
    """Interactive terminal entry point for standalone verification (Stage A)."""
    print("PlateRoute | Steel Mounting Plate Routing Optimizer (Standalone CLI)")
    print("-" * 68)
    try:
        frame = pd.read_excel(DATA_PATH, engine="openpyxl")
        data = validate_machine_data(frame)
    except Exception as exc:
        print(f"Error loading machine dataset ({DATA_PATH}): {exc}")
        return

    print(f"Loaded {len(data)} machines from {DATA_PATH.name}. Press Enter to use defaults.\n")
    try:
        params = {
            key: prompt_value(label, DEFAULTS[key], cast)
            for key, label, cast in [
                ("demand", "Annual demand (parts/yr)", int),
                ("max_waste", "Annual waste cap (kg/yr)", float),
                ("max_shop_hours", "Shop operator-hour budget (hr/yr)", float),
                ("max_share", "Max share per machine (0 < alpha <= 1)", float),
                ("waste_cost_per_kg", "Net steel waste cost ($/kg)", float),
            ]
        }
        answer = solve_part_routing(data, **params)
    except (ValueError, RuntimeError) as exc:
        print(f"\nValidation / Solver Error: {exc}")
        return

    print(f"\nSolver Status : {answer['status']} ({answer['solve_time_ms']:.2f} ms)")
    if not answer["is_optimal"]:
        print(f"Diagnostic    : {answer['message']}")
        return

    print("\nOptimal Annual Part Routing:")
    print(answer["table"].to_string(index=False))
    print("-" * 68)
    print(f"Total Parts Routed : {answer['total_parts']:,} parts/yr")
    print(f"Total Shop Hours   : {answer['total_hours']:,.2f} hr/yr")
    print(f"Total Steel Waste  : {answer['total_waste']:,.2f} kg/yr")
    print(f"Machining Cost     : ${answer['machining_cost']:,.2f}/yr")
    print(f"Net Waste Cost     : ${answer['waste_cost']:,.2f}/yr")
    print(f"Total Annual Cost  : ${answer['total_cost']:,.2f}/yr")

    base = answer["baseline"]
    status_tag = "Feasible" if base["feasible"] else "Infeasible under current caps"
    print(
        f"Proportional Base  : ${base['total_cost']:,.2f}/yr "
        f"({base['total_waste']:,.2f} kg waste, {base['total_hours']:,.2f} hr) [{status_tag}]"
    )
    print(
        f"Savings vs Base    : ${answer['savings_vs_baseline_dollars']:,.2f}/yr "
        f"({answer['savings_vs_baseline_pct']:.2f}%)"
    )


if __name__ == "__main__":
    main()
