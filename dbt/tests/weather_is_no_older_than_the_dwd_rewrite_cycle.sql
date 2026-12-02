{{ config(severity = var('clock_freshness_severity')) }}

-- Freshness, case three of three: the weather, which is a third shape again.
--
-- DWD does not append rows; it rewrites one file per station per day. So there is no
-- meaningful "hours behind the source" to measure - bronze and the published file are
-- the same object. The only question that can be asked is how old the newest
-- observation is in absolute terms, and section 5 sets that at 48 hours.
--
-- 48 is not a round number chosen for comfort. The rewrite cycle is daily and the
-- publication lag is roughly a day and a half, so anything under about 40 hours
-- would fail routinely on a healthy pipeline. a17's own measurement supports it: the
-- newest weather hour sits four days behind the newest power hour in the current
-- load, which is what a daily rewrite plus a weekly-chunked power source produces.
--
-- Severity is a variable, not the default. See the note in dbt_project.yml.

SELECT max(hour_start_utc)                                            AS newest_weather_hour,
       current_timestamp()                                            AS checked_at,
       timestampdiff(HOUR, max(hour_start_utc), current_timestamp())  AS hours_old
FROM {{ ref('weather_germany_hourly') }}
HAVING timestampdiff(HOUR, max(hour_start_utc), current_timestamp())
       > {{ var('max_weather_age_hours') }}
