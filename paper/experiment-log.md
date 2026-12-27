# Experiment log

One entry per run. Keep failed runs.

## 2026-12-27: first run with a real model

- Commit: 00e60d8
- Question: does the whole path work, and what does the model propose for scenario 1?
- Pass condition: the table is reported.
- Setup: WSL2, PostgreSQL 18 image, 200,000 rows, model set in `.env` (confirm the name in `hybriddb.events`).
- Runs and results: one run. Rules reported the table. The model proposed an index on `(customer_id)`, an
  overlapping index on `(customer_id, total)`, and `SET UNLOGGED` on the table, which was graded level 3.
- Conclusion: passed. Faults found: `SET UNLOGGED` graded too low, plain `CREATE INDEX` graded level 1,
  overlapping proposals not merged (still open).

## 2026-12-27: second run, after the risk fix

- Commit: 4ed8d09
- Question: what changes in the model's proposals on the same scenario?
- Pass condition: the table is reported.
- Setup: as the first run, same database volume.
- Runs and results: one run. Both index proposals now used `CONCURRENTLY`. `SET UNLOGGED` was not proposed, so
  the new grading was not exercised by the model. A new proposal, `ANALYZE`, repeats what the demo had already done.
  The two overlapping indexes were proposed again.
- Conclusion: passed. Proposals differ between runs, so results need repeated runs.

## YYYY-MM-DD: name

- Commit:
- Question:
- Pass condition (written before the run):
- Setup (hardware, data size, workload, model):
- Runs and results:
- Conclusion:
