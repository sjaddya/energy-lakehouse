"""The export is a published interface, so the tests pin its shape, not its rows.

What a dashboard export can get wrong is not arithmetic - dbt already tested the
numbers. It is drift: a filter quietly dropped, a column renamed, a file written
empty and a page rendering a convincing picture of nothing. These tests hold the
three things that would do real damage.
"""

from pathlib import Path
from typing import Any

import pytest

from energy_lakehouse.export import (
    EXPORT_NAMES,
    EXPORTS,
    HOURS_SQL,
    META_SQL,
    QUARTILES_SQL,
    ExportSpec,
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
