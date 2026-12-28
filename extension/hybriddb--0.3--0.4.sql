\echo Use "ALTER EXTENSION hybriddb UPDATE" to load this file. \quit

-- Every change HybridDB made to your database, and what became of it. The agent's role has no access here.
CREATE TABLE changes (
    id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    advice_id    bigint NOT NULL REFERENCES advice (id) ON DELETE CASCADE,
    at           timestamptz NOT NULL DEFAULT now(),
    updated_at   timestamptz NOT NULL DEFAULT now(),
    table_schema text NOT NULL,
    table_name   text NOT NULL,
    index_name   text NOT NULL,
    statement    text NOT NULL,
    status       text NOT NULL CHECK (status IN ('building', 'watching', 'kept', 'removed', 'failed')),
    reason       text NOT NULL DEFAULT '',
    baseline     jsonb NOT NULL DEFAULT '{}'
);
