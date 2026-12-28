# Design

## Principles

1. Build on PostgreSQL, not a new engine.
2. The model proposes. Ordinary code decides and executes.
3. The agent is never the safety boundary. Database permissions are.
4. Rules first. Call a model only where rules cannot answer.
5. A crisis gets small reversible actions. Redesign happens afterwards.
6. Old queries must keep returning the same answers after any redesign.

## Shape

```mermaid
flowchart LR
    app([Your app]) --> pg
    subgraph container [HybridDB container]
      pg[(PostgreSQL + hybriddb extension)]
      agent[Agent process]
      agent -->|statistics only| pg
    end
    agent -->|optional| model[[Model provider]]
```

The agent ships inside the database image and starts with it, but runs as its own unprivileged process.
A hung or crashed model call therefore cannot take the database down.

## Who can see what

| Part | Reads your rows | Talks to the model | Runs suggested changes |
|---|---|---|---|
| Agent | No (granted nothing) | Yes | No |
| Rehearser | Yes | No | Only in the copy, rebuilt from parsed parts |
| Applier | Statistics only | No | One verified index, when a person runs it |

The rehearser runs each replayed query as the role that first ran it, so a query cannot gain rights in the copy.
The copy is made with `pg_basebackup`, because `CREATE DATABASE ... TEMPLATE` refuses a database in use.

## Stages

| Stage | The agent can | Needed before moving on |
|---|---|---|
| 1. Advise (built) | Observe, record, suggest | Advice judged correct on several workloads |
| 2. Rehearse (first version) | Try a change on a full clone with replayed traffic | Bad changes reliably rejected |
| 3. Apply (first version) | Build one verified index on request, remove it if it does not help | Rollback tested under load |
| 4. Reshape | Level 3 changes, moved over in stages (expand and contract) | Old and new proven to give the same results |

Level 4 always needs a person.

## Open questions

- Recent read counts come from snapshots that keep only the 15 slowest queries, so a query outside them is
  counted over its whole life.
- How to replay real traffic. Sampled values work only for simple equality filters.
- How to show two schemas give the same answers, beyond testing.
- How to keep a clone in step with a database that is still being written to.
- Whether the agent should later become a PostgreSQL background worker.
