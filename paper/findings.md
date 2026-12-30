# Findings so far (paper 1)

What the data supports today, and how far. Numbers and method: [experiment log](experiment-log.md),
[method](method.md).

## TPC-H, which did not agree

42 candidate indexes chosen by rule, 5 of which helped.

- As first built, rehearsal verified none of them (two runs, same decisions), so both checks together did worse
  than the live check alone, which kept 3 good indexes and no bad one, after building 34 for nothing. The cause:
  rehearsal averaged the gain over queries that could not use the index.
- With that fixed, rehearsal verified 4 of the 5, and also 3 indexes that did nothing. One of them no query even
  used: rehearsal's before-and-after timing moves by 15% or more on its own.
- The planner's estimate, the worst check on our own cases, kept no bad index in any run, and only 1 of the 5
  good ones.

- With the second fix, a run of 8 of the candidates verified 2 of the 3 that helped in it and none that did not.

Both fixes to rehearsal were made after seeing these results, so TPC-H is a benchmark the system was developed on.
The checks are now frozen; the numbers on this page are from earlier versions and will be replaced by one full run.

## Our own synthetic cases

The latest full run: 63 case runs (21 cases, 3 runs), rehearsal replaying real values,
scored with a change "helping" from 10% faster.

| Check | Right | Kept a bad index | Missed a good one | Unclear | Built for nothing |
|---|---|---|---|---|---|
| Planner's estimate alone | 37 | 17 | 0 | 9 | 17 |
| Rehearsal alone | 46 | 6 | 1 | 10 | 6 |
| Live check alone | 49 | 2 | 3 | 9 | 29 |
| Rehearsal and live check | 50 | 0 | 4 | 9 | 6 |

1. **On these cases the two checks fail in different places, and together kept no bad index.** Rehearsal cannot see traffic that
   changes afterwards (6 bad indexes). The live check cannot judge thin traffic (2 kept) and takes a pause in
   reads for a stop (3 missed).
2. **Which values rehearsal replays decides how good it is.** With guessed values it kept 20 bad indexes; with
   the values the application sent, 6. All 6 are cases where the traffic changed after rehearsal. It also keeps work off the real database: 6 builds that did no good,
   against 29 for the live check alone.
3. **How time is measured changes the answer.** The same index saved far more with queries back to back than 20 ms
   or more apart; from 20 to 200 ms it made little difference. Our own first measure was wrong for this reason.

## Why this is not yet enough for a paper

- The main result comes from cases on one table of 200,000 rows, written by the system's author, and did not carry
  over to TPC-H.
- One machine, one PostgreSQL version, one kind of index.
- One benchmark, at one size, without writes. No existing index tool to compare with.
- In most cases the traffic after the change is like the traffic before it, which favours rehearsal.
- The closest work was searched for a comparison of what each check catches and misses, and none was found. That
  was a check through a summary tool, not a full reading; see [related work](related-work.md).
