-- Section 5: "generation and load not negative".
--
-- This cannot be a range test on the value column, because that column also
-- holds the day-ahead price, and a price of -500 EUR/MWh is normal in Germany
-- and is the subject of one of the three dashboard views. The two live in the
-- same column because silver is one row per series per hour.
--
-- So the rule is expressed through the unit rather than through a list of
-- series groups: anything measured in MWh is a quantity of energy and cannot be
-- negative, and the one series that may be is in EUR/MWh. A new generation
-- series added to the seed is covered the day it is added, with no edit here -
-- which a hand-written list of group names would not be.
--
-- Nulls are not failures. SMARD pads the current week with rows whose value is
-- not published yet; that absence is tested elsewhere, as an absence.

SELECT hour_start_utc,
       filter_id,
       series_name,
       unit,
       value
FROM {{ ref('power_hourly') }}
WHERE unit = 'MWh'
  AND value < 0
