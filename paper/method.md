# Method (draft)

This describes what the code does today. It covers indexes only; reshaping tables is not built.

## Safety rules

A language model may suggest a change. It cannot run one, set its risk level or mark it as tested. Those are done
by ordinary code, and database permissions keep the parts apart.

| Part | Reads rows | Talks to the model | Changes the real database |
|---|---|---|---|
| Agent | No | Yes | Only its own notes: statistics and suggestions |
| Rehearser | Yes, in a copy, and reads sampled values from the server log if that is turned on | No | Records results and may add a smaller suggestion |
| Applier, started by a person | Statistics only | No | Builds or removes one index |

## 1. Observe

The agent stores table, index and statement statistics. Fixed rules report large full scans, dead rows and
unused indexes.

## 2. Suggest

If a key is set, the model receives table, column and index names, types, counts, timings and up to 15 query
shapes (10 are sent) with strings, numbers and comments removed. It receives no rows. Its reply is stored as
text. Code computes the risk level from the statement, and rebuilds plain index and `ANALYZE` suggestions into
one standard form so that the same idea stays one entry.

## 3. Rehearse

The rehearser takes a physical copy of the running database. It replays up to five `SELECT` statements that
read the table, those that search by the index's first column first, as the role that first ran each. With guessed values these must be one-table statements with
equality filters; with logged values they may also be ranges and joins. It times each with `EXPLAIN ANALYZE`
before and after the change. It also tries shorter versions of the index.

What it runs comes from one of two places. If the owner has turned it on, PostgreSQL logs a sample of statements
with their values, and the rehearser runs up to 20 of those logged under the query's id, as they were sent, taking
the average over them. It does not save them, and leaves out any text holding a semicolon. Otherwise it guesses, with two samples of up to 20 values from the table, one drawn from rows
and one from distinct values, taking the middle timing of each.

For an index, the gain is that of the replayed queries that search by its first column or whose plan uses it. A
query whose plan does not use the index counts as unchanged, and if none uses it the index is rejected. The other
queries are replayed only to see that they do not get slower. Each index is timed without, with, with and without
again, and the two timings of each side are averaged. Before the TPC-H run the
gain was averaged over every replayed query; see the [experiment log](experiment-log.md).

A suggestion is verified only if, weighted by call counts:

- reads are at least 20% and 0.1 ms per call faster (with guessed values, in one of the two samples);
- no query is more than 1.2 times and 0.5 ms slower in either;
- the read time saved over the last 24 hours of traffic exceeds the estimated added write time, where that
  can be estimated.

Write cost comes from timed inserts of 5000 rows that are rolled back. Of two verified indexes that do the same
job, one is marked redundant.

## 4. Apply and check

A person applies one index whose rehearsal passed within 24 hours. The applier watches the traffic, builds the
index concurrently, and watches again (30 seconds each by default). With at least 50 matching reads on both
sides, it keeps the index only if the queries used it, the rehearsal's speed conditions hold on the live
figures, and the time saved exceeds the measured added write time where comparable writes were seen. Otherwise it
removes the index. With too little traffic the index stays until a later check; if it is never used while the
table is written, that check removes it.

## Evaluation

Each case builds its own database, runs the same rehearser and applier, then measures the truth separately: 11
paired timings of the later traffic with and without the index, and a 95% bootstrap interval of the median ratio.
Statements are sent as the application sends them, 50 ms apart, and only their own time is counted. The same batch
is also timed back to back and recorded, without scoring.
A change "helps" if the whole interval is at least 10% faster, "hurts" if at least 10% slower, "no difference"
if it lies inside those lines, and otherwise "unclear".

Six policies are compared: do nothing, apply directly, planner estimate, rehearse only, apply and watch (the live
check without rehearsal), and rehearse and watch. Planner estimate stands for advisors that go by PostgreSQL's
estimated query cost: it keeps the index if the estimate for 50 reads like the observed ones falls by 20%. Scores are reported with the line at 10% and again at 20%.

A second set of cases is a grid: the share of rows the asked key holds, crossed with the rows updated for each
read.

**TPC-H.** Scale 0.1, without q17 and q20, which would take nearly all the measured time without extra indexes.
The candidates are chosen by rule: one single-column index for every column that some query searches, joins,
groups or sorts by, unless an index already begins with it. For each, the truth is the queries that search by that
column, timed together. The live check watches all the queries that read the table. There are no writes.

The rules of the checks were frozen at commit e45311d, after two changes to rehearsal that TPC-H results led to.

**Join Order Benchmark.** Primary keys only; the first query of each family, without the two that take over 10 s
(31 queries). A candidate for every column they filter or join by, except primary keys and tables under 10,000
rows (41). The truth is the queries that use the column, 7 paired rounds, with a 60 s limit on a statement. The
candidates, their order and watch times were fixed in [job_plan.json](../failure_lab/hybriddb_lab/job_plan.json)
before any check ran on the benchmark.

A second run holds the planner's statistics still: one `ANALYZE` after loading, autovacuum off, no `ANALYZE` in
the truth, and one database for all candidates. Its results are for that one draw of statistics.

## Limits of this method

- A query measured more than 1.2 times slower rejects an index, even when the query's plan did not use it, so
  timing noise can reject a good index.

- Nine synthetic cases on one table of 200,000 rows, on one computer. Several were written after seeing
  failures, to test the fixes.
- The same project wrote the system, the cases and the measure of truth.
- Each synthetic case has one read statement, so those cases could not show how rehearsal treats a table that
  several different queries read.
- The rehearsal's rules for which queries count, and how it times them, were changed after seeing TPC-H results.
  TPC-H is therefore a benchmark the system was developed on, not a test of it.
- "Helps" starts at 10% in the evaluation's first table and at 20% in the system, so both are reported.
- Rehearsal replays single statements, not recorded traffic: no concurrency, order or timing. Without the log,
  even the values are guessed.
- Write cost is not estimated in rehearsal where copied rows cannot be inserted, such as with a primary key that
  is not generated.
- The lab logs every observed statement. A real system samples a small part, and may miss rare values.
- The planner estimate is given values drawn as the observed traffic draws them.
- The live check has no statistical test, and other load can change its result.
- Seconds of traffic stand in for a day when deciding that an index is unused.
- A short watch can end before the live check has enough reads; the index then stays.
- How much an index helps depends on the gap between statements: in one case about 40% back to back and 10% at
  50 ms. Scores use one gap. The rehearsal times its reads back to back.
- One model has been tried.
- The truth runs `VACUUM ANALYZE` before each side of each round. On the Join Order Benchmark this re-samples the
  statistics and changes plans, which makes many labels unclear and lets the truth and a check see different plans.
- Rehearsal stops a statement at 60 s, and the applier stops a build that waits more than 10 s for a lock. With
  queries of several seconds, both leave candidates without an answer.
