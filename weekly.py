import duckdb

con = duckdb.connect("data/retail.duckdb")

con.execute("""
CREATE OR REPLACE TABLE weekly_sales AS
WITH good_stores AS (
    SELECT store_id
    FROM sales
    WHERE sales IS NOT NULL
    GROUP BY store_id
    HAVING COUNT(DISTINCT date) >= 1025
)
SELECT
    s.store_id,
    p.hierarchy1_id AS category,
    DATE_TRUNC('week', s.date)::DATE AS week_start,
    SUM(s.sales) AS units
FROM sales AS s
JOIN good_stores AS g
    ON s.store_id = g.store_id
JOIN product_hierarchy AS p
    ON s.product_id = p.product_id
WHERE s.sales IS NOT NULL
  AND s.date BETWEEN DATE '2017-01-02' AND DATE '2019-10-27'
  AND p.hierarchy1_id IN ('H00', 'H01', 'H03')
  AND s.sales <= 1000
GROUP BY s.store_id, p.hierarchy1_id, DATE_TRUNC('week', s.date)::DATE
ORDER BY s.store_id, category, week_start
""")

con.execute("""
CREATE OR REPLACE TABLE weekly_full AS
WITH all_series AS (
    SELECT DISTINCT store_id, category
    FROM weekly_sales
),
all_weeks AS (
    SELECT DISTINCT week_start
    FROM weekly_sales
)
SELECT
    s.store_id,
    s.category,
    w.week_start,
    COALESCE(ws.units, 0.0) AS units,
    (ws.week_start IS NULL) AS was_filled
FROM all_series AS s
CROSS JOIN all_weeks AS w
LEFT JOIN weekly_sales AS ws
    ON s.store_id = ws.store_id
   AND s.category = ws.category
   AND w.week_start = ws.week_start
ORDER BY s.store_id, s.category, w.week_start
""")

print("=== Check weekly_sales totals ===")
con.sql("""
SELECT
    COUNT(DISTINCT store_id) AS stores,
    COUNT(DISTINCT (store_id, category)) AS series,
    COUNT(DISTINCT week_start) AS weeks,
    COUNT(*) AS rows,
    ROUND(SUM(units), 3) AS total_units
FROM weekly_sales
""").show()

print("=== Check weekly_full totals ===")
con.sql("""
SELECT
    COUNT(DISTINCT store_id) AS stores,
    COUNT(DISTINCT (store_id, category)) AS series,
    COUNT(DISTINCT week_start) AS weeks,
    COUNT(*) AS rows,
    COUNT(*) FILTER (WHERE was_filled) AS filled_rows,
    ROUND(SUM(units), 3) AS total_units
FROM weekly_full
""").show()

print("=== Puzzle: missing (store_id, category, week_start) rows ===")
con.sql("""
WITH all_series AS (
    SELECT DISTINCT store_id, category
    FROM weekly_sales
),
all_weeks AS (
    SELECT DISTINCT week_start
    FROM weekly_sales
),
expected AS (
    SELECT s.store_id, s.category, w.week_start
    FROM all_series AS s
    CROSS JOIN all_weeks AS w
)
SELECT
    e.store_id,
    e.category,
    e.week_start
FROM expected AS e
LEFT JOIN weekly_sales AS ws
    ON e.store_id = ws.store_id
   AND e.category = ws.category
   AND e.week_start = ws.week_start
WHERE ws.week_start IS NULL
ORDER BY e.store_id, e.category, e.week_start
""").show(max_rows=50)

print("=== Missing count grouped by store_id and category ===")
con.sql("""
WITH all_series AS (
    SELECT DISTINCT store_id, category
    FROM weekly_sales
),
all_weeks AS (
    SELECT DISTINCT week_start
    FROM weekly_sales
)
SELECT
    s.store_id,
    s.category,
    COUNT(*) AS missing_weeks
FROM all_series AS s
CROSS JOIN all_weeks AS w
LEFT JOIN weekly_sales AS ws
    ON s.store_id = ws.store_id
   AND s.category = ws.category
   AND w.week_start = ws.week_start
WHERE ws.week_start IS NULL
GROUP BY s.store_id, s.category
ORDER BY missing_weeks DESC, s.store_id, s.category
""").show(max_rows=50)
