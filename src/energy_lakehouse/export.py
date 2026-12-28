"""What the dashboard reads, and why it is a file rather than a query.

The dashboard never connects to Databricks. It reads Parquet files committed
beside it. That is not a simplification - it is the only design that survives
contact with how this project is hosted:

- A public page that queries the warehouse needs a token in the hosting
  environment. The one rule this project has never bent is that the Databricks
  token lives outside the repository.
- Free Edition serverless has a daily allowance. A dashboard anyone can open is
  a dashboard anyone can spend that allowance on, and the one failure that stops
  this pipeline dead is the allowance running out.
- A warehouse that is asleep takes tens of seconds to wake. A file does not
  sleep.

So the pipeline writes files and the dashboard reads them. The cost is that the
page is as old as the last export, which is why `meta` carries the timestamps
that let the page say so out loud instead of implying it is live.

THE FILTER THAT MATTERS
-----------------------
`in_headline_window` alone is not a filter for "the data behind the claim", and
believing it is would put empty hours on the screen. Measured on the live table:

    13,945 rows, running to 2026-12-06, with the anchor at 2026-12-04

SMARD pads the current week with rows whose values are not published yet, so the
window's last days hold rows that exist and are blank. The headline window flags
2,161 hours; 2,134 of them carry a price. The missing 27 are 21.11.2026, where
SMARD published no day-ahead price at all, plus the ragged final hours of the
newest day.

A price alone is not enough to plot an hour, because the x axis is wind and solar
output: a further 20 hours carry a price but an incomplete generation mix. That
leaves 2,114. Every export therefore filters on `has_price AND mix_is_complete`
as well as the window, and it is those 2,114 hours that both produce the headline
number and get drawn - which is the whole point: a chart and the sentence above it
must describe the same data or the page contradicts itself.

Provenance of the three figures, because they are not equally checkable. 2,161 is
`meta.window_hours` and 2,114 is `meta.charted_hours`, so both can be read back
from the exported Parquet at any time. 2,134 was measured against the warehouse
and is NOT reproducible from this repository alone; it is recorded here as an
observation, not as something a test asserts. An earlier version of this docstring
said the 2,134 hours were the ones that get drawn, which contradicted this
module's own WHERE clause and the figure the page prints - the exact failure this
paragraph exists to warn about, committed in the docstring warning about it.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from energy_lakehouse.tables import DASHBOARD_HOURS, PRICE_BY_RENEWABLE_QUARTILE


class DataFrameLike(Protocol):
    """The slice of a pandas DataFrame this module needs.

    Typed as a protocol so the writer can be unit-tested with a stand-in and
    without importing pandas into the loader package's import graph.
    """

    def to_parquet(self, path: Any, index: bool = ..., **kwargs: Any) -> None: ...

    def __len__(self) -> int: ...


Fetch = Callable[[str], DataFrameLike]

# The hours behind the claim. Only the columns the page draws: an export is a
# published interface, and every column in it is one more thing that cannot be
# renamed in gold without breaking the page.
HOURS_SQL = f"""
SELECT hour_start_berlin,
       date_berlin,
       hour_of_day_berlin,
       day_ahead_price_eur_mwh,
       wind_solar_mwh,
       renewable_mwh,
       generation_mwh,
       grid_load_mwh,
       renewable_share,
       wind_solar_share,
       wind_speed_ms_avg,
       sunshine_minutes_avg,
       is_cheap_or_negative_price,
       in_recent_window
FROM {DASHBOARD_HOURS}
WHERE in_headline_window
  AND has_price
  AND mix_is_complete
ORDER BY hour_start_berlin
"""  # noqa: S608 - the only interpolation is a constant from tables.py

# The answer itself, already aggregated by dbt. Exported rather than recomputed
# in the page, so the number on the screen is the number the data tests ran
# against. A page that recomputes its own headline can disagree with the
# warehouse and still look right.
QUARTILES_SQL = f"""
SELECT quartile,
       hours,
       wind_solar_mwh_min,
       wind_solar_mwh_avg,
       wind_solar_mwh_max,
       day_ahead_price_eur_mwh_avg,
       price_eur_mwh_vs_bottom_quartile
FROM {PRICE_BY_RENEWABLE_QUARTILE}
ORDER BY quartile
"""  # noqa: S608 - the only interpolation is a constant from tables.py

# One row. Everything the page needs to say how old it is and what period it
# describes, so neither has to be inferred from the data by the reader.
META_SQL = f"""
SELECT max(latest_day)                                   AS anchor_day,
       min(CASE WHEN in_headline_window THEN date_berlin END)  AS window_start,
       max(CASE WHEN in_headline_window THEN date_berlin END)  AS window_end,
       count_if(in_headline_window)                      AS window_hours,
       count_if(in_headline_window AND has_price
                AND mix_is_complete)                     AS charted_hours,
       max(CASE WHEN has_price THEN hour_start_berlin END)     AS newest_priced_hour,
       max(CASE WHEN has_weather THEN hour_start_berlin END)   AS newest_weather_hour,
       max(fetched_at)                                   AS exported_from_load_at
FROM {DASHBOARD_HOURS}
"""  # noqa: S608 - the only interpolation is a constant from tables.py


@dataclass(frozen=True)
class ExportSpec:
    """One Parquet file: its name, the query behind it, and what it is for."""

    name: str
    sql: str
    purpose: str
    expect_rows: str


EXPORTS: tuple[ExportSpec, ...] = (
    ExportSpec(
        name="hours",
        sql=HOURS_SQL,
        purpose="Every hour behind the headline claim, filtered to published data.",
        expect_rows="about 2,100 - ninety days of hours, less the unpublished ones.",
    ),
    ExportSpec(
        name="quartiles",
        sql=QUARTILES_SQL,
        purpose="The answer: average price in each quartile of renewable output.",
        expect_rows="exactly 4.",
    ),
    ExportSpec(
        name="meta",
        sql=META_SQL,
        purpose="Window bounds and freshness, so the page can state its own age.",
        expect_rows="exactly 1.",
    ),
)

EXPORT_NAMES: tuple[str, ...] = tuple(spec.name for spec in EXPORTS)


def parquet_path(directory: Path, name: str) -> Path:
    """Where one export lands. One place, so the writer and reader agree."""
    return directory / f"{name}.parquet"


def write_exports(
    fetch: Fetch,
    directory: Path,
    specs: Sequence[ExportSpec] = EXPORTS,
) -> dict[str, int]:
    """Run every export and write it as Parquet. Returns rows written per name.

    `fetch` is injected rather than built here so this is testable without a
    warehouse: the scheduled job passes a real connection, the unit tests pass a
    function that returns fixed frames.
    """
    directory.mkdir(parents=True, exist_ok=True)
    written: dict[str, int] = {}
    for spec in specs:
        frame = fetch(spec.sql)
        if len(frame) == 0:
            # An empty export is worse than a failed one: the page would render,
            # look fine and describe nothing. Fail where it can be seen.
            raise ValueError(f"export '{spec.name}' returned no rows")
        frame.to_parquet(parquet_path(directory, spec.name), index=False)
        written[spec.name] = len(frame)
    return written
