"""The export is a published interface, so the tests pin its shape, not its rows.

What a dashboard export can get wrong is not arithmetic - dbt already tested the
numbers. It is drift: a filter quietly dropped, a column renamed, a file written
empty and a page rendering a convincing picture of nothing. These tests hold the
three things that would do real damage.
"""

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from energy_lakehouse.export import (
    EXPORT_NAMES,
    EXPORTS,
    HOURS_SQL,
    MAX_LOAD_AGE,
    META_SQL,
    QUARTILES_SQL,
    ExportSpec,
    judge_load_age,
    parquet_path,
    write_exports,
)
from energy_lakehouse.tables import DASHBOARD_HOURS, PRICE_BY_RENEWABLE_QUARTILE


class FakeFrame:
    """Stands in for a DataFrame: counts rows and records where it was written."""

    def __init__(self, rows: int) -> None:
        self.rows = rows
        self.written_to: Path | None = None

    def to_parquet(self, path: Any, index: bool = True, **kwargs: Any) -> None:
        self.written_to = Path(path)

    def __len__(self) -> int:
        return self.rows


def test_every_export_has_a_name_a_query_and_a_stated_purpose() -> None:
    for spec in EXPORTS:
        assert spec.name
        assert spec.sql.strip()
        assert spec.purpose.endswith("."), f"{spec.name}: purpose is not a sentence"
        assert spec.expect_rows.endswith("."), f"{spec.name}: expect_rows is not a sentence"


def test_export_names_are_unique() -> None:
    assert len(set(EXPORT_NAMES)) == len(EXPORT_NAMES)


def test_the_hours_export_filters_on_published_data_not_only_the_window() -> None:
    """The filter this project got wrong once and would not notice twice.

    `in_headline_window` alone admits SMARD's padding - rows that exist with no
    published value. A page built on those draws empty hours and still looks
    fine, so the filter is asserted rather than trusted.
    """
    assert "in_headline_window" in HOURS_SQL
    assert "has_price" in HOURS_SQL
    assert "mix_is_complete" in HOURS_SQL


def test_the_quartile_export_reads_the_model_rather_than_recomputing_it() -> None:
    """The page must publish the number the data tests ran against."""
    assert PRICE_BY_RENEWABLE_QUARTILE in QUARTILES_SQL
    assert "avg(" not in QUARTILES_SQL.lower()
    assert "ntile" not in QUARTILES_SQL.lower()


def test_every_query_names_a_table_from_the_tables_module() -> None:
    """No hand-typed table name can drift away from the one source of truth."""
    assert DASHBOARD_HOURS in HOURS_SQL
    assert DASHBOARD_HOURS in META_SQL
    assert PRICE_BY_RENEWABLE_QUARTILE in QUARTILES_SQL


def test_meta_carries_both_window_bounds_and_both_freshness_hours() -> None:
    """The page states its own age and period; neither may be inferred."""
    for column in (
        "anchor_day",
        "window_start",
        "window_end",
        "window_hours",
        "charted_hours",
        "newest_priced_hour",
        "newest_weather_hour",
        "exported_from_load_at",
    ):
        assert column in META_SQL, f"meta export is missing {column}"


def test_write_exports_writes_one_file_per_spec_and_reports_row_counts(
    tmp_path: Path,
) -> None:
    frames = {spec.name: FakeFrame(rows) for spec, rows in zip(EXPORTS, (2114, 4, 1), strict=True)}
    lookup = {spec.sql: frames[spec.name] for spec in EXPORTS}

    written = write_exports(lookup.__getitem__, tmp_path)

    assert written == {"hours": 2114, "quartiles": 4, "meta": 1}
    for name, frame in frames.items():
        assert frame.written_to == parquet_path(tmp_path, name)


def test_an_empty_export_raises_rather_than_writing_a_convincing_blank_page(
    tmp_path: Path,
) -> None:
    """A page that renders nothing while looking healthy is the worst outcome."""
    spec = ExportSpec(name="hours", sql="SELECT 1", purpose="x.", expect_rows="y.")

    with pytest.raises(ValueError, match="returned no rows"):
        write_exports(lambda _: FakeFrame(0), tmp_path, [spec])

    assert not parquet_path(tmp_path, "hours").exists()


def test_write_exports_creates_the_directory_if_it_is_missing(tmp_path: Path) -> None:
    target = tmp_path / "does" / "not" / "exist"
    spec = ExportSpec(name="hours", sql="SELECT 1", purpose="x.", expect_rows="y.")

    write_exports(lambda _: FakeFrame(1), target, [spec])

    assert target.is_dir()


# ---------------------------------------------------------------------------
# The freshness watchdog
# ---------------------------------------------------------------------------
#
# This check exists because a green export is not evidence of a fresh page, and
# these tests exist because the check is only worth having if its boundary and
# its timezone handling are pinned. Both are places where a silent off-by-one
# turns the watchdog into decoration.

NOW = datetime(2026, 12, 29, 6, 0, tzinfo=UTC)


def test_an_hour_old_load_is_fresh() -> None:
    verdict = judge_load_age(NOW - timedelta(hours=1), NOW)
    assert verdict.is_fresh
    assert "the pipeline is moving" in verdict.message


def test_a_three_week_old_load_is_not_fresh() -> None:
    """The actual failure: 04.12 data served on 28.12 while every job looked fine."""
    verdict = judge_load_age(NOW - timedelta(days=24), NOW)
    assert not verdict.is_fresh
    assert verdict.age == timedelta(days=24)


def test_the_stale_message_points_at_dbt_build_not_ingestion() -> None:
    """The one diagnostic that was wrong for three weeks belongs in the message.

    Ingestion was green on every run while gold was frozen, so a message that
    only says "stale" sends the reader to the task that was working.
    """
    verdict = judge_load_age(NOW - timedelta(days=24), NOW)
    assert "dbt_build" in verdict.message
    assert "green while every gold model is skipped" in verdict.message


def test_the_boundary_is_inclusive() -> None:
    """Exactly at the limit passes; one second past it does not.

    Pinned because `<` and `<=` is precisely the one-character difference that
    took a day to find in the dbt test this watchdog now guards.
    """
    assert judge_load_age(NOW - MAX_LOAD_AGE, NOW).is_fresh
    assert not judge_load_age(NOW - MAX_LOAD_AGE - timedelta(seconds=1), NOW).is_fresh


def test_a_naive_timestamp_is_read_as_utc_not_as_local_time() -> None:
    """Parquet may hand back a naive timestamp; it must not shift the answer.

    If the naive value were read as Berlin time it would appear an hour younger
    in winter and two in summer, which near the boundary flips the verdict.
    """
    aware = judge_load_age(NOW - timedelta(hours=5), NOW)
    naive = judge_load_age((NOW - timedelta(hours=5)).replace(tzinfo=None), NOW)
    assert naive.age == aware.age


def test_a_naive_now_is_also_read_as_utc() -> None:
    """Both sides get the same treatment, so no comparison crosses an offset."""
    verdict = judge_load_age(NOW - timedelta(hours=5), NOW.replace(tzinfo=None))
    assert verdict.age == timedelta(hours=5)
    assert verdict.is_fresh


def test_the_limit_is_reported_so_a_failure_explains_itself() -> None:
    verdict = judge_load_age(NOW - timedelta(days=2), NOW, limit=timedelta(hours=12))
    assert verdict.limit == timedelta(hours=12)
    assert "12h limit" in verdict.message
