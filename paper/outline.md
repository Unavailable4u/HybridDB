# Outline

Working title: Safely reshaping a live PostgreSQL database with a built-in agent

## What the paper can claim (to decide)

Suggesting an index, testing it, applying it, checking it on live traffic and undoing it is **not new**. See
[related work](related-work.md). The paper must not claim it. Two directions are left, and neither is yet shown
to be new:

| Direction | Question | Built so far | Still needed |
|---|---|---|---|
| A. What safety checks miss | Which bad changes does each check catch, and which pass? | Index checks, 8 hard cases, timing with intervals | Standard benchmarks, many more cases, several models, existing tools as baselines |
| B. Reshaping (question below) | Can a schema be changed this way with no lost data and no downtime? | Nothing of the reshaping | All of stage 4, and a way to show old and new answer the same |

## Research question (direction B)

Can an agent reshape a live PostgreSQL database as its workload changes, with no lost or wrong data and no
noticeable downtime?

## Hypotheses (fix the thresholds before the experiments)

- H1: Rehearsing on a full clone rejects most changes that would make performance worse.
- H2: Staged migration keeps p99 latency within a set limit while the change is in progress.
- H3: Reshaping beats index-only tuning on workloads whose access pattern has changed.

## Measures

Lost or wrong rows (target: none), downtime, p99 latency during a change, speed after it, share of bad proposals
rejected, model cost.

Run every experiment with at least two models of different strength. Expected: the model changes which suggestions
appear, not what is allowed to run.

## Compare against

No action; rules only; an index-only advisor; a model with no checking step.

## To settle

- [ ] Direction A or B.
- [ ] One "helps" line for the system and the experiment (now 20% and 10%).

- [ ] Novelty: finish the literature review before claiming any gap.
- [ ] Target journal, and its current author rules.
- [ ] Name: Alibaba Cloud sold "HybridDB for PostgreSQL" until it was renamed AnalyticDB in 2019.
