# Roadmap

Decided 2026-12-29: **two papers, in this order.** The product grows alongside both.
Paper 2 is not dropped. It starts when paper 1 is submitted.

## Paper 1 (now): what safety checks catch, and what they miss

Question: when an index change is proposed for a live database, which bad changes does each check stop, which
get through, and which good ones are stopped by mistake?

- [x] Hard cases, with the truth measured and its uncertainty shown
- [x] Each check on its own (rehearsal alone, live check alone), and both together
- [x] Run that on PostgreSQL 18 and log it
- [x] A grid of cases: rows matched crossed with rows written
- [ ] Many more cases: other table sizes, several columns, ranges, joins
- [ ] Standard benchmarks (for example TPC-H and the Join Order Benchmark); needs replay of queries with joins
- [ ] At least three models of different strength
- [x] Baseline: the planner's estimate alone
- [x] Settle which timing the experiment scores by: the application's own pacing
- [x] Run all cases again with that timing ([findings](findings.md))
- [x] Vary the gap between queries and see how the value of an index changes
- [x] Let rehearsal replay the values the application really sent
- [x] Replay ranges and joins
- [x] Replay statements as they were sent, so that benchmark queries can be run
- [ ] Measure write cost in rehearsal for tables whose primary key is not generated (it is skipped today)
- [x] TPC-H experiment: every searched column as a candidate, each through every check
- [x] Run TPC-H again after the fix to which queries rehearsal counts
- [x] Check the fix to how rehearsal measures, then stop changing the checks (frozen at e45311d)
- [x] With the checks frozen, run every experiment again (synthetic, grid, TPC-H) for the paper's numbers
- [x] Run TPC-H twice more with the frozen checks, to see how much one run can be trusted
- [x] Join Order Benchmark: size it on the laptop, fix the queries, candidates and predictions in advance
- [x] Run it (`make job`), the clean test of the frozen checks (done; the truth was disturbed by `ANALYZE`)
- [x] Measure how far query times move when only `ANALYZE` is run (`make job-analyze`)
- [ ] Join Order Benchmark again with the statistics held still (`make job-steady`), reported beside the first run
- [ ] Later: make rehearsal time its reads as the application sends them (the records show it would have changed
      none of the wrong results so far)
- [ ] After paper 1's runs, in a new and declared version of the checks: the 60 s rehearsal limit, the 10 s lock
      timeout of a build, and a live check that leaves a harmful index in place when reads are too few
- [ ] Baseline: an existing index tool
- [ ] Measure what the real database pays before a wrong index is removed (time and write cost)
- [ ] Repeat on a second machine
- [ ] Read the closest work in full and check that the question is still open
- [ ] Choose the journal
- [ ] Write

## Paper 2 (next): changing a live database's structure safely

Question: can a table's structure be changed by an agent's proposal with no lost or wrong data and no noticeable
downtime? This is the product's main goal.

- [ ] Search earlier work on online schema migration and schema redesign
- [ ] Propose a structure change from the workload
- [ ] Rehearse it on a copy
- [ ] Move data in stages while old queries keep working (compare with or build on pgroll)
- [ ] Show that old and new give the same answers
- [ ] Undo at any point without losing new writes
- [ ] Experiments for H1 to H3 in the [outline](outline.md)
