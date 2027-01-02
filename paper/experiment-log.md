# Experiment log

One entry per run. Keep failed runs.

**Scores before 2026-12-29's paced-timing entry are provisional:** they judged indexes by back-to-back timing,
which showed more gain than the application's own traffic got.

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

## 2026-12-28: hard cases in the container

- Commit:
- Question: where does HybridDB decide wrongly, and is it better than applying a suggestion unchecked?
- Predictions (written before this run, after the pilot above):
  read_heavy kept; write_heavy rejected at rehearsal; reads_stop left in place while harmful (a failure);
  rare_values rejected although it helps (a failure); big_customer removed by the live check.
- Scoring (fixed): right means the index stays exactly when it makes the later traffic at least 10% faster.
- Setup: `make experiment`, PostgreSQL 18 image, fixed suggestion, 3 runs.
- Runs and results: 15 case runs, none failed (`paper/results/20261228-144123.jsonl`). All five predictions held
  in all runs. Right decisions: apply directly 9, rehearse only 9, do nothing 6, rehearse and watch 6.
  HybridDB kept a harmful index 3 times (reads_stop, 1.38 to 1.68 of the time without it) and missed a helpful
  one 6 times (rare_values, big_customer).
- Disagreement: in big_customer the separate timing found the index 11 to 18% faster, but the live check saw no
  gain (about 14 ms before, 15 ms after). The cause is not known, so this case's truth is in doubt.
- Added after seeing the results: counting right answers weighs a small miss like a large one. Time under each
  policy relative to the better choice (geometric mean, 15 runs): apply directly 1.12, rehearse only 1.98,
  rehearse and watch 2.05, do nothing 3.39. Here unchecked applying lost the least time, as the worst harm was
  1.7 times and the best gain about 20 times.
- Conclusion: HybridDB did not do better than simpler policies on these cases.

## 2026-12-28: after two fixes, with two counter-cases

- Commit: a35fc7f
- Question: do the fixes for reads_stop and rare_values work, and what do they break?
- Changes: rehearsal also tries less common values; an unused index on a written table is removed after a wait.
- Predictions (written before the run in the container): reads_stop removed; rare_values kept;
  reads_pause removed although it helps (a failure); common_only passes rehearsal and is removed by the live
  check; read_heavy, write_heavy and big_customer behave as before.
- Setup: `make experiment`, 7 cases, 3 runs. The wait for an unused index is 10 s here, not one day.
- Runs and results: 21 case runs, none failed (`paper/results/20261228-162943.jsonl`). All predictions held in all
  runs. Right / kept bad / missed: rehearse and watch 16/0/5, rehearse only 14/7/0, apply directly 11/10/0,
  do nothing 10/0/11. The five misses: reads_pause 3, big_customer 2.
- Time under each policy relative to the better choice (geometric mean, worst case): rehearse only 1.07, 1.6;
  apply directly 1.08, 1.6; rehearse and watch 1.82, 72.9; do nothing 4.42, 72.9.
- The big_customer disagreement repeated: the live check saw no gain in all three runs (14.0 to 16.7, 29.0 to
  28.4 and 12.0 to 12.7 ms), while the separate timing gave 0.83, 0.83 and 0.95. Still unexplained.
- Conclusion: HybridDB had the most right answers and kept no bad index, but one wrong removal cost up to 72.9
  times, far more than any kept bad index here (1.6 times). By time lost it was worse than rehearsal alone.
  The first five cases shaped the fixes, so their better score is not evidence of a general improvement.
  reads_pause stands for a pause longer than the wait before removal.

## 2026-12-28: the same cases with a real model

- Commit: 2248510
- Question: does a real model's suggestion change what the policies decide?
- Predictions (written before the run): the model suggests an index starting with `key` in every case and run;
  the decisions of rehearse and watch are the same per case as with the fixed suggestion.
- Setup: `make experiment ASK_MODEL=1`, 7 cases, 3 runs; model name is in the records.
- Runs and results: 21 case runs, none failed (`paper/results/20261228-164755.jsonl`, `openai/gpt-oss-120b`).
  Every suggestion started with `key`; 10 of 21 added `INCLUDE (value)`. Rehearse and watch decided as with the
  fixed suggestion: 16 right, 0 kept bad, 5 missed. Rehearse only 12/9/0, apply directly 11/10/0.
- Smaller index: in big_customer runs 2 and 3 the model's covering index made the later traffic about twice as
  fast (0.53). Rehearsal swapped it for the key-only index, which barely helps that traffic, and the live check
  removed that. Applying the suggestion directly was better here.
- Measurement fault: the key-only index in big_customer run 2, on the same data and queries, timed 0.83, 0.99
  and 0.82 in three experiments. The noise is larger than the 10% line, so labels near it (big_customer,
  write_heavy) cannot be trusted, in this run or the earlier ones. Labels far from it (0.04, 1.4) are safe.
- Conclusion: both predictions held. One model only, so nothing about model strength yet.


## 2026-12-28: timing with an interval

- Commit: b1eae63
- Question: which truth labels survive when the timing has to show its uncertainty?
- Change to the instrument, not the system: 11 paired rounds, a checkpoint first, a label only if the whole 95%
  interval supports it. Made after seeing the noise; earlier scores are kept as they were recorded.
- Predictions (written before the run in the container): read_heavy, rare_values and reads_pause help;
  reads_stop hurts; common_only makes no difference; big_customer and write_heavy are unclear in at least one
  run each. HybridDB's decisions do not change.
- Setup: `make experiment`, fixed suggestion, 7 cases, 3 runs.
- Runs and results: 21 case runs, none failed (`paper/results/20261228-171107.jsonl`). All predictions held:
  write_heavy unclear in 3 runs, big_customer in 2. Right / kept bad / missed / unclear: rehearse and watch
  12/0/4/5, rehearse only 10/6/0/5, apply directly 10/6/0/5, do nothing 6/0/10/5.
- Conclusion: of the 16 runs with a clear truth, HybridDB got 12 right and kept no bad index. Its misses were
  reads_pause (3) and big_customer (1). The interval shows noise within one session only, not between sessions.

## 2026-12-28: trying the other index after a failed one

- Commit: 75e86eb
- Question: does HybridDB still lose a good larger index to a smaller one that fails on live traffic?
- Changes: after a removed index, the one rehearsal had set aside may be applied. The experiment's table is now
  vacuumed when filled, as a table in use would be. New case `covering`, written to exercise the change.
- Predictions (written before any run of this code): in covering, rehearsal sets the suggested index aside, the
  smaller one is removed, the suggested one is then kept and is right; rehearse only misses there. The other
  seven cases decide as before.
- Setup: `make experiment`, 8 cases, 3 runs.
- Runs and results: 24 case runs, none failed (`paper/results/20261228-174205.jsonl`). Right / kept bad / missed /
  unclear: rehearse and watch 15/0/5/4, rehearse only 13/6/0/5, apply directly 14/6/0/4, do nothing 6/0/14/4.
- Predictions, checked:
  - In covering, all 3 runs went as predicted for HybridDB: the smaller index was removed, the suggested one was
    then kept, and it was truly helpful (0.51 to 0.52).
  - **Wrong:** "rehearse only misses there". The smaller index it keeps did help by the 10% rule in 2 runs
    (0.88, 0.82) and was unclear in 1 (0.85), so rehearse only was not marked as missing anything.
  - The other seven cases decided as before.
