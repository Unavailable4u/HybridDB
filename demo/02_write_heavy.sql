-- Failure Lab scenario 7: many writes and few reads. An index here should not be worth it.
DROP SCHEMA IF EXISTS logs CASCADE;
CREATE SCHEMA logs;
CREATE TABLE logs.events (
    id       bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    device   int NOT NULL,
    reading  numeric(10,2) NOT NULL
);
INSERT INTO logs.events (device, reading)
SELECT (random() * 5000)::int, (random() * 500)::numeric(10,2) FROM generate_series(1, 500000);
SELECT pg_stat_force_next_flush();
ANALYZE logs.events;

SELECT format('SELECT count(*) FROM logs.events WHERE device = %s', i) FROM generate_series(1, 10) AS i \gexec
