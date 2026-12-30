import math
import duckdb
import pandas as pd
import streamlit as st

st.set_page_config(page_title="Retail Demand Forecasting", layout="wide")


@st.cache_resource
def get_connection() -> duckdb.DuckDBPyConnection:
    return duckdb.connect("data/retail.duckdb", read_only=True)


@st.cache_data
def load_backtest() -> pd.DataFrame:
    con = get_connection()
    df = con.execute("""
        SELECT
            fold,
            store_id,
            category,
            week_start::DATE AS week_start,
            actual,
            moving_avg_4w,
            seasonal_naive,
            lgbm
        FROM model_backtest_preds
        ORDER BY week_start, store_id, category
    """).df()
    df["week_start"] = pd.to_datetime(df["week_start"])
    return df


@st.cache_data
def load_reorder_and_flags() -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    con = get_connection()
    plan = con.execute("SELECT * FROM reorder_plan ORDER BY store_id, category").df()
    flags = con.execute("SELECT * FROM inventory_flags").df()
    st_df = con.execute("SELECT * FROM sell_through").df()
    return plan, flags, st_df


def calc_metrics(df: pd.DataFrame, col: str) -> tuple[float, float]:
    total_actual = df["actual"].sum()
    if total_actual == 0:
        return 0.0, 0.0
    wape = (df[col] - df["actual"]).abs().sum() / total_actual * 100.0
    bias = (df[col] - df["actual"]).sum() / total_actual * 100.0
    return wape, bias


st.title("Retail Demand Forecasting & Reorder Plan")
st.caption(
    "Turkish retailer with anonymised products (categories H00, H01, H03; 117 stores; "
    "weekly rolling backtest across 13 four-week periods, Oct 2018 – Oct 2019)."
)

page = st.sidebar.radio("Navigate", ["Forecast", "Accuracy", "Stock"])
preds = load_backtest()

# ------------------------------------------------------------------
# Page 1: Forecast
# ------------------------------------------------------------------
if page == "Forecast":
    st.header("Actual Sales vs All Three Methods")

    col_f1, col_f2 = st.columns(2)
    cats = ["All"] + sorted(preds["category"].unique().tolist())
    stores = ["All"] + sorted(preds["store_id"].unique().tolist())
    sel_cat = col_f1.selectbox("Category", cats)
    sel_store = col_f2.selectbox("Store", stores)

    filtered = preds.copy()
    if sel_cat != "All":
        filtered = filtered[filtered["category"] == sel_cat]
    if sel_store != "All":
        filtered = filtered[filtered["store_id"] == sel_store]

    w_lgbm, b_lgbm = calc_metrics(filtered, "lgbm")
    w_ma, b_ma = calc_metrics(filtered, "moving_avg_4w")
    w_sn, b_sn = calc_metrics(filtered, "seasonal_naive")

    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Total Actual Units", f"{filtered['actual'].sum():,.0f}")
    m2.metric("LightGBM WAPE", f"{w_lgbm:.2f}%", f"Bias {b_lgbm:+.2f}%", delta_color="off", delta_arrow="off")
    m3.metric("Moving Avg (4w) WAPE", f"{w_ma:.2f}%", f"Bias {b_ma:+.2f}%", delta_color="off", delta_arrow="off")
    m4.metric("Seasonal Naive WAPE", f"{w_sn:.2f}%", f"Bias {b_sn:+.2f}%", delta_color="off", delta_arrow="off")

    weekly_chart = (
        filtered.groupby("week_start", as_index=False)[
            ["actual", "lgbm", "moving_avg_4w", "seasonal_naive"]
        ]
        .sum()
        .set_index("week_start")
    )
    weekly_chart.columns = ["Actual", "LightGBM", "Moving Avg (4w)", "Seasonal Naive"]
    st.line_chart(weekly_chart)

    with st.expander("View weekly data table"):
        st.dataframe(weekly_chart.round(1), width="stretch")

