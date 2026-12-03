-- The invariant the run log rests on, asserted on every row it has ever written.
--
-- `classification_sql` in src/energy_lakehouse/monitoring.py sorts each incoming
-- row into exactly one of five kinds with a single CASE expression. That shape is
-- what makes `rows_seen` equal to the five kind columns added together: a CASE
-- assigns one branch per row, so the partition is a property of the code rather
-- than a coincidence. The unit tests check the shape is still a CASE with five
-- branches in the right priority order. They cannot check the arithmetic, because
-- that only happens in a warehouse.
--
-- This does, on real rows, forever. If somebody splits the CASE into independent
-- predicates, a row matching two of them is counted twice and this fails. If
-- somebody adds a sixth kind and forgets to add it to the sum, the total falls
-- short and this fails. If a value is written into the wrong column, the total is
-- wrong and this fails.
--
-- values_retracted is coalesced because it was added to the table after the first
-- rows existed. Treating a null there as zero is right for rows written before the
-- column: nothing was retracted, because nothing was looking. A null in a row
-- written after it would be a bug, and the source's own not_null-free range test
-- plus this sum are what would show it.

SELECT run_id,
       source,
       started_at,
       rows_seen,
       rows_inserted
         + values_published
         + values_revised
         + rows_unchanged
         + coalesce(values_retracted, 0) AS kinds_total,
       rows_seen
         - (
             rows_inserted
             + values_published
             + values_revised
             + rows_unchanged
             + coalesce(values_retracted, 0)
           )                             AS unaccounted_rows
FROM {{ source('monitoring', 'pipeline_runs') }}
WHERE rows_seen <> rows_inserted
                   + values_published
                   + values_revised
                   + rows_unchanged
                   + coalesce(values_retracted, 0)
