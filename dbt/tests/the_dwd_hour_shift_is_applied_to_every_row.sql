-- The hour-label shift, asserted structurally.
--
-- docs/dwd-notes.md section 6 calls this "the one that would have shipped
-- silently": DWD labels an observation with the hour it ENDS, SMARD with the
-- hour it starts, and if the two are joined without the shift then every
-- weather value explains the wrong hour of generation. Nothing fails, the
-- pipeline runs green, and every quartile average in the headline number is
-- computed from the wrong weather.
--
-- The a3 notes proposed catching this by recomputing the correlations at lag
-- -1, 0 and +1 each month and requiring lag 0 to win. That turned out not to be
-- assertable - the margin is about 0.01 and the month-to-month noise is about
-- the same size, so the test would be red roughly one month in seventeen on
-- correct data. The three correlations are an inspection for the monitoring
-- page in a19, not a test; the measurements are in the learning log.
--
-- What IS exact is the shift itself. Every bronze row must appear in silver one
-- hour earlier, carrying the same value. That catches the failure that can
-- actually happen in this repository - the shift removed, doubled, or applied
-- in the wrong direction during a refactor - with no statistics and no
-- tolerance. 210,802 bronze wind rows, all matched, zero mismatches.
--
-- Only the two wind parameters are checked. Sunshine is imputed to zero for the
-- night hours DWD never published, so a bronze-to-silver value comparison on
-- sunshine would have to carve out the imputed rows, and the shift is a
-- property of the row rather than of the measure: proving it on wind proves it.

WITH bronze AS (
    SELECT station_id, timestamp_utc, parameter, value
    FROM {{ source('bronze', 'dwd_raw') }}
    WHERE parameter IN ('wind_speed_ms', 'wind_direction_deg')
),

matched AS (
    SELECT b.station_id,
           b.timestamp_utc AS bronze_hour_end_utc,
           b.parameter,
           b.value         AS bronze_value,
           s.hour_start_utc AS silver_hour_start_utc,
           CASE WHEN b.parameter = 'wind_speed_ms' THEN s.wind_speed_ms
                ELSE s.wind_direction_deg
           END             AS silver_value
    FROM bronze AS b
    LEFT JOIN {{ ref('weather_station_hourly') }} AS s
           ON s.station_id     = b.station_id
          AND s.hour_start_utc = b.timestamp_utc - INTERVAL 1 HOUR
)

SELECT *
FROM matched
-- No silver row one hour earlier: the shift is gone, or points the other way.
WHERE silver_hour_start_utc IS NULL
-- A row is there but holds a different number: the shift is applied twice, or
-- the pivot picked up the wrong parameter. <=> is null-safe, so a null on one
-- side and a value on the other is a mismatch rather than an unknown.
   OR NOT (bronze_value <=> silver_value)
