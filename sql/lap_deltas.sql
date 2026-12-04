-- Question: How far is each lap from my best lap in the same session?
-- Result:   one row per valid lap.
--
-- Written in DuckDB. The same query should run in Snowflake.
-- Oracle: remove the word AS before table aliases (FROM laps l, not FROM laps AS l).

WITH with_best AS (
    SELECT
        l.session_id,
        t.track,
        t.layout,
        s.recorded_at_utc,
        s.session_type,
        s.car_class,
        s.car,
        s.weather,
        l.lap_number,
        l.lap_time_s,
        -- A window function looks across a group of rows but keeps every row.
        -- GROUP BY would give the same best time, but only one row per session.
        MIN(l.lap_time_s) OVER (PARTITION BY l.session_id) AS session_best_s,
        -- a session with one lap always has a delta of 0, so keep the count
        -- to be able to filter those out later
        COUNT(*) OVER (PARTITION BY l.session_id) AS valid_laps_in_session
    FROM laps AS l
    JOIN sessions AS s ON s.session_id = l.session_id
    JOIN tracks AS t ON t.track_id = s.track_id
    -- WHERE runs before the window functions, so the best is a best *valid* lap
    WHERE l.is_valid = 1
)

SELECT
    session_id,
    track,
    layout,
    recorded_at_utc,
    session_type,
    car_class,
    car,
    weather,
    lap_number,
    lap_time_s,
    session_best_s,
    valid_laps_in_session,
    ROUND(lap_time_s - session_best_s, 3) AS delta_to_best_s
FROM with_best
ORDER BY recorded_at_utc, lap_number;


-- ---------------------------------------------------------------------------
-- Question: For each session, which lap number was my best lap,
--           and what was its time?
-- Result:   one row per session that has a valid lap.
-- ---------------------------------------------------------------------------
WITH ranked AS (
    SELECT session_id, 
    lap_number, 
    lap_time_s, 
    ROW_NUMBER() OVER (PARTITION BY session_id ORDER BY lap_time_s) AS lap_rank 
    FROM laps
    WHERE is_valid = 1
)
SELECT session_id, lap_number, lap_time_s
FROM ranked
WHERE lap_rank = 1;