- Misses: reads_pause (3) and big_customer (2).
- Found while logging: the experiment calls a change helpful from 10% faster, but the live check keeps an index
  only from 20%. The key-only index in big_customer truly gained 12% to 17%, so HybridDB would remove it even
  with perfect live timing. Rescored after the run with a 20% line (not planned beforehand, so not a result):
  rehearse and watch 19/0/3/2, rehearse only 10/11/0/3, apply directly 12/10/0/2, do nothing 10/0/12/2. The only
  misses left are reads_pause.
- Not explained: separately from the two lines, the live check saw at most a 4% gain in big_customer while the
  experiment's own timing saw 12% to 17%. The cause is not known.
- Conclusion: offering the other index fixes the case it was written for, which is not evidence that it helps
  elsewhere. The two lines must be one number, or both reported, fixed before the next experiments.

## 2026-12-29: each check on its own

- Commit: 11ecc41
- Question: what does rehearsal add to the live check, and the live check to rehearsal?
- Change to the experiment, not the system: a fifth policy, "apply and watch", which skips rehearsal. Where the
  suggested index was not the one watched first, a fresh database is built, rehearsal is marked as passed there,
  and the normal apply runs. The summary now scores at both 10% and 20%, and counts which rule stopped what.
- Predictions (written before any run of this code): apply and watch decides as rehearse and watch in seven
  cases. The exception is write_heavy, where too few reads run for the live check to judge, so the index stays.
  In covering it keeps the suggested index at the first try. If so, rehearsal's only effect on a decision in
  these cases is in write_heavy, whose truth has been unclear.
- Added after one trial run in the container, so without a prediction: a count of indexes each policy built on
  the real database for no gain.
- Setup: `make experiment`, 8 cases, 3 runs.
- Runs and results: 24 case runs, none failed (`paper/results/20261229-012807.jsonl`). Right / kept bad / missed /
  unclear / built for nothing:

  | Policy | "Helps" from 10% | "Helps" from 20% |
  |---|---|---|
  | do nothing | 10/0/13/1/0 | 10/0/12/2/0 |
  | apply directly | 13/10/0/1/10 | 12/10/0/2/10 |
  | rehearse only | 14/7/0/3/7 | 10/11/0/3/11 |
  | apply and watch | 16/3/4/1/10 | 18/1/3/2/10 |
  | rehearse and watch | 19/0/4/1/7 | 19/0/3/2/11 |

- Predictions held: apply and watch decided as rehearse and watch in every run outside write_heavy, and kept the
  suggested index at the first try in covering.
- What this does not show: in write_heavy the live check never judged. It saw 4 or 5 matching reads in 10
  seconds and needs 50, so the index stayed. That rehearsal judges better than the live check is not shown.
- Rehearsal can add a useless build: at the 20% line it built 11 against 10. In two covering runs it first built
  the smaller index, which did little, before the suggested one.
- The unused rule was right in reads_stop (3) and wrong in reads_pause (3). In seconds they look the same.
- Differs from the session before, with the same timing code: write_heavy truly hurt in all 3 runs (1.14 to
  1.24) where it had been unclear (1.09 to 1.11). The interval shows variation within a session only.
- Not explained: in big_customer the live check saw reads get slower after the build (for example 14.2 to
  15.7 ms) while the experiment's timing saw them 9% to 16% faster.
- Conclusion: in these eight cases rehearsal changed a final result only in write_heavy, and there the live check
  had not yet had its say.

## 2026-12-29: does rehearsal still matter once the live check has enough traffic?

- Commit: b0c948d
- Question: in a write-heavy case, does the live check alone reach the same decision when it watches long enough?
- Changes: new case `write_steady`. write_heavy cannot answer this, as its inserts grow the table during a long
  watch until the index starts to pay. In the new case the writes update rows in place. `WATCH=` sets the watch
  time.
- Predictions (written before any run of this code): the index truly hurts and rehearsal rejects it. Watching
  for 10 s, the live check cannot judge and the index stays. Watching for 150 s, it removes the index because of
  write cost, so apply and watch is then as right as rehearse and watch. If so, what rehearsal saves here is
  building the index and carrying it while watching, not a better decision.
- Setup: `make experiment CASE=write_steady`, then the same with `WATCH=150`. 3 runs each.
- One trial run of each in the container, after the predictions, to see that they run. Not a result.
- Runs and results: 6 case runs, none failed. 10 s (`paper/results/20261229-020256.jsonl`): the live check could
  not judge in 3 of 3 (5 matching reads, 50 needed) and the index stayed. 150 s
  (`paper/results/20261229-020519.jsonl`): it removed the index in 3 of 3 for write cost (reads saved 1.3 to 1.4 s,
  writes added 4.9 to 6.9 s). Rehearsal rejected it in 6 of 6. The index truly hurt in 5 runs (1.19 to 1.28) and
  was unclear in 1 (1.14, interval from 1.096).
- Predictions held.
- Conclusion: with enough traffic the live check alone reached rehearsal's decision. What rehearsal added here was
  not a better decision but an earlier one, made away from the real database: without it, the index sat there
  through 150 s of watching while writes paid for it. One case, written for this question.

## 2026-12-29: the planner's estimate as a baseline

- Commit: e15eb34
- Question: how far does the simplest common method get, going only by PostgreSQL's estimated query cost?
- Changes: a sixth policy, "planner estimate". On the fresh database the experiment builds the suggested index,
  compares the estimated cost of 50 of the observed reads with and without it, and drops it. It keeps the index
  if the cost is at least 20% lower. It gets the real values the application asked for, which rehearsal does not.
- Predictions (written before any run of this code): it keeps the index in every case but common_only, where the
  one key asked for is too common for the index to be used. So it is wrong on write_heavy, write_steady and
  reads_stop, as it knows nothing of write cost or of reads stopping, and it misses nothing: it is right in
  reads_pause, where the live check is wrong.
- Setup: `make experiment`, 9 cases, 3 runs.
- One trial run in the container, after the predictions, to see that it runs. Not a result.
- Runs and results: 27 case runs, none failed, no truth unclear at 10%
  (`paper/results/20261229-023549.jsonl`). Right / kept bad / missed / unclear:

  | Policy | "Helps" from 10% | "Helps" from 20% |
  |---|---|---|
  | do nothing | 12/0/15/0 | 8/0/13/6 |
  | apply directly | 15/12/0/0 | 13/8/0/6 |
  | planner estimate | 18/9/0/0 | 16/5/0/6 |
  | rehearse only | 21/6/0/0 | 13/6/0/8 |
  | apply and watch | 15/6/6/0 | 15/2/4/6 |
  | rehearse and watch | 21/0/6/0 | 17/0/4/6 |

- Predictions held: the planner estimate missed nothing and kept a useless index in write_heavy, write_steady and
  reads_stop (3 runs each).
- Against the planner, rehearsal gained the 6 write-heavy runs and lost the 3 common_only runs, where the planner
  had the real value asked for and rehearsal only sampled ones.
- At 10%, the live check added no right decision to rehearsal alone (21 each): it removed 6 useless indexes and 6
  useful ones. At 20% it added 4.
- The live check is wrong in big_customer. The index truly helped in 3 of 3 (0.74 to 0.80) and was removed in 3 of
  3, once when the gain passed the system's own 20% line. The difference between the two lines does not explain
  this.
- Conclusion: in these cases, made to attack the checks, rehearsal and the live check fail in different places,
  and the live check's two kinds of miss (reads_pause, big_customer) need fixing. The counts follow from which
  cases were chosen and say nothing about how often each happens in real use.

