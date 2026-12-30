import duckdb

con = duckdb.connect("data/retail.duckdb", read_only=True)

queries = {
    "0. Schema check (column names & inferred types)": """
        SELECT table_name, column_name, data_type
        FROM information_schema.columns
        WHERE table_name IN ('sales', 'product_hierarchy', 'store_cities')
        ORDER BY table_name, ordinal_position
    """,
    "1. Date range, stores, and products": """
        SELECT
            MIN(date) AS first_date,
            MAX(date) AS last_date,
            COUNT(DISTINCT store_id) AS n_stores,
            COUNT(DISTINCT product_id) AS n_products,
            COUNT(*) AS total_rows
        FROM sales
    """,
    "2. Duplicate (store_id, product_id, date) count": """
        SELECT COUNT(*) AS duplicate_keys
        FROM (
            SELECT store_id, product_id, date
            FROM sales
            GROUP BY store_id, product_id, date
            HAVING COUNT(*) > 1
        )
    """,
    "3. Missing (NULL) and negative values in sales, stock, price": """
        SELECT
            COUNT(*) AS total_rows,
            COUNT(*) FILTER (WHERE sales IS NULL) AS sales_nulls,
            COUNT(*) FILTER (WHERE sales < 0) AS sales_neg,
            COUNT(*) FILTER (WHERE stock IS NULL) AS stock_nulls,
            COUNT(*) FILTER (WHERE stock < 0) AS stock_neg,
            COUNT(*) FILTER (WHERE price IS NULL) AS price_nulls,
            COUNT(*) FILTER (WHERE price < 0) AS price_neg
        FROM sales
    """,
    "4. Row count and total sales by month": """
        SELECT
            DATE_TRUNC('month', date)::DATE AS month,
            COUNT(DISTINCT date) AS n_days,
            COUNT(*) AS row_count,
            SUM(sales) AS total_sales,
            COUNT(*) FILTER (WHERE sales IS NULL) AS null_sales
        FROM sales
        GROUP BY 1
        ORDER BY 1
    """,
    "5. Total sales by hierarchy1_id (LEFT JOIN)": """
        SELECT
            COALESCE(p.hierarchy1_id, '<UNMATCHED>') AS hierarchy1_id,
            COUNT(*) AS row_count,
            COUNT(DISTINCT s.product_id) AS n_products,
            SUM(s.sales) AS total_sales
        FROM sales AS s
        LEFT JOIN product_hierarchy AS p
            ON s.product_id = p.product_id
        GROUP BY 1
        ORDER BY total_sales DESC NULLS LAST
    """,
    "6. Stock sanity check: today stock vs (yesterday stock - today sales)": """
        WITH lagged AS (
            SELECT
                store_id,
                product_id,
                date,
                sales,
                stock,
                LAG(date) OVER (PARTITION BY store_id, product_id ORDER BY date) AS prev_date,
                LAG(stock) OVER (PARTITION BY store_id, product_id ORDER BY date) AS prev_stock
            FROM sales
        ),
        diffs AS (
            SELECT
                *,
                stock - (prev_stock - sales) AS stock_diff,
                DATEDIFF('day', prev_date, date) AS day_gap
            FROM lagged
            WHERE prev_stock IS NOT NULL
              AND stock IS NOT NULL
              AND sales IS NOT NULL
        )
        SELECT
            COUNT(*) AS compared_rows,
            COUNT(*) FILTER (WHERE day_gap = 1) AS consecutive_day_rows,
            COUNT(*) FILTER (WHERE day_gap = 1 AND stock_diff = 0) AS exact_match,
            COUNT(*) FILTER (WHERE day_gap = 1 AND stock_diff > 0) AS stock_higher,
            COUNT(*) FILTER (WHERE day_gap = 1 AND stock_diff < 0) AS stock_lower,
            COUNT(*) FILTER (WHERE day_gap > 1) AS non_consecutive_rows
        FROM diffs
    """,
}

for title, sql in queries.items():
    print(f"\n=== {title} ===")
    con.sql(sql).show(max_rows=50)
