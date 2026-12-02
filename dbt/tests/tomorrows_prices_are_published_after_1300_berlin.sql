{{ config(severity = var('clock_freshness_severity')) }}

-- Freshness, case two of three: the day-ahead price, where the check is inverted.
--
-- Generation arrives late, so for generation the alarm is data that is too old. The
-- day-ahead auction clears around midday Berlin and publishes the FOLLOWING day, so
-- for the price the alarm is the opposite: after 13:00 Berlin, tomorrow's hours must
-- already be here, and their absence is the fault. A pipeline that is perfectly
-- current by every other measure is broken if it does not know tomorrow's prices at
-- 14:00.
--
-- The time-of-day condition is inside the test rather than in a schedule. Before
-- 13:00 Berlin the query returns no rows and the test passes, because before 13:00
-- the absence of tomorrow is not yet information. That asymmetry is the whole
-- content of this test and it would be lost if it ran as a plain not-null check.
--
-- Severity is a variable, not the default. See the note in dbt_project.yml.

WITH clock AS (
    SELECT from_utc_timestamp(current_timestamp(), 'Europe/Berlin') AS berlin_now
),

tomorrow AS (
    SELECT count(*) AS price_hours_for_tomorrow
    FROM {{ ref('hourly_market') }} AS m
    CROSS JOIN clock AS c
    WHERE m.date_berlin = date_add(date(c.berlin_now), 1)
      AND m.has_price
)

SELECT c.berlin_now,
       t.price_hours_for_tomorrow
FROM clock AS c
CROSS JOIN tomorrow AS t
WHERE hour(c.berlin_now) >= 13
  AND t.price_hours_for_tomorrow = 0