## 2026-12-29: why the live check misses in big_customer

- Commit: 1806b8c
- Question: does the live check see no gain because parallel workers hide the work the scan does?
- Instrument: `failure_lab/parallel_probe.sql`, then run by `make probe`, builds the big_customer table in a throwaway database and times its read with and
  without the index, with parallel workers allowed and not, back to back and 50 ms apart.
- Seen first in the container (PostgreSQL 16, 2 processors), so not a prediction there. In 4 trials the scan used
  1 worker and the index plan none. The index took 0.87 to 1.10 of the scan's time with workers allowed and 0.47 to
  0.91 without. The timings are noisy.
- Predictions for PostgreSQL 18 (written before the run): without the index the scan starts at least 1 worker and
  with it none; at both pauses the index's share of the time is lower when workers are not allowed.
- This would not explain why the experiment's own timing, with workers allowed, sees a gain the live check does not.
- Runs and results: one run on PostgreSQL 18.7. The scan started 1 worker and the index plan none, as predicted.
  The index's share of the time was 0.84 and 0.95 with workers allowed, 0.91 and 1.05 without.
- **Wrong:** "lower when workers are not allowed". It was higher at both pauses.
- Conclusion: parallel workers are not shown to be why the live check misses. The four shares run from 0.84 to
  1.05 for one query on unchanged data, and each compares timings taken one block after another, as the live check
  does.

## 2026-12-29: side by side or one after the other

- Commit: cd72ab0
- Question: does the index make this read faster when the two are timed side by side, and does the machine's speed
  move enough on its own to hide that from a before and after comparison?
- Instrument: `make probe` now runs `failure_lab/pair_probe.sql`. It times the read in 100 pairs, one with the
  index and one with index scans switched off, then times the unchanged read without the index in 8 blocks.
- Predictions (written before any run of this code): side by side, the index takes at most 0.90 of the time at
  both pauses. The slowest block takes more than 1.2 times as long as the fastest. If the first fails, the single
  read barely gains and the experiment's own timing is what needs checking.
- One trial run in the container, after the predictions, to see that it runs. Not a result.
- Runs and results: one run on PostgreSQL 18.7. Side by side the index took 0.86 of the time back to back and 0.90
  at 50 ms apart. The slowest block took 1.10 times as long as the fastest.
- Held: at most 0.90 side by side (the second only just). **Wrong:** more than 1.2 between blocks.
- Conclusion: side by side, one read gains 10% to 14%. That is less than the 20% the system asks for, so removing
  the index follows its own rule. **This withdraws "the live check is wrong in big_customer" above**, which rested
  on the experiment's timing of 20% to 26%. In that run, the live check saw 12% and 14% twice, in line with side by
  side, and once, when the read ran about twice as fast (14.5 ms against 29), saw it get 10% slower. Why the
  experiment's timing of a batch sees more gain than a single read is not known. The speed moved little within
  this minute, so this run does not show how it moves between experiment runs.

## 2026-12-29: a second way of measuring the truth

- Commit: c8e928b
- Question: does the truth near the lines depend on how the time is taken?
- Change to the instrument, not the system: in each round the same batch is run again with `EXPLAIN ANALYZE`, and
  the server's execution times are added up. Scores still use the first way, the client's clock around the batch.
- Prediction (written before any run of this code, and held with little confidence): in big_customer the server's
  figure is at least 0.05 nearer to 1 than the client's.
- One trial run in the container, after the prediction, to see that it runs. Not a result.
- Setup: `make experiment CASE=big_customer`, 3 runs.
- Runs and results: 3 runs, none failed (`paper/results/20261229-032835.jsonl`). The index took 0.76, 0.77 and
  0.77 of the time by the client's clock, and 0.78, 0.78 and 0.76 by the server's. The labels agree. The live
  check saw 0.89 to 0.90 and removed it each time.
- **Wrong:** the server's figure is not nearer to 1.
- Conclusion: the client's clock is not why the experiment sees more gain. Timing a batch gives 22% to 24%;
  timing one read at a time gave 10% to 14%. The 20% line falls between them, so whether the live check is wrong
  here depends on how the read is timed. Not settled, and left here.

## 2026-12-29: a grid of cases

- Commit: 9a53ada
- Question: at what mix of rows matched and rows written does each check go wrong?
- Why: the earlier cases were picked by hand to break particular checks. These 12 come from two values crossed,
  though the two were chosen knowing where failures had appeared.
- The grid: the key asked for holds 0% (keys spread evenly, about 40 rows each), 5%, 20% or 50% of the rows; 1,
  1000 or 10000 rows are updated for each read. The traffic does not change after rehearsal. Each update draws
  new keys the way the table was filled. The live check watches for 60 s, so that write-heavy cells get enough
  reads.
- Predictions (written before any run of this code):
  1. At 1 row per read the index truly helps at 0%, 5% and 20%, and makes no difference at 50%.
  2. At 10000 rows per read it truly hurts at 5%, 20% and 50%.
  3. The planner estimate keeps the index at 0%, 5% and 20% however much is written.
  4. At 50% with 1 row per read, rehearsal verifies the index from other keys' values, and the live check
     removes it.
  5. At 20% with 1 row per read, the live check removes an index that truly helps.
- A trial of three cells in the container, after the predictions, to see that they run. Not a result.
- Setup: `make experiment GRID=1 WATCH=60`, 12 cells, 3 runs.
- Runs and results: 36 case runs, none failed (`paper/results/20261229-111149.jsonl`). Truth over 3 runs, with the
  middle ratio:

  | Rows the key holds | 1 row updated per read | 1000 | 10000 |
  |---|---|---|---|
  | 0% (about 40) | helps, 0.04 | helps, 0.38 | unclear, 1.11 |
  | 5% | helps, 0.29 | helps, 0.60 | hurts in 2 of 3, 1.15 |
  | 20% | helps, 0.64 | unclear in 2 of 3, 0.94 | hurts, 1.22 |
  | 50% | no difference, 1.00 | unclear, 1.09 | hurts, 1.27 |

  Right / kept bad / missed / unclear / built for nothing:

  | Policy | "Helps" from 10% | "Helps" from 20% |
  |---|---|---|
  | do nothing | 12/0/15/9/0 | 12/0/14/10/0 |
  | apply directly | 15/12/0/9/12 | 14/12/0/10/12 |
  | planner estimate | 21/6/0/9/6 | 22/4/0/10/4 |
  | rehearse only | 23/4/0/9/4 | 17/9/0/10/9 |
  | apply and watch | 23/0/4/9/12 | 23/0/3/10/12 |
  | rehearse and watch | 23/0/4/9/4 | 23/0/3/10/9 |

- Predictions: 1, 4 and 5 held in every run. 2 held in 8 of 9 (one unclear, at 5%). 3 held in 26 of 27 (in one run at
  20% and 1000 rows the planner did not keep it).
- With a 60 s watch, the live check alone was as often right as with rehearsal before it. Rehearsal added no right
  decision; it avoided builds that did no good (4 against 12 at the 10% line, 9 against 12 at 20%).
- The planner estimate missed nothing and kept 6 useless or harmful indexes, 5 of them at 10000 rows per read.
- All 4 misses of the live check are reads it saw gain less than the experiment did. At 20% and 1 row, the live
  check saw 9% to 19% and the experiment 31% to 43%. Without the index the two agree on a read's time (about
  11 ms); with it, 9.2 ms live against 6.6 ms in the experiment.
