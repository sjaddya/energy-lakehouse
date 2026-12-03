"""The run log's shape must agree with itself in three places.

`classification_sql` emits column aliases, `pipeline_runs_ddl` declares columns,
and the notebooks write a row positionally from `PIPELINE_RUNS_COLUMNS`. All
three are derived from `_COLUMNS` and `KIND_TO_COLUMN`, so they cannot drift by
accident - but they can drift if somebody adds a column to one of the two source
structures and not the other, and the failure mode is ugly: the write succeeds
with a value in the wrong column, and the monitoring table reads plausibly while
being wrong.

These tests cannot check the thing that matters most - that the five kinds
partition the incoming batch exactly - because that is a property of SQL running
against a warehouse. It is asserted there instead, by a dbt test over the rows
this module writes, which is the stronger place for it: it keeps holding on
every real run rather than once on a fixture.
"""

import pytest

from energy_lakehouse.monitoring import (
    KIND_TO_COLUMN,
    PIPELINE_RUNS_COLUMNS,
    RUN_KINDS,
    classification_sql,
    pipeline_runs_ddl,
)
from energy_lakehouse.tables import PIPELINE_RUNS

SMARD_KEYS = ("filter_id", "timestamp_utc")
DWD_KEYS = ("station_id", "timestamp_utc", "parameter")


def _smard_sql() -> str:
    return classification_sql(
        table="energy.bronze.smard_raw",
        incoming_view="incoming",
        key_columns=SMARD_KEYS,
    )


def test_every_kind_has_a_column_and_every_column_exists() -> None:
    """The map from kind to column is the join between the CASE and the table.

    A kind with no column would be counted and then dropped; a column naming a
    kind the CASE cannot produce would always be zero and would look like a
    source that never does that thing.
    """
    assert set(KIND_TO_COLUMN) == set(RUN_KINDS)
    for column in KIND_TO_COLUMN.values():
        assert column in PIPELINE_RUNS_COLUMNS


def test_a_withdrawal_is_judged_before_a_publication() -> None:
    """The order of the CASE is a decision about what matters, not an accident.

    A row can lose one value and gain another in the same batch. Reordering
    these two branches would silently reclassify every such row as a healthy
    publication and hide the withdrawal, so the order is pinned here: anybody
    changing it has to change this test and say why.
    """
    assert RUN_KINDS.index("retracted") < RUN_KINDS.index("published")
    sql = _smard_sql()
    assert sql.index("'retracted'") < sql.index("'published'")


def test_the_classification_counts_exactly_the_five_kinds() -> None:
    sql = _smard_sql()
    for kind in RUN_KINDS:
        assert f"count_if(kind = '{kind}') AS {KIND_TO_COLUMN[kind]}" in sql
    assert sql.count("count_if(") == len(RUN_KINDS)
    assert "count(*) AS rows_seen" in sql


def test_the_key_is_joined_in_full() -> None:
    """Every key column must appear in the join.

    A dropped key column would not error. It would match one incoming row
    against many target rows, inflating every count, and for DWD - whose key
    includes `parameter` - it would compare a wind reading against a sunshine
    reading and call the difference a revision.
    """
    sql = classification_sql(
        table="energy.bronze.dwd_raw",
        incoming_view="incoming_weather",
        key_columns=DWD_KEYS,
    )
    for column in DWD_KEYS:
        assert f"t.{column} = s.{column}" in sql


def test_a_batch_cannot_be_classified_without_a_key() -> None:
    """No key means a cross join: every incoming row against the whole table."""
    with pytest.raises(ValueError, match="without a key"):
        classification_sql(
            table="energy.bronze.smard_raw",
            incoming_view="incoming",
            key_columns=(),
        )


def test_matched_is_a_literal_and_not_a_nullable_column() -> None:
    """ "No such row" and "a row with a null in it" must stay distinguishable.

    That difference is what separates an insert from a publication, so the
    existence test cannot rest on a column that is allowed to be null.
    """
    sql = _smard_sql()
    assert "1 AS matched" in sql
    assert "t.matched IS NULL THEN 'inserted'" in sql


def test_the_ddl_declares_every_column_and_only_those() -> None:
    """The notebooks write rows positionally, so an extra or missing column in
    the DDL puts every later value in the wrong field."""
    ddl = pipeline_runs_ddl(PIPELINE_RUNS)
    for column in PIPELINE_RUNS_COLUMNS:
        assert f"  {column} " in ddl, column
    # One declaration line per column, plus CREATE, the closing paren and COMMENT.
    declarations = [line for line in ddl.splitlines() if line.startswith("  ")]
    assert len(declarations) == len(PIPELINE_RUNS_COLUMNS)


def test_every_column_carries_a_comment_that_is_a_sentence() -> None:
    """The table exists to be read by a person months later. A column whose
    meaning is not written down is a column that gets guessed at.

    The assertion is that a comment exists and is a finished sentence, not that
    it is long. `source` is documented completely by "smard or dwd." - a short
    comment there is the column being simple, not the comment being lazy, and a
    length threshold would only push somebody to pad it.
    """
    ddl = pipeline_runs_ddl(PIPELINE_RUNS)
    declarations = [line for line in ddl.splitlines() if line.startswith("  ")]
    assert len(declarations) == len(PIPELINE_RUNS_COLUMNS)
    for line in declarations:
        assert "COMMENT '" in line, line
        comment = line.split("COMMENT '", 1)[1].rstrip(",").rstrip("'")
        assert comment, line
        assert comment.endswith("."), line


def test_only_the_two_nullable_columns_are_nullable() -> None:
    """`job_run_id` is null for an interactive run and `values_retracted` was
    added after the table existed. Everything else is a fact the loader always
    knows, and a nullable column is one a reader has to check before trusting."""
    ddl = pipeline_runs_ddl(PIPELINE_RUNS)
    nullable = {
        line.split()[0]
        for line in ddl.splitlines()
        if line.startswith("  ") and "NOT NULL" not in line
    }
    assert nullable == {"job_run_id", "values_retracted"}
