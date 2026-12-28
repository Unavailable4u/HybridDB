-- The big_customer read, with and without its index, timed side by side. The index stays; "without" switches
-- index scans off, so the two can alternate query by query. Then the same read is timed in blocks, to see how
-- much the machine's speed moves when nothing changes. Run with `make probe`.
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
CREATE INDEX ON t (key);
VACUUM ANALYZE t;
CHECKPOINT;                                    -- so writing out the loaded rows does not slow later timings

CREATE TABLE pairs (pause_ms int, without float, with_index float, plans_right boolean);
CREATE TABLE blocks (block int, ms float);

-- One run of the read: how long it took, and whether it used the index.
CREATE FUNCTION timed(indexed boolean, pause_ms int, OUT ms float, OUT used boolean) LANGUAGE plpgsql AS $$
DECLARE
    plan json;
BEGIN
    PERFORM set_config('enable_indexscan', indexed::text, false),
            set_config('enable_indexonlyscan', indexed::text, false),
            set_config('enable_bitmapscan', indexed::text, false);
    PERFORM pg_sleep(pause_ms / 1000.0);
    EXECUTE 'EXPLAIN (ANALYZE, TIMING OFF, SUMMARY, FORMAT JSON) '
            'SELECT count(*), sum(value) FROM t WHERE key = 0' INTO plan;
    ms := (plan -> 0 ->> 'Execution Time')::float;
    used := plan::text LIKE '%Index%';
END $$;

CREATE FUNCTION measure_pairs(pause_ms int) RETURNS void LANGUAGE plpgsql AS $$
DECLARE
    a record; b record;
BEGIN
    FOR i IN 0..100 LOOP
        IF i % 2 = 0 THEN                      -- take turns going first
            a := timed(false, pause_ms); b := timed(true, pause_ms);
        ELSE
            b := timed(true, pause_ms); a := timed(false, pause_ms);
        END IF;
        IF i > 0 THEN                          -- the first pair only warms the cache
            INSERT INTO pairs VALUES (pause_ms, a.ms, b.ms, b.used AND NOT a.used);
        END IF;
    END LOOP;
END $$;

CREATE FUNCTION measure_blocks() RETURNS void LANGUAGE plpgsql AS $$
DECLARE
    times float[];
BEGIN
    FOR block IN 1..8 LOOP
        times := '{}';
        FOR i IN 1..50 LOOP
            times := times || (timed(false, 50)).ms;
        END LOOP;
        INSERT INTO blocks SELECT block, percentile_cont(0.5) WITHIN GROUP (ORDER BY x) FROM unnest(times) AS x;
    END LOOP;
END $$;

SELECT measure_pairs(p) FROM (VALUES (0), (50)) v(p) \g /dev/null
SELECT measure_blocks() \g /dev/null

\pset footer off
SHOW server_version;
\echo Side by side, 100 pairs. "share" is the time with the index over the time without, pair by pair.
SELECT pause_ms,
       round(percentile_cont(0.5) WITHIN GROUP (ORDER BY without)::numeric, 2) AS ms_without,
       round(percentile_cont(0.5) WITHIN GROUP (ORDER BY with_index)::numeric, 2) AS ms_with,
       round(percentile_cont(0.5) WITHIN GROUP (ORDER BY with_index / without)::numeric, 2) AS share,
       round(percentile_cont(0.1) WITHIN GROUP (ORDER BY with_index / without)::numeric, 2) AS share_low_tenth,
       round(percentile_cont(0.9) WITHIN GROUP (ORDER BY with_index / without)::numeric, 2) AS share_high_tenth,
       bool_and(plans_right) AS plans_right
  FROM pairs GROUP BY pause_ms ORDER BY pause_ms;
\echo The same read without the index, in 8 blocks of 50, nothing changing.
SELECT string_agg(round(ms::numeric, 1)::text, '  ' ORDER BY block) AS block_medians_ms,
       round((max(ms) / min(ms))::numeric, 2) AS slowest_over_fastest
  FROM blocks;

\c postgres
DROP DATABASE hybriddb_probe;
