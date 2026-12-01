"""Automated verification tests for PlateRoute (ENMF 514).

Run from repository root:
    python -m unittest discover -s tests
"""

import sys
from pathlib import Path
import unittest
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from Part_Routing_Core import (
    DATA_PATH,
    DEFAULTS,
    solve_part_routing,
    validate_machine_data,
)


class TestPartRoutingModel(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.base_df = pd.read_excel(DATA_PATH, engine="openpyxl")

    def test_hand_verified_three_machine_case(self) -> None:
        """Independently hand-calculated 3-machine check case.

        Hand solution for D=1000, W_max=800, H_shop=300, alpha=0.60, cw=2.50:
        - Mill-1 ($17.30/part, 0.68 kg): hits risk cap -> 600 parts (408 kg)
        - Remaining 400 parts split between Mill-5 ($22.67, 1.18 kg) and WJ-1 ($23.03, 0.38 kg)
        - Waste balance: 0.38*(400 - x3) + 1.18*x3 = 392 -> 0.80*x3 = 240 -> x3 = 300, x1 = 100
        - Exact optimal cost: 100*23.03 + 600*17.30 + 300*22.67 = $19,484.00
        """
        mini = pd.DataFrame(
            [
                ("WJ-1 (New Waterjet)", "Abrasive Waterjet", 0.24, 92.0, 0.38, 1900),
                ("Mill-1 (New 5-Axis)", "CNC Mill", 0.20, 78.0, 0.68, 1950),
                ("Mill-5 (Old CNC)", "CNC Mill", 0.34, 58.0, 1.18, 1450),
            ],
            columns=[
                "Machine Name",
                "Machine Type",
                "Cycle Time (hr/part)",
                "Operating Cost ($/hr)",
                "Waste (kg/part)",
                "Available Hours (hr/yr)",
            ],
        )
        ans = solve_part_routing(
            mini,
            demand=1000,
            max_waste=800.0,
            max_shop_hours=300.0,
            max_share=0.60,
            waste_cost_per_kg=2.50,
        )
        self.assertTrue(ans["is_optimal"])
        self.assertEqual(ans["table"]["Parts Routed"].tolist(), [100, 600, 300])
        self.assertAlmostEqual(ans["total_cost"], 19484.00, places=2)
        self.assertAlmostEqual(ans["total_waste"], 800.00, places=2)
        self.assertAlmostEqual(ans["total_hours"], 246.00, places=2)

    def test_base_case_optimality_and_constraints(self) -> None:
        """Verify 8-machine base case feasibility, optimality, and savings vs baseline."""
        ans = solve_part_routing(self.base_df, **DEFAULTS)
        self.assertTrue(ans["is_optimal"])
        self.assertEqual(ans["status"], "Optimal")
        self.assertEqual(ans["total_parts"], DEFAULTS["demand"])
        self.assertLessEqual(ans["total_waste"], DEFAULTS["max_waste"] + 1e-6)
        self.assertLessEqual(ans["total_hours"], DEFAULTS["max_shop_hours"] + 1e-6)
        self.assertLessEqual(ans["max_machine_share_pct"], DEFAULTS["max_share"] * 100 + 1e-6)
        self.assertTrue((ans["table"]["Utilization (%)"] <= 100.0).all())
        self.assertTrue(ans["baseline"]["feasible"])
        self.assertLess(ans["total_cost"], ans["baseline"]["total_cost"])

    def test_tighter_waste_cap_monotonicity(self) -> None:
        """Tightening the waste cap should reduce waste without lowering minimum cost."""
        base_ans = solve_part_routing(self.base_df, **DEFAULTS)
        tight_params = dict(DEFAULTS, max_waste=20000.0)
        tight_ans = solve_part_routing(self.base_df, **tight_params)
        self.assertTrue(tight_ans["is_optimal"])
        self.assertLessEqual(tight_ans["total_waste"], 20000.0 + 1e-6)
        self.assertGreaterEqual(tight_ans["total_cost"], base_ans["total_cost"])

    def test_infeasible_waste_cap_handled_cleanly(self) -> None:
        """A waste cap below the cleanest achievable waste must return Infeasible cleanly."""
        infeasible_params = dict(DEFAULTS, max_waste=10000.0)
        ans = solve_part_routing(self.base_df, **infeasible_params)
        self.assertFalse(ans["is_optimal"])
        self.assertEqual(ans["status"], "Infeasible")
        self.assertIsNone(ans["table"])
        self.assertIn("theoretical minimum", ans["message"])

    def test_infeasible_share_cap_handled_cleanly(self) -> None:
        """An overly tight single-machine share cap (8 * 10% < 100%) must return Infeasible."""
        infeasible_params = dict(DEFAULTS, max_share=0.10)
        ans = solve_part_routing(self.base_df, **infeasible_params)
        self.assertFalse(ans["is_optimal"])
        self.assertEqual(ans["status"], "Infeasible")
        self.assertIsNone(ans["table"])

    def test_invalid_inputs_raise_value_error(self) -> None:
        """Missing columns and invalid parameter values must raise clear ValueErrors."""
        bad_df = self.base_df.rename(columns={"Waste (kg/part)": "Scrap"})
        with self.assertRaises(ValueError):
            validate_machine_data(bad_df)

        with self.assertRaises(ValueError):
            solve_part_routing(self.base_df, **{**DEFAULTS, "demand": -500})

        with self.assertRaises(ValueError):
            solve_part_routing(self.base_df, **{**DEFAULTS, "max_share": 1.5})


if __name__ == "__main__":
    unittest.main()
