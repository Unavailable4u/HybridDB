\echo Use "CREATE EXTENSION hybriddb" to load this file. \quit

-- What the agent saw, over time. This is also the raw data for experiments.
CREATE TABLE snapshots (
    id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    taken_at   timestamptz NOT NULL DEFAULT now(),
    tables     jsonb NOT NULL,
    indexes    jsonb NOT NULL,
    statements jsonb NOT NULL
);

CREATE TABLE advice (
    id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    created_at    timestamptz NOT NULL DEFAULT now(),
    updated_at    timestamptz NOT NULL DEFAULT now(),
    source        text NOT NULL CHECK (source IN ('rules', 'model')),
    kind          text NOT NULL,
    target        text NOT NULL,
    title         text NOT NULL,
    reason        text NOT NULL,
    suggested_sql text,
    -- 0 note only, 1 easily undone, 2 adds or removes a structure, 3 reshapes, 4 can lose data
    risk          smallint NOT NULL CHECK (risk BETWEEN 0 AND 4),
    status        text NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'resolved', 'dismissed')),
    UNIQUE (source, kind, target)
);

CREATE TABLE agent_state (
    key        text PRIMARY KEY,
    value      jsonb NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE events (
    id     bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    at     timestamptz NOT NULL DEFAULT now(),
    kind   text NOT NULL,
    detail jsonb NOT NULL DEFAULT '{}'
);

CREATE FUNCTION events_are_append_only() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'hybriddb.events is append-only';
END $$;

CREATE TRIGGER events_append_only
    BEFORE UPDATE OR DELETE OR TRUNCATE ON events
    FOR EACH STATEMENT EXECUTE FUNCTION events_are_append_only();

CREATE FUNCTION observe_now() RETURNS text LANGUAGE sql AS $$
    SELECT pg_notify('hybriddb_run', '');
    SELECT 'asked the agent to observe now'::text;
$$;

CREATE FUNCTION dismiss(advice_id bigint) RETURNS void LANGUAGE sql AS $$
    UPDATE hybriddb.advice SET status = 'dismissed', updated_at = now() WHERE id = advice_id;
$$;

CREATE VIEW status AS
SELECT
    (SELECT updated_at FROM agent_state WHERE key = 'last_cycle')              AS last_observation,
    (SELECT (value ->> 'model_enabled')::boolean FROM agent_state WHERE key = 'last_cycle') AS model_enabled,
    (SELECT count(*) FROM advice WHERE status = 'open')                        AS open_advice,
    (SELECT value ->> 'model_error' FROM agent_state WHERE key = 'last_cycle') AS model_error;
