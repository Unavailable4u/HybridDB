-- Why does the live check see no gain in big_customer when the experiment's timing does?
-- Builds that table in a throwaway database and times the read with and without the index, with PostgreSQL's
-- parallel workers allowed and not. Run with `make probe`.
\set ON_ERROR_STOP on
\set QUIET on
SET client_min_messages = warning;
DROP DATABASE IF EXISTS hybriddb_probe;
CREATE DATABASE hybriddb_probe;
\c hybriddb_probe
CREATE TABLE t (id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, key int NOT NULL,
                value numeric(10,2) NOT NULL, note text NOT NULL DEFAULT repeat('x', 50));
SELECT setseed(0.001) \g /dev/null
INSERT INTO t (key, value)
SELECT CASE WHEN random() < 0.3 THEN 0 ELSE 1 + floor(random() * 5000)::int END, (random() * 500)::numeric(10,2)
  FROM generate_series(1, 200000);
VACUUM ANALYZE t;
CHECKPOINT;                                    -- so writing out the loaded rows does not slow later timings

CREATE TABLE results (workers_allowed text, index text, pause_ms int, median_ms numeric, workers_launched int);

-- Elapsed time of the read, as the server sees it, and how many extra processes it started.
CREATE FUNCTION measure(allowed int, indexed text, pause_ms int) RETURNS void LANGUAGE plpgsql AS $$
DECLARE
    plan json; times float[] := '{}'; launched int := 0;
BEGIN
    PERFORM set_config('max_parallel_workers_per_gather', allowed::text, false);
    FOR i IN 1..101 LOOP
        EXECUTE 'EXPLAIN (ANALYZE, TIMING OFF, SUMMARY, FORMAT JSON) '
                'SELECT count(*), sum(value) FROM t WHERE key = 0' INTO plan;
        IF i > 1 THEN                                     -- the first only warms the cache
            times := times || (plan -> 0 ->> 'Execution Time')::float;
            launched := greatest(launched, coalesce(
                (jsonb_path_query_first(plan::jsonb, 'lax $.**."Workers Launched"'))::int, 0));
        END IF;
        PERFORM pg_sleep(pause_ms / 1000.0);
    END LOOP;
    INSERT INTO results SELECT CASE WHEN allowed = 0 THEN 'no' ELSE 'yes' END, indexed, pause_ms,
        round((percentile_cont(0.5) WITHIN GROUP (ORDER BY x))::numeric, 2), launched FROM unnest(times) AS x;
END $$;

SELECT measure(w, 'without', p) FROM (VALUES (2), (0)) a(w), (VALUES (0), (50)) b(p) \g /dev/null
CREATE INDEX ON t (key);
CHECKPOINT;
VACUUM ANALYZE t;
SELECT measure(w, 'with', p) FROM (VALUES (2), (0)) a(w), (VALUES (0), (50)) b(p) \g /dev/null

\pset footer off
SHOW server_version;
SELECT workers_allowed, pause_ms,
       max(median_ms) FILTER (WHERE index = 'without') AS ms_without,
       max(median_ms) FILTER (WHERE index = 'with') AS ms_with,
       round(max(median_ms) FILTER (WHERE index = 'with') / max(median_ms) FILTER (WHERE index = 'without'), 2) AS ratio,
       max(workers_launched) FILTER (WHERE index = 'without') AS workers_without,
       max(workers_launched) FILTER (WHERE index = 'with') AS workers_with
  FROM results GROUP BY workers_allowed, pause_ms ORDER BY workers_allowed DESC, pause_ms;

\c postgres
DROP DATABASE hybriddb_probe;
