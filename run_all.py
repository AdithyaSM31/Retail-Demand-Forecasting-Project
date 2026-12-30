"""Run the full Retail Demand Forecasting pipeline end-to-end."""

import subprocess
import sys

STEPS = [
    ("1/8 Load raw CSVs into DuckDB", [sys.executable, "-X", "utf8", "load.py"]),
    ("2/8 Build weekly_sales & weekly_full", [sys.executable, "-X", "utf8", "weekly.py"]),
    ("3/8 Score single-period baselines", [sys.executable, "-X", "utf8", "baselines.py"]),
    ("4/8 Run 13-fold baseline backtest", [sys.executable, "-X", "utf8", "backtest.py"]),
    ("5/8 Train & backtest LightGBM (13 folds)", [sys.executable, "-X", "utf8", "model.py"]),
    ("6/8 Compute reorder plan & inventory flags", [sys.executable, "-X", "utf8", "reorder.py"]),
    ("7/8 Export Excel workbook", [sys.executable, "-X", "utf8", "export_excel.py"]),
    ("8/8 Run automated tests (pytest)", [sys.executable, "-X", "utf8", "-m", "pytest", "-v"]),
]


def main() -> None:
    for label, cmd in STEPS:
        print(f"\n{'=' * 65}\n{label}\n{'=' * 65}", flush=True)
        res = subprocess.run(cmd)
        if res.returncode != 0:
            raise SystemExit(f"Step failed ({res.returncode}): {label}")
    print("\nAll pipeline steps completed successfully!")
    print("To launch the dashboard: .venv\\Scripts\\streamlit run dashboard.py")


if __name__ == "__main__":
    main()
