{{ config(severity = var('clock_freshness_severity')) }}

-- Freshness, case two of three: the day-ahead price, where the check is inverted.
--
-- Generation arrives late, so for generation the alarm is data that is too old. The
-- day-ahead auction clears around midday Berlin and publishes the FOLLOWING day, so
-- for the price the alarm is the opposite: after 14:00 Berlin, tomorrow's hours must
-- already be here, and their absence is the fault. A pipeline that is perfectly
-- current by every other measure is broken if it does not know tomorrow's prices at
-- 14:00.
--
-- The threshold was 13:00 until 08.12.2026, and 13:00 was the wrong hour for a
-- structural reason rather than an unlucky one. The auction closes at 12:00 Berlin,
-- EPEX publishes the result shortly after, and SMARD then has to ingest it before
-- this pipeline can see it. A deadline set at the publication moment itself allows
-- nothing for that hop, so it fails on ordinary variance rather than on a fault. It
-- did, at 13:20 on 08.12.2026: that run failed, and the 14:20 run of the same day
-- passed with no code changed in between. 14:00 buys an hour for the hop and still
-- leaves the alarm nine hours before the day it is describing begins.
--
-- The time-of-day condition is inside the test rather than in a schedule. Before
-- 14:00 Berlin the query returns no rows and the test passes, because before 14:00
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
WHERE hour(c.berlin_now) >= 14
  AND t.price_hours_for_tomorrow = 0
