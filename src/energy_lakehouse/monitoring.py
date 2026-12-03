"""What the warehouse cannot say about itself.

Bronze, silver and gold are current-state tables. They answer what the data says
now, and that is the only question they can answer: both loaders write with

    MERGE ... WHEN MATCHED THEN UPDATE SET *

which overwrites every column of a matched row, `load_id` and `fetched_at`
included. So after the next run a row no longer records which run brought it,
only which run last touched it. Grouping bronze by `load_id` counts the
footprint of the newest load and nothing before it, and even that count is
correct only until the next run overwrites it too.

That makes "how many rows did this run bring in" unanswerable from the data, and
it is the question monitoring exists to answer. Delta's transaction log is no
substitute: its `numTargetRowsInserted` is structurally near zero here, because
SMARD pads the current week with null rows ahead of publication, so a newly
published hour arrives as an *update* to a row that already exists rather than
as an insert. The number that matters - a value appearing where there was none -
is recorded nowhere unless it is measured before the merge and written down.

Hence one append-only row per loader run, and the SQL below that measures it.

Duration and result state are deliberately *not* recorded here.
`system.lakeflow.job_task_run_timeline` already holds them, per task, to the
minute, for nothing. Copying them would mean two records of one fact that can
disagree, and the copy in this repository would be the less reliable of the two.
`job_run_id` is stored instead, so the two can be joined when both are wanted.
"""

from collections.abc import Sequence

# The classification is one CASE expression rather than five independent
# predicates, and that is the point of it. Five predicates would be mutually
# exclusive only by my getting all five right, and a row matching two of them
# would be counted twice with nothing in the output to show it. A CASE gives
# each row exactly one kind by construction, so `rows_seen` equals the sum of
# the kinds as a property of the shape rather than as a coincidence to check.
#
# The order is a priority, because a row can be more than one thing at once - a
# station-hour that loses one value while gaining another. A withdrawal is the
# most alarming thing that can happen to a number somebody has already
# published, so it is reported even when the same row also gained one.
RUN_KINDS: tuple[str, ...] = (
    "inserted",
    "retracted",
    "published",
    "revised",
    "unchanged",
)

KIND_TO_COLUMN: dict[str, str] = {
    "inserted": "rows_inserted",
    "retracted": "values_retracted",
    "published": "values_published",
    "revised": "values_revised",
    "unchanged": "rows_unchanged",
}

# The run log's columns as data, not as a DDL string: the DDL below is generated
# from this, so a column cannot exist in one and be missing from the other. The
# rows are (name, type, nullable, comment).
_COLUMNS: tuple[tuple[str, str, bool, str], ...] = (
    (
        "run_id",
        "STRING",
        False,
        "The loader run uuid, the same value it wrote to load_id on the rows it merged.",
    ),
    ("source", "STRING", False, "smard or dwd."),
    (
        "job_run_id",
        "STRING",
        True,
        "The Databricks job run id when the loader ran from a job, null when it ran "
        "interactively. Joins to system.lakeflow.job_task_run_timeline for duration "
        "and result state, which are deliberately not copied into this table.",
    ),
    ("started_at", "TIMESTAMP", False, "When the loader began, in UTC."),
    ("finished_at", "TIMESTAMP", False, "When the loader finished writing, in UTC."),
    (
        "chunks_fetched",
        "INT",
        False,
        "Payloads fetched successfully: one per series-week for SMARD, one per "
        "station-parameter archive for DWD.",
    ),
    (
        "chunks_missing",
        "INT",
        False,
        "Payloads the source answered 404 for, which the loader skipped. Nonzero "
        "means the run is incomplete even though it succeeded.",
    ),
    (
        "rows_seen",
        "BIGINT",
        False,
        "Rows parsed out of the fetched payloads, before the merge. Equals the five "
        "kind columns added together, which is what one of the data tests asserts.",
    ),
    (
        "rows_inserted",
        "BIGINT",
        False,
        "Rows whose key did not exist yet. Structurally near zero for SMARD: the "
        "current week is padded with null rows ahead of publication, so a newly "
        "published hour arrives as an update rather than as an insert.",
    ),
    (
        "values_published",
        "BIGINT",
        False,
        "Rows that held null and now hold a number. This is the real "
        "did-anything-happen signal, and nothing else in the platform records it.",
    ),
    (
        "values_revised",
        "BIGINT",
        False,
        "Rows whose value changed from one number to a different number. The only "
        "evidence of how often the source revises what it published, and therefore "
        "the only justification this project has for re-fetching at all.",
    ),
    (
        "rows_unchanged",
        "BIGINT",
        False,
        "Rows the merge rewrote to the value they already held.",
    ),
    ("status", "STRING", False, "ok, or partial when some chunks were missing."),
    (
        "values_retracted",
        "BIGINT",
        True,
        "Rows that held a number and now hold null: the source withdrew something it "
        "had already published. Expected to be zero forever, and recorded anyway, "
        "because the five kinds must partition rows_seen exactly and an invariant "
        "that holds is a test.",
    ),
)

