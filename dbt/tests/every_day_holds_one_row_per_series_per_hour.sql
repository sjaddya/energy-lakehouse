-- Section 5: "expected row count per day".
--
-- The expected count is not a number that can be written down. It is
-- hours_in_that_day x series_in_the_seed, and the first factor is 23, 24 or 25
-- depending on the clock changes. Both factors are therefore read: the hours
-- from the day itself, the series from the lookup.
--
-- One comparison catches three different faults, because of what it is combined
-- with. power_hourly already has a uniqueness test on (filter_id,
-- hour_start_utc), so no pair can appear twice. Given that, total rows equal to
-- hours x series can only hold if every series has exactly one row in every
-- hour of the day. A series that stopped publishing mid-day, a series dropped
-- from the load entirely, and an hour that never arrived for one series all
-- break the equality.
--
-- Note what is NOT asserted here: that a day has 24 hours. The first and last
-- day of the loaded range are partial, and a count derived from the day itself
-- stays correct for them. Whether a day's hour count is one the calendar allows
-- is a separate test, which is how a partial day can be accepted here and
-- questioned there.

WITH per_day AS (
    SELECT date_berlin,
           count(*)                       AS rows_total,
           count(DISTINCT hour_start_utc) AS hours,
           count(DISTINCT filter_id)      AS series_present
    FROM {{ ref('power_hourly') }}
    GROUP BY date_berlin
),

expected AS (
    SELECT count(*) AS series FROM {{ ref('series_lookup') }}
)

SELECT d.date_berlin,
       d.hours,
       d.series_present,
       e.series        AS series_expected,
       d.rows_total,
       d.hours * e.series AS rows_expected
FROM per_day AS d
CROSS JOIN expected AS e
WHERE d.rows_total <> d.hours * e.series
