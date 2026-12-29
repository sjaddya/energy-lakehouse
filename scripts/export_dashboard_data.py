"""Run the dashboard exports against Databricks and write Parquet into data/.

Local use:

    uv run python scripts/export_dashboard_data.py

Reads the connection from the same three environment variables dbt uses
(DATABRICKS_HOST, DATABRICKS_HTTP_PATH, DATABRICKS_TOKEN), so there is one place
a credential comes from and it is never this file. Nothing is printed that could
carry a token.

WHO RUNS THIS, AND WHY THAT CHANGED
-----------------------------------
The hourly Databricks job does not run this script - its notebook calls
`write_exports` directly on the Spark session, which needs no token at all. But
that path writes into the warehouse, not into this repository, and the three
Parquet files the page reads are committed here. So for most of this project's
life nothing refreshed them except a human remembering to run this command.
Nobody remembered between 04.12.2026 and 28.12.2026, and the published page
described a three-week-old market while every job dashboard looked healthy.

This script is now what .github/workflows/refresh-dashboard.yml runs daily, and
it is the only thing that puts fresh data in front of a reader. It is no longer
a convenience for local development.

A WARNING FROM THE WINDOWS SHELL
---------------------------------
Run from Git Bash, MSYS path conversion rewrites any environment variable whose
value starts with `/`, so DATABRICKS_HTTP_PATH arrives as
`C:/Program Files/Git/sql/1.0/warehouses/...` and every request 404s behind a
generic `RequestError`. Six hours went into diagnosing that as an expired token,
a wrong path, a sleeping warehouse and "it is just flaky". Before running here:

    export MSYS_NO_PATHCONV=1 MSYS2_ENV_CONV_EXCL="DATABRICKS_HTTP_PATH"

Linux runners, and therefore the workflow, are unaffected.

EXIT CODES
----------
0  exported, and the gold layer behind it is still moving
1  a required environment variable is missing; nothing ran
2  the export succeeded but describes a frozen warehouse - see judge_load_age
"""

import os
import sys
from datetime import UTC, datetime
from pathlib import Path

import pandas as pd
from databricks import sql

from energy_lakehouse.export import EXPORTS, judge_load_age, parquet_path, write_exports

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

    # Read the freshness back out of the file that was just written, rather
    # than off the frame still in memory. Two things get checked for the price
    # of one: that the Parquet is actually readable by the same stack the page
    # uses, and what period it describes. A file that cannot be read back is a
    # file the dashboard cannot read either, and finding that out here beats
    # finding it out from a blank page.
    meta = pd.read_parquet(parquet_path(DATA_DIR, "meta"))
    loaded_at = pd.Timestamp(meta.loc[0, "exported_from_load_at"]).to_pydatetime()
    verdict = judge_load_age(loaded_at, datetime.now(UTC))

    print()
    print(f"  window        {meta.loc[0, 'window_start']} -> {meta.loc[0, 'window_end']}")
    print(
        f"  charted       {int(meta.loc[0, 'charted_hours']):,} hours "
        f"of {int(meta.loc[0, 'window_hours']):,} in the window"
    )
    print(f"  gold loaded   {loaded_at:%Y-%m-%d %H:%M} UTC")
    print()
    print(f"{'OK   ' if verdict.is_fresh else 'STALE'} {verdict.message}")

    # Deliberately AFTER the files are written, not before. A stale export is
    # still the best data there is, and refusing to write it would leave the
    # page on something older still. The non-zero exit is the alarm; the files
    # are the fallback.
    return 0 if verdict.is_fresh else 2


if __name__ == "__main__":
    raise SystemExit(main())
