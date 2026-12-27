-- Runs once, when the data volume is first created.
CREATE EXTENSION hybriddb CASCADE;

-- The agent can read statistics and write its own tables. It is granted nothing on your data.
CREATE ROLE hybriddb_agent LOGIN CONNECTION LIMIT 3;
ALTER ROLE hybriddb_agent SET statement_timeout = '5s';
ALTER ROLE hybriddb_agent SET lock_timeout = '1s';

GRANT USAGE ON SCHEMA hybriddb TO hybriddb_agent;
GRANT EXECUTE ON FUNCTION hybriddb.statement_stats() TO hybriddb_agent;
GRANT SELECT, INSERT ON hybriddb.events, hybriddb.snapshots TO hybriddb_agent;
GRANT SELECT, INSERT, UPDATE ON hybriddb.advice, hybriddb.agent_state TO hybriddb_agent;