- Also seen: at 20% and 1000 rows the live check saw reads get about 15% slower where the experiment saw them
  slightly faster. The table is being updated between its two windows, which may be why; not tested. The added
  write time it measured in one cell was twice as large in one run as in the other two, and that decided the run.
- Conclusion: the index goes from helping to hurting as expected across the grid. How much rehearsal is worth
  here is the builds it avoids. The misses cannot be judged until the two ways of timing are reconciled.

## 2026-12-29: timing the traffic the way it is sent

- Commit: 6fdde2e
- Question: does the experiment see more gain than the live check because it sends queries with no gap?
- Change to the instrument, not the system: the second timing is now "paced". The same batch is timed statement by
  statement with the application's 50 ms gap before each, and the times are added up. It replaces the server's
  clock, which agreed with the client's in 33 of 36 runs. Scores still use the first timing.
- Predictions (written before any run of this code, with little confidence): paced, the index takes at least 0.75
  of the time in grid_share20_rows1 (batch: 0.57 to 0.69) and at least 0.83 in big_customer (batch: 0.76, 0.77).
  If not, the gap is not why, and the difference lies in how the live check measures.
- One trial run in the container, after the predictions, to see that it runs. Not a result.
- Setup: `make experiment CASE="grid_share20_rows1 big_customer"`, 3 runs.
- Runs and results: 6 case runs, none failed (`paper/results/20261229-124853.jsonl`). Share of the time with the
  index, paced against back to back: grid_share20_rows1 0.89, 0.90, 0.89 against 0.62, 0.60, 0.64; big_customer
  1.07, 1.06, 1.05 against 0.85, 0.88, 0.86.
- Predictions held.
- Conclusion: the gap between statements is why the experiment saw more gain than the live check. The same index on
  the same data saves about 40% when reads follow each other at once and about 10% when they come 50 ms apart
  (grid_share20_rows1). The live check, which watches the application's own traffic, agreed with the paced figure.
  Why the gap matters this much is not known.
- Decided after seeing this: the experiment scores by the paced timing from now on, as that is the traffic the
  application sends; back to back is recorded beside it. **Every score above this entry came from back-to-back
  timing and is provisional**, including the live check's misses in big_customer and the grid, and how much
  rehearsal added.

## 2026-12-29: all cases again, scored by the paced timing

- Commit: 49e7e30
- Question: which of the earlier results stay when the truth is timed as the application sends its queries?
- Predictions (written before any run of this code):
  1. Where the index took under half the time back to back, it still truly helps.
  2. In the grid the live check misses nothing. In the hard cases it misses only reads_pause.
  3. In big_customer, removing the index is right or the truth is unclear.
  4. Rehearsal times its reads back to back, so rehearse only keeps more useless indexes than apply and watch.
- One trial run of two cases in the container, after the predictions, to see that it runs. Not a result.
- Setup: `make experiment`, then `make experiment GRID=1 WATCH=60`. 3 runs each.
- Runs and results: 63 case runs, none failed (hard cases, 10 s watch: `paper/results/20261229-135846.jsonl`;
  grid, 60 s watch: `paper/results/20261229-145556.jsonl`). Right / kept bad / missed / unclear / built for nothing:

  | Policy | "Helps" from 10% | "Helps" from 20% |
  |---|---|---|
  | do nothing | 31/0/26/6/0 | 36/0/24/3/0 |
  | apply directly | 26/31/0/6/31 | 24/36/0/3/36 |
  | planner estimate | 36/21/0/6/21 | 36/24/0/3/24 |
  | rehearse only | 37/20/0/6/20 | 38/22/0/3/22 |
  | apply and watch | 50/3/4/6/31 | 51/6/3/3/36 |
  | rehearse and watch | 53/0/4/6/20 | 57/0/3/3/22 |

- The printed tables had one grid run as missed that its own row calls unclear (rounding when the label was
  worked out again). Fixed; the table above is corrected.
- Predictions: 1, 3 and 4 held. 2 held for the hard cases. In the grid the live check missed 1 at the 10% line
  (20% share, 1 row, run 2: truly 0.80, seen live as a 19.6% gain, just under its 20%) and none at 20%.
- With both checks no useless or harmful index was kept. The 3 that watching alone kept were write-heavy cases
  where 10 s gave it too few reads to judge. In the grid, at 60 s, both did the same.
- Rehearsal alone kept about as many bad indexes as the planner estimate (20 and 21). It times reads back to back
  and makes traffic from sampled values; which of the two matters is not separated.
- In one grid run rehearsal passed an index on write cost by 148 ms against 145 ms. It was truly 56% slower, and
  the live check removed it.
- The live check's other misses are reads_pause (3 runs): in seconds, a pause and a stop look the same.
- Conclusion: in these cases the live check is what stops bad indexes. Rehearsal covers it when traffic is too
  thin to judge, and cuts builds that do no good from 31 to 20. The cases were made to attack the checks, on one
  table and one machine, so the counts say nothing about how often each happens in use.

## 2026-12-29: how the gap between queries changes what an index is worth

- Commit: 0246a5c
- Question: does the share of time an index saves change steadily with the gap, and where?
- Instrument: `make experiment GAPS=1` measures only the truth, for four cases, with 0, 5, 20, 50 and 200 ms
  between statements. Every other run takes the gaps in reverse order.
- Seen already, so not predictions: the index saves more back to back than at 50 ms in three of these cases.
- Predictions (written before any run of this code):
  1. In grid_share00_rows1 the index takes under 0.2 of the time at every gap.
  2. In the other three, its share never falls by more than 0.05 from one gap to the next larger one.
  3. At 200 ms it is within 0.10 of the share at 50 ms.
- One trial run of one case in the container, after the predictions, to see that it runs. Not a result.
- Runs and results: 4 cases, 5 gaps, 3 runs, none failed (`paper/results/20261229-174319.jsonl`). Share of the
  time with the index, mean of the 3 runs:

  | Case | 0 ms | 5 ms | 20 ms | 50 ms | 200 ms |
  |---|---|---|---|---|---|
  | grid_share00_rows1 | 0.04 | 0.08 | 0.11 | 0.12 | 0.12 |
  | grid_share05_rows1 | 0.28 | 0.37 | 0.43 | 0.44 | 0.44 |
  | grid_share20_rows1 | 0.64 | 0.72 | 0.79 | 0.78 | 0.78 |
  | big_customer | 0.88 | 0.94 | 0.97 | 0.96 | 0.96 |

- Predictions held. The largest fall from one gap to the next, within a run, was 0.048, just inside the 0.05.
- Conclusion: in these four cases the change happens between 0 and 20 ms; from 20 to 200 ms the share is flat
  within the noise. So 50 ms, used for scoring, is not a special choice among the longer gaps. Queries take longer
  after a gap both with and without the index, and with it by a larger factor. Why is not known. In one
  big_customer run the index "helps" at the 10% line back to back and makes no difference at 5 ms and above.
  One machine.

## 2026-12-30: rehearsal with the values the application really sent

- Commit: 2ed746c
- What led to it: the records of the full paced run show why rehearsal alone kept 20 bad indexes. In 11 it tried
  values the application never asks for (common_only, and the grid with a 20% or 50% key), and reported a large
  gain from them. In 9 the traffic changed after rehearsal (reads_stop, big_customer, covering). In none was
  timing the reason: the gains it saw were far too large for that. The earlier guess that back-to-back timing
  made rehearsal weak was wrong, and the plan to pace its reads is put off.
