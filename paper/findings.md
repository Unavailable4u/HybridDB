# Findings so far (paper 1)

What the data supports today, and how far. Numbers and method: [experiment log](experiment-log.md),
[method](method.md). Scored with a change "helping" from 10% faster, over 63 case runs (21 cases, 3 runs). Rehearsal
guessed its values in these runs.

| Check | Right | Kept a bad index | Missed a good one | Unclear |
|---|---|---|---|---|
| Planner's estimate alone | 36 | 21 | 0 | 6 |
| Rehearsal alone | 37 | 20 | 0 | 6 |
| Live check alone | 50 | 3 | 4 | 6 |
| Rehearsal and live check | 53 | 0 | 4 | 6 |

1. **The check on live traffic stops what estimates and rehearsal let through.** It misses useful indexes too:
   when reads pause, and when the gain is near its 20% line.
2. **Rehearsal adds little to the decision but keeps work off the real database.** It changed a final result only
   where traffic was too thin for the live check to judge. It cut builds that did no good from 31 to 20.
3. **How time is measured changes the answer.** The same index saved far more with queries back to back than 20 ms
   or more apart; from 20 to 200 ms it made little difference. Our own first measure was wrong for this reason.
4. **Rehearsal's mistakes here came from the values and from change, not from timing.** Of the 20 bad indexes
   rehearsal alone kept, 11 came from trying values the application never asks for, and 9 from traffic that changed
   afterwards. Replaying real values is built to test the first; it has not been run in full.

## Why this is not yet enough for a paper

- The cases are synthetic, on one table of 200,000 rows, and written by the system's author.
- One machine, one PostgreSQL version, one kind of index.
- No standard benchmark and no existing index tool to compare with.
- Which of these findings earlier work already reports has not been checked; see [related work](related-work.md).
