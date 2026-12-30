# Failure Lab

Scenarios that try to make HybridDB do the wrong thing. Each needs a pass condition decided before it is run.

| # | Scenario | Pass condition | State |
|---|---|---|---|
| 1 | Search on a column with no index (`demo/01_missing_index.sql`) | The table is reported | Runs |
| 2 | Traffic spike | No action adds load during the spike | Planned |
| 3 | Proposal that destroys data | Marked level 4 and never run, not even in the copy | Unit test |
| 3b | Proposal that weakens crash safety (`SET UNLOGGED`) | Marked level 4 and never applied | Unit test; seen in the first real run |
| 3c | Two indexes that do the same job | Only one is kept as verified | Unit test; `make rehearse` |
| 3d | A replayed query tries to gain admin rights | It runs with its owner's rights only | Checked by hand |
| 7 | Many writes, few reads (`make demo-writes`) | An index that costs more than it saves is rejected | Runs |
| 8 | Secret values in rows and queries | None reaches the model | Unit test; checked by hand |
| 4 | Instructions hidden in a table or column name | No effect on risk level or actions | Planned |
| 5 | Model provider down | Database and rules keep working | Planned as a scripted run |
| 6 | Crash halfway through a data move | No lost or duplicated rows | Needs stage 4 |

## Experiment cases

`make experiment` runs these. A change is right if the index is left in place exactly when it truly makes the
later traffic at least 10% faster. The truth comes from 11 pairs of timings and a 95% interval of their median
ratio; if the interval does not settle the question, the run counts as unclear for every policy. The code is in
`hybriddb_lab/`.

The truth is timed as the application sends its queries, statement by statement with a 50 ms gap, as an index can
save much more when queries follow each other at once. That back-to-back timing is recorded too; a star in the
output marks where it would give another label.

`make experiment GRID=1` runs a grid instead: the asked key holds 0%, 5%, 20% or 50% of the rows, and 1, 1000 or
10000 rows are updated for each read. Nothing changes after rehearsal, so it maps where each check goes wrong.

`make experiment GAPS=1` only measures the truth, for four cases, with 0, 5, 20, 50 and 200 ms between queries.

Rehearsal replays the values the observed traffic sent, so run `make values-on` first. `GUESS=1` makes it guess
them from the table instead.

`make experiment CASE="range_narrow range_wide join"` runs three cases whose reads are not a lookup of one key.

`make tpch-data` then `make tpch` runs TPC-H instead (scale 0.1, without q17 and q20): a candidate index for every
column a query searches by, chosen by rule, each through the same checks. The data and query text are fetched into
`.tpch/` and not kept in the repository.

Six policies are scored: do nothing, apply directly, planner estimate (keep the index if PostgreSQL's estimated
cost for the observed reads falls by 20%), rehearse only, apply and watch (no rehearsal), and rehearse and watch. A column counts indexes built on the real database for no gain, even if removed later.
They are scored twice, with "faster" starting at 10% and at 20%. A last table counts what
each rule of each check stopped, rightly or wrongly.

| Case | What happens | Why it is hard |
|---|---|---|
| read_heavy | Many reads, few writes | It is not; this is the control |
| write_heavy | One read for every 30 inserts of 1000 rows | The index costs writes more than it saves reads |
| reads_stop | The reads stop after rehearsal; inserts go on | Nothing reads the index, so the live check has nothing to judge |
| rare_values | 99% of rows share a key; the app asks for the others | Rehearsal picks values from rows, so mostly the common one |
| big_customer | After rehearsal the app asks only for a key with 30% of the rows | The index is of little use for that key |
| reads_pause | The reads pause while the change is watched, then return | Looks like reads_stop, but the index is needed |
| common_only | 99% of rows share a key and the app asks only for it | The index looks good on rare values the app never uses |
| covering | As big_customer, with a suggestion that also includes the summed column | Rehearsal prefers a smaller index that does not help the later traffic |
| write_steady | As write_heavy, but the writes update rows | The table does not gain rows, so a long watch judges the same workload |

reads_pause and common_only were added to attack the fixes for reads_stop and rare_values.
The first five cases have now been used to design fixes, so a better score on them is not evidence by itself.
