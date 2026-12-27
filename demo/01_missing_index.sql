-- Failure Lab scenario 1: a table searched by a column that has no index.
DROP SCHEMA IF EXISTS shop CASCADE;
CREATE SCHEMA shop;
CREATE TABLE shop.orders (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    customer_id int NOT NULL,
    total       numeric(10,2) NOT NULL,
    created_at  timestamptz NOT NULL DEFAULT now()
);
INSERT INTO shop.orders (customer_id, total)
SELECT (random() * 5000)::int, (random() * 500)::numeric(10,2)
  FROM generate_series(1, 200000);
SELECT pg_stat_force_next_flush();
ANALYZE shop.orders;

SELECT format('SELECT count(*), sum(total) FROM shop.orders WHERE customer_id = %s', i)
  FROM generate_series(1, 1000) AS i \gexec
