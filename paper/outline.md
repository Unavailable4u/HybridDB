# Outline

The order of the two papers, and what is left to do, is in the [roadmap](roadmap.md).

Suggesting an index, testing it, applying it, checking it on live traffic and undoing it is **not new**. See
[related work](related-work.md). Neither paper may claim it, and neither question is yet shown to be new.

## Paper 1 (now)

Working title: What safety checks miss: testing index changes before and after they reach a live database

### Research question

Which bad index changes does each safety check stop, which get through, and which good ones does it stop by
mistake?

### Checks studied

Rehearsal on a copy (speed, then write cost), and the check on live traffic (use, speed, write cost, unused).
Each is run on its own and both together.

### Measures

For each policy: right, kept a useless or harmful index, missed a helpful one, unclear, and indexes built on the
real database for no gain. For each rule: what it stopped rightly and wrongly. Still to add: what the real
database pays in time and write cost before a wrong index is removed. The line for "helps" is reported at both 10% and 20%.

### Compare against

Do nothing; apply directly; the planner's estimate alone; an existing index tool.

## Paper 2 (next)

Working title: Safely reshaping a live PostgreSQL database with a built-in agent

### Research question

Can an agent reshape a live PostgreSQL database as its workload changes, with no lost or wrong data and no
noticeable downtime?

### Hypotheses (fix the thresholds before the experiments)

- H1: Rehearsing on a full clone rejects most changes that would make performance worse.
- H2: Staged migration keeps p99 latency within a set limit while the change is in progress.
- H3: Reshaping beats index-only tuning on workloads whose access pattern has changed.

### Measures

Lost or wrong rows (target: none), downtime, p99 latency during a change, speed after it, share of bad proposals
rejected, model cost.

Run every experiment with at least two models of different strength. Expected: the model changes which suggestions
appear, not what is allowed to run.

### Compare against

No action; rules only; an index-only advisor; a model with no checking step.

## To settle

- [ ] Novelty: finish the literature review before claiming any gap.
- [ ] Target journal, and its current author rules.
- [ ] Name: Alibaba Cloud sold "HybridDB for PostgreSQL" until it was renamed AnalyticDB in 2019.
