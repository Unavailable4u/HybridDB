-- Steady traffic for about four minutes, so a change can be measured before and after it.
SELECT v.q
  FROM generate_series(1, 2400) AS round,
       LATERAL (VALUES
           (1, format('SELECT count(*), sum(total) FROM shop.orders WHERE customer_id = %s', round % 5000)),
           (2, CASE WHEN round % 10 = 0 THEN
                   'INSERT INTO shop.orders (customer_id, total) SELECT (random() * 5000)::int, '
                   '(random() * 500)::numeric(10,2) FROM generate_series(1, 20)'
               END),
           (3, 'SELECT pg_sleep(0.1)')) AS v(step, q)
 WHERE v.q IS NOT NULL
 ORDER BY round, v.step \gexec
