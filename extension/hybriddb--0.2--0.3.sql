\echo Use "ALTER EXTENSION hybriddb UPDATE" to load this file. \quit

-- The rehearser can propose smaller versions of a suggestion.
ALTER TABLE advice DROP CONSTRAINT advice_source_check;
ALTER TABLE advice ADD CONSTRAINT advice_source_check CHECK (source IN ('rules', 'model', 'rehearsal'));

-- The only way the agent sees query text. It used to hold pg_read_all_stats, which also exposed
-- the live queries of other sessions, values included.
CREATE FUNCTION statement_stats()
RETURNS TABLE (queryid bigint, query text, calls bigint, total_ms float8, mean_ms float8, rows bigint)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT s.queryid, s.query, s.calls, s.total_exec_time, s.mean_exec_time, s.rows
      FROM public.pg_stat_statements s
     WHERE s.dbid = (SELECT d.oid FROM pg_database d WHERE d.datname = current_database())
       AND s.userid <> (SELECT r.oid FROM pg_roles r WHERE r.rolname = session_user)
$$;
REVOKE ALL ON FUNCTION statement_stats() FROM PUBLIC;

-- Databases created before this version already have the role.
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'hybriddb_agent') THEN
        REVOKE pg_read_all_stats FROM hybriddb_agent;
        GRANT EXECUTE ON FUNCTION hybriddb.statement_stats() TO hybriddb_agent;
    END IF;
END $$;
