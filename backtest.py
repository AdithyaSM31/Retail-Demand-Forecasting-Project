from datetime import date, timedelta
import duckdb
import pandas as pd


def make_forecasts(con: duckdb.DuckDBPyConnection, first_test_week: date) -> pd.DataFrame:
    """Return 4-week-ahead baseline forecasts starting at first_test_week."""
    query = """
    WITH params AS (
        SELECT CAST(? AS DATE) AS first_test_week
    ),
    test_weeks AS (
        SELECT
            w.store_id,
            w.category,
            w.week_start,
            w.units AS actual
        FROM weekly_full AS w, params AS p
        WHERE w.week_start BETWEEN p.first_test_week
                               AND (p.first_test_week + INTERVAL 3 WEEK)::DATE
    ),
    moving_avg AS (
        SELECT
            w.store_id,
            w.category,
            AVG(w.units) AS ma_4w
        FROM weekly_full AS w, params AS p
        WHERE w.week_start BETWEEN (p.first_test_week - INTERVAL 4 WEEK)::DATE
                               AND (p.first_test_week - INTERVAL 1 WEEK)::DATE
        GROUP BY w.store_id, w.category
    )
    SELECT
        t.store_id,
        t.category,
        t.week_start,
        t.actual,
        sn.units AS seasonal_naive,
        ma.ma_4w AS moving_avg_4w
    FROM test_weeks AS t
    LEFT JOIN weekly_full AS sn
        ON t.store_id = sn.store_id
       AND t.category = sn.category
       AND sn.week_start = (t.week_start - INTERVAL 52 WEEK)::DATE
    LEFT JOIN moving_avg AS ma
        ON t.store_id = ma.store_id
       AND t.category = ma.category
    ORDER BY t.store_id, t.category, t.week_start
    """
    return con.execute(query, [first_test_week]).df()


def main() -> None:
    con = duckdb.connect("data/retail.duckdb")

    start = date(2018, 10, 29)
    frames = []
    for fold in range(1, 14):
        first_test_week = start + timedelta(weeks=4 * (fold - 1))
        df = make_forecasts(con, first_test_week)
        df.insert(0, "fold", fold)
        frames.append(df)

    all_preds = pd.concat(frames, ignore_index=True)
    con.register("all_preds_df", all_preds)
    con.execute("CREATE OR REPLACE TABLE backtest_preds AS SELECT * FROM all_preds_df")
    con.unregister("all_preds_df")

    print("=== Backtest check ===")
    con.sql("""
        SELECT
            COUNT(*) AS rows,
            COUNT(DISTINCT fold) AS folds,
            COUNT(DISTINCT (store_id, category)) AS series,
            MIN(week_start)::DATE AS first_week,
            MAX(week_start)::DATE AS last_week,
            ROUND(SUM(actual), 3) AS total_actual,
            COUNT(*) FILTER (WHERE seasonal_naive IS NULL OR moving_avg_4w IS NULL) AS missing_forecasts
        FROM backtest_preds
    """).show()

    print("=== Scores overall ===")
    con.sql("""
        SELECT
            method,
            ROUND(SUM(actual), 3) AS total_actual,
            ROUND(SUM(ABS(forecast - actual)) / SUM(actual) * 100, 2) AS wape_pct,
            ROUND(SUM(forecast - actual) / SUM(actual) * 100, 2) AS bias_pct
        FROM (
            SELECT 'moving_avg_4w' AS method, actual, moving_avg_4w AS forecast FROM backtest_preds
            UNION ALL
            SELECT 'seasonal_naive' AS method, actual, seasonal_naive AS forecast FROM backtest_preds
        )
        GROUP BY method
        ORDER BY wape_pct
    """).show()

    print("=== Scores by category ===")
    con.sql("""
        SELECT
            category,
            method,
            ROUND(SUM(actual), 3) AS total_actual,
            ROUND(SUM(ABS(forecast - actual)) / SUM(actual) * 100, 2) AS wape_pct,
            ROUND(SUM(forecast - actual) / SUM(actual) * 100, 2) AS bias_pct
        FROM (
            SELECT category, 'moving_avg_4w' AS method, actual, moving_avg_4w AS forecast FROM backtest_preds
            UNION ALL
            SELECT category, 'seasonal_naive' AS method, actual, seasonal_naive AS forecast FROM backtest_preds
        )
        GROUP BY category, method
        ORDER BY category, wape_pct
    """).show()

    print("=== Scores by period (fold 1 to 13) ===")
    con.sql("""
        SELECT
            fold,
            MIN(week_start)::DATE AS start_week,
            MAX(week_start)::DATE AS end_week,
            ROUND(SUM(actual), 1) AS actual_units,
            ROUND(SUM(ABS(moving_avg_4w - actual)) / SUM(actual) * 100, 2) AS ma_wape,
            ROUND(SUM(moving_avg_4w - actual) / SUM(actual) * 100, 2) AS ma_bias,
            ROUND(SUM(ABS(seasonal_naive - actual)) / SUM(actual) * 100, 2) AS sn_wape,
            ROUND(SUM(seasonal_naive - actual) / SUM(actual) * 100, 2) AS sn_bias,
            CASE
                WHEN SUM(ABS(seasonal_naive - actual)) < SUM(ABS(moving_avg_4w - actual))
                    THEN 'seasonal_naive'
                ELSE 'moving_avg_4w'
            END AS winner
        FROM backtest_preds
        GROUP BY fold
        ORDER BY fold
    """).show(max_rows=20)


if __name__ == "__main__":
    main()