PIPELINE_RUNS_COLUMNS: tuple[str, ...] = tuple(name for name, _, _, _ in _COLUMNS)

_TABLE_COMMENT = (
    "One row per loader run. Bronze is a current-state table whose MERGE "
    "overwrites load_id on every matched row, so a run leaves no durable trace "
    "there; this is the event log that does."
)


def classification_sql(
    *,
    table: str,
    incoming_view: str,
    key_columns: Sequence[str],
    value_column: str = "value",
) -> str:
    """Build the query that classifies an incoming batch against the target.

    It must run *before* the merge. Afterwards the target holds the source's own
    values, every row classifies as unchanged, and the measurement is silently
    worthless - which is the trap this module exists because of.

    `matched` is a literal 1 selected over the target rather than a test on one
    of the target's columns, because any of those columns may legitimately be
    null, and `t.<column> IS NULL` cannot then tell "no such row" from "a row
    with a null in it". That distinction is exactly what separates an insert
    from a publication, so it cannot be left to a nullable column.
    """
    if not key_columns:
        raise ValueError("a batch cannot be classified without a key")

    join = "\n           AND ".join(f"t.{column} = s.{column}" for column in key_columns)
    counts = ",\n       ".join(
        f"count_if(kind = '{kind}') AS {KIND_TO_COLUMN[kind]}" for kind in RUN_KINDS
    )

    # Every name interpolated here comes from this repository - table names from
    # tables.py, key and value columns from the notebook that owns the table. No
    # value reaching this function has been anywhere near a request or a payload,
    # so there is no untrusted string to parameterise away.
    return f"""
WITH classified AS (
    SELECT CASE
               WHEN t.matched IS NULL THEN 'inserted'
               WHEN t.{value_column} IS NOT NULL AND s.{value_column} IS NULL THEN 'retracted'
               WHEN t.{value_column} IS NULL AND s.{value_column} IS NOT NULL THEN 'published'
               WHEN NOT (t.{value_column} <=> s.{value_column}) THEN 'revised'
               ELSE 'unchanged'
           END AS kind
    FROM {incoming_view} AS s
    LEFT JOIN (SELECT *, 1 AS matched FROM {table}) AS t
           ON {join}
)

SELECT count(*) AS rows_seen,
       {counts}
FROM classified
"""  # noqa: S608


def pipeline_runs_ddl(table: str) -> str:
    """The run log's DDL, generated from `_COLUMNS`.

    The notebooks create their bronze tables by saving an empty DataFrame, which
    is shorter but carries no column comments. This table is read by a person
    asking what the pipeline did, months after whoever wrote it has forgotten,
    so the comments are the greater part of its value and the verbosity buys
    them.
    """
    width_name = max(len(name) for name, _, _, _ in _COLUMNS)
    width_type = max(len(kind) for _, kind, _, _ in _COLUMNS)

    lines = []
    for name, kind, nullable, comment in _COLUMNS:
        null = "        " if nullable else "NOT NULL"
        escaped = comment.replace("'", "''")
        lines.append(f"  {name:<{width_name}} {kind:<{width_type}} {null} COMMENT '{escaped}'")

    body = ",\n".join(lines)
    return f"""
CREATE TABLE IF NOT EXISTS {table} (
{body}
)
COMMENT '{_TABLE_COMMENT}'
"""
