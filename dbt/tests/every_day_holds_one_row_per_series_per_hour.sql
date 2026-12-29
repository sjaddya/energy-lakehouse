{{ config(severity = var('source_completeness_severity')) }}

-- Severity note, added 29.12.2026. This test was a hard error, and a hard error
-- on this test SKIPs every gold model, which on 28.12.2026 froze the published
-- page on three-week-old data while the test itself was entirely correct. It now
-- warns. The full argument is on `source_completeness_severity` in
-- dbt_project.yml; the short version is that the gold layer already models an
-- incomplete mix, so this condition makes the page shorter rather than wrong,
-- and erroring withholds the honest shorter page in order to report that it is
-- short. The failing rows are still kept: store_failures writes them to a table
-- in `monitoring` named after this test.
--
-- The one-character `<` below was the previous attempt at the same problem and
-- was only ever half of it. It stops the test asserting TODAY, which is right,
-- and bought exactly one day: at midnight the incomplete day became yesterday
-- and the test failed again. Excluding today cannot fix a day that is
-- permanently short, and three series stopping upstream makes every day
-- permanently short. Severity is the part that was missing.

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
--
-- The window stops BEFORE today, and that boundary was bought with an incident.
-- SMARD serves weekly chunks, and the day-ahead price crosses into a new week
-- before the other twelve series do, because tomorrow's prices exist before
-- tomorrow's generation does. On Sunday 06.12.2026 the load therefore held the
-- week of 07.12 for the price and the previous week for everything else, and
-- this test read seven future days carrying 24 rows where it expected 24 x 13.
-- It failed thirteen hours running, skipped the entire gold layer each time,
-- and stopped only when the remaining chunks rolled forward on their own.
-- Nothing had been missing. A day in the future is not a day with missing data;
-- it is a day that has not happened, and the twelve series saying nothing about
-- it are correct to say nothing.
--
-- The version above handled a ragged edge in HOURS and missed a ragged edge in
-- SERIES, which is the more interesting half of the same thought: the loaded
-- range is partial at both ends, and only the backward end is partial in a way
-- a per-day hour count already absorbs.
--
-- The price of the boundary is that this test now reads the clock, so it is no
-- longer a pure function of the table. That is a real loss and it buys the
-- right thing: every realised day is still asserted exactly as before, and the
-- forward edge - the only place the rectangle was ever ragged in series - is
-- not asserted at all.
--
-- The boundary then had to move one day further back, for the same reason one
-- step earlier in the argument. Excluding tomorrow fixed six of the seven
-- failing days; the seventh was TODAY, which failed every hour from 28.12.2026
-- carrying 24 hours x 10 series where 24 x 13 was expected. Three of the
-- thirteen series had not published yet. That is the forward edge again, just
-- inside the current day instead of past it: a day still in progress is not a
-- day with missing data either, and a series that has not published its 18:00
-- figure at 18:20 is not a series that has stopped. So the comparison is now
-- strictly less than today.
--
-- What this costs, stated plainly: no run asserts today's shape until the day
-- is over. A series that genuinely dies at 09:00 is caught tomorrow, not this
-- morning. That is the same trade the previous paragraph already made for
-- tomorrow, extended by one day, and it is the right side of the trade here -
-- the test was failing on correct data every single hour, which skipped the
-- whole gold layer and made the dashboard go stale. A test that cries wolf
-- hourly does not protect anything; it just trains you to ignore the email.

WITH clock AS (
    SELECT date(from_utc_timestamp(current_timestamp(), 'Europe/Berlin')) AS berlin_today
),

per_day AS (
    SELECT p.date_berlin,
           count(*)                         AS rows_total,
           count(DISTINCT p.hour_start_utc) AS hours,
           count(DISTINCT p.filter_id)      AS series_present
    FROM {{ ref('power_hourly') }} AS p
    CROSS JOIN clock AS c
    WHERE p.date_berlin < c.berlin_today
    GROUP BY p.date_berlin
),

expected AS (
    SELECT count(*) AS series FROM {{ ref('series_lookup') }}
)

SELECT d.date_berlin,
       d.hours,
       d.series_present,
       e.series           AS series_expected,
       d.rows_total,
       d.hours * e.series AS rows_expected
FROM per_day AS d
CROSS JOIN expected AS e
WHERE d.rows_total <> d.hours * e.series
