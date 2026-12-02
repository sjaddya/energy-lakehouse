-- The position of the window, not its shape.
--
-- the_windows_resolve_to_whole_days already asserts that the headline window
-- spans exactly headline_days Berlin dates, and it passed throughout the bug
-- this test exists for: the window WAS ninety whole days, anchored four days
-- too late. Shape and position are separate claims, and only one of them was
-- being checked.
--
-- What went wrong: SMARD pads the current week with rows whose value is not
-- published yet, so max(date_berlin) over hourly_market returns the newest ROW
-- rather than the newest DATA. After the first scheduled load, bronze ran to
-- 2026-12-06 while generation stopped on 2026-12-02. The window gained four
-- empty days at one end and dropped four real ones at the other, the published
-- hour count fell from 2161 to 2034, and the headline number moved by five
-- euros per megawatt hour. Nothing failed.
--
-- So the assertion is that the day the window ends on is a day the claim can
-- actually be made about: the newest Berlin date that has a complete generation
-- mix. Both window-resolving models are checked, because they must agree -
-- dashboard_hours exists so the main chart and the headline cannot describe
-- different ninety days, and that only holds if both anchor identically.

WITH anchor AS (
    SELECT max(CASE WHEN mix_is_complete THEN date_berlin END) AS newest_complete_day
    FROM {{ ref('hourly_market') }}
),

published AS (
    SELECT 'price_by_renewable_quartile' AS model,
           max(window_end_berlin)        AS window_end_berlin
    FROM {{ ref('price_by_renewable_quartile') }}
    UNION ALL
    SELECT 'dashboard_hours'  AS model,
           max(latest_day)    AS window_end_berlin
    FROM {{ ref('dashboard_hours') }}
)

SELECT p.model,
       p.window_end_berlin,
       a.newest_complete_day,
       datediff(p.window_end_berlin, a.newest_complete_day) AS days_adrift
FROM published AS p
CROSS JOIN anchor AS a
WHERE p.window_end_berlin <> a.newest_complete_day
   OR p.window_end_berlin IS NULL
