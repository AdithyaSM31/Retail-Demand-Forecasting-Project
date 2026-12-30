import duckdb

con = duckdb.connect("data/retail.duckdb", read_only=True)

con.execute("""
CREATE OR REPLACE TEMP TABLE baseline_preds AS
WITH test_weeks AS (
    SELECT
        store_id,
        category,
        week_start,
        units AS actual
    FROM weekly_full
    WHERE week_start BETWEEN DATE '2019-09-30' AND DATE '2019-10-21'
),
moving_avg AS (
    SELECT
        store_id,
        category,
        AVG(units) AS ma_4w
    FROM weekly_full
    WHERE week_start BETWEEN DATE '2019-09-02' AND DATE '2019-09-23'
    GROUP BY store_id, category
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
""")

print("=== Test set check ===")
con.sql("""
SELECT
    COUNT(*) AS rows,
    COUNT(DISTINCT (store_id, category)) AS series,
    COUNT(DISTINCT week_start) AS weeks,
    MIN(week_start) AS min_week,
    MAX(week_start) AS max_week,
    ROUND(SUM(actual), 3) AS total_actual,
    COUNT(*) FILTER (WHERE seasonal_naive IS NULL) AS sn_nulls,
    COUNT(*) FILTER (WHERE moving_avg_4w IS NULL) AS ma_nulls
FROM baseline_preds
""").show()

print("=== Overall scores ===")
con.sql("""
SELECT
    method,
    ROUND(SUM(ABS(forecast - actual)) / SUM(actual) * 100, 2) AS wape_pct,
    ROUND(SUM(forecast - actual) / SUM(actual) * 100, 2) AS bias_pct,
    ROUND(SUM(actual), 3) AS total_actual,
    ROUND(SUM(forecast), 3) AS total_forecast
FROM (
    SELECT 'seasonal_naive' AS method, actual, seasonal_naive AS forecast FROM baseline_preds
    UNION ALL
    SELECT 'moving_avg_4w' AS method, actual, moving_avg_4w AS forecast FROM baseline_preds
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
    SELECT category, 'seasonal_naive' AS method, actual, seasonal_naive AS forecast FROM baseline_preds
    UNION ALL
    SELECT category, 'moving_avg_4w' AS method, actual, moving_avg_4w AS forecast FROM baseline_preds
)
GROUP BY category, method
ORDER BY category, wape_pct
""").show()

print("=== Series wins (out of 351, by total absolute error / WAPE per series) ===")
con.sql("""
WITH series_err AS (
    SELECT
        store_id,
        category,
        SUM(ABS(seasonal_naive - actual)) AS sn_abs_err,
        SUM(ABS(moving_avg_4w - actual)) AS ma_abs_err
    FROM baseline_preds
    GROUP BY store_id, category
)
SELECT
    CASE
        WHEN sn_abs_err < ma_abs_err THEN 'seasonal_naive'
        WHEN ma_abs_err < sn_abs_err THEN 'moving_avg_4w'
        ELSE 'tie'
    END AS winner,
    COUNT(*) AS n_series
FROM series_err
GROUP BY 1
ORDER BY n_series DESC
""").show()

print("=== Series wins by category ===")
con.sql("""
WITH series_err AS (
    SELECT
        store_id,
        category,
        SUM(ABS(seasonal_naive - actual)) AS sn_abs_err,
        SUM(ABS(moving_avg_4w - actual)) AS ma_abs_err
    FROM baseline_preds
    GROUP BY store_id, category
)
SELECT
    category,
    COUNT(*) FILTER (WHERE sn_abs_err < ma_abs_err) AS seasonal_naive_wins,
    COUNT(*) FILTER (WHERE ma_abs_err < sn_abs_err) AS moving_avg_wins,
    COUNT(*) FILTER (WHERE sn_abs_err = ma_abs_err) AS ties
FROM series_err
GROUP BY category
ORDER BY category
""").show()
