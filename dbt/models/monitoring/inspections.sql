{{ config(materialized='view', schema='monitoring') }}

-- Measurements a person reads. Not tests, and the difference is the point.
--
-- A test is a number plus the sentence saying which values are unacceptable. If
-- that sentence cannot be written honestly, the measurement does not belong in
-- the suite - it belongs somewhere a human looks at it and thinks. a17 learned
-- this the hard way: a correlation margin was promised as a test at a3, measured
-- at -0.00176 over ninety days, and would have been red on correct data. The
-- measurement was worth keeping; the assertion was not.
--
-- So these are published with no threshold, and the notes say what each one is
-- for rather than what would be wrong. Two of them are strong enough to become
-- tests one day: wind speed against wind generation sits at about +0.85 and
-- sunshine against solar at about +0.86, both a long way above anything a broken
-- join would produce. What stops them being tests today is that I have seen one
-- ninety-day window. A floor set from a single observation is a guess wearing a
-- threshold's clothing; after a month of scheduled runs there will be a spread to
-- set it from, and that is the right time.
--
-- A view, not a table: it adds no facts and recomputes in milliseconds.
--
-- Nothing here reads system.billing or system.lakeflow, deliberately. Both are
-- genuinely useful and both are documented in the README instead, because a model
-- that selects from a system table breaks the build for anybody who clones this
-- repository into a workspace where those tables are not exposed. An inspection
-- is not worth making the project unbuildable for.

WITH window_hours AS (
    SELECT * FROM {{ ref('dashboard_hours') }} WHERE in_headline_window
),

complete AS (
    SELECT * FROM window_hours WHERE mix_is_complete
)

-- Physical sanity. If the DWD hour shift were dropped, or the weather join were
-- wrong by a station or an hour, these would collapse towards zero. The
-- structural tests already assert the shift row by row; this says the result
-- behaves like weather driving generation, which no structural test can.
SELECT 'wind_speed_vs_wind_generation' AS inspection,
       round(corr(wind_speed_ms_avg, wind_onshore_mwh + wind_offshore_mwh), 4) AS value,
       'correlation'                   AS unit,
       'Measured wind speed across eight stations against national wind output. '
       || 'Around +0.85. Collapsing towards zero would mean the weather join or '
       || 'the one-hour DWD shift had broken in a way no row-level test can see.' AS note
FROM window_hours

UNION ALL
SELECT 'sunshine_vs_solar_generation',
       round(corr(sunshine_minutes_avg, solar_pv_mwh), 4),
       'correlation',
       'Measured sunshine minutes against national solar output. Around +0.86. '
       || 'The night-hour imputation makes this the stronger of the two physical '
       || 'checks, because a wrongly imputed daytime zero would show up here.'
FROM window_hours

UNION ALL
-- The headline relationship, from a different direction. The quartile table
-- answers it by splitting hours into four groups; this answers it in one number
-- over every hour. Two methods disagreeing would mean one of them is wrong.
SELECT 'wind_solar_vs_price',
       round(corr(wind_solar_mwh, day_ahead_price_eur_mwh), 4),
       'correlation',
       'Around -0.71. This is the project question as a single number, computed '
       || 'over every hour rather than by quartile, so it corroborates the '
       || 'headline table instead of restating it.'
FROM complete

UNION ALL
SELECT 'hours_in_headline_window', count(*), 'hours',
       'Every hour the window spans, including the ones the headline excludes.'
FROM window_hours

UNION ALL
SELECT 'hours_missing_weather', count_if(NOT has_weather), 'hours',
       'Hours with no reliable German average, because fewer than min_stations '
       || 'reported. They stay in hourly_market and are excluded from any claim '
       || 'about weather.'
FROM window_hours

UNION ALL
SELECT 'hours_missing_price', count_if(NOT has_price), 'hours',
       'Hours with no published day-ahead price. Cannot be compared on price, so '
       || 'the headline drops them rather than imputing one.'
FROM window_hours

UNION ALL
SELECT 'hours_with_incomplete_mix', count_if(NOT mix_is_complete), 'hours',
       'Hours where at least one named generation series had not arrived. Their '
       || 'wind and solar total would be short by an unknown amount, so they are '
       || 'excluded from the quartile split rather than sorted on a partial sum.'
FROM window_hours

UNION ALL
-- The two import numbers sit next to each other on purpose. Read alone, the
-- first invites the conclusion the second refutes.
SELECT 'net_importing_hours_share',
       round(100.0 * count_if(net_exports_mwh < 0) / count(*), 2),
       'percent of hours',
       'The share of HOURS Germany was a net importer in. Around 56 percent. '
       || 'This is not the share of electricity imported - see the next row, '
       || 'which is roughly eight times smaller. Published together because the '
       || 'first number alone reads as the second.'
FROM complete

UNION ALL
SELECT 'net_imports_share_of_load',
       round(100.0 * sum(CASE WHEN net_exports_mwh < 0 THEN -net_exports_mwh ELSE 0 END)
             / sum(grid_load_mwh), 2),
       'percent of load',
       'Imported energy as a share of grid load. Around 7 percent. Derived from '
       || 'the residual between generation and load, not from SMARD cross-border '
       || 'flows, which is why anything built on it says approximate.'
FROM complete
