-- Runs once, when the data volume is first created.
CREATE EXTENSION hybriddb CASCADE;

-- The agent can read statistics and write its own tables. It cannot read or change your data.
CREATE ROLE hybriddb_agent LOGIN CONNECTION LIMIT 3;
GRANT pg_read_all_stats TO hybriddb_agent;
ALTER ROLE hybriddb_agent SET statement_timeout = '5s';
ALTER ROLE hybriddb_agent SET lock_timeout = '1s';

GRANT USAGE ON SCHEMA hybriddb TO hybriddb_agent;
GRANT SELECT, INSERT ON hybriddb.events, hybriddb.snapshots TO hybriddb_agent;
GRANT SELECT, INSERT, UPDATE ON hybriddb.advice, hybriddb.agent_state TO hybriddb_agent;
