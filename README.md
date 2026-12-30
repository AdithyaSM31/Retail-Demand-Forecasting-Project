# Retail Demand Forecasting

**Work in progress.** So far this project covers data loading, cleaning in SQL, two baseline forecasts, a LightGBM model and a rolling backtest. Reorder suggestions, a dashboard and an Excel export are planned but not built yet.

The goal is to forecast weekly unit sales for each store and category, 4 weeks ahead, and check honestly whether a machine learning model beats simple methods.

## Data

[Retail Sales Data](https://www.kaggle.com/datasets/berkayalan/retail-sales-data) on Kaggle (CC0): daily sales, price, promotion and end-of-day stock from a Turkish retailer, 2017 to 2019. Store and product names are anonymised. The data is not included in this repo.

Cleaning rules:

- Use the 147 full weeks from 2 January 2017 to 27 October 2019. Sales are missing for all of November and December 2019.
- Keep the 117 stores with sales recorded on at least 1,025 days.
- Keep categories H00, H01 and H03.
- Leave out eight daily rows above 1,000 units. All are from one store, and it is not known whether they are bulk orders or errors.
- Fill 10 missing store-category weeks with 0 and mark them.

## Results so far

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

## How to run

Uses Python 3.11.

1. Download the dataset from Kaggle and put `sales.csv`, `product_hierarchy.csv` and `store_cities.csv` directly in `data/raw`.
2. Install the packages: `pip install duckdb pandas lightgbm pytest`
3. Run these in order:

```
python -X utf8 load.py
python -X utf8 weekly.py
python -X utf8 backtest.py
python -X utf8 model.py
python -m pytest
```
