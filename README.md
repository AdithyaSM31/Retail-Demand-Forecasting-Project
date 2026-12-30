# Retail Demand Forecasting

The goal is to forecast weekly unit sales for each store and category, 4 weeks ahead, and check honestly whether a machine learning model beats simple methods. The forecasts then feed a reorder plan, an Excel planning workbook and a Streamlit dashboard.

## Data

[Retail Sales Data](https://www.kaggle.com/datasets/berkayalan/retail-sales-data) on Kaggle (CC0): daily sales, price, promotion and end-of-day stock from a Turkish retailer, 2017 to 2019. Store and product names are anonymised. The data is not included in this repo.

Cleaning rules:

- Use the 147 full weeks from 2 January 2017 to 27 October 2019. Sales are missing for all of November and December 2019.
- Keep the 117 stores with sales recorded on at least 1,025 days.
- Keep categories H00, H01 and H03.
- Leave out eight daily rows above 1,000 units. All are from one store, and it is not known whether they are bulk orders or errors.
- Fill 10 missing store-category weeks with 0 and mark them.

## Forecast results

Tested on 13 periods of 4 weeks each, from 29 October 2018 to 27 October 2019, across 351 store-category series.

| Method | WAPE | Bias |
|---|---|---|
| LightGBM | 19.96% | +0.88% |
| Moving average (last 4 weeks) | 22.36% | +0.83% |
| Seasonal naive (same week last year) | 31.21% | +13.08% |

WAPE is total absolute error divided by total actual sales. Positive bias means forecasting too much.

WAPE by category:

| Category | LightGBM | Moving average | Seasonal naive |
|---|---|---|---|
| H00 | 17.02% | 18.95% | 28.16% |
| H01 | 31.93% | 40.06% | 42.66% |
| H03 | 25.54% | 25.53% | 37.82% |

LightGBM does not win everywhere. H03 is a tie with the moving average, and the moving average wins 4 of the 13 periods (2, 6, 7 and 8).

The model is retrained for each period using only weeks before that period starts, and `test_leakage.py` checks that changing future sales does not change any forecast. A few LightGBM setups were compared on these same 13 periods before the settings were chosen, so there is no fully untouched test period.

## Reorder plan

Order quantity = 4-week forecast + safety stock - stock on hand, rounded up and never below zero.

- **Stock on hand** is real data: end-of-day stock on 29 September 2019.
- **Safety stock** is 1.65 x the standard deviation of each series' past 4-week forecast errors (periods 1 to 12 only).
- **Assumed:** a 2-week delivery time and one order every 2 weeks. The dataset has no supplier information.

For the last period (30 September to 27 October 2019), the plan orders 40,457 units across 151 of the 351 series. Compared with actual sales, stock plus orders would have covered 92.3% of series, below the 95% target. H03 was the weak spot at 77.8%, because its forecast for that period was 14.8% too low.

| Safety factor | Series ordering | Units ordered | Series covered |
|---|---|---|---|
| 1.28 | 140 | 33,605 | 89.7% |
| 1.65 | 151 | 40,457 | 92.3% |
| 2.05 | 162 | 48,386 | 93.4% |

Other stock findings on 29 September 2019:

- Slow-moving items (more than 12 weeks of stock, or stock with no sales in the last 4 weeks) held 52% of stock but made 7.5% of recent sales.
- 940 store-product pairs had probably run out: they sold in the last 4 weeks, had no record that day, and their last recorded stock was 0. Some may have been discontinued instead.
- Sell-through for 2 to 29 September, as units sold / (units sold + closing stock), was 42.4% overall: H00 46.6%, H01 34.0%, H03 35.5%.

## Limitations

- The coverage check is a simulation of one period. It assumes orders arrive in time and products in the same category can replace each other.
- Sales are not the same as demand. When a product ran out, the lost sales are not visible in the data.
- Forecasts are by store and category, not by product, so the plan does not say which products to order.
- Products are anonymised, so results can't be explained by product type.

## How to run

Uses Python 3.11 on Windows.

1. Download the dataset from Kaggle and put `sales.csv`, `product_hierarchy.csv` and `store_cities.csv` directly in `data/raw`.
2. Create an environment and install the packages:

```
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
```

3. Run everything (about a minute). This rebuilds the database, scores every method, writes the Excel file and runs the tests:

```
.venv\Scripts\python run_all.py
```

4. Open the dashboard:

```
.venv\Scripts\streamlit run dashboard.py
```

The workbook is saved to `outputs/retail_demand_forecast.xlsx`. Its Plan sheet uses live formulas, so changing the safety factor on the Assumptions sheet updates every order.
