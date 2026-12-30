import math
import duckdb
import pandas as pd

Z_95 = 1.65


def calc_reorder_qty(
    forecast_4w: float,
    error_std_4w: float,
    stock_on_hand: float,
    z: float = Z_95,
) -> int:
    """Compute 4-week reorder quantity, rounded up and never negative."""
    safety_stock = z * error_std_4w
    raw_order = forecast_4w + safety_stock - stock_on_hand
    return max(0, math.ceil(raw_order))


def main() -> None:
    con = duckdb.connect("data/retail.duckdb")

    print("=== Query 7: stock = 0 vs stock > 0 vs missing (all rows in sales) ===")
    con.sql("""
        SELECT
            CASE
                WHEN stock IS NULL THEN 'missing'
                WHEN stock = 0 THEN 'zero'
                WHEN stock < 0 THEN 'negative'
                ELSE 'in stock'
            END AS stock_status,
            COUNT(*) AS n_rows,
            ROUND(AVG(sales), 4) AS avg_sales,
            ROUND(AVG(CASE WHEN sales = 0 THEN 1.0 ELSE 0.0 END) * 100, 2) AS pct_zero_sales,
            COUNT(*) FILTER (WHERE sales IS NULL) AS null_sales_rows
        FROM sales
        GROUP BY 1
        ORDER BY n_rows DESC
    """).show()

    # Build period-13 reorder inputs (error_std strictly from folds 1..12)
    reorder_df = con.execute("""
        WITH fold_err AS (
            SELECT
                fold,
                store_id,
                category,
                SUM(actual) - SUM(lgbm) AS err_4w
            FROM model_backtest_preds
            WHERE fold <= 12
            GROUP BY fold, store_id, category
        ),
        ss AS (
            SELECT
                store_id,
                category,
                STDDEV_SAMP(err_4w) AS error_std_4w
            FROM fold_err
            GROUP BY store_id, category
        ),
        f13 AS (
            SELECT
                store_id,
                category,
                SUM(lgbm) AS forecast_4w,
                SUM(actual) AS actual_4w
            FROM model_backtest_preds
            WHERE fold = 13
            GROUP BY store_id, category
        ),
        soh AS (
            SELECT
                s.store_id,
                p.hierarchy1_id AS category,
                SUM(s.stock) AS stock_on_hand
            FROM sales AS s
            JOIN product_hierarchy AS p
                ON s.product_id = p.product_id
            WHERE s.date = DATE '2019-09-29'
              AND p.hierarchy1_id IN ('H00', 'H01', 'H03')
              AND s.store_id IN (SELECT DISTINCT store_id FROM weekly_full)
            GROUP BY s.store_id, p.hierarchy1_id
        )
        SELECT
            f13.store_id,
            f13.category,
            f13.forecast_4w,
            ss.error_std_4w,
            COALESCE(soh.stock_on_hand, 0.0) AS stock_on_hand,
            f13.actual_4w
        FROM f13
        JOIN ss USING (store_id, category)
        LEFT JOIN soh USING (store_id, category)
        ORDER BY f13.store_id, f13.category
    """).df()

    reorder_df["safety_stock"] = Z_95 * reorder_df["error_std_4w"]
    reorder_df["order_qty"] = [
        calc_reorder_qty(fc, sd, soh)
        for fc, sd, soh in zip(
            reorder_df["forecast_4w"],
            reorder_df["error_std_4w"],
            reorder_df["stock_on_hand"],
        )
    ]
    reorder_df["available_units"] = reorder_df["stock_on_hand"] + reorder_df["order_qty"]
    reorder_df["covered"] = reorder_df["available_units"] >= reorder_df["actual_4w"]
    reorder_df["shortfall"] = (reorder_df["actual_4w"] - reorder_df["available_units"]).clip(lower=0.0)

    con.register("reorder_df_reg", reorder_df)
    con.execute("CREATE OR REPLACE TABLE reorder_plan AS SELECT * FROM reorder_df_reg")
    con.unregister("reorder_df_reg")

    print("=== Reorder plan check (Period 13: 2019-09-30 to 2019-10-27) ===")
    con.sql("""
        SELECT
            COUNT(*) AS total_series,
            COUNT(*) FILTER (WHERE order_qty > 0) AS series_needing_order,
            SUM(order_qty) AS total_order_units,
            ROUND(SUM(forecast_4w), 1) AS total_forecast_4w,
            ROUND(SUM(safety_stock), 1) AS total_safety_stock,
            ROUND(SUM(stock_on_hand), 1) AS total_stock_on_hand,
            ROUND(SUM(actual_4w), 1) AS total_actual_4w
        FROM reorder_plan
    """).show()

    print("=== Step 4: Simulation check (stock + order >= actual sales) ===")
    con.sql("""
        SELECT
            COUNT(*) AS total_series,
            COUNT(*) FILTER (WHERE covered) AS covered_series,
            COUNT(*) FILTER (WHERE NOT covered) AS stockout_series,
            ROUND(AVG(CASE WHEN covered THEN 1.0 ELSE 0.0 END) * 100, 2) AS would_have_covered_pct,
            ROUND(SUM(shortfall), 1) AS total_shortfall_units,
            ROUND((1 - SUM(shortfall) / SUM(actual_4w)) * 100, 2) AS unit_fill_rate_pct
        FROM reorder_plan
    """).show()

    print("=== Would have covered by category ===")
    con.sql("""
        SELECT
            category,
            COUNT(*) AS n_series,
            COUNT(*) FILTER (WHERE order_qty > 0) AS n_ordered,
            SUM(order_qty) AS total_order,
            COUNT(*) FILTER (WHERE covered) AS covered_series,
            ROUND(AVG(CASE WHEN covered THEN 1.0 ELSE 0.0 END) * 100, 2) AS would_have_covered_pct,
            ROUND((SUM(forecast_4w) - SUM(actual_4w)) / SUM(actual_4w) * 100, 2) AS fc_bias_pct,
            ROUND(SUM(shortfall), 1) AS shortfall_units
        FROM reorder_plan
        GROUP BY category
        ORDER BY category
    """).show()

    print("=== Service level: ordered vs not ordered ===")
    con.sql("""
        SELECT
            CASE WHEN order_qty > 0 THEN 'ordered (>0)' ELSE 'no order (0)' END AS bucket,
            COUNT(*) AS n_series,
            COUNT(*) FILTER (WHERE covered) AS covered_series,
            ROUND(AVG(CASE WHEN covered THEN 1.0 ELSE 0.0 END) * 100, 2) AS service_level_pct,
            ROUND(SUM(shortfall), 1) AS shortfall_units
        FROM reorder_plan
        GROUP BY 1
        ORDER BY 1
    """).show()

    # Step 5: Store x Product inventory flags using last 4 weeks ending 2019-09-29
    # Includes 'likely_out_of_stock' for pairs that sold in Sep 2-29, have no row
    # on Sep 29, and whose last recorded stock on/before Sep 29 was 0.
    con.execute("""
        CREATE OR REPLACE TABLE inventory_flags AS
        WITH recent_sales AS (
            SELECT
                s.store_id,
                s.product_id,
                p.hierarchy1_id AS category,
                SUM(s.sales) AS sales_4w,
                SUM(s.sales) / 4.0 AS avg_weekly_sales
            FROM sales AS s
            JOIN product_hierarchy AS p
                ON s.product_id = p.product_id
            WHERE s.date BETWEEN DATE '2019-09-02' AND DATE '2019-09-29'
              AND s.sales IS NOT NULL
              AND s.sales <= 1000
              AND p.hierarchy1_id IN ('H00', 'H01', 'H03')
              AND s.store_id IN (SELECT DISTINCT store_id FROM weekly_full)
            GROUP BY s.store_id, s.product_id, p.hierarchy1_id
        ),
        soh AS (
            SELECT
                s.store_id,
                s.product_id,
                p.hierarchy1_id AS category,
                s.stock AS stock_on_hand,
                s.date AS last_stock_date
            FROM sales AS s
            JOIN product_hierarchy AS p
                ON s.product_id = p.product_id
            WHERE s.date = DATE '2019-09-29'
              AND s.stock IS NOT NULL
              AND p.hierarchy1_id IN ('H00', 'H01', 'H03')
              AND s.store_id IN (SELECT DISTINCT store_id FROM weekly_full)
        ),
        last_stock AS (
            SELECT
                s.store_id,
                s.product_id,
                arg_max(s.stock, s.date) AS last_stock_val,
                MAX(s.date) AS last_stock_date
            FROM sales AS s
            WHERE s.date <= DATE '2019-09-29'
              AND s.stock IS NOT NULL
              AND s.store_id IN (SELECT DISTINCT store_id FROM weekly_full)
            GROUP BY s.store_id, s.product_id
        ),
        on_sep29_flags AS (
            SELECT
                soh.store_id,
                soh.product_id,
                soh.category,
                soh.stock_on_hand,
                soh.last_stock_date,
                COALESCE(r.sales_4w, 0.0) AS sales_4w,
                COALESCE(r.avg_weekly_sales, 0.0) AS avg_weekly_sales,
                CASE
                    WHEN COALESCE(r.avg_weekly_sales, 0.0) > 0
                        THEN soh.stock_on_hand / r.avg_weekly_sales
                    ELSE NULL
                END AS weeks_of_cover,
                CASE
                    WHEN COALESCE(r.avg_weekly_sales, 0.0) > 0
                     AND soh.stock_on_hand / r.avg_weekly_sales < 1.0
                        THEN 'stockout_risk'
                    WHEN (COALESCE(r.avg_weekly_sales, 0.0) > 0
                          AND soh.stock_on_hand / r.avg_weekly_sales > 12.0)
                      OR (COALESCE(r.avg_weekly_sales, 0.0) = 0.0
                          AND soh.stock_on_hand > 0)
                        THEN 'slow_moving'
                    ELSE 'healthy'
                END AS flag
            FROM soh
            LEFT JOIN recent_sales AS r
                ON soh.store_id = r.store_id
               AND soh.product_id = r.product_id
        ),
        likely_oos AS (
            SELECT
                r.store_id,
                r.product_id,
                r.category,
                0.0 AS stock_on_hand,
                ls.last_stock_date,
                r.sales_4w,
                r.avg_weekly_sales,
                0.0 AS weeks_of_cover,
                'likely_out_of_stock' AS flag
            FROM recent_sales AS r
            LEFT JOIN soh
                ON r.store_id = soh.store_id
               AND r.product_id = soh.product_id
            JOIN last_stock AS ls
                ON r.store_id = ls.store_id
               AND r.product_id = ls.product_id
            WHERE soh.store_id IS NULL
              AND r.sales_4w > 0
              AND ls.last_stock_val = 0
        )
        SELECT * FROM on_sep29_flags
        UNION ALL
        SELECT * FROM likely_oos
        ORDER BY
            CASE flag
                WHEN 'likely_out_of_stock' THEN 1
                WHEN 'stockout_risk' THEN 2
                WHEN 'healthy' THEN 3
                ELSE 4
            END,
            sales_4w DESC,
            store_id,
            product_id
    """)

    print("=== Step 5: Store x product inventory flags (as of 2019-09-29) ===")
    con.sql("""
        SELECT
            flag,
            COUNT(*) AS n_store_products,
            ROUND(COUNT(*) * 100.0 / SUM(COUNT(*)) OVER (), 2) AS pct_of_total,
            ROUND(SUM(stock_on_hand), 1) AS total_stock_units,
            ROUND(SUM(sales_4w), 1) AS total_sales_4w,
            ROUND(SUM(avg_weekly_sales), 1) AS total_avg_weekly_sales,
            ROUND(SUM(stock_on_hand) * 100.0 / SUM(SUM(stock_on_hand)) OVER (), 2) AS pct_of_stock,
            ROUND(SUM(avg_weekly_sales) * 100.0 / SUM(SUM(avg_weekly_sales)) OVER (), 2) AS pct_of_weekly_sales
        FROM inventory_flags
        GROUP BY flag
        ORDER BY n_store_products DESC
    """).show()

    print("=== Inventory flags by category ===")
    con.sql("""
        SELECT
            category,
            COUNT(*) AS total,
            COUNT(*) FILTER (WHERE flag = 'likely_out_of_stock') AS likely_out_of_stock,
            COUNT(*) FILTER (WHERE flag = 'stockout_risk') AS stockout_risk,
            COUNT(*) FILTER (WHERE flag = 'slow_moving') AS slow_moving,
            COUNT(*) FILTER (WHERE flag = 'healthy') AS healthy
        FROM inventory_flags
        GROUP BY category
        ORDER BY category
    """).show()

    # Step 6: Sell-through by category for 2–29 Sep 2019
    con.execute("""
        CREATE OR REPLACE TABLE sell_through AS
        WITH sold AS (
            SELECT
                p.hierarchy1_id AS category,
                SUM(s.sales) AS units_sold
            FROM sales AS s
            JOIN product_hierarchy AS p
                ON s.product_id = p.product_id
            WHERE s.date BETWEEN DATE '2019-09-02' AND DATE '2019-09-29'
              AND s.sales IS NOT NULL
              AND s.sales <= 1000
              AND p.hierarchy1_id IN ('H00', 'H01', 'H03')
              AND s.store_id IN (SELECT DISTINCT store_id FROM weekly_full)
            GROUP BY p.hierarchy1_id
        ),
        closing AS (
            SELECT
                p.hierarchy1_id AS category,
                SUM(s.stock) AS closing_stock
            FROM sales AS s
            JOIN product_hierarchy AS p
                ON s.product_id = p.product_id
            WHERE s.date = DATE '2019-09-29'
              AND s.stock IS NOT NULL
              AND p.hierarchy1_id IN ('H00', 'H01', 'H03')
              AND s.store_id IN (SELECT DISTINCT store_id FROM weekly_full)
            GROUP BY p.hierarchy1_id
        )
        SELECT
            s.category,
            s.units_sold,
            c.closing_stock,
            s.units_sold / (s.units_sold + c.closing_stock) * 100.0 AS sell_through_pct
        FROM sold AS s
        JOIN closing AS c USING (category)
        UNION ALL
        SELECT
            'Overall' AS category,
            SUM(s.units_sold) AS units_sold,
            SUM(c.closing_stock) AS closing_stock,
            SUM(s.units_sold) / (SUM(s.units_sold) + SUM(c.closing_stock)) * 100.0 AS sell_through_pct
        FROM sold AS s
        JOIN closing AS c USING (category)
        ORDER BY CASE category WHEN 'H00' THEN 1 WHEN 'H01' THEN 2 WHEN 'H03' THEN 3 ELSE 4 END
    """)

    print("=== Sell-through by category (2019-09-02 to 2019-09-29) ===")
    con.sql("""
        SELECT
            category,
            ROUND(units_sold, 1) AS units_sold,
            ROUND(closing_stock, 1) AS closing_stock,
            ROUND(sell_through_pct, 1) AS sell_through_pct
        FROM sell_through
    """).show()


if __name__ == "__main__":
    main()
