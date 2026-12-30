import math
from pathlib import Path
import duckdb
import xlsxwriter

OUTPUT_PATH = Path("outputs/retail_demand_forecast.xlsx")
DEFAULT_Z = 1.65


def main() -> None:
    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect("data/retail.duckdb", read_only=True)

    plan_df = con.execute("""
        SELECT
            store_id,
            category,
            forecast_4w,
            error_std_4w,
            stock_on_hand,
            actual_4w
        FROM reorder_plan
        ORDER BY store_id, category
    """).df()

    data_df = con.execute("""
        SELECT
            store_id,
            category,
            week_start::DATE AS week_start,
            STRFTIME(week_start, '%Y-%m') AS month,
            EXTRACT(YEAR FROM week_start)::INTEGER AS year,
            units,
            was_filled
        FROM weekly_full
        ORDER BY store_id, category, week_start
    """).df()

    flags_df = con.execute("""
        SELECT
            store_id,
            product_id,
            category,
            stock_on_hand,
            last_stock_date::DATE AS last_stock_date,
            sales_4w,
            avg_weekly_sales,
            weeks_of_cover,
            flag
        FROM inventory_flags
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
    """).df()

    sell_through_df = con.execute("SELECT * FROM sell_through").df()

    # Check totals across the 3 safety factors for verification
    print("=== Formula check (expected Excel recalculation) ===")
    for z in (1.28, 1.65, 2.05):
        orders = [
            max(0, math.ceil(fc + z * sd - soh))
            for fc, sd, soh in zip(
                plan_df["forecast_4w"], plan_df["error_std_4w"], plan_df["stock_on_hand"]
            )
        ]
        n_ord = sum(1 for o in orders if o > 0)
        tot_ord = sum(orders)
        print(f"  z = {z:.2f} -> series ordering: {n_ord}, total units: {tot_ord:,}")

    # Pre-compute cached formula results at DEFAULT_Z so previews never show 0
    plan_calc = plan_df.copy()
    plan_calc["safety_stock"] = DEFAULT_Z * plan_calc["error_std_4w"]
    plan_calc["order_qty"] = [
        max(0, math.ceil(fc + DEFAULT_Z * sd - soh))
        for fc, sd, soh in zip(
            plan_calc["forecast_4w"], plan_calc["error_std_4w"], plan_calc["stock_on_hand"]
        )
    ]
    plan_calc["available_units"] = plan_calc["stock_on_hand"] + plan_calc["order_qty"]
    plan_calc["covered_bool"] = plan_calc["available_units"] >= plan_calc["actual_4w"]
    plan_calc["covered_str"] = plan_calc["covered_bool"].map({True: "Yes", False: "No"})
    plan_calc["shortfall"] = (plan_calc["actual_4w"] - plan_calc["available_units"]).clip(lower=0.0)

    n_series = len(plan_calc)
    n_ordering = int((plan_calc["order_qty"] > 0).sum())
    tot_order = int(plan_calc["order_qty"].sum())
    tot_fc = float(plan_calc["forecast_4w"].sum())
    tot_ss = float(plan_calc["safety_stock"].sum())
    tot_soh = float(plan_calc["stock_on_hand"].sum())
    tot_actual = float(plan_calc["actual_4w"].sum())
    tot_avail = float(plan_calc["available_units"].sum())
    tot_shortfall = float(plan_calc["shortfall"].sum())
    covered_frac = float(plan_calc["covered_bool"].mean())

    wb = xlsxwriter.Workbook(str(OUTPUT_PATH))

    # Formats
    title_fmt = wb.add_format({"bold": True, "font_size": 14, "font_color": "#1F4E78"})
    section_fmt = wb.add_format({"bold": True, "font_size": 11, "bg_color": "#D9E1F2", "border": 1})
    hdr_fmt = wb.add_format({"bold": True, "bg_color": "#1F4E78", "font_color": "#FFFFFF", "border": 1, "align": "center"})
    input_fmt = wb.add_format({"bold": True, "font_color": "#0000FF", "bg_color": "#FFF2CC", "border": 1, "num_format": "0.00", "align": "center"})
    int_fmt = wb.add_format({"num_format": "#,##0"})
    year_fmt = wb.add_format({"num_format": "0"})
    dec1_fmt = wb.add_format({"num_format": "#,##0.0"})
    dec2_fmt = wb.add_format({"num_format": "#,##0.00"})
    pct_fmt = wb.add_format({"num_format": "0.0%"})
    date_fmt = wb.add_format({"num_format": "yyyy-mm-dd"})
    bold_int = wb.add_format({"bold": True, "num_format": "#,##0", "top": 1, "bottom": 6, "bg_color": "#F2F2F2"})
    bold_dec1 = wb.add_format({"bold": True, "num_format": "#,##0.0", "top": 1, "bottom": 6, "bg_color": "#F2F2F2"})
    bold_lbl = wb.add_format({"bold": True, "top": 1, "bottom": 6, "bg_color": "#F2F2F2"})
    bold_pct = wb.add_format({"bold": True, "num_format": "0.0%", "top": 1, "bottom": 6, "bg_color": "#F2F2F2"})
    note_fmt = wb.add_format({"text_wrap": True, "valign": "top"})
    red_fmt = wb.add_format({"bg_color": "#FFC7CE", "font_color": "#9C0006"})
    amber_fmt = wb.add_format({"bg_color": "#FFEB9C", "font_color": "#9C5700"})
    green_fmt = wb.add_format({"bg_color": "#C6EFCE", "font_color": "#006100"})
    gray_fmt = wb.add_format({"bg_color": "#EDEDED", "font_color": "#3F3F3F"})

    # ------------------------------------------------------------------
    # Sheet 1: Assumptions
    # ------------------------------------------------------------------
    ws_a = wb.add_worksheet("Assumptions")
    ws_a.set_column("A:A", 32)
    ws_a.set_column("B:B", 16)
    ws_a.set_column("C:C", 64)

    ws_a.write("A1", "Retail Demand Forecasting — Reorder Model Assumptions", title_fmt)
    ws_a.write("A3", "Parameter", hdr_fmt)
    ws_a.write("B3", "Value", hdr_fmt)
    ws_a.write("C3", "Notes (Data vs Assumption)", hdr_fmt)

    ws_a.write("A4", "Safety factor (z)")
    ws_a.write_number("B4", DEFAULT_Z, input_fmt)
    ws_a.write("C4", "EDITABLE input (yellow cell). 1.28 ~ 90%, 1.65 ~ 95%, 2.05 ~ 98% cycle service level.", note_fmt)

    ws_a.write("A5", "Supplier lead time (weeks)")
    ws_a.write_number("B5", 2, int_fmt)
    ws_a.write("C5", "ASSUMED — fixed, for information only. Forecast is fixed at 4 weeks; changing this does not change orders.", note_fmt)

    ws_a.write("A6", "Review / order cycle (weeks)")
    ws_a.write_number("B6", 2, int_fmt)
    ws_a.write("C6", "ASSUMED — fixed, for information only. Forecast is fixed at 4 weeks; changing this does not change orders.", note_fmt)

    ws_a.write("A7", "Total cover horizon (weeks)")
    ws_a.write_formula("B7", "=B5+B6", int_fmt, value=4)
    ws_a.write("C7", "Lead time + review cycle = 4 weeks (Period 13: 2019-09-30 to 2019-10-27).", note_fmt)

    ws_a.write("A9", "Live Plan Totals (linked to Plan sheet)", section_fmt)
    ws_a.write("B9", "", section_fmt)
    ws_a.write("C9", "", section_fmt)

    last_plan_row = n_series + 1  # rows 2..352
    ws_a.write("A10", "Total store-category series")
    ws_a.write_formula("B10", f"=COUNTA(Plan!A2:A{last_plan_row})", int_fmt, value=n_series)
    ws_a.write("C10", "117 stores x 3 categories (H00, H01, H03)")

    ws_a.write("A11", "Series needing an order (> 0)")
    ws_a.write_formula("B11", f'=COUNTIF(Plan!G2:G{last_plan_row},">0")', int_fmt, value=n_ordering)
    ws_a.write("C11", "Updates automatically when B4 changes (1.28->140, 1.65->151, 2.05->162).")

    ws_a.write("A12", "Total order units")
    ws_a.write_formula("B12", f"=SUM(Plan!G2:G{last_plan_row})", int_fmt, value=tot_order)
    ws_a.write("C12", "Updates automatically when B4 changes (1.28->33,605, 1.65->40,457, 2.05->48,386).")

    ws_a.write("A13", "Would have covered (%)")
    ws_a.write_formula(
        "B13",
        f'=COUNTIF(Plan!J2:J{last_plan_row},"Yes")/COUNTA(Plan!J2:J{last_plan_row})',
        pct_fmt,
        value=covered_frac,
    )
    ws_a.write("C13", "Simulation of one period; assumes products within a category can substitute each other.")

    ws_a.write("A15", "Sell-Through by Category (2–29 Sep 2019)", section_fmt)
    ws_a.write("B15", "", section_fmt)
    ws_a.write("C15", "", section_fmt)
    ws_a.write("A16", "Category", hdr_fmt)
    ws_a.write("B16", "Sell-through", hdr_fmt)
    ws_a.write("C16", "Formula: units sold / (units sold + closing stock on 29 Sep)", hdr_fmt)
    for i, r in enumerate(sell_through_df.itertuples(index=False), start=17):
        ws_a.write(f"A{i}", r.category)
        ws_a.write_number(f"B{i}", float(r.sell_through_pct) / 100.0, pct_fmt)
        ws_a.write(f"C{i}", f"{r.units_sold:,.1f} sold / ({r.units_sold:,.1f} + {r.closing_stock:,.1f} closing stock)")

    ws_a.write("A22", "Key Data & Caveat Notes", section_fmt)
    ws_a.write("B22", "", section_fmt)
    ws_a.write("C22", "", section_fmt)

    notes = [
        ("Dataset", "Turkish retailer with anonymised products (categories H00, H01, H03; not clothing). CC0 licence."),
        ("Stock on hand", "REAL end-of-day stock on 2019-09-29 (day before Period 13 starts)."),
        ("Error std dev", "Sample std dev (ddof=1) of 4-week LightGBM errors from folds 1–12 only (no Period 13 leakage)."),
        ("Order formula", "IF(forecast_4w + z * error_std_4w - stock_on_hand > 0, ROUNDUP(..., 0), 0)."),
        ("Likely out of stock", "940 store-product pairs sold in Sep 2–29, had no row on Sep 29, and last stock = 0 (likely OOS or discontinued)."),
        ("Monthly totals", "Months are based on the week's start date, so they contain 3 to 5 weeks. Compare units per week."),
    ]
    for i, (k, v) in enumerate(notes, start=23):
        ws_a.write(f"A{i}", k)
        ws_a.merge_range(f"B{i}:C{i}", v, note_fmt)
        ws_a.set_row(i - 1, 24)

    # ------------------------------------------------------------------
    # Sheet 2: Plan (351 rows with live formulas + cached values)
    # ------------------------------------------------------------------
    ws_p = wb.add_worksheet("Plan")
    plan_headers = [
        "store_id",
        "category",
        "forecast_4w",
        "error_std_4w",
        "safety_stock",
        "stock_on_hand",
        "order_qty",
        "actual_4w",
        "available_units",
        "covered",
        "shortfall",
    ]
    for c, h in enumerate(plan_headers):
        ws_p.write(0, c, h, hdr_fmt)

    for idx, row in enumerate(plan_calc.itertuples(index=False), start=1):
        excel_row = idx + 1
        ws_p.write(idx, 0, row.store_id)
        ws_p.write(idx, 1, row.category)
        ws_p.write_number(idx, 2, float(row.forecast_4w), dec1_fmt)
        ws_p.write_number(idx, 3, float(row.error_std_4w), dec2_fmt)
        ws_p.write_formula(
            idx, 4, f"=Assumptions!$B$4*D{excel_row}", dec1_fmt, value=float(row.safety_stock)
        )
        ws_p.write_number(idx, 5, float(row.stock_on_hand), dec1_fmt)
        ws_p.write_formula(
            idx,
            6,
            f"=IF(C{excel_row}+E{excel_row}-F{excel_row}>0,ROUNDUP(C{excel_row}+E{excel_row}-F{excel_row},0),0)",
            int_fmt,
            value=int(row.order_qty),
        )
        ws_p.write_number(idx, 7, float(row.actual_4w), dec1_fmt)
        ws_p.write_formula(
            idx, 8, f"=F{excel_row}+G{excel_row}", dec1_fmt, value=float(row.available_units)
        )
        ws_p.write_formula(
            idx, 9, f'=IF(I{excel_row}>=H{excel_row},"Yes","No")', value=row.covered_str
        )
        ws_p.write_formula(
            idx, 10, f"=MAX(0,H{excel_row}-I{excel_row})", dec1_fmt, value=float(row.shortfall)
        )

    tot_row = n_series + 1  # Excel row 353
    ws_p.write(tot_row, 0, "TOTAL", bold_lbl)
    ws_p.write(tot_row, 1, f"{n_series} series", bold_lbl)
    ws_p.write_formula(tot_row, 2, f"=SUM(C2:C{last_plan_row})", bold_dec1, value=tot_fc)
    ws_p.write(tot_row, 3, "", bold_lbl)
    ws_p.write_formula(tot_row, 4, f"=SUM(E2:E{last_plan_row})", bold_dec1, value=tot_ss)
    ws_p.write_formula(tot_row, 5, f"=SUM(F2:F{last_plan_row})", bold_dec1, value=tot_soh)
    ws_p.write_formula(tot_row, 6, f"=SUM(G2:G{last_plan_row})", bold_int, value=tot_order)
    ws_p.write_formula(tot_row, 7, f"=SUM(H2:H{last_plan_row})", bold_dec1, value=tot_actual)
    ws_p.write_formula(tot_row, 8, f"=SUM(I2:I{last_plan_row})", bold_dec1, value=tot_avail)
    ws_p.write_formula(
        tot_row,
        9,
        f'=COUNTIF(J2:J{last_plan_row},"Yes")/COUNTA(J2:J{last_plan_row})',
        bold_pct,
        value=covered_frac,
    )
    ws_p.write_formula(tot_row, 10, f"=SUM(K2:K{last_plan_row})", bold_dec1, value=tot_shortfall)

    ws_p.set_column("A:B", 11)
    ws_p.set_column("C:K", 15)
    ws_p.freeze_panes(1, 0)
    ws_p.autofilter(0, 0, last_plan_row - 1, len(plan_headers) - 1)
    ws_p.conditional_format(1, 9, last_plan_row - 1, 9, {"type": "cell", "criteria": "==", "value": '"No"', "format": red_fmt})
    ws_p.conditional_format(1, 9, last_plan_row - 1, 9, {"type": "cell", "criteria": "==", "value": '"Yes"', "format": green_fmt})

    # ------------------------------------------------------------------
    # Sheet 3: Data (PivotTable-ready weekly_full)
    # ------------------------------------------------------------------
    ws_d = wb.add_worksheet("Data")
    data_headers = ["store_id", "category", "week_start", "month", "year", "units", "was_filled"]
    for c, h in enumerate(data_headers):
        ws_d.write(0, c, h, hdr_fmt)

    for idx, row in enumerate(data_df.itertuples(index=False), start=1):
        ws_d.write(idx, 0, row.store_id)
        ws_d.write(idx, 1, row.category)
        ws_d.write_datetime(idx, 2, row.week_start.to_pydatetime(), date_fmt)
        ws_d.write(idx, 3, row.month)
        ws_d.write_number(idx, 4, int(row.year), year_fmt)
        ws_d.write_number(idx, 5, float(row.units), dec2_fmt)
        ws_d.write_boolean(idx, 6, bool(row.was_filled))

    ws_d.set_column("A:B", 11)
    ws_d.set_column("C:D", 13)
    ws_d.set_column("E:G", 12)
    ws_d.freeze_panes(1, 0)
    ws_d.autofilter(0, 0, len(data_df), len(data_headers) - 1)

    # ------------------------------------------------------------------
    # Sheet 4: Flags (store x product inventory flags including likely_out_of_stock)
    # ------------------------------------------------------------------
    ws_f = wb.add_worksheet("Flags")
    flag_headers = [
        "store_id",
        "product_id",
        "category",
        "stock_on_hand",
        "last_stock_date",
        "sales_4w",
        "avg_weekly_sales",
        "weeks_of_cover",
        "flag",
    ]
    for c, h in enumerate(flag_headers):
        ws_f.write(0, c, h, hdr_fmt)

    for idx, row in enumerate(flags_df.itertuples(index=False), start=1):
        ws_f.write(idx, 0, row.store_id)
        ws_f.write(idx, 1, row.product_id)
        ws_f.write(idx, 2, row.category)
        ws_f.write_number(idx, 3, float(row.stock_on_hand), dec1_fmt)
        ws_f.write_datetime(idx, 4, row.last_stock_date.to_pydatetime(), date_fmt)
        ws_f.write_number(idx, 5, float(row.sales_4w), dec1_fmt)
        ws_f.write_number(idx, 6, float(row.avg_weekly_sales), dec2_fmt)
        if row.weeks_of_cover is not None and not math.isnan(float(row.weeks_of_cover)):
            ws_f.write_number(idx, 7, float(row.weeks_of_cover), dec1_fmt)
        ws_f.write(idx, 8, row.flag)

    ws_f.set_column("A:C", 12)
    ws_f.set_column("D:H", 16)
    ws_f.set_column("I:I", 22)
    ws_f.freeze_panes(1, 0)
    ws_f.autofilter(0, 0, len(flags_df), len(flag_headers) - 1)
    ws_f.conditional_format(1, 8, len(flags_df), 8, {"type": "cell", "criteria": "==", "value": '"likely_out_of_stock"', "format": red_fmt})
    ws_f.conditional_format(1, 8, len(flags_df), 8, {"type": "cell", "criteria": "==", "value": '"stockout_risk"', "format": amber_fmt})
    ws_f.conditional_format(1, 8, len(flags_df), 8, {"type": "cell", "criteria": "==", "value": '"healthy"', "format": green_fmt})
    ws_f.conditional_format(1, 8, len(flags_df), 8, {"type": "cell", "criteria": "==", "value": '"slow_moving"', "format": gray_fmt})

    wb.close()
    print(f"Wrote {OUTPUT_PATH} ({OUTPUT_PATH.stat().st_size / 1024 / 1024:.2f} MB)")
    print(f"  Assumptions: editable z cell at B4 (1.65), live cached values written")
    print(f"  Plan:  {len(plan_df):,} rows (live formulas + cached values)")
    print(f"  Data:  {len(data_df):,} rows (year formatted as 0)")
    print(f"  Flags: {len(flags_df):,} rows (incl. likely_out_of_stock)")


if __name__ == "__main__":
    main()
