# Method (draft)

This describes what the code does today. It covers indexes only; reshaping tables is not built.

## Safety rules

A language model may suggest a change. It cannot run one, set its risk level or mark it as tested. Those are done
by ordinary code, and database permissions keep the parts apart.

| Part | Reads rows | Talks to the model | Changes the real database |
|---|---|---|---|
| Agent | No | Yes | Only its own notes: statistics and suggestions |
| Rehearser | Yes, in a copy, and samples values there | No | Records results and may add a smaller suggestion |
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

The rehearser takes a physical copy of the running database. It replays up to five one-table `SELECT`
statements with equality filters, as the role that first ran each, with two samples of up to 20 values: one drawn
from rows and one from distinct values. It times each with `EXPLAIN ANALYZE` before and after the change. It also
tries shorter versions of the index.

A suggestion is verified only if, weighted by call counts:

- reads are at least 20% and 0.1 ms per call faster in one of the samples;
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

## Limits of this method

- Nine synthetic cases on one table of 200,000 rows, on one computer. Several were written after seeing
  failures, to test the fixes.
- The same project wrote the system, the cases and the measure of truth.
- "Helps" starts at 10% in the evaluation's first table and at 20% in the system, so both are reported.
- Traffic in rehearsal is made from sampled values, not recorded.
- The live check has no statistical test, and other load can change its result.
- Seconds of traffic stand in for a day when deciding that an index is unused.
- A short watch can end before the live check has enough reads; the index then stays.
- How much an index helps depends on the gap between statements: in one case about 40% back to back and 10% at
  50 ms. One gap is used. The rehearsal times its reads back to back.
- One model has been tried.
