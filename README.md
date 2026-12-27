# HybridDB

PostgreSQL with a built-in agent that watches the database and advises how to improve it.
The goal is a database that can safely maintain and reshape itself.

**Today (stage 1) it observes and advises. It does not change anything.**

## Quick start

Needs Docker with the compose plugin, `make` and `openssl`.

```bash
make setup          # creates .env with a random database password
nano .env           # paste your key after LLM_API_KEY=  (optional)
make up             # builds the image and starts the database
make demo           # creates a slow table and lets the agent find it
make advice         # shows open advice
```

Connect your app to `postgresql://postgres:<POSTGRES_PASSWORD>@localhost:5433/hybriddb`.

## Inside the database

```sql
SELECT * FROM hybriddb.status;
SELECT * FROM hybriddb.advice WHERE status = 'open' ORDER BY risk;
SELECT hybriddb.observe_now();
SELECT hybriddb.dismiss(1);
SELECT * FROM hybriddb.events ORDER BY id DESC;
```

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

Nothing without a key. With a key, the model provider receives table, column and index names, row and scan counts,
and query shapes with string literals removed. Rows are never read: the agent's database role has no access to them.
Names themselves can be sensitive, so check this is acceptable before using real data.

## Current limits

- Watches one database, `hybriddb`.
- Snapshots are never pruned.
- Model advice is unverified. Test it on a copy before running it.
- `hybriddb.events` blocks edits, but a superuser can get round that.
- The first-time setup runs only on an empty volume. `make reset` deletes all data and starts again.

## Layout

| Path | Contents |
|---|---|
| `agent/` | The agent: collector, rules, model client |
| `extension/` | The `hybriddb` PostgreSQL extension |
| `docker/` | Image, start script, first-time setup |
| `demo/`, `failure_lab/` | Scenarios that try to break it |
| `docs/` | Design |
| `paper/` | Research question, related work, experiment log |

`make test` runs the unit tests.
