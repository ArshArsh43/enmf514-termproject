# PlateRoute | Annual Steel Plate Routing Optimizer (ENMF 514)

**PlateRoute** is an Integer Linear Programming (ILP) decision-support tool built for ENMF 514 (Integrated Manufacturing Systems, University of Calgary). It helps a contract machine shop's manufacturing engineer allocate annual steel mounting-plate demand across a heterogeneous fleet of abrasive waterjets and CNC mills to minimize total annual machining and material-waste cost.

## Architecture

The project follows a decoupled two-layer architecture so the mathematical model is never duplicated:

- **`Part_Routing_Core.py` (Stage A — Standalone Solver):** Reads `data/machines.xlsx`, validates machine and scenario inputs, computes a proportional-capacity baseline, formulates and solves the ILP using Google OR-Tools (CBC), and prints results in the terminal.
- **`Part_Routing_App.py` (Stage B — Streamlit Web Interface):** Imports `solve_part_routing` and `validate_machine_data` directly from `Part_Routing_Core.py`. Provides Excel/CSV upload, inline table editing, scenario controls, KPI cards, baseline comparison, utilization charts, infeasibility diagnostics, and CSV export.
- **`data/machines.xlsx` & `data/machines.csv`:** Synthetic 8-machine Calgary contract shop case-study fleet (2 abrasive waterjets, 6 CNC mills).
- **`tests/test_model.py`:** Automated `unittest` suite verifying the hand-calculated 3-machine check case, base-case optimality, constraint monotonicity, infeasibility diagnostics, and input validation.

## Required Input Columns

Uploaded `.xlsx` or `.csv` files must contain these exact headers:

1. `Machine Name` (unique text)
2. `Machine Type` (text, e.g., `Abrasive Waterjet` or `CNC Mill`)
3. `Cycle Time (hr/part)` (positive number)
4. `Operating Cost ($/hr)` (non-negative number)
5. `Waste (kg/part)` (non-negative number)
6. `Available Hours (hr/yr)` (positive number)

## Default Case-Study Parameters

| Parameter | Default Value | Units |
| :--- | :---: | :--- |
| Annual demand (`demand`) | 32,000 | parts/yr |
| Annual steel waste cap (`max_waste`) | 25,000.0 | kg/yr |
| Shop operator-hour budget (`max_shop_hours`) | 9,000.0 | hr/yr |
| Single-machine max share (`max_share`) | 0.25 | fraction (25%) |
| Net steel waste cost (`waste_cost_per_kg`) | 2.50 | $/kg |

## Local Setup & Execution

Recommended environment: **Python 3.11** (tested on Python 3.10–3.11 with OR-Tools 9.10+).

```bash
python -m venv .venv
# Windows Command Prompt: .venv\Scripts\activate.bat
# Windows PowerShell:     .venv\Scripts\Activate.ps1
# macOS / Linux:          source .venv/bin/activate
python -m pip install -r requirements.txt
```

### 1. Run automated verification tests

```bash
python -m unittest discover -s tests
```

Expected output: `Ran 6 tests ... OK`.

### 2. Run the standalone terminal solver (Stage A)

```bash
python Part_Routing_Core.py
```

Press **Enter** five times to accept the base-case defaults.
Expected optimal objective: **$609,162.47/yr** (`7,644.84` shop hours, `24,999.98` kg waste), saving **$53,990.68/yr (8.14%)** versus the feasible proportional-capacity baseline (`$663,153.15/yr`).

### 3. Launch the Streamlit web app locally (Stage B)

```bash
python -m streamlit run Part_Routing_App.py
```

Open the local URL displayed in the terminal (typically `http://localhost:8501`).

## Reproducing Reported Case-Study Scenarios

| Scenario | Demand | Waste Cap (kg) | Shop Hours | Max Share | Waste $/kg | Optimal Total Cost |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| Base Case | 32,000 | 25,000 | 9,000 | 0.25 | 2.50 | $609,162.47 |
| S1: Strict Waste Cap | 32,000 | 20,000 | 9,000 | 0.25 | 2.50 | $651,593.74 |
| S2: Demand Surge | 38,000 | 25,000 | 9,000 | 0.25 | 2.50 | $765,250.03 |
| S3: Tighter Risk Cap | 32,000 | 25,000 | 9,000 | 0.18 | 2.50 | $636,441.52 |
| Infeasible Test | 32,000 | 10,000 | 9,000 | 0.25 | 2.50 | Infeasible (diagnostic shown) |

## Deploying to GitHub & Streamlit Community Cloud

1. Create a public GitHub repository (e.g., `enmf514-plateroute`) and upload all extracted files and folders from `enmf514-plateroute/` (do **not** upload a ZIP file directly).
2. Sign in at <https://share.streamlit.io> and connect your GitHub account.
3. Click **Create app** -> **Deploy an existing app**, select your repository, branch `main`, and main file path **`Part_Routing_App.py`** (Python 3.11 if prompted).
4. Click **Deploy** and verify the hosted base case returns **$609,162.47/yr**.

## Known Limitations

- Single-year deterministic planning horizon; seasonal demand swings and job sequencing/setup times are excluded.
- Linear per-part cycle time, hourly rate, and scrap rate assumptions (no learning curves or volume discounts).
- Fixed fleet sizing (capital acquisition and machine retirement are outside model scope).