- Question: how many of the 11 go away if rehearsal replays a sample of the values really sent, and does it
  start missing useful indexes?
- Change: with `make values-on`, PostgreSQL logs a sample of statements with their values. The rehearser reads up
  to 20 of them for each query and takes the average over them. The lab logs every observed statement, as its
  traffic is small. `GUESS=1` gives the old behaviour.
- Predictions (written before any full run):
  1. Every rehearsal says it used real values.
  2. Rehearse only keeps a useless or harmful index only in reads_stop, big_customer and covering: at most 9
     case runs, against 20.
  3. Rehearse only misses no useful index.
  4. Rehearse and watch keeps no bad index, misses no more than 4, and builds for nothing at most 10 times,
     against 20.
- Seen before these were written: one trial of common_only, rare_values and grid_share50_rows1 in the container
  captured real values and rejected, verified and rejected them. For those three these are not predictions.
- What will flatter it: in most cases the later traffic asks for the same kind of values as the observed traffic.
- Setup: `make values-on`, `make experiment`, `make experiment GRID=1 WATCH=60`. 3 runs each.
- Runs and results: 63 case runs, none failed (hard cases: `paper/results/20261230-015754.jsonl`; grid:
  `paper/results/20261230-025712.jsonl`). Right / kept bad / missed / unclear / built for nothing:

  | Policy | "Helps" from 10% | "Helps" from 20% |
  |---|---|---|
  | do nothing | 29/0/25/9/0 | 38/0/23/2/0 |
  | apply directly | 25/29/0/9/29 | 23/38/0/2/38 |
  | planner estimate | 37/17/0/9/17 | 35/26/0/2/26 |
  | rehearse only | 46/6/1/10/6 | 50/11/0/2/11 |
  | apply and watch | 49/2/3/9/29 | 51/7/3/2/38 |
  | rehearse and watch | 50/0/4/9/6 | 58/0/3/2/11 |

- Prediction 1 held: 63 of 63 used real values.
- Prediction 2 held: the 6 bad indexes rehearse only kept are reads_stop (3), covering (2) and big_customer (1).
  The 11 caused by guessed values are gone. The other change from 9 to 6 is not the method: in three of those
  runs the truth came out unclear this time.
- **Prediction 3 failed at the 10% line**: rehearse only missed one useful index (grid_share20_rows1, run 1).
  Rehearsal saw it 19.5% faster and the truth was 19% faster, under the system's own 20% line. At the 20% line it
  missed none. The live check removed indexes of the same case in runs 2 and 3, so the line is what decides.
- Prediction 4 held: no bad index kept, 4 missed, 6 built for nothing. The 4 are reads_pause (3) and the run above.
- "Rehearse and watch" has fewer right than in the last run (50 against 53) only because more truths are unclear
  (9 against 6). The two runs were on different days and are not paired.
- Conclusion: with real values and unchanged traffic, rehearsal alone made about as good a decision as the live
  check alone, and built far less for nothing (6 against 29 at 10%). It cannot see traffic that changes later;
  there the live check is still needed. Most of these cases keep their traffic the same, which flatters it.

## 2026-12-30: ranges and joins

- Commit: 382b18c
- Question: with real values, do the two checks still work when a read is a range of keys or a join?
- Change: a query with logged values is replayed whatever its form. The live check counts a SELECT that reads the
  table and searches by the indexed column. Three new cases: range_narrow, range_wide (40% of the rows), join.
- Predictions (written before any run of this code):
  1. Rehearsal replays all three, verifies range_narrow and join, and rejects range_wide.
  2. The live check keeps the index in range_narrow and join, and removes it in range_wide.
  3. The truth is "helps" for range_narrow and join, and not "helps" for range_wide.
- Setup: `make values-on`, `make experiment CASE="range_narrow range_wide join"`. 3 runs.
- One trial run of each case in the container, after the predictions, to see that they run. Not a result.
- Runs and results: 9 case runs, none failed (`paper/results/20261230-055133.jsonl`). All used real values.
  Share of the time with the index: range_narrow 0.13 to 0.14, join 0.13 to 0.17, range_wide 1.03 to 1.04.
  Rehearsal verified range_narrow and join and rejected range_wide in every run; the live check kept, kept and
  removed. The planner's estimate was also right in all 9.
- All three predictions held.
- Conclusion: both checks work on ranges and a join with real values. These are easy cases: nothing in them
  misleads any check.

## 2026-12-30: what a standard benchmark needs (a probe, not a result)