# ------------------------------------------------------------------
# Page 2: Accuracy
# ------------------------------------------------------------------
elif page == "Accuracy":
    st.header("Accuracy: WAPE & Bias Across 13 Periods")

    overall_rows = []
    for label, col in [
        ("LightGBM", "lgbm"),
        ("Moving Avg (4w)", "moving_avg_4w"),
        ("Seasonal Naive", "seasonal_naive"),
    ]:
        w, b = calc_metrics(preds, col)
        overall_rows.append({"Method": label, "WAPE (%)": round(w, 2), "Bias (%)": round(b, 2)})
    st.subheader("Overall (13 folds, 18,252 rows)")
    st.dataframe(pd.DataFrame(overall_rows), hide_index=True, width="stretch")

    st.subheader("By Category")
    cat_rows = []
    for cat in sorted(preds["category"].unique()):
        sub = preds[preds["category"] == cat]
        wl, bl = calc_metrics(sub, "lgbm")
        wm, bm = calc_metrics(sub, "moving_avg_4w")
        ws, bs = calc_metrics(sub, "seasonal_naive")
        winner = min(
            [("LightGBM", wl), ("Moving Avg (4w)", wm), ("Seasonal Naive", ws)],
            key=lambda x: x[1],
        )[0]
        cat_rows.append({
            "Category": cat,
            "Actual Units": round(sub["actual"].sum(), 1),
            "LightGBM WAPE (%)": round(wl, 2),
            "LightGBM Bias (%)": round(bl, 2),
            "MA 4w WAPE (%)": round(wm, 2),
            "SN WAPE (%)": round(ws, 2),
            "Winner": winner,
        })
    cat_df = pd.DataFrame(cat_rows)
    st.dataframe(cat_df, hide_index=True, width="stretch")

    st.info(
        "**Where LightGBM loses:**\n"
        "- **Category `H03`:** virtually tied, losing to 4-week moving average by **0.01 pp** "
        "(25.54% vs 25.53%).\n"
        "- **4 of 13 periods (Folds 2, 6, 7, and 8):** all lost to 4-week moving average, "
        "most notably Fold 8 (27.74% vs 25.07%, with +17.16% over-forecast bias)."
    )

    st.subheader("By Period (Folds 1–13)")
    fold_rows = []
    for fold in sorted(preds["fold"].unique()):
        sub = preds[preds["fold"] == fold]
        wl, bl = calc_metrics(sub, "lgbm")
        wm, bm = calc_metrics(sub, "moving_avg_4w")
        ws, bs = calc_metrics(sub, "seasonal_naive")
        winner = min(
            [("LightGBM", wl), ("Moving Avg (4w)", wm), ("Seasonal Naive", ws)],
            key=lambda x: x[1],
        )[0]
        fold_rows.append({
            "Fold": int(fold),
            "Start Week": sub["week_start"].min().strftime("%Y-%m-%d"),
            "LightGBM WAPE (%)": round(wl, 2),
            "LightGBM Bias (%)": round(bl, 2),
            "MA 4w WAPE (%)": round(wm, 2),
            "SN WAPE (%)": round(ws, 2),
            "Winner": winner,
        })
    fold_df = pd.DataFrame(fold_rows)
    st.line_chart(
        fold_df.set_index("Start Week")[
            ["LightGBM WAPE (%)", "MA 4w WAPE (%)", "SN WAPE (%)"]
        ]
    )
    st.dataframe(fold_df, hide_index=True, width="stretch")

