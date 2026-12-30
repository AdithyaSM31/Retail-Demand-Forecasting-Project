from datetime import date, timedelta
import duckdb
import pandas as pd

from backtest import make_forecasts


def _make_sample_con() -> duckdb.DuckDBPyConnection:
    """Create an in-memory DuckDB with 60 weeks of synthetic data for 2 series."""
    con = duckdb.connect(":memory:")
    start = date(2018, 1, 1)
    rows = []
    for store_id, category, base in [("S1", "H00", 100.0), ("S2", "H03", 10.0)]:
        for w in range(60):
            week_start = start + timedelta(weeks=w)
            units = base + (w % 7) * 5.0
            rows.append((store_id, category, week_start, units, False))

    df = pd.DataFrame(
        rows, columns=["store_id", "category", "week_start", "units", "was_filled"]
    )
    con.register("sample_df", df)
    con.execute("CREATE TABLE weekly_full AS SELECT * FROM sample_df")
    con.unregister("sample_df")
    return con


def test_no_future_leakage() -> None:
    con = _make_sample_con()
    first_test_week = date(2019, 1, 14)  # week index 54 (52 weeks after 2018-01-15)

    before = make_forecasts(con, first_test_week)
    assert len(before) == 8  # 2 series * 4 test weeks
    assert before["seasonal_naive"].notna().all()
    assert before["moving_avg_4w"].notna().all()

    # Overwrite all actuals on or after first_test_week with 999,999
    con.execute(
        "UPDATE weekly_full SET units = 999999.0 WHERE week_start >= CAST(? AS DATE)",
        [first_test_week],
    )

    after = make_forecasts(con, first_test_week)

    # Confirm the future actuals really changed
    assert (after["actual"] == 999999.0).all()

    # Forecasts must be identical
    pd.testing.assert_series_equal(before["seasonal_naive"], after["seasonal_naive"])
    pd.testing.assert_series_equal(before["moving_avg_4w"], after["moving_avg_4w"])
