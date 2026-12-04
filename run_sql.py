"""Run every query in sql/ on the processed tables and save the results for Tableau.

Reads   data/processed/*.csv and sql/*.sql
Writes  data/tableau/<name of the .sql file>.csv

Run from the project folder, after run_pipeline.py:  python run_sql.py
"""
from pathlib import Path

import duckdb

DATA_DIR = Path("data/processed")
SQL_DIR = Path("sql")
OUT_DIR = Path("data/tableau")


def main():
    con = duckdb.connect()  # a temporary database held in memory

    for table in ["tracks", "sessions", "laps"]:
        con.execute(f"CREATE TABLE {table} AS SELECT * FROM read_csv_auto('{DATA_DIR.as_posix()}/{table}.csv')")

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    for sql_file in sorted(SQL_DIR.glob("*.sql")):
        # a file may hold more than one query, so run them one at a time
        queries = con.extract_statements(sql_file.read_text(encoding="utf-8"))
        for number, query in enumerate(queries, start=1):
            result = con.execute(query).df()
            # the first query takes the file's name; later ones are numbered
            name = sql_file.stem if number == 1 else f"{sql_file.stem}_{number}"
            result.to_csv(OUT_DIR / f"{name}.csv", index=False)
            print(f"\n{name}.csv: {len(result)} rows. First 5:")
            print(result.head().to_string(index=False))


if __name__ == "__main__":
    main()