# ------------------------------------------------------------------
# Page 3: Stock
# ------------------------------------------------------------------
else:
    st.header("Stock, Reorder Plan & Inventory Flags")
    st.warning(
        "**Data vs Assumptions:** End-of-day stock on hand (29 Sep 2019) is **real data**. "
        "Supplier lead time (**2 weeks**), review/order cycle (**2 weeks**), and safety factor (**z**) "
        "are **assumptions**. Coverage numbers describe a single-period simulation ('would have covered') "
        "and assume products within a category can replace each other."
    )

    plan, flags, sell_through_df = load_reorder_and_flags()

    z = st.slider("Safety factor (z)", min_value=1.00, max_value=2.50, value=1.65, step=0.01)
    sim = plan.copy()
    sim["safety_stock"] = z * sim["error_std_4w"]
    sim["order_qty"] = [
        max(0, math.ceil(fc + z * sd - soh))
        for fc, sd, soh in zip(sim["forecast_4w"], sim["error_std_4w"], sim["stock_on_hand"])
    ]
    sim["available_units"] = sim["stock_on_hand"] + sim["order_qty"]
    sim["covered"] = sim["available_units"] >= sim["actual_4w"]
    sim["shortfall"] = (sim["actual_4w"] - sim["available_units"]).clip(lower=0.0)

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Series Ordering", f"{(sim['order_qty'] > 0).sum()} / {len(sim)}")
    c2.metric("Total Order Units", f"{sim['order_qty'].sum():,.0f}")
    c3.metric("Would Have Covered", f"{sim['covered'].mean() * 100:.2f}%")
    c4.metric(
        "Unit Fill Rate",
        f"{(1 - sim['shortfall'].sum() / sim['actual_4w'].sum()) * 100:.2f}%",
    )

    st.subheader("Reorder Simulation by Category (Period 13)")
    cat_sim = (
        sim.groupby("category", as_index=False)
        .agg(
            series=("store_id", "count"),
            ordering=("order_qty", lambda s: int((s > 0).sum())),
            order_units=("order_qty", "sum"),
            forecast_4w=("forecast_4w", "sum"),
            actual_4w=("actual_4w", "sum"),
            covered=("covered", "sum"),
            shortfall=("shortfall", "sum"),
        )
    )
    cat_sim["would_have_covered_%"] = (cat_sim["covered"] / cat_sim["series"] * 100).round(2)
    cat_sim["forecast_bias_%"] = (
        (cat_sim["forecast_4w"] - cat_sim["actual_4w"]) / cat_sim["actual_4w"] * 100
    ).round(2)
    st.dataframe(cat_sim.round(1), hide_index=True, width="stretch")

    st.caption(
        "At z = 1.65, H03 is the weak spot: LightGBM's Period 13 forecast was 14.8% too low, "
        "so stock + order would have covered only 77.8% of H03 series (26 of 27 total stockouts)."
    )

    st.subheader("Reorder Orders by Store & Category")
    store_opts = ["All"] + sorted(sim["store_id"].unique().tolist())
    col_o1, col_o2 = st.columns([1, 1])
    sel_order_store = col_o1.selectbox("Filter orders by store", store_opts)
    only_ordering = col_o2.checkbox("Show only rows with order > 0", value=True)
    orders_view = sim[["store_id", "category", "forecast_4w", "stock_on_hand", "order_qty", "covered"]].copy()
    if sel_order_store != "All":
        orders_view = orders_view[orders_view["store_id"] == sel_order_store]
    if only_ordering:
        orders_view = orders_view[orders_view["order_qty"] > 0]
    orders_view = orders_view.sort_values(["order_qty", "store_id", "category"], ascending=[False, True, True])
    orders_view.columns = ["Store", "Category", "Forecast (4w)", "Stock on Hand", "Order Qty", "Covered"]
    st.dataframe(orders_view.round(1), hide_index=True, width="stretch")

    st.subheader("Sell-Through by Category (2–29 Sep 2019)")
    st_view = sell_through_df.copy()
    st_view["sell_through_pct"] = st_view["sell_through_pct"].round(1)
    st_view.columns = ["Category", "Units Sold", "Closing Stock (29 Sep)", "Sell-Through (%)"]
    st.dataframe(st_view.round(1), hide_index=True, width="stretch")

    st.subheader("Store × Product Inventory Flags (as of 29 Sep 2019)")
    flag_summary = (
        flags.groupby("flag", as_index=False)
        .agg(
            pairs=("product_id", "count"),
            stock_units=("stock_on_hand", "sum"),
            sales_4w=("sales_4w", "sum"),
            avg_weekly_sales=("avg_weekly_sales", "sum"),
        )
    )
    flag_summary["pct_of_stock"] = (
        flag_summary["stock_units"] / flag_summary["stock_units"].sum() * 100
    ).round(1)
    flag_summary["pct_of_weekly_sales"] = (
        flag_summary["avg_weekly_sales"] / flag_summary["avg_weekly_sales"].sum() * 100
    ).round(1)
    st.dataframe(flag_summary.round(1), hide_index=True, width="stretch")

    st.info(
        "**Key finding:** Slow-moving items hold **~52% of the stock** "
        "but generate only **~8% of recent weekly sales**, while **940 `likely_out_of_stock` pairs** "
        "(last recorded stock = 0, no row on Sep 29) sold **7,107.5 units** in the prior 4 weeks."
    )

    sel_flag = st.selectbox(
        "Inspect flag",
        ["likely_out_of_stock", "stockout_risk", "slow_moving", "healthy"],
    )
    st.dataframe(
        flags[flags["flag"] == sel_flag].sort_values("sales_4w", ascending=False).head(200),
        hide_index=True,
        width="stretch",
    )
