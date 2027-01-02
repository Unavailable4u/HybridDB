# HybridDB

PostgreSQL with a built-in agent that watches the database and advises how to improve it.
The goal is a database that can safely maintain and reshape itself.

**Today it observes, advises and tries suggestions on a copy. It does not change your database's structure or data.**

**Plan:** two research papers, then the product keeps growing from them. See the [roadmap](paper/roadmap.md).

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
make apply ID=3     # builds one verified index on the real database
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
| verified | Queries use the index, those on its column get at least 20% and 0.1 ms per call faster, none gets clearly slower, and it is worth its write cost |
| rejected | No clear gain, a query got slower, or writes cost more than reads save |
| redundant | Another verified index does the same job |
| not_tested | Not an allowed action, or no query could be replayed |

Know its limits:

- Only plain B-tree `CREATE INDEX` and `ANALYZE` are tried.
- `SELECT`s are replayed one at a time, not your traffic as a whole.
- Unless you turn on real values (below), only one-table `SELECT`s with `=` filters are replayed, with values
  guessed from the table: two samples are tried, common values and less common ones, and a gain in either passes. That can pass an index your queries never benefit
  from, which the live check in `make apply` then has to catch.
- Write cost is estimated from timed inserts and the rows written in the last `HYBRIDDB_WINDOW_HOURS`. It is rough,
  and skipped where copied rows cannot be inserted (a primary key that is not generated). `make apply` still
  measures it on your real writes.
- For a multi-column index, the smaller versions are tried too and offered if they pass.
- Making the copy reads the whole database, so run it at a quiet time. It needs free disk of about 1.5 times the size.
- Functions called by your queries run again in the copy, including any that reach outside the database.

The rehearser reads your data, so it is a separate program that never talks to the model.

### Real values

```bash
make values-on             # samples 1% of statements; RATE=0.1 for 10%. Restarts the database
make values-off            # stops, and deletes the samples
```

With this on, rehearsal runs a sample of the statements your application really sent, with their values, and can
also try ranges, joins and other `SELECT`s. Know what it stores: PostgreSQL writes the
sampled statements **with their values** to log files inside the database volume, kept about a week. Writes and any
other statement can be among them, including ones with passwords. The files are readable only by the database's own
system user, so the agent and the model cannot read them. It is off unless you turn it on. While it is on, server
messages go to files too, so `make logs` shows less.

## Applying a change

Nothing changes your tables until you run `make apply ID=<advice>`. It works only for a plain index whose
rehearsal passed in the last 24 hours. It then:

1. watches your traffic for `HYBRIDDB_WATCH_S` seconds (default 30);
2. builds the index without blocking writes;
3. watches for the same time again;
4. keeps the index, or removes it.

The index is kept only if all of these hold:

- at least 50 matching reads ran both before and after;
- those reads got at least 20% and 0.1 ms per call faster, and none got clearly slower;
- the queries actually used the new index;
- the read time saved is more than the write time added.

With too little traffic it says so and leaves the index in place until `make check` can judge it.
If nothing has used the index for `HYBRIDDB_PATIENCE_S` (default one day) while the table was written to,
the next `make check` removes it. Nothing runs that check for you yet.
`make undo ID=<advice>` removes it at any time, and `make changes` shows the history.
A removed suggestion is dismissed, so it is not offered again.
If rehearsal had set another index aside in favour of the removed one, it says so, and you can apply that one.

To try it on the demo, run `make traffic` in a second terminal first.

Know its limits:

- Before and after are measured one after the other, not side by side. Other load can change the result.
- A matching read is a `SELECT` on the table that filters, joins, groups or sorts by the first indexed column.
- Write cost is compared only for statements that still write about as many rows each.
- Without traffic just before the build, the "before" figures come from all recorded history.
- A report that runs less often than `HYBRIDDB_PATIENCE_S` can lose its index between runs.

## Experiments

```bash
make values-on                       # once, so that rehearsal replays real values
make experiment                      # nine hard cases, three runs each, with a fixed suggestion
make experiment ASK_MODEL=1          # the same, with suggestions from your model
make experiment MODEL=<model name>   # with another model from the same provider
make experiment CASE=write_steady WATCH=150   # one case, watched for longer
make experiment GRID=1 WATCH=60      # rows matched crossed with rows written, 12 cells; takes hours
make experiment GAPS=1               # what an index is worth at gaps of 0 to 200 ms between queries
make experiment GUESS=1              # rehearsal guesses its values instead of replaying real ones
make tpch-data && make tpch          # TPC-H: every column its queries search by, tried as an index; hours
make job-data && make job-probe      # Join Order Benchmark: load it and time its queries
make job                             # the checks on it, candidate by candidate; about a day; `make job-stop`, then again
make job-analyze                     # how far its query times move when only ANALYZE is run again
make job-steady                      # `make job` again with the statistics held still; stop and continue the same way
```

Each run builds its own database (`hybriddb_lab`, dropped afterwards), rehearses and applies with the same
commands you use, then times the later traffic with and without the index, in pairs, to see what was really true. Where the
timing is too noisy to tell, the run is marked unclear.
Records are saved in `paper/results/`. It takes about half an hour for three runs and leaves your data alone,
but it loads the machine, so do not run it on a busy server.

With a model, it receives the names, statistics and query shapes of the made-up experiment table.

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
| `agent/` | The agent (collector, rules, model client), the rehearser and the applier |
| `extension/` | The `hybriddb` PostgreSQL extension |
| `docker/` | Image, start script, first-time setup |
| `demo/`, `failure_lab/` | Scenarios that try to break it, and the experiment runner |
| `docs/` | Design |
| `paper/` | Roadmap, outline, related work, method, experiment log |

`make test` runs the unit tests.
