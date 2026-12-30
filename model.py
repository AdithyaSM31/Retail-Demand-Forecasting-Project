from datetime import date, timedelta
import duckdb
import lightgbm as lgb
import numpy as np
import pandas as pd

FEATURE_COLS = [
    "lag_0",
    "lag_1",
    "lag_2",
    "lag_3",
    "ma_4",
    "ma_13",
    "ma_52",
    "same_week_last_year",
    "horizon",
    "week_of_year",
    "store_id",
    "category",
]

CAT_COLS = ["store_id", "category"]

DEFAULT_PARAMS = {
    "objective": "regression_l1",
    "learning_rate": 0.05,
    "num_leaves": 31,
    "min_data_in_leaf": 50,
    "seed": 42,
    "num_threads": 0,
    "verbose": -1,
    "force_col_wise": True,
}
DEFAULT_NUM_BOOST_ROUND = 200


def build_features(
    con: duckdb.DuckDBPyConnection,
    first_test_week: date,
    min_history_weeks: int = 52,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Build strictly leak-free train and test feature frames for one fold.

    Training rows keep only examples where target_week < first_test_week
    (NOT merely origin_week < first_test_week).
    Test rows use origin_week = first_test_week - 1 week and horizons 1..4.
    """
    sql = """
    WITH params AS (
        SELECT
            CAST(? AS DATE) AS first_test_week,
            CAST(? AS INTEGER) AS min_hist
    ),
    origin_feats AS (
        SELECT
            store_id,
            category,
            week_start AS origin_week,
            units AS lag_0,
            LAG(units, 1) OVER w AS lag_1,
            LAG(units, 2) OVER w AS lag_2,
            LAG(units, 3) OVER w AS lag_3,
            AVG(units) OVER (
                PARTITION BY store_id, category
                ORDER BY week_start
                ROWS BETWEEN 3 PRECEDING AND CURRENT ROW
            ) AS ma_4,
            AVG(units) OVER (
                PARTITION BY store_id, category
                ORDER BY week_start
                ROWS BETWEEN 12 PRECEDING AND CURRENT ROW
            ) AS ma_13,
            AVG(units) OVER (
                PARTITION BY store_id, category
                ORDER BY week_start
                ROWS BETWEEN 51 PRECEDING AND CURRENT ROW
            ) AS ma_52,
            COUNT(units) OVER (
                PARTITION BY store_id, category
                ORDER BY week_start
                ROWS BETWEEN 51 PRECEDING AND CURRENT ROW
            ) AS hist_cnt
        FROM weekly_full
        WINDOW w AS (PARTITION BY store_id, category ORDER BY week_start)
    ),
    horizons(horizon) AS (
        VALUES (1), (2), (3), (4)
    ),
    expanded AS (
        SELECT
            o.store_id,
            o.category,
            o.origin_week,
            h.horizon,
            (o.origin_week + (h.horizon * INTERVAL 1 WEEK))::DATE AS target_week,
            EXTRACT(WEEK FROM (o.origin_week + (h.horizon * INTERVAL 1 WEEK))::DATE)::INTEGER AS week_of_year,
            o.lag_0,
            o.lag_1,
            o.lag_2,
            o.lag_3,
            o.ma_4,
            o.ma_13,
            o.ma_52,
            sn.units AS same_week_last_year,
            tgt.units AS target_units
        FROM origin_feats AS o
        CROSS JOIN horizons AS h
        JOIN params AS p
            ON o.hist_cnt >= p.min_hist
           AND o.origin_week <= (p.first_test_week - INTERVAL 1 WEEK)::DATE
        LEFT JOIN weekly_full AS sn
            ON o.store_id = sn.store_id
           AND o.category = sn.category
           AND sn.week_start = (
               (o.origin_week + (h.horizon * INTERVAL 1 WEEK))::DATE - INTERVAL 52 WEEK
           )::DATE
        LEFT JOIN weekly_full AS tgt
            ON o.store_id = tgt.store_id
           AND o.category = tgt.category
           AND tgt.week_start = (o.origin_week + (h.horizon * INTERVAL 1 WEEK))::DATE
    )
    SELECT *
    FROM expanded
    WHERE same_week_last_year IS NOT NULL
      AND target_units IS NOT NULL
    ORDER BY store_id, category, origin_week, horizon
    """
    df = con.execute(sql, [first_test_week, min_history_weeks]).df()
    df["target_week"] = pd.to_datetime(df["target_week"]).dt.date
    df["origin_week"] = pd.to_datetime(df["origin_week"]).dt.date

    cutoff = first_test_week
    test_origin = first_test_week - timedelta(weeks=1)

    train_df = df[df["target_week"] < cutoff].copy()
    test_df = df[df["origin_week"] == test_origin].copy()
    return train_df, test_df


def train_and_predict_fold(
    con: duckdb.DuckDBPyConnection,
    first_test_week: date,
    params: dict | None = None,
    num_boost_round: int = DEFAULT_NUM_BOOST_ROUND,
    min_history_weeks: int = 52,
) -> pd.DataFrame:
    """Train LightGBM strictly before first_test_week and predict the 4 test weeks."""
    model_params = dict(DEFAULT_PARAMS)
    if params:
        model_params.update(params)

    train_df, test_df = build_features(
        con, first_test_week, min_history_weeks=min_history_weeks
    )

    # Fit categorical encoding strictly on training data
    for col in CAT_COLS:
        categories = sorted(train_df[col].unique().tolist())
        dtype = pd.CategoricalDtype(categories=categories)
        train_df[col] = train_df[col].astype(dtype)
        test_df[col] = test_df[col].astype(dtype)

    dtrain = lgb.Dataset(
        train_df[FEATURE_COLS],
        label=train_df["target_units"],
        categorical_feature=CAT_COLS,
        free_raw_data=True,
    )
    booster = lgb.train(
        model_params,
        dtrain,
        num_boost_round=num_boost_round,
    )

    preds = np.clip(booster.predict(test_df[FEATURE_COLS]), 0.0, None)
    out = test_df[["store_id", "category", "target_week", "target_units"]].copy()
    out = out.rename(columns={"target_week": "week_start", "target_units": "actual"})
    out["lgbm"] = preds
    out["train_rows"] = len(train_df)
    return out.sort_values(["store_id", "category", "week_start"]).reset_index(drop=True)


def main() -> None:
    con = duckdb.connect("data/retail.duckdb")

    start = date(2018, 10, 29)
    frames = []
    for fold in range(1, 14):
        first_test_week = start + timedelta(weeks=4 * (fold - 1))
        df = train_and_predict_fold(con, first_test_week)
        df.insert(0, "fold", fold)
        n_train = int(df["train_rows"].iloc[0])
        df = df.drop(columns=["train_rows"])
        frames.append(df)
        print(f"Fold {fold:2d} ({first_test_week}): trained on {n_train:,} rows, predicted {len(df):,} rows")

    lgbm_preds = pd.concat(frames, ignore_index=True)
    con.register("lgbm_preds_df", lgbm_preds)
    con.execute("""
        CREATE OR REPLACE TABLE model_backtest_preds AS
        SELECT
            b.fold,
            b.store_id,
            b.category,
            b.week_start::DATE AS week_start,
            b.actual,
            b.moving_avg_4w,
            b.seasonal_naive,
            l.lgbm
        FROM backtest_preds AS b
        JOIN lgbm_preds_df AS l
            ON b.fold = l.fold
           AND b.store_id = l.store_id
           AND b.category = l.category
           AND b.week_start::DATE = l.week_start::DATE
        ORDER BY b.fold, b.store_id, b.category, b.week_start
    """)
    con.unregister("lgbm_preds_df")

    print("\n=== Combined backtest check ===")
    con.sql("""
        SELECT
            COUNT(*) AS rows,
            COUNT(DISTINCT fold) AS folds,
            ROUND(SUM(actual), 3) AS total_actual,
            COUNT(*) FILTER (WHERE lgbm IS NULL OR moving_avg_4w IS NULL OR seasonal_naive IS NULL) AS missing_preds
        FROM model_backtest_preds
    """).show()

    print("=== Overall scores (all 13 folds) ===")
    con.sql("""
        SELECT
            method,
            ROUND(SUM(ABS(forecast - actual)) / SUM(actual) * 100, 2) AS wape_pct,
            ROUND(SUM(forecast - actual) / SUM(actual) * 100, 2) AS bias_pct
        FROM (
            SELECT 'lgbm' AS method, actual, lgbm AS forecast FROM model_backtest_preds
            UNION ALL
            SELECT 'moving_avg_4w' AS method, actual, moving_avg_4w AS forecast FROM model_backtest_preds
            UNION ALL
            SELECT 'seasonal_naive' AS method, actual, seasonal_naive AS forecast FROM model_backtest_preds
        )
        GROUP BY method
        ORDER BY wape_pct
    """).show()

    print("=== Scores by split (Folds 1-9 vs Folds 10-13) ===")
    con.sql("""
        SELECT
            CASE WHEN fold <= 9 THEN 'folds_01_09' ELSE 'folds_10_13' END AS split,
            method,
            ROUND(SUM(ABS(forecast - actual)) / SUM(actual) * 100, 2) AS wape_pct,
            ROUND(SUM(forecast - actual) / SUM(actual) * 100, 2) AS bias_pct
        FROM (
            SELECT fold, 'lgbm' AS method, actual, lgbm AS forecast FROM model_backtest_preds
            UNION ALL
            SELECT fold, 'moving_avg_4w' AS method, actual, moving_avg_4w AS forecast FROM model_backtest_preds
            UNION ALL
            SELECT fold, 'seasonal_naive' AS method, actual, seasonal_naive AS forecast FROM model_backtest_preds
        )
        GROUP BY split, method
        ORDER BY split, wape_pct
    """).show()

    print("=== Scores by category ===")
    con.sql("""
        SELECT
            category,
            method,
            ROUND(SUM(actual), 1) AS total_actual,
            ROUND(SUM(ABS(forecast - actual)) / SUM(actual) * 100, 2) AS wape_pct,
            ROUND(SUM(forecast - actual) / SUM(actual) * 100, 2) AS bias_pct
        FROM (
            SELECT category, 'lgbm' AS method, actual, lgbm AS forecast FROM model_backtest_preds
            UNION ALL
            SELECT category, 'moving_avg_4w' AS method, actual, moving_avg_4w AS forecast FROM model_backtest_preds
            UNION ALL
            SELECT category, 'seasonal_naive' AS method, actual, seasonal_naive AS forecast FROM model_backtest_preds
        )
        GROUP BY category, method
        ORDER BY category, wape_pct
    """).show()

    print("=== Scores by period (folds 1 to 13) ===")
    con.sql("""
        SELECT
            fold,
            MIN(week_start)::DATE AS start_week,
            ROUND(SUM(ABS(lgbm - actual)) / SUM(actual) * 100, 2) AS lgbm_wape,
            ROUND(SUM(lgbm - actual) / SUM(actual) * 100, 2) AS lgbm_bias,
            ROUND(SUM(ABS(moving_avg_4w - actual)) / SUM(actual) * 100, 2) AS ma_wape,
            ROUND(SUM(ABS(seasonal_naive - actual)) / SUM(actual) * 100, 2) AS sn_wape,
            CASE
                WHEN SUM(ABS(lgbm - actual)) <= SUM(ABS(moving_avg_4w - actual))
                 AND SUM(ABS(lgbm - actual)) <= SUM(ABS(seasonal_naive - actual))
                    THEN 'lgbm'
                WHEN SUM(ABS(moving_avg_4w - actual)) <= SUM(ABS(seasonal_naive - actual))
                    THEN 'moving_avg_4w'
                ELSE 'seasonal_naive'
            END AS winner
        FROM model_backtest_preds
        GROUP BY fold
        ORDER BY fold
    """).show(max_rows=20)

    print("=== Series wins across full backtest (out of 351) ===")
    con.sql("""
        WITH err AS (
            SELECT
                store_id,
                category,
                SUM(ABS(lgbm - actual)) AS lgbm_e,
                SUM(ABS(moving_avg_4w - actual)) AS ma_e,
                SUM(ABS(seasonal_naive - actual)) AS sn_e
            FROM model_backtest_preds
            GROUP BY store_id, category
        )
        SELECT
            CASE
                WHEN lgbm_e <= ma_e AND lgbm_e <= sn_e THEN 'lgbm'
                WHEN ma_e <= sn_e THEN 'moving_avg_4w'
                ELSE 'seasonal_naive'
            END AS winner,
            COUNT(*) AS n_series
        FROM err
        GROUP BY 1
        ORDER BY n_series DESC
    """).show()


if __name__ == "__main__":
    main()
