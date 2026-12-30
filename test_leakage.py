from datetime import date, timedelta
import duckdb
import numpy as np
import pandas as pd

from backtest import make_forecasts
from model import build_features, train_and_predict_fold


def _make_sample_con(n_weeks: int = 70) -> duckdb.DuckDBPyConnection:
    """Create an in-memory DuckDB with synthetic weekly data for 2 series."""
    con = duckdb.connect(":memory:")
    start = date(2018, 1, 1)
    rows = []
    for store_id, category, base in [("S1", "H00", 100.0), ("S2", "H03", 10.0)]:
        for w in range(n_weeks):
            week_start = start + timedelta(weeks=w)
            units = base + (w % 7) * 5.0 + (w * 0.5)
            rows.append((store_id, category, week_start, units, False))

    df = pd.DataFrame(
        rows, columns=["store_id", "category", "week_start", "units", "was_filled"]
    )
    con.register("sample_df", df)
    con.execute("CREATE TABLE weekly_full AS SELECT * FROM sample_df")
    con.unregister("sample_df")
    return con


def test_baselines_no_future_leakage() -> None:
    con = _make_sample_con(n_weeks=60)
    first_test_week = date(2019, 1, 14)

    before = make_forecasts(con, first_test_week)
    assert len(before) == 8
    assert before["seasonal_naive"].notna().all()
    assert before["moving_avg_4w"].notna().all()

    con.execute(
        "UPDATE weekly_full SET units = 999999.0 WHERE week_start >= CAST(? AS DATE)",
        [first_test_week],
    )

    after = make_forecasts(con, first_test_week)
    assert (after["actual"] == 999999.0).all()
    pd.testing.assert_series_equal(before["seasonal_naive"], after["seasonal_naive"])
    pd.testing.assert_series_equal(before["moving_avg_4w"], after["moving_avg_4w"])


def test_lgbm_no_future_leakage() -> None:
    con = _make_sample_con(n_weeks=70)
    first_test_week = date(2019, 3, 25)  # week index 64 (12+ weeks after 52w history)
    params = {
        "min_data_in_leaf": 5,
        "num_leaves": 7,
        "seed": 42,
        "num_threads": 1,
    }

    train_before, test_before = build_features(con, first_test_week)
    assert len(train_before) > 0
    assert (train_before["target_week"] < first_test_week).all()
    assert (test_before["origin_week"] == first_test_week - timedelta(weeks=1)).all()
    assert (test_before["target_week"] >= first_test_week).all()

    before = train_and_predict_fold(con, first_test_week, params=params, num_boost_round=30)
    assert len(before) == 8

    # Mutate ALL sales on or after first_test_week to 999,999
    con.execute(
        "UPDATE weekly_full SET units = 999999.0 WHERE week_start >= CAST(? AS DATE)",
        [first_test_week],
    )

    after = train_and_predict_fold(con, first_test_week, params=params, num_boost_round=30)
    assert (after["actual"] == 999999.0).all()
    np.testing.assert_array_equal(before["lgbm"].to_numpy(), after["lgbm"].to_numpy())
