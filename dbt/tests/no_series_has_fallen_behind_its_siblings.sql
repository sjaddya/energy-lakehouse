{{ config(severity = var('source_completeness_severity')) }}

-- Which question this answers, and why nothing else in the suite answered it.
--
-- On 29.12.2026 the hourly job had failed fourteen times running. The ingestion
-- task was green every time. `chunks_fetched` was 13 of 13, `chunks_missing`
-- was 0, `status` was ok, `rows_seen` was 2,184 on the nose - every hour, all
-- day. Every instrument this project had said the pipeline was healthy.
--
-- It was. SMARD had stopped publishing wind onshore, wind offshore and solar at
-- 17:00 UTC on 27.12 and had not resumed. The loader fetched every chunk the
-- source offered, which is all a loader can do. Nothing was broken here.
--
-- Finding that out took reading a dbt log for a FAIL count, then a job API, then
-- four ad-hoc warehouse queries, then the SMARD API directly. The information
-- was in the warehouse the whole time; no test asked for it. This is that
-- question written down.
--
-- WHY THE COHORT MEDIAN, RATHER THAN THE CLOCK OR THE COHORT MAXIMUM
--
-- Against the wall clock, this test would report an outage as a lag of some
-- hours and say nothing about whose fault it is - which is the whole problem it
-- exists to solve, and is already covered by the two clock-freshness tests.
--
-- Against the cohort MAXIMUM, every generation series fails permanently. The
-- day-ahead price publishes the evening before the day it describes, so it runs
-- legitimately ahead of realised generation - measured at 44 hours ahead of the
-- median on a healthy day. A maximum-based test would be red forever by design.
--
-- Against the cohort MEDIAN, each series is compared with what its siblings
-- managed in the same conditions. Measured on 29.12.2026:
--
--     11 generation and load series  newest realised hour 29.12 02:00   0 h
--     day_ahead_price_de_lu          newest realised hour 30.12 22:00  -44 h
--     wind_onshore, wind_offshore,
--     solar_pv                       newest realised hour 27.12 17:00  +33 h
--
-- Eleven series at *exactly* the same hour is not a coincidence of that
-- afternoon: SMARD releases the generation mix as one bundle, so in health the
-- spread is zero rather than merely small. And only a lag is reported, never a
-- lead, which is what keeps the price series out of it without special-casing
-- the price series by name.
--
-- The median also keeps every series in scope. Grouping by `series_group` was
-- the obvious alternative and is worse: `load` and `price` hold exactly one
-- series each, so each would be compared against itself, score zero forever,
-- and the two series whose absence would most obviously break the page would be
-- the two this test could never see.
--
-- ON THE THRESHOLD, WHICH IS NOT FITTED TO THE MEASUREMENT ABOVE
--
-- `inspections.sql` warns that a floor set from a single observation is a guess
-- wearing a threshold's clothing, and that caution applies here: one afternoon
-- of one outage is one observation. So the threshold is not read off the 33
-- hours above. It is one full publication day - 24 hours - because a day is the
-- unit SMARD itself publishes in, and a series that has missed a whole one while
-- its siblings kept going has missed a release rather than run late. Had the
-- spread above been 30 hours or 40, the threshold would still be 24.
--
-- WHY THIS WARNS INSTEAD OF FAILING THE RUN
--
-- See `source_completeness_severity` in dbt_project.yml. In short: the gold
-- layer already models this exact condition through `mix_is_complete`, so an
-- upstream stall produces a smaller honest page, not a wrong one - and erroring
-- would skip the gold models that produce that honest page.

WITH newest_per_series AS (
    SELECT filter_id,
           -- Realised, not merely present. SMARD pads the current week with
           -- rows whose values are not published yet, so `max(hour_start_utc)`
           -- alone measures how far the padding reaches and would sit at the
           -- same value for a live series and a dead one.
           max(CASE WHEN value IS NOT NULL THEN hour_start_utc END) AS newest_realised_hour
    FROM {{ ref('power_hourly') }}
    GROUP BY filter_id
),

cohort AS (
    -- Through epoch seconds because `percentile` takes a number. Interpolation
    -- between two timestamps is harmless here: the comparison that follows is
    -- in whole hours against a threshold of twenty-four.
    SELECT timestamp_seconds(int(percentile(unix_timestamp(newest_realised_hour), 0.5)))
               AS cohort_newest_hour
    FROM newest_per_series
)

SELECT s.filter_id,
       s.series_name,
       s.series_group,
       n.newest_realised_hour,
       c.cohort_newest_hour,
       timestampdiff(HOUR, n.newest_realised_hour, c.cohort_newest_hour) AS hours_behind_cohort
FROM newest_per_series AS n
JOIN {{ ref('series_lookup') }} AS s
  ON s.filter_id = n.filter_id
CROSS JOIN cohort AS c
-- A series with no realised value at all is not this test's business: that is
-- `every_named_series_has_realised_data`, which is a hard error because it means
-- the project is claiming to cover something it never loaded. Here a null would
-- make the comparison null and drop the row anyway; this says so out loud.
WHERE n.newest_realised_hour IS NOT NULL
  AND timestampdiff(HOUR, n.newest_realised_hour, c.cohort_newest_hour)
      > {{ var('max_series_lag_hours') }}
