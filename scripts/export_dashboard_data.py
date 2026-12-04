"""Run the dashboard exports against Databricks and write Parquet into data/.

Local use:

    uv run python scripts/export_dashboard_data.py

Reads the connection from the same three environment variables dbt uses
(DATABRICKS_HOST, DATABRICKS_HTTP_PATH, DATABRICKS_TOKEN), so there is one place
a credential comes from and it is never this file. Nothing is printed that could
carry a token.

In the scheduled job this script is not what runs - the notebook calls
`write_exports` directly on the Spark session, which needs no token at all. This
exists so the page can be developed and checked without waiting for a job.
"""

import os
import sys
from pathlib import Path

import pandas as pd
from databricks import sql

from energy_lakehouse.export import EXPORTS, write_exports

REPO_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = REPO_ROOT / "data" / "dashboard"

REQUIRED_ENV = ("DATABRICKS_HOST", "DATABRICKS_HTTP_PATH", "DATABRICKS_TOKEN")


def main() -> int:
    missing = [name for name in REQUIRED_ENV if not os.environ.get(name)]
    if missing:
        print(f"missing environment variables: {', '.join(missing)}", file=sys.stderr)
        print("see .env.example; the token is never read from the repository.", file=sys.stderr)
        return 1

    connection = sql.connect(
        server_hostname=os.environ["DATABRICKS_HOST"].replace("https://", "").rstrip("/"),
        http_path=os.environ["DATABRICKS_HTTP_PATH"],
        access_token=os.environ["DATABRICKS_TOKEN"],
    )

    def fetch(query: str) -> pd.DataFrame:
        with connection.cursor() as cursor:
            cursor.execute(query)
            return cursor.fetchall_arrow().to_pandas()

    try:
        written = write_exports(fetch, DATA_DIR)
    finally:
        connection.close()

    for spec in EXPORTS:
        rows = written[spec.name]
        print(f"  {spec.name + '.parquet':24} {rows:>6,} rows   expected {spec.expect_rows}")
    print(f"\nwritten to {DATA_DIR}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
