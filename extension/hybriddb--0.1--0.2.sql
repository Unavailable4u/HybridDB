\echo Use "ALTER EXTENSION hybriddb UPDATE" to load this file. \quit

-- Evidence from trying a suggestion on a copy. The agent's role has no access to write here.
CREATE TABLE rehearsals (
    id        bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    at        timestamptz NOT NULL DEFAULT now(),
    advice_id bigint NOT NULL REFERENCES advice (id) ON DELETE CASCADE,
    sql       text NOT NULL,
    verdict   text NOT NULL CHECK (verdict IN ('verified', 'rejected', 'redundant', 'not_tested')),
    summary   text NOT NULL,
    detail    jsonb NOT NULL DEFAULT '{}'
);

-- A verdict is shown only while the suggestion still has the statement that was tested.
CREATE VIEW open_advice AS
SELECT a.id, a.risk, a.source, a.title, a.reason, a.suggested_sql, r.verdict, r.summary AS evidence
  FROM advice a
  LEFT JOIN LATERAL (
       SELECT verdict, summary FROM rehearsals
        WHERE advice_id = a.id AND sql = a.suggested_sql
        ORDER BY id DESC LIMIT 1) r ON true
 WHERE a.status = 'open';
