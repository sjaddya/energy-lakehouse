{{ config(materialized='view') }}

-- The windows the dashboard reads, resolved in one place.
--
-- hourly_market holds every hour and no date filter on purpose: a window is a
-- property of a claim, not of the data. That leaves every chart to work out
-- "the last 90 days" for itself, and the moment two of them disagree the screen
-- contradicts itself. The main chart would plot one 90 days while the headline
-- number printed beneath it describes another, with the two quartile averages
-- marked on hours that are not the hours being drawn. Nothing would error and
-- both numbers would be defensible on their own.
--
-- So both windows are resolved exactly once, here, with the same anchor
-- price_by_renewable_quartile uses. latest_day is published for the same reason
-- the quartile model publishes its bounds - an anchor that is not shown cannot
-- be questioned.
--
-- A view rather than a table because it adds no facts. Every column of
-- hourly_market passes through untouched; the only new information is which
-- window each hour falls in, which is a filter, and materialising a filter
-- over a table in the same warehouse buys nothing and can go stale.

-- The anchor is the newest day with a COMPLETE MIX, not the newest day the
-- table holds. Those are different, and a18 is what revealed it: SMARD pads the
-- current week with rows whose value is not published yet, so max(date_berlin)
-- finds the newest ROW rather than the newest DATA. After the first scheduled
-- load, bronze ran to 2026-12-06 while generation stopped on 2026-12-02, and the
-- window silently gained four empty days at one end and lost four real ones at
-- the other. a16's rule - anchor on the data, never on current_date - was right;
-- max(date_berlin) was not an implementation of it.
--
-- The cost of this anchor is that it can move backwards if a generation series
-- stops publishing, which would describe an older period while looking healthy.
-- That is covered rather than ignored: every_named_series_has_realised_data and
-- power_is_not_behind_the_newest_published_hour both fail on it, and the bounds
-- below are published columns, so the slide is visible rather than silent.

WITH bounds AS (
    SELECT max(CASE WHEN mix_is_complete THEN date_berlin END) AS latest_day
    FROM {{ ref('hourly_market') }}
)

SELECT m.*,
       b.latest_day,
       -- Inclusive of both ends, so headline_days of 90 spans 90 Berlin dates.
       -- A 25-hour changeover day therefore contributes 25 hours and a 23-hour
       -- one 23, which is correct: the window is a span of days, not of hours.
       --
       -- BETWEEN, not a bare >=. The upper bound used to be redundant because
       -- latest_day was max(date_berlin) and nothing could be later than it. The
       -- moment the anchor became the newest day with a complete mix, four later
       -- days existed and a bare >= swept them in: 94 days flagged for a 90-day
       -- window. the_windows_resolve_to_whole_days caught it, which is the first
       -- thing that test has ever caught - an open bound is only safe while
       -- something else guarantees there is nothing above it.
       (m.date_berlin BETWEEN date_sub(b.latest_day, {{ var('headline_days') - 1 }})
                          AND b.latest_day)
           AS in_headline_window,
       (m.date_berlin BETWEEN date_sub(b.latest_day, {{ var('recent_days') - 1 }})
                          AND b.latest_day)
           AS in_recent_window
FROM {{ ref('hourly_market') }} AS m
CROSS JOIN bounds AS b
