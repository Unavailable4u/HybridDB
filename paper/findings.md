# Findings so far (paper 1)

What the data supports today, and how far. Numbers and method: [experiment log](experiment-log.md),
[method](method.md).

## Results with the checks frozen

One run of everything on the same version of the checks: 72 case runs on our own data (24 cases, 3 runs) and 42
candidate indexes on TPC-H (1 run). A change "helps" if it is at least 10% faster.

Our own cases:

| Check | Right | Kept a useless index | Missed a good one | Unclear | Built for nothing |
|---|---|---|---|---|---|
| Planner's estimate alone | 48 | 18 | 0 | 6 | 18 |
| Rehearsal alone | 56 | 6 | 3 | 7 | 6 |
| Live check alone | 61 | 2 | 3 | 6 | 33 |
| Rehearsal and live check | 60 | 0 | 6 | 6 | 6 |

TPC-H (5 candidates helped):

| Check | Right | Kept a useless index | Missed a good one | Unclear | Built for nothing |
|---|---|---|---|---|---|
| Planner's estimate alone | 34 | 0 | 4 | 4 | 0 |
| Rehearsal alone | 36 | 0 | 2 | 4 | 0 |
| Live check alone | 35 | 1 | 2 | 4 | 33 |
| Rehearsal and live check | 36 | 0 | 2 | 4 | 0 |

"Built for nothing" is an index built on the real database that did no good, even if it was removed later.

1. **The two checks together kept no useless or harmful index** in 114 case runs. The price is 8 missed good
   ones: 3 where the reads paused, and 5 whose gain rehearsal measured under its own 20% line. Scored from 20%
   faster, they kept 1 index that fell short of it (on TPC-H).
2. **Rehearsal's main value is what it keeps off the real database**: 6 useless builds, against 66 for the live
   check alone.
3. **The checks fail in different places.** Rehearsal cannot see traffic that changes afterwards: all 6 useless
   indexes it kept were such cases. The live check takes a pause in reads for a stop (3 missed), leaves an index
   in place when too little traffic arrives to judge (2 kept), and can mistake a change in the machine's speed
   for a gain (1 kept, which rehearsal rejected).
4. **The planner's estimate does not stand in for either**: 18 useless indexes kept on our cases, and 4 of 5 good
   ones missed on TPC-H.

## Three runs of TPC-H

Rehearse and watch decided the same way for all 42 candidates in three runs, and so did the planner's estimate.
Rehearsal alone and the live check alone each changed for one candidate. The truth's labels changed more (12
candidates), so the counts of "right" and "missed" move while the decisions do not.

## The Join Order Benchmark (one run, predeclared)

40 indexes measured: 5 helped, 6 hurt, 8 made no difference, 21 unclear. Rehearse and watch kept no index the
truth calls useless or harmful, missed 4 of the 5 good ones, and was right once more than doing nothing. Five of
six predictions held; the one about the planner's estimate failed.

These are **not** error rates: the measure of truth re-ran `ANALYZE` between timings, which changes plans on this
data (one query: 2.6 to 46.9 s with nothing else changed). See the [log](experiment-log.md).

What stands without the truth's labels is that the checks often had no answer on slow, unstable queries:

- rehearsal hit its 60 s statement limit for 15 of 40;
- the applier gave up 5 builds on its 10 s lock timeout;
- the live check was still waiting for enough reads for 8;
- and it left a 7.8 times slower index in place, because the slowdown itself cut the reads it was waiting for.

## ANALYZE alone, on the Join Order Benchmark

With no index and no change to the data, 4 of 31 queries differed 3 times or more between 10 runs of `ANALYZE`
(30a: 2 s to over 120 s), while the planner's cost for them moved by under 0.3%. A run with the statistics held
still is set up (`make job-steady`).

## What we learned about measuring

- With guessed values, an earlier version of rehearsal kept 20 useless indexes on our cases; with the values the
  application sent, 6.
- The same index saved far more with queries sent back to back than 20 ms or more apart. Our own first measure
  of truth was wrong for this reason.
- A procedure that was sound on one benchmark was not on the next: running `ANALYZE` before each timing did no
  visible harm on TPC-H and redrew the plans on the Join Order Benchmark.
- On TPC-H, the first rehearsal verified nothing: it averaged the gain over queries that could not use the index.
  Fixing that exposed timing noise: it then verified an index no query used. Our own cases have one read per
  table and could show neither.

## Why this is not yet enough for a paper

- The checks were changed after seeing TPC-H, so TPC-H is a benchmark the system was developed on, not a test of
  it. The Join Order Benchmark was to be that test, and its truth was disturbed by how it was measured.
- TPC-H was run at one size, without writes.
- Our own cases use one table of 200,000 rows and were written by the system's author. Three runs of a case are
  not three independent cases.
- One machine, one PostgreSQL version, one kind of index. No existing index tool to compare with.
- The closest work was searched for a comparison of what each check catches and misses, and none was found. That
  was a check through a summary tool, not a full reading; see [related work](related-work.md).
