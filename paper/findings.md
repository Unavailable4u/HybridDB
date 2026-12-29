# Findings so far (paper 1)

What the data supports today, and how far. Numbers and method: [experiment log](experiment-log.md),
[method](method.md). The latest full run: 63 case runs (21 cases, 3 runs), rehearsal replaying real values,
scored with a change "helping" from 10% faster.

| Check | Right | Kept a bad index | Missed a good one | Unclear | Built for nothing |
|---|---|---|---|---|---|
| Planner's estimate alone | 37 | 17 | 0 | 9 | 17 |
| Rehearsal alone | 46 | 6 | 1 | 10 | 6 |
| Live check alone | 49 | 2 | 3 | 9 | 29 |
| Rehearsal and live check | 50 | 0 | 4 | 9 | 6 |

1. **The two checks fail in different places, and together kept no bad index.** Rehearsal cannot see traffic that
   changes afterwards (6 bad indexes). The live check cannot judge thin traffic (2 kept) and takes a pause in
   reads for a stop (3 missed).
2. **Which values rehearsal replays decides how good it is.** With guessed values it kept 20 bad indexes; with
   the values the application sent, 6. All 6 are cases where the traffic changed after rehearsal. It also keeps work off the real database: 6 builds that did no good,
   against 29 for the live check alone.
3. **How time is measured changes the answer.** The same index saved far more with queries back to back than 20 ms
   or more apart; from 20 to 200 ms it made little difference. Our own first measure was wrong for this reason.

## Why this is not yet enough for a paper

- The cases are synthetic, on one table of 200,000 rows, and written by the system's author.
- One machine, one PostgreSQL version, one kind of index.
- No standard benchmark and no existing index tool to compare with.
- In most cases the traffic after the change is like the traffic before it, which favours rehearsal.
- The closest work was searched for a comparison of what each check catches and misses, and none was found. That
  was a check through a summary tool, not a full reading; see [related work](related-work.md).