- Setup: TPC-H at scale 0.1 (`tpchgen-cli` 2; queries from DuckDB's `extension/tpch`), PostgreSQL 16 in the
  container, each of the 22 queries sent 5 times.
- Found: PostgreSQL's recorded form of a query could be prepared again for only 16 of 22. Matching logged lines
  to it by text found values for 19. All 22 had a log line carrying the query's own id.
- Also: q17 and q20 took 18 s and 29 s, every other query under 0.3 s. A benchmark run has to plan for that.
- Change: the rehearser takes each logged statement as it was sent, matched by query id, and runs that. A text
  holding a semicolon is left out, so that nothing but the one statement can run.
- Tried after the change: the rehearser ran the benchmark's queries on a copy and verified an index on
  lineitem(l_partkey) (q17 and q20 from 17 s and 29 s to under 0.1 s) and rejected one on orders(o_orderdate).
- **Gap found:** write cost was not measured for either. The rehearser times inserts of copied rows, which a
  primary key that is not generated refuses. Most real tables have such keys. The live check still measures it.

## 2026-12-30: replaying statements as sent (check on PostgreSQL 18)

- Commit: 1774e20
- Question: do earlier verdicts stay the same now that the statements themselves are replayed?
- Predictions (written before the run): common_only and range_wide are rejected, join is verified, in every run,
  all with real values.
- Setup: `make values-on`, `make experiment CASE="common_only range_wide join"`. 3 runs.
- One trial run of each case in the container, after the predictions, to see that they run. Not a result.
- Runs and results: 9 case runs, none failed (`paper/results/20261230-063650.jsonl`). common_only and range_wide
  rejected and join verified in every run, all with real values.
- Prediction held.
- Conclusion: the change in how statements are replayed did not move these verdicts on PostgreSQL 18.

## 2026-12-30: TPC-H, every searched column as a candidate index (not yet run)

- Commit:
- Question: on a benchmark whose queries and candidates the author did not design, what does each check catch and
  miss?
- Setup: `make tpch-data`, `make values-on`, `make tpch`. TPC-H at scale 0.1, 20 queries (q17 and q20 are left
  out: without extra indexes they take about 100 times as long as the others, and would be all that is measured).
  One fixed set of query values. No writes. 1 run.
- Candidates: one single-column index for every column that some query searches, joins, groups or sorts by, unless
  an index already begins with it.
- Truth: the queries that search by the column, timed together in 11 paired rounds with and without the index,
  sent 50 ms apart. "Helps" from 10% faster.
- Predictions (written before any code for this experiment):
  1. For more than half of the candidates the index does not help.
  2. The planner estimate keeps at least 3 indexes that do not help.
  3. Rehearsal alone keeps no more of them than the planner estimate does.
  4. Rehearsal and live check together keep at most 2.
  5. Rehearsal alone misses at most 2 of the indexes that help.
- The rule gave 42 candidates.
- One trial of three of them in the container, after the predictions, with a 30 s watch: lineitem(l_shipdate),
  orders(o_custkey), part(p_size). Every check rejected all three. Not a result, and not predictions for these.
- Changed before the run: the rehearser replays the queries that could use an index first, as it replays only five.
- Commit: f1df349
- Runs and results: 42 candidates, 1 run, none failed (`paper/results/tpch-20261230-080117.jsonl`), PostgreSQL 18.7.
  All rehearsals used real values. 5 candidates helped, 34 did not, 3 were unclear. The median share of the time
  with the index was 1.00. Line at 10%:

  | Policy | Right | Kept a bad index | Missed a good one | Unclear | Built for nothing |
  |---|---|---|---|---|---|
  | Do nothing | 34 | 0 | 5 | 3 | 0 |
  | Apply directly | 5 | 34 | 0 | 3 | 34 |
  | Planner's estimate alone | 35 | 0 | 4 | 3 | 0 |
  | Rehearsal alone | 34 | 0 | 5 | 3 | 0 |
  | Live check alone | 37 | 0 | 2 | 3 | 34 |
  | Rehearsal and live check | 34 | 0 | 5 | 3 | 0 |

  At 20%, 2 candidates helped. The live check alone was right on 41 (1 bad index kept), the planner's estimate on
  39, rehearsal alone and both together on 40.
- Predictions: 1 held. 2 failed: the planner's estimate kept no index that did not help. 3 held, but trivially
  (none against none). 4 held. 5 failed: rehearsal missed all 5 of the indexes that helped.
- Rehearsal verified nothing, so it was no different from doing nothing, and putting it before the live check
  threw away the 3 good indexes that check kept: lineitem(l_partkey), lineitem(l_shipmode) and
  partsupp(ps_supplycost).
- Cause: the rehearser replays up to five queries that read the table, and averaged the gain over all of them. A
  benchmark table is read by many queries, most of which cannot use a given index, and some take hundreds of
  milliseconds. For l_shipinstruct one replayed query could use the index. The live check and the truth count
  only queries that search by the column. Seen by replaying the five helpful candidates again in the container
  (PostgreSQL 16) and reading what rehearsal had timed. The synthetic cases could not show this: each has one
  read statement.
- Conclusion: on this benchmark the live check alone was the best check, and the planner's estimate did better
  than rehearsal, by one
  index. The earlier finding that rehearsal and live check together do best did not carry over.

## 2026-12-30: TPC-H a second time, same code

- Commit: 3879739 (the same program as f1df349)
- Meant to be the run below. The program that ran did not have the change (the records show the old
  rehearser), so this repeated the run above. It is kept as a repeat.
- Runs and results: 42 candidates, 1 run, none failed (`paper/results/tpch-20261230-134804.jsonl`).
- Compared with the first run: rehearsal's verdict, the live check's decision and the planner's decision were the
  same for all 42. The same 5 candidates helped. The truth label was the same for 38; the other 4 moved between
  "no difference" and "unclear", leaving 32 that did not help and 5 unclear. Rehearsal's reason was "a query got
  slower" for 6 candidates, against 11 before.
- Conclusion: the TPC-H result repeats on this machine.

## 2026-12-30: TPC-H again, rehearsal judging only the queries that search by the column

- Commit:
- **This change was made after seeing the run above.** A rerun shows whether it does what the cause says it should.
  It is not a clean test of the system; that needs a workload nobody has looked at.
- Change: the gain is averaged over the replayed queries that search by the index's first column. The others are
  only checked for getting slower. The 20% line is as it was.
- Setup: as above.
- Already seen when the predictions were written: the first run, and the five helpful candidates' rehearsal
  timings in the container, before the change. The repeat above came in afterwards, and the predictions were not
  changed.
- Predictions (written before any run of the changed code):
  1. Rehearsal verifies lineitem(l_shipmode) and partsupp(ps_supplycost).
  2. It still rejects lineitem(l_receiptdate), whose own queries gained about 11%, under the 20% line.
  3. Rehearsal alone keeps at most 2 indexes that do not help or are unclear.
  4. Rehearsal and live check together keep at most 1 index that does not help.
- One trial of two candidates in the container, after the predictions, with a 10 s watch: rehearsal verified
  lineitem(l_shipmode) and rejected lineitem(l_shipdate). Not a result, though it bears on prediction 1.
- Commit of the run: d4d2c21.
- Runs and results: 42 candidates, 1 run, none failed (`paper/results/tpch-20261230-181042.jsonl`). The same 5
  candidates helped, 31 did not, 6 were unclear. Line at 10%:

  | Policy | Right | Kept a bad index | Missed a good one | Unclear | Built for nothing |
  |---|---|---|---|---|---|
  | Planner's estimate alone | 32 | 0 | 4 | 6 | 0 |
  | Rehearsal alone | 33 | 2 | 1 | 6 | 2 |
  | Live check alone | 32 | 3 | 1 | 6 | 31 |
  | Rehearsal and live check | 33 | 1 | 2 | 6 | 2 |

  At 20%, rehearsal and live check together were right on 39 (1 bad index kept), the planner's estimate on 37,
  rehearsal alone and the live check alone on 36 (4 bad kept each).
- Predictions: 1 held. 2 failed: rehearsal verified l_receiptdate, measuring a 26% gain where the truth was 15%.
  3 failed: it verified 3 indexes that did not help or were unclear: customer(c_acctbal), customer(c_comment) and
  lineitem(l_discount). 4 held (1: l_discount).
- **Rehearsal's timing moves by itself.** It verified an index on customer(c_comment) with a 21% gain, although the
  live check found that no query used that index. Among replayed queries that did not search by the column, 90%
  took between 0.86 and 1.15 times as long "after" as "before". Averaging over every query had hidden this; with
  one counted query, noise can pass the 20% line.
- **The machine was slower for the first 22 candidates**, taking about 2.7 times as long as in the first two runs.
  The cause is not known. The live check therefore saw too few reads for 4 candidates and left their indexes in
  place, which counts as keeping them: the 3 bad indexes of the live check alone are these. Its figures in this
  run cannot be compared with the earlier runs.
- Conclusion: the diagnosis was right (rehearsal went from 0 to 4 of the 5 good indexes), and it exposed a second
  weakness, in how rehearsal measures.

## 2026-12-31: TPC-H check of rehearsal's measurement

- Commit:
- **Also made after seeing results.** TPC-H is now a benchmark the system was developed on.
- Change: a query whose plan does not use the new index brings no gain, and an index no query uses is rejected.
  Each index is timed without, with, with, without, and each side is averaged. The 20% line is as it was.
- Setup: the 5 candidates that helped and the 3 that rehearsal wrongly verified:
  `make tpch ONLY="..."`, 1 run. The machine left idle and plugged in.
- Predictions (written before any run of the changed code):
  1. Rehearsal rejects customer(c_comment), saying no replayed query used the index.
  2. It rejects customer(c_acctbal) and lineitem(l_discount).
  3. It still verifies lineitem(l_shipmode) and partsupp(ps_supplycost).
- Tried in the container after the predictions (PostgreSQL 16): each of the 12 hard and shape cases once, with
  the same rehearsal verdicts as before; and two TPC-H candidates, where customer(c_comment) was rejected as used
  by no query and lineitem(l_shipmode) verified. Not results, though the last two bear on predictions 1 and 3.
- Commit of the run: e45311d.
- Runs and results: 8 candidates, 1 run, none failed (`paper/results/tpch-20261231-030405.jsonl`). All three
  predictions held. 3 candidates helped, 1 did not, 4 were unclear. Rehearsal verified 2 of the 3 that helped and
  none that did not. It rejected lineitem(l_shipinstruct), where its one counted query gained 19%, under the 20%
  line. The live check alone kept all 3; for l_shipinstruct it had 49 of the 50 reads it needs, and left the index
  in place undecided.
- lineitem(l_partkey) and lineitem(l_receiptdate) were unclear this time, at 0.94 and 0.89 of the time with the
  index, after helping in the three earlier runs at 0.84 to 0.89. Both sit near the 10% line: the index speeds up
  one query and leaves or slows others.
- Noise still decides some cases: lineitem(l_receiptdate) was rejected because one query measured 1.2 times
  slower, although its plan did not use the index.
- **The checks are frozen from here, at e45311d.** No rule or threshold is changed for what is seen on TPC-H or
  our own cases. A later change would be listed here with its reason.

## 2026-12-31: every experiment again with the checks frozen

- Commit:
- Question: with one version of the checks, what does each catch and miss? These are the paper's numbers.
- Setup: `make values-on`, then `make experiment`, `make experiment CASE="range_narrow range_wide join"`,
  `make experiment GRID=1 WATCH=60` and `make tpch`. The machine plugged in and otherwise unused.
- Predictions (written before the runs):
  1. In the hard, shape and grid cases, rehearsal and live check together keep no index that does not help.
  2. In the hard and grid cases, rehearsal alone keeps at most 6 such indexes, as many as in the last full run.
  3. In the same cases, rehearsal alone misses at most 3 indexes that help.
  4. On TPC-H, rehearsal verifies lineitem(l_shipmode) and partsupp(ps_supplycost).
  5. On TPC-H, rehearsal alone keeps at most 1 index that does not help.
  6. On TPC-H, rehearsal misses at least one index that helps, as its line is 20% and the truth's 10%.
- Commit of the run: 6acfa26 (the checks as frozen).
- Runs and results: 114 case runs, none failed, PostgreSQL 18.7. Own cases: 72 (24 cases, 3 runs;
  `paper/results/20261231-040928.jsonl`, `20261231-051231.jsonl`, `20261231-052733.jsonl`). TPC-H: 42
  candidates, 1 run (`tpch-20261231-072442.jsonl`). All rehearsals used real values. The tables are in
  [findings](findings.md).
- Predictions: all six held; 2 (6 useless indexes) and 3 (3 missed) exactly at their limits.
- Rehearsal and live check together kept no useless or harmful index in either set, and missed 6 of our own
  cases and 2 on TPC-H. At the 20% line they kept none on our cases and 1 on TPC-H.
- The live check alone kept 1 useless index on TPC-H with enough traffic to judge: customer(c_nationkey), where
  it measured 69 ms before and 53 ms after, and the paired truth was 1.00. It compares two different 120 s
  windows, so a change in the machine's speed can look like a gain. Rehearsal had rejected it.
- The printed rule tables of these runs call rehearsal's "no replayed query used the index" by the name "other".
  The report now names it; no record or decision changes.
- Conclusion: these are the numbers to report for this version of the checks.

## 2026-12-31: what the Join Order Benchmark costs to run (sizing, no check tried)

- Commit:
- Question: how large is it, how long do its queries take, and so how much of it can an experiment use?
- Setup: the May 2013 IMDb tables (row counts checked), primary keys only, 113 queries, each timed on its second
  run. `make job-data && make job-probe`.
- Seen already: one run in the container (PostgreSQL 16, 2 cores, 8 GB): 7.4 GB database, 411 s for one pass,
  median query 2.1 s, one query (29c) 96 s. No index and no check was tried on it, here or anywhere.
- Runs and results ([records](results/job-probe-20261231-192259.jsonl)): laptop, PostgreSQL 18, 16 cores, 9.2 GB
  memory. 7.4 GB database. Of 113 queries one (28a) ran longer than 120 s; one pass over the rest 304 s; median
  1.7 s; nine in ten under 3.8 s; slowest 30b 46 s, 29c 29 s, 26c 20 s.
- Conclusion: all 113 queries for every candidate would take weeks. The experiment uses the first query of each
  family, and leaves out the two of those that take more than 10 s.

## 2027-01-01: Join Order Benchmark with the frozen checks (written before the run)

- Commit: the one saved in each record
- Question: on a benchmark that had no part in designing the checks, and whose values are skewed and columns
  correlated, how often is each way of deciding wrong?
- Fixed in advance ([plan](../failure_lab/hybriddb_lab/job_plan.json), made by `jobplan.py` from the query texts,
  the probe's times and the row counts):
  - Checks: unchanged since e45311d.
  - Data: primary keys only.
  - Workload: 31 queries (the first of each family; 23a and 28a are over 10 s).
  - Candidates: 41, every column the workload filters or joins by, except primary keys and columns of tables
    under 10,000 rows. The order is shuffled, so a run stopped early is a random sample of them.
  - Truth: the queries that use the column (alias worked out), 7 paired rounds, sent with 50 ms gaps.
    "Helps" means the whole 95% interval is at least 10% faster.
  - Traffic: every workload query that reads the table, cycled.
  - Live check: watches long enough for 1.5 times its 50 matching reads, at least 120 s and at most 600 s,
    worked out from the probe's times.
  - A statement is stopped after 60 s, as the rehearsal already does. In the truth it counts as 60 s.
  - The traffic's queries are run once after the rehearsal, because copying 7.4 GB pushes the database out of
    memory and the watching would otherwise start cold.
- Differences from the TPC-H runs: 7 rounds instead of 11, no back-to-back timing, the two items just above,
  and a watch time per candidate instead of 120 s.
- Known limit, left in on purpose: the checks match a column by its name, not its table. For 12 candidates they
  count queries that do not use that column (`movie_info.note`: 1 query uses it, the checks count 12).
- The program was tried only on made-up rows in the benchmark's tables, after the predictions were written.
- Predictions (written before any check was run on this benchmark, here or anywhere):
  1. At most 15 of the 41 candidates help.
  2. At least one candidate hurts.
  3. The planner's estimate keeps more useless or harmful indexes than rehearse and watch does.
  4. Rehearse and watch keeps a useless or harmful index for at most 3 candidates.
  5. Rehearse and watch misses at least one index that helps.
  6. The live check alone is still "watching", or could not build, for at least 2 candidates.
- Commit of the run: 752eedb, PostgreSQL 18.7, one session of about 15 h.
- Runs and results ([records](results/job-frozen.jsonl)): 40 of 41 candidates measured. `movie_info(info)` cannot
  have a B-tree index: an entry would need 9392 bytes and the most is 8191. By the truth, 5 help, 6 hurt, 8 make
  no difference and 21 are unclear.

  | Policy | Right | Kept a useless index | Missed a good one | Unclear | Built for nothing |
  |---|---|---|---|---|---|
  | Do nothing | 14 | 0 | 5 | 21 | 0 |
  | Apply directly | 5 | 14 | 0 | 21 | 14 |
  | Planner's estimate | 14 | 0 | 5 | 21 | 0 |
  | Rehearsal alone | 15 | 1 | 3 | 21 | 1 |
  | Live check alone | 14 | 4 | 1 | 21 | 14 |
  | Rehearsal and live check | 15 | 0 | 4 | 21 | 1 |

  (3 of the live check's 14 were builds it gave up part way.)
- The checks often gave no answer:
  - Rehearsal: 15 of 40 `not_tested`, each a statement stopped at its 60 s limit. Its times in the copy ran about
    twice the application's for the same query (7a: 10 s against 4.5 s), probably the cost of `EXPLAIN ANALYZE`.
  - Applier: 5 builds given up on its 10 s lock timeout, as a build waits for the queries already running.
  - Live check: 8 still `watching`, without 50 matching reads on each side.
- Predictions: 1 held as labelled (5 help), but 21 unclear leave it unsettled. 2 held. **3 failed**: neither the
  planner's estimate nor rehearse and watch kept any index the truth calls useless or harmful. 4 held (0). 5 held
  (4 missed). 6 held (13).
- Cases worth keeping:
  - `title(title)` (7.8 times slower) and `keyword(keyword)` (2.8 times): the live check alone left both in place.
    It had 8 and 38 of its 50 reads. A slower query sends fewer calls, so harm can starve this check.
    (`title(title)` was also at the 600 s cap on watching, with little to spare.)
  - `movie_keyword(keyword_id)`: rehearsal verified it; the truth is 1.9 times slower. Query 30a went from 2 s to
    24 s and was not among the 5 replayed. The live check removed it.
  - `movie_link(linked_movie_id)`: helps (0.32) and rehearsal verified it. The live check removed it because a
    query got more than 1.2 times slower; in the truth 33a went from 315 to 380 ms and 7a from 4.9 to 1.2 s.
  - Rehearsal's 3 misses (`complete_cast(subject_id)`, `complete_cast(movie_id)`, `char_name(name)`) were all
    `not_tested`.
- **A fault in the measure of truth.** It ran `VACUUM ANALYZE` before each side of each round, as the TPC-H runs
  did. Here that changes the plans. With no index at all, the same query's median differed between candidates:
  29a from 2.5 to 27.7 s, 30a from 2.0 to 31.2 s. Seen again in the container (PostgreSQL 16) with only `ANALYZE`
  run between timings: 29a 2.6 to 46.9 s, 30a 2.3 to 35.7 s, 26a 2.0 to 9.7 s, 11a 0.3 to 2.1 s, while the
  planner's cost moved by under 0.3%. So:
  - many of the 21 unclear labels come from the procedure, not from the indexes;
  - candidates did not start from the same statistics, as each one's truth re-sampled them for the next;
  - a check and the truth could be looking at different plans, so a disagreement is not always the check's error.
  PostgreSQL's documentation says [plans can change after `ANALYZE`](https://www.postgresql.org/docs/18/sql-analyze.html),
  and calls it rare. It is not a new finding. The statistics should have been held still, or the truth measured
  over several samples on purpose.
- Conclusion: the numbers stand as the predeclared run, but they are not error rates of the checks. What does
  not depend on the truth's labels is how often the checks could not answer. Rehearse and watch was right once
  more than doing nothing.

## 2027-01-02: TPC-H twice more with the frozen checks

- Commit of the run: 71fbdbc (checks unchanged since e45311d).
- Question: how much can one TPC-H run be trusted? No predictions were written.
- Runs and results ([records](results/tpch-20261231-194704.jsonl)): 2 more runs of 42 candidates, none failed.
  Rehearse and watch, right / kept useless / missed / unclear: 36/0/2/4 (the first frozen run), 37/0/1/4, 31/0/1/10.
- Over the three runs, candidate by candidate:
  - Rehearse and watch made the same decision for all 42.
  - The planner's estimate did too.
  - Rehearsal alone changed for one: `lineitem(l_shipinstruct)`, close to its 20% line.
  - The live check alone changed for one: `customer(c_nationkey)`. Its false gain did not come back.
  - The truth's label changed for 12, mostly between "no difference" and "unclear". The same 4 helped in all
    three; `lineitem(l_receiptdate)` was "helps" once and "unclear" twice.
- The third run had 10 unclear labels against 4. The cause is not known.
- Conclusion: on TPC-H the decisions repeat. The counts of right and missed move with the truth's labels, not
  with what the checks did.

## 2027-01-02: how far query times move when only ANALYZE is run

- Commit: the one saved in each record.
- Question: on the laptop and PostgreSQL 18, how much do the workload's 31 queries move between samples of the
  statistics, with no index and no change to the data?
- Setup: `make job-analyze`: 10 samples; in each, `ANALYZE`, then every query timed on its second run.
- Seen already: the container run above, on 4 queries picked because they had moved. The predictions are informed
  by it.
- Predictions:
  1. At least 3 of the 31 queries differ 3 times or more.
  2. For each of those, the planner's cost moves by less than 5%.
  3. 29a or 30a is one of them.
- Runs and results ([records](results/job-analyze-20270102-174733.jsonl)): laptop, PostgreSQL 18.7, commit
  2aeb41a, 310 timings. 4 of 31 queries differ 3 times or more between the 10 samples:

  | Query | Fastest | Slowest | Plans seen in 10 samples | Planner's cost moved |
  |---|---|---|---|---|
  | 30a | 2.2 s | over 120 s (stopped) | 6 | 0.1% |
  | 29a | 2.6 s | 25.9 s | 10 | 0.2% |
  | 11a | 0.26 s | 1.9 s | 2 | 0.1% |
  | 26a | 2.0 s | 7.9 s | 6 | 0.05% |

  27a differs 2.7 times. The other 26 differ less than 2 times.
- Predictions: all three held.
- Conclusion: a few queries move a long way on the draw of statistics alone, and the planner puts almost the same
  cost on plans whose times are far apart. An index's effect on this workload cannot be measured without saying
  which statistics it was measured under.

## 2027-01-02: Join Order Benchmark with the statistics held still (written before the run)

- Commit: the one saved in each record.
- Question: with the planner's statistics the same for every candidate, and for the checks and the truth alike,
  what does each check get wrong?
- Setup: `make job-steady`. As the first run (same [plan](../failure_lab/hybriddb_lab/job_plan.json), checks
  unchanged since e45311d, 7 rounds, 60 s limit), except:
  - `ANALYZE` once, after loading, with autovacuum off for the tables. An index is then built and dropped on each,
    so that the exact row counts are in place from the start.
  - The truth no longer runs `VACUUM ANALYZE`.
  - The database is kept between sessions. The run refuses to go on if it is gone.
  - Each record keeps every query's plan without an added index, to show whether the statistics held.
- Checked first, in the container on the real data, with no check run: 40 candidate indexes built and dropped one
  after another, and no query's plan without them moved.
- Known limit: this is one draw of the statistics, whatever the first `ANALYZE` gives. The results are for that
  draw. It is reported beside the first run, not in place of it.
- Predictions (informed by the first run and the study above):
  1. Every query keeps its plan without an added index, for all candidates.
  2. At most 10 indexes are unclear (21 in the first run).
  3. Rehearse and watch keeps at most 2 indexes that hurt or make no difference.
  4. Rehearse and watch misses at least one index that helps.
  5. The live check alone leaves at least one index that hurts in place.
  6. Rehearsal gives no answer for at least 5 candidates.
- Runs and results:
- Conclusion:

## YYYY-MM-DD: name

- Commit:
- Question:
- Pass condition (written before the run):
- Setup (hardware, data size, workload, model):
- Runs and results:
- Conclusion:
