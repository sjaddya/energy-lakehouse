-- Freshness, case one of three: realised generation and load.
--
-- Section 5 phrases this against the SOURCE and not against the clock: "gold is
-- never more than 2 hours behind the newest published hour". That is deliberate,
-- and it is the strongest of the three tests because it needs no wall clock to be
-- meaningful. It asks whether the rebuild kept up with what was ingested, which is
-- true or false today regardless of when the last ingestion ran.
--
-- A full rebuild should make these equal. The tolerance exists because a run that
-- starts while a bronze merge is committing can legitimately see one hour less, and
-- a test that fails on a race is a test that gets disabled.
--
-- What it catches: a rebuild that did not happen, a rebuild that half happened, and
-- a date filter accidentally introduced into silver or gold - which is exactly the
-- mistake the gold layer's design invites, since dashboard_hours exists to hold the
-- filters that hourly_market deliberately does not.

WITH ends AS (
    SELECT (SELECT max(timestamp_utc)
            FROM {{ source('bronze', 'smard_raw') }}) AS newest_bronze_hour,
           (SELECT max(hour_start_utc)
            FROM {{ ref('hourly_market') }})          AS newest_gold_hour
)

SELECT newest_bronze_hour,
       newest_gold_hour,
       timestampdiff(HOUR, newest_gold_hour, newest_bronze_hour) AS hours_behind
FROM ends
WHERE timestampdiff(HOUR, newest_gold_hour, newest_bronze_hour)
      > {{ var('max_power_lag_hours') }}
