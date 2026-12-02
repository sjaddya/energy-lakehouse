-- The dead station. docs/dwd-notes.md section 6 names this the runner-up trap:
-- a station that stops appearing in the DWD recent/ archive would silently drop
-- the national average from eight stations to seven, and the average would stay
-- plausible the whole time.
--
-- Nothing already in the suite catches it:
--   * station_counts_cannot_exceed_the_stations_that_exist is an UPPER bound
--   * min_stations (6) is an hour-level reliability flag, so the same two
--     stations could be dead for the entire window and every hour would still
--     be flagged reliable
--   * the hourly spine means a dead station keeps producing rows, just null ones
--
-- so the only way to see it is per station, over a window, as a proportion.
--
-- Coverage is measured on wind speed, not sunshine. Sunshine is imputed to zero
-- for the six night hours DWD did not publish, so count(sunshine_minutes) would
-- credit a station with six values a day it never sent. Wind has no imputation,
-- which makes count(wind_speed_ms) a clean count of "this station published".
--
-- Measured over the current window: the worst station is Essen-Bredeney at
-- 0.9732 and four stations are at 1.0, so the 0.90 threshold is clear of real
-- data while still being well above the 0.875 a single dead station of eight
-- would produce.

WITH bounds AS (
    SELECT max(date_berlin)                                           AS window_end_berlin,
           date_sub(max(date_berlin), {{ var('headline_days') - 1 }}) AS window_start_berlin
    FROM {{ ref('weather_station_hourly') }}
),

coverage AS (
    SELECT s.station_id,
           s.station_name,
           count(*)               AS hours_in_window,
           count(s.wind_speed_ms) AS hours_reported,
           try_divide(count(s.wind_speed_ms), count(*)) AS coverage
    FROM {{ ref('weather_station_hourly') }} AS s
    CROSS JOIN bounds AS b
    WHERE s.date_berlin BETWEEN b.window_start_berlin AND b.window_end_berlin
    GROUP BY s.station_id, s.station_name
)

SELECT station_id,
       station_name,
       hours_in_window,
       hours_reported,
       coverage,
       {{ var('min_station_coverage') }} AS coverage_required
FROM coverage
WHERE coverage < {{ var('min_station_coverage') }}
