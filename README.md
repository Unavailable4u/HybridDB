# HybridDB

PostgreSQL with a built-in agent that watches the database and advises how to improve it.
The goal is a database that can safely maintain and reshape itself.

**Today it observes, advises and tries suggestions on a copy. It does not change your database's structure or data.**

## Quick start

Needs Docker with the compose plugin, `make` and `openssl`.

```bash
make setup          # creates .env with a random database password
nano .env           # paste your key after LLM_API_KEY=  (optional)
make up             # builds the image and starts the database
make demo           # creates a slow table and lets the agent find it
make demo-writes    # a busy-writing table, where an index should not pay off
make rehearse       # tries each suggestion on a temporary copy
make advice         # shows open advice and verdicts
```

Connect your app to `postgresql://postgres:<POSTGRES_PASSWORD>@localhost:5433/hybriddb`.

## Inside the database

```sql
SELECT * FROM hybriddb.status;
SELECT * FROM hybriddb.open_advice ORDER BY risk;
SELECT hybriddb.observe_now();
SELECT hybriddb.dismiss(1);
SELECT * FROM hybriddb.events ORDER BY id DESC;
```

## How long advice stays

A model suggestion for a plain index or `ANALYZE` stays open until one of these happens: you dismiss it, the
table is gone, an index already does the job, or the model has not repeated it for `HYBRIDDB_ADVICE_DAYS`
(default 7). It is one entry however the model words it, and its statement is rebuilt by code.

Other suggestions cannot be matched by code, so they stay only while the model keeps repeating them.

## Rehearsal

`make rehearse` takes a physical copy of the database inside the container, replays your recorded queries
before and after each suggestion, and deletes the copy.

| Verdict | Meaning |
|---|---|
| verified | At least 20% and 0.1 ms per call faster, no query clearly slower, and worth its write cost |
| rejected | No clear gain, a query got slower, or writes cost more than reads save |
| redundant | Another verified index does the same job |
| not_tested | Not an allowed action, or no query could be replayed |

Know its limits:

- Only plain B-tree `CREATE INDEX` and `ANALYZE` are tried.
- Only one-table `SELECT`s with `=` filters are replayed, with values sampled from the table, not your real traffic.
- Write cost is estimated from timed inserts and the rows written in the last `HYBRIDDB_WINDOW_HOURS`. It is rough.\n- For a multi-column index, the smaller versions are tried too and offered if they pass.
- Making the copy reads the whole database, so run it at a quiet time. It needs free disk of about 1.5 times the size.
- Functions called by your queries run again in the copy, including any that reach outside the database.

The rehearser reads your data, so it is a separate program that never talks to the model.

## Risk levels

| Level | Meaning |
|---|---|
| 0 | A note, with no statement to run |
| 1 | Easily undone |
| 2 | Adds or removes a structure, or blocks writes while it runs |
| 3 | Reshapes existing data |
| 4 | Can lose data, or not recognised |

The level is computed by code from the statement. The model cannot set it.
It comes from reading the text, so treat it as an early warning, not a guarantee.

## What leaves your machine

Nothing without a key. With a key, the model provider receives:

- table, column and index names, and column types
- row and scan counts and query timings
- query shapes, with string and number values removed

It does not receive rows. The agent is granted no access to your tables. If you have granted a table to `PUBLIC`,
the agent's role could read it too, and the agent reports that. Names can themselves be sensitive.
To keep everything on your machine, leave the key empty, or point `LLM_BASE_URL` at a model you run yourself.

The model you choose affects which suggestions appear. It does not affect what is allowed to run.

## Current limits

- Watches one database, `hybriddb`.
- Snapshots are never pruned.
- A verdict covers only the queries that were replayed. Read the statement before running it.
- `hybriddb.events` blocks edits, but a superuser can get round that.
- The first-time setup runs only on an empty volume. `make reset` deletes all data and starts again.

## Layout

| Path | Contents |
|---|---|
| `agent/` | The agent (collector, rules, model client) and the rehearser |
| `extension/` | The `hybriddb` PostgreSQL extension |
| `docker/` | Image, start script, first-time setup |
| `demo/`, `failure_lab/` | Scenarios that try to break it |
| `docs/` | Design |
| `paper/` | Research question, related work, experiment log |

`make test` runs the unit tests.
