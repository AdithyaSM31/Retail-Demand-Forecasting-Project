import duckdb

con = duckdb.connect("data/retail.duckdb")
for name in ["sales", "product_hierarchy", "store_cities"]:
    con.execute(
        f"CREATE OR REPLACE TABLE {name} AS SELECT * FROM read_csv('data/raw/{name}.csv')"
    )
    con.sql(f"SELECT COUNT(*) AS row_count FROM {name}").show()
