# Outline

Working title: Safely reshaping a live PostgreSQL database with a built-in agent

## Research question

Can an agent reshape a live PostgreSQL database as its workload changes, with no lost or wrong data and no
noticeable downtime?

## Hypotheses (fix the thresholds before the experiments)

- H1: Rehearsing on a full clone rejects most changes that would make performance worse.
- H2: Staged migration keeps p99 latency within a set limit while the change is in progress.
- H3: Reshaping beats index-only tuning on workloads whose access pattern has changed.

## Measures

Lost or wrong rows (target: none), downtime, p99 latency during a change, speed after it, share of bad proposals
rejected, model cost.

Run every experiment with at least two models of different strength. Expected: the model changes which suggestions\nappear, not what is allowed to run.\n\n## Compare against

No action; rules only; an index-only advisor; a model with no checking step.

## To settle

- [ ] Novelty: finish the literature review before claiming any gap.
- [ ] Target journal, and its current author rules.
- [ ] Name: Alibaba Cloud sold "HybridDB for PostgreSQL" until it was renamed AnalyticDB in 2019.
