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

## 2026-12-28: first rehearsal in the container

- Commit: 30a4752
- Question: does rehearsal run on the PostgreSQL 18 image?
- Pass condition: a verdict is produced.
- Setup: as before.
- Runs and results: one run. The model proposed only `(customer_id, total)`. Verified: 6.184 ms to 0.021 ms per call,
  inserts +171% (one timing).
- Conclusion: passed. A verdict said nothing about whether a smaller index would do, and ignored write cost.

## 2026-12-28: write cost in the container

- Commit: 3883f57
- Question: does the verdict separate a useful index from one that costs more than it saves?
- Pass condition: the index on the busy-writing table is rejected.
- Setup: PostgreSQL 18 image; 200,000 rows read 1,000 times; 500,000 rows read 10 times.
- Runs and results: one run. `shop.orders(customer_id)` verified: reads save 5958 ms, writes add 189 ms.
  `logs.events(device)` rejected: reads save 138 ms, writes add 607 ms.
- Conclusion: passed. A second suggestion, with `INCLUDE (total)`, disappeared before rehearsal because the model
  did not repeat it. The smaller-index step was therefore not exercised.

## 2026-12-28: first apply in the container

- Commit: f277da9
- Question: does a verified index also help live traffic, and can it be taken back?
- Pass condition (written before the run): with `make traffic` running, `make apply` keeps the index on
  `shop.orders(customer_id)`; `make undo` then removes it and no index starting `hybriddb_` remains.
- Keep or remove rule (fixed before the run): at least 50 matching reads before and after; at least 20% and
  0.1 ms per call faster; no query more than 1.2 times and 0.5 ms slower; the index is used; read time saved
  exceeds write time added.
- Setup: PostgreSQL 18 image, 200,000 rows, `demo/traffic.sql`, 30 s windows.
- Runs and results: one run. Kept: 11.146 ms to 0.190 ms per call; reads saved 3166 ms, writes added 3 ms,
  against the 30 s before the build. Rehearsal just before had given 7.389 ms to 0.059 ms. `make undo` reported
  the index removed; the list of indexes was not checked separately.
- Conclusion: the keep half passed. The removal half rests on the program's own report. One run, one easy
  workload; automatic removal was not exercised here.

## 2026-12-28: hard cases, pilot on a development machine

- Commit: the one that added the experiment runner
- Purpose: build and debug the runner. Not a result: PostgreSQL 16, not the product's image.
- Setup: 200,000 rows, fixed suggestion (index on `key`), 3 runs, 10 s watch windows.
- Runs and results: 15 case runs. Right decisions: do nothing 9, apply directly 6, rehearse only 6,
  rehearse and watch 9. HybridDB kept a useless or harmful index 3 times (reads_stop) and missed a helpful one
  3 times (rare_values).
- Notes: the cases were written by someone who knows how the system works, to make it fail. big_customer sits
  near the 10% line (0.89 to 0.94 of the time without the index). The system keeps an index only for a 20% gain,
  while the truth label counts 10%. Neither number was changed after seeing results.

## 2026-12-28: hard cases in the container (not yet run)

- Commit:
- Question: where does HybridDB decide wrongly, and is it better than applying a suggestion unchecked?
- Predictions (written before this run, after the pilot above):
  read_heavy kept; write_heavy rejected at rehearsal; reads_stop left in place while harmful (a failure);
  rare_values rejected although it helps (a failure); big_customer removed by the live check.
- Scoring (fixed): right means the index stays exactly when it makes the later traffic at least 10% faster.
- Setup: `make experiment`, PostgreSQL 18 image, fixed suggestion, 3 runs.
- Runs and results:
- Conclusion:

## YYYY-MM-DD: name

- Commit:
- Question:
- Pass condition (written before the run):
- Setup (hardware, data size, workload, model):
- Runs and results:
- Conclusion:
