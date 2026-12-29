"""The numbers dbt uses in SQL must be the numbers Python uses.

`night_hours_utc` and `min_stations` are decisions, not data. The Python
ingestion reads them from silver.py; the dbt models read them from
dbt_project.yml. Two copies of a decision drift silently - the SQL keeps
running, it just answers a slightly different question than the Python does.
This test is the thing that makes them one decision again.

Not every variable has a Python twin, and `headline_days` does not: no Python
reads it, because it is a property of one gold model's claim. So the variables
are split into two named sets below and the test asserts their union. Adding a
variable still fails this file until somebody says which set it belongs to,
which is the point - a variable nobody classified is a variable nobody decided
whether to mirror.
"""

from pathlib import Path
from typing import Any

import yaml

from energy_lakehouse.dwd import STATION_IDS
from energy_lakehouse.silver import MIN_STATIONS, NIGHT_HOURS_UTC

DBT_PROJECT = Path(__file__).resolve().parents[2] / "dbt" / "dbt_project.yml"

# Variables that exist in both places and must agree.
MIRRORED_IN_PYTHON = {"night_hours_utc", "min_stations"}

# Variables only SQL reads. Listing them is the decision being recorded.
SQL_ONLY = {
    "headline_days",
    "recent_days",
    "min_station_coverage",
    "max_power_lag_hours",
    "max_weather_age_hours",
    "clock_freshness_severity",
    "max_series_lag_hours",
    "source_completeness_severity",
}


def dbt_vars() -> dict[str, Any]:
    parsed: dict[str, Any] = yaml.safe_load(DBT_PROJECT.read_text(encoding="utf-8"))
    variables: dict[str, Any] = parsed["vars"]
    return variables


def test_every_variable_is_either_mirrored_or_deliberately_sql_only() -> None:
    assert set(dbt_vars()) == MIRRORED_IN_PYTHON | SQL_ONLY
    assert not MIRRORED_IN_PYTHON & SQL_ONLY


def test_the_night_hours_match_the_python_constant() -> None:
    assert tuple(dbt_vars()["night_hours_utc"]) == NIGHT_HOURS_UTC


def test_the_station_threshold_matches_the_python_constant() -> None:
    assert dbt_vars()["min_stations"] == MIN_STATIONS


def test_the_night_hours_are_real_hours_of_a_day() -> None:
    assert all(0 <= hour <= 23 for hour in dbt_vars()["night_hours_utc"])


def test_the_threshold_cannot_exceed_the_stations_that_exist() -> None:
    assert 1 <= dbt_vars()["min_stations"] <= len(STATION_IDS)


def test_the_headline_window_is_a_whole_number_of_days() -> None:
    # A quartile comparison over a window shorter than a week would be one
    # weather system rather than a pattern, and the var is substituted straight
    # into date_sub(), which needs an integer.
    days = dbt_vars()["headline_days"]
    assert isinstance(days, int)
    assert days >= 7


def test_the_recent_window_fits_inside_the_headline_window() -> None:
    # The seven-day views are meant to show the shape of one week inside the
    # period the headline describes. A recent window longer than the headline
    # window would put hours on the supporting charts that the headline number
    # never saw.
    assert isinstance(dbt_vars()["recent_days"], int)
    assert 1 <= dbt_vars()["recent_days"] <= dbt_vars()["headline_days"]


def test_the_freshness_thresholds_are_positive_whole_hours() -> None:
    for name in ("max_power_lag_hours", "max_weather_age_hours", "max_series_lag_hours"):
        value = dbt_vars()[name]
        assert isinstance(value, int), name
        assert value >= 1, name


def test_the_clock_freshness_severity_is_one_dbt_accepts() -> None:
    # It is a variable so that a18 can turn both wall-clock freshness tests into
    # run-stopping failures with one edit. A typo here would not fail parsing: dbt
    # would quietly treat an unknown severity as its default, and the two tests
    # would start erroring months before the pipeline is scheduled to pass them.
    assert dbt_vars()["clock_freshness_severity"] in {"warn", "error"}


def test_the_source_completeness_severity_is_one_dbt_accepts() -> None:
    # Same trap as above, and it matters more here, because this one is
    # deliberately `warn`. A typo would be read by dbt as its default severity -
    # error - which is precisely the behaviour this variable exists to turn off,
    # and the symptom would be the whole gold layer being skipped again the next
    # time a series goes quiet upstream. Silent reversion to the thing you fixed
    # is the worst shape a configuration bug can take.
    assert dbt_vars()["source_completeness_severity"] in {"warn", "error"}


def test_a_series_must_miss_at_least_a_whole_publication_day_to_count_as_stalled() -> None:
    # The threshold is a publication day, not a number read off the outage that
    # prompted it. Pinned at a floor of 24 rather than at exactly 24 so it can be
    # loosened on evidence, and never tightened into the noise: eleven of the
    # thirteen series publish at the identical hour, so a threshold below a day
    # would be measuring SMARD's release jitter instead of a missed release.
    lag = dbt_vars()["max_series_lag_hours"]
    assert isinstance(lag, int)
    assert lag >= 24


def test_the_station_coverage_threshold_is_a_share_not_a_count() -> None:
    # 0.90 means "ninety per cent of the window's hours". Written as 90 it would
    # still be valid YAML, would still parse as a number, and would make the test
    # compare a ratio of at most 1.0 against 90 - so every station would fail on
    # every run. The upper bound is exclusive because a threshold of exactly 1.0
    # would demand a perfect station and has never been true of any of the eight.
    coverage = dbt_vars()["min_station_coverage"]
    assert isinstance(coverage, float)
    one_dead_station_of_eight = 7 / 8
    assert one_dead_station_of_eight < coverage < 1.0
