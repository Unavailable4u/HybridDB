"""Run with `make experiment`. Builds each hard case in its own database, runs the real rehearser and applier
on it, then measures separately whether the index truly helped. Records go to stdout, one JSON object a line;
progress and the summary go to stderr."""
import argparse
import itertools
import json
import os
import random
import statistics
import subprocess
import sys
import threading
import time

import psycopg
from psycopg import sql
from psycopg.rows import dict_row

from hybriddb_agent import collector, model
from hybriddb_agent.config import Config
from hybriddb_agent.lifecycle import canonical
from hybriddb_agent.rules import Advice
from hybriddb_rehearser import logic, values

from . import score
from .cases import CASES, GRID, REGIONS, SHAPES, SMALL_KEYS, Case, Mix, read_sql

DATABASE = "hybriddb_lab"      # dropped and created again for every run
ROLE = "lab_app"               # the pretend application
MARK = "HybridDB experiment database"
ROWS = 200_000
PAUSE_S = 0.05                              # the gap the application leaves between statements
ROUNDS = 11
GAPS_MS = (0, 5, 20, 50, 200)              # for the study of how the gap changes what an index is worth
GAP_CASES = ("grid_share00_rows1", "grid_share05_rows1", "grid_share20_rows1", "big_customer")


def say(text: str) -> None:
    print(text, file=sys.stderr, flush=True)


def connect(database: str, role: str | None = None):
    conn = psycopg.connect(dbname=database, host="/var/run/postgresql", autocommit=True, row_factory=dict_row,
                           client_encoding="utf8", prepare_threshold=None)
    if role:
        conn.execute(sql.SQL("SET ROLE {}").format(sql.Identifier(role)))
    return conn


def drop_database(admin) -> None:
    row = admin.execute("SELECT shobj_description(oid, 'pg_database') AS note FROM pg_database WHERE datname = %s",
                        (DATABASE,)).fetchone()
    if row is None:
        return
    if row["note"] != MARK:
        raise RuntimeError(f"a database called {DATABASE} exists and was not made by this program")
    admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(DATABASE)))


def build(admin, case: Case, run: int) -> None:
    drop_database(admin)
    name, role = sql.Identifier(DATABASE), sql.Identifier(ROLE)
    admin.execute(sql.SQL("CREATE DATABASE {}").format(name))
    admin.execute(sql.SQL("COMMENT ON DATABASE {} IS {}").format(name, sql.Literal(MARK)))
    if not admin.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (ROLE,)).fetchone():
        # No password, so it cannot log in over the network. The copy used for rehearsal lets it in.
        admin.execute(sql.SQL("CREATE ROLE {} LOGIN").format(role))
    with connect(DATABASE) as conn:
        # Nothing is sampled into the log here but what observe() asks for, so it cannot slow the timings.
        conn.execute(sql.SQL("ALTER DATABASE {} SET log_min_duration_sample = -1").format(name))
        conn.execute("CREATE EXTENSION hybriddb CASCADE")
        conn.execute("CREATE SCHEMA lab")
        conn.execute("CREATE TABLE lab.t (id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, key int NOT NULL, "
                     "value numeric(10,2) NOT NULL, note text NOT NULL DEFAULT repeat('x', 50))")
        conn.execute("SELECT setseed(%s)", (run / 1000,))
        conn.execute(f"INSERT INTO lab.t (key, value) SELECT {case.key_sql}, (random() * 500)::numeric(10,2) "
                     f"FROM generate_series(1, {ROWS}) AS g")
        # A table that has been in use a while has been vacuumed; index-only scans depend on it.
        conn.execute("VACUUM ANALYZE lab.t")
        conn.execute(sql.SQL("GRANT USAGE ON SCHEMA lab TO {}").format(role))
        conn.execute(sql.SQL("GRANT SELECT, INSERT, UPDATE ON lab.t TO {}").format(role))
        if "join" in (case.observed.read, case.later.read):
            conn.execute("CREATE TABLE lab.c (id int PRIMARY KEY, region int NOT NULL)")
            conn.execute(f"INSERT INTO lab.c SELECT g, g % {REGIONS} FROM generate_series(1, {SMALL_KEYS}) AS g")
            conn.execute("VACUUM ANALYZE lab.c")
            conn.execute(sql.SQL("GRANT SELECT ON lab.c TO {}").format(role))


def statement(mix: Mix, step: str, rng: random.Random) -> sql.Composable:
    if step == "read":
        return sql.SQL(read_sql(mix, rng))
    if mix.in_place:
        first = rng.randrange(1, ROWS - mix.write_rows)
        key = sql.SQL(mix.write_key_sql) if mix.write_key_sql else sql.Literal(mix.key(rng) or 1)
        return sql.SQL("UPDATE lab.t SET key = {}, value = (random() * 500)::numeric(10,2) "
                       "WHERE id >= {} AND id < {}").format(
            key, sql.Literal(first), sql.Literal(first + mix.write_rows))
    return sql.SQL("INSERT INTO lab.t (key, value) SELECT {}, (random() * 500)::numeric(10,2) "
                   "FROM generate_series(1, {})").format(sql.Literal(mix.key(rng) or 1), sql.Literal(mix.write_rows))


def observe(case: Case, run: int, guess: bool = False) -> dict:
    """The first snapshot, as the agent would take it, then the traffic, then what the agent would see."""
    rng = random.Random(run)
    with connect(DATABASE) as conn:
        first = collector.collect(conn)
        conn.execute("INSERT INTO hybriddb.snapshots (tables, indexes, statements) VALUES (%s, %s, %s)",
                     tuple(json.dumps(first[k], default=str) for k in ("tables", "indexes", "statements")))
    with connect(DATABASE) as app:
        if not guess:               # as `make values-on` does, but every statement, as there are so few
            app.execute("SET log_min_duration_sample = 0")
            app.execute("SET log_statement_sample_rate = 1")
        app.execute(sql.SQL("SET ROLE {}").format(sql.Identifier(ROLE)))
        for step in case.observed.cycle() * case.observe_cycles:
            app.execute(statement(case.observed, step, rng))
    time.sleep(1)             # let the table counters arrive
    with connect(DATABASE) as conn:
        return collector.collect(conn)


def ask_model(seen: dict, config: Config) -> list[Advice]:
    for wait in (20, 60, None):
        try:
            return model.propose(seen, config.api_key, config.base_url, config.model)
        except (OSError, ValueError, KeyError, IndexError, TypeError) as error:
            if wait is None:
                raise RuntimeError(f"the model could not be asked: {error}") from error
            say(f"    model call failed, trying again in {wait} s: {error}")
            time.sleep(wait)


def program(*arguments: str, watch_s: int, guess: bool = False, database: str = DATABASE) -> str:
    """The same commands a person runs, pointed at the experiment database."""
    # A few seconds of traffic stand for a day here, so the wait before removing an unused index shrinks too.
    environment = {**os.environ, "HYBRIDDB_DATABASE": database, "HYBRIDDB_WATCH_S": str(watch_s),
                   "HYBRIDDB_PATIENCE_S": str(watch_s), "HYBRIDDB_GUESS": "1" if guess else ""}
    result = subprocess.run([sys.executable, "-m", *arguments], env=environment, capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError(f"{arguments[0]} failed: {(result.stderr or result.stdout)[-600:]}")
    return result.stdout


class Traffic:
    """Keeps the application's traffic running while the applier watches."""

    def __init__(self, database: str, statements):
        self.database, self.statements = database, statements
        self.stop, self.error = threading.Event(), None
        self.thread = threading.Thread(target=self.send)

    def send(self):
        try:
            with connect(self.database, ROLE) as app:
                while not self.stop.is_set():
                    app.execute(next(self.statements))
                    time.sleep(PAUSE_S)
        except psycopg.Error as error:
            self.error = error

    def __enter__(self):
        self.thread.start()

    def __exit__(self, *_):
        self.stop.set()
        self.thread.join()
        if self.error:
            raise RuntimeError(f"the traffic stopped: {self.error}")


def measure_truth(case: Case, action: logic.Action, run: int, gap_s: float = PAUSE_S) -> dict:
    """Time the same later traffic with and without the index. Nothing here uses HybridDB's figures."""
    steps = case.later.cycle()
    while len(steps) < 40:
        steps += case.later.cycle()
    rng = random.Random(2000 + run)
    batch = [statement(case.later, step, rng) for step in steps]
    with connect(DATABASE) as conn:
        truth = paired(conn, "lab.t", action, batch, gap_s)
    del truth["per_statement"]
    return truth


def paired(conn, table: str, action: logic.Action, batch: list, gap_s: float) -> dict:
    """One batch of statements, with and without the index, in pairs taken one right after the other, sent as the
    application sends them, with its gaps. A back-to-back timing is recorded too."""
    times = {False: [], True: []}
    paced = {False: [], True: []}
    each = {False: [], True: []}
    for row in conn.execute("SELECT indexrelid::regclass::text AS name FROM pg_index "
                            "WHERE indrelid = %s::regclass AND NOT indisprimary", (table,)).fetchall():
        conn.execute(f"DROP INDEX {row['name']}")
    conn.execute("CHECKPOINT")      # so writing out the loaded data does not fall inside some timings only
    for round_number in range(ROUNDS + 1):
        for indexed in ((False, True) if round_number % 2 else (True, False)):
            if indexed:
                conn.execute(action.sql("lab_truth"))
            conn.execute(f"VACUUM ANALYZE {table}")
            with conn.transaction(force_rollback=True):
                started = time.perf_counter()
                for query in batch:
                    conn.execute(query)
                if round_number:              # the first round only warms the cache
                    times[indexed].append((time.perf_counter() - started) * 1000)
            conn.execute(f"VACUUM ANALYZE {table}")
            if round_number:                  # the same batch, sent as the application sends it: this one scores
                spent = paced_times(conn, batch, gap_s)
                paced[indexed].append(sum(spent))
                each[indexed].append(spent)
            if indexed:
                conn.execute(f"DROP INDEX {action.schema}.lab_truth")
    per_statement = [[round(statistics.median(spent[i] for spent in each[indexed]), 2) for indexed in (False, True)]
                     for i in range(len(batch))]
    return {"without_ms": round(statistics.median(paced[False]), 2),
            "with_ms": round(statistics.median(paced[True]), 2),
            "statements": len(batch),
            **score.compare(paced[False], paced[True]),
            "back_to_back": score.compare(times[False], times[True]),
            "per_statement": per_statement}


def paced_times(conn, batch: list, gap_s: float) -> list[float]:
    """Each statement of the batch after the application's usual gap, the gaps not counted. Rolled back."""
    spent = []
    with conn.transaction(force_rollback=True):
        for query in batch:
            time.sleep(gap_s)
            started = time.perf_counter()
            conn.execute(query)
            spent.append((time.perf_counter() - started) * 1000)
    return spent


def planner_estimate(case: Case, run: int, action: logic.Action) -> float:
    """The planner's total cost for reads like the observed ones, with the index over without. An advisor that
    only asks the planner goes by this. The planner counts no cost for keeping an index up to date."""
    rng = random.Random(3000 + run)
    reads = [statement(case.observed, "read", rng) for _ in range(50)]
    with connect(DATABASE) as conn:
        def cost() -> float:
            return sum(conn.execute(sql.SQL("EXPLAIN (FORMAT JSON) ") + read).fetchone()
                       ["QUERY PLAN"][0]["Plan"]["Total Cost"] for read in reads)
        without = cost()
        conn.execute(action.sql("lab_estimate"))
        with_index = cost()
        conn.execute("DROP INDEX lab.lab_estimate")
    return with_index / without


def add_advice(conn, advice: Advice) -> int:
    return conn.execute(
        """INSERT INTO hybriddb.advice (source, kind, target, title, reason, suggested_sql, risk)
           VALUES ('model', %s, %s, %s, %s, %s, %s) RETURNING id""",
        (advice.kind, advice.target, advice.title, advice.reason, advice.suggested_sql, advice.risk)
    ).fetchone()["id"]


def watched_apply(database: str, statements, advice_id: int, watch_s: int) -> dict:
    """The normal apply, while the application's traffic runs."""
    with Traffic(database, statements):
        program("hybriddb_applier", "apply", str(advice_id), watch_s=watch_s, database=database)
    with connect(database) as conn:
        return conn.execute("SELECT status, reason FROM hybriddb.changes ORDER BY id DESC LIMIT 1").fetchone()


def apply(case: Case, run: int, advice_id: int, watch_s: int) -> dict:
    mix, rng = case.watched or case.later, random.Random(1000 + run)
    statements = (statement(mix, step, rng) for step in itertools.cycle(mix.cycle()))
    return watched_apply(DATABASE, statements, advice_id, watch_s)


def pretend_rehearsal(conn, number: int, suggested_sql: str) -> None:
    """The applier insists on a passed rehearsal. To try the live check alone, the database is told of one."""
    conn.execute("INSERT INTO hybriddb.rehearsals (advice_id, sql, verdict, summary, detail) "
                 "VALUES (%s, %s, 'verified', 'skipped by the experiment', '{}')", (number, suggested_sql))


def live_alone(admin, case: Case, run: int, advice: Advice, watch_s: int) -> dict:
    """The live check by itself: a fresh database, no rehearsal, then the normal apply."""
    build(admin, case, run)
    observe(case, run)
    with connect(DATABASE) as conn:
        number = add_advice(conn, advice)
        pretend_rehearsal(conn, number, advice.suggested_sql)
    return apply(case, run, number, watch_s)


def one_run(admin, case: Case, run: int, config: Config, use_model: bool, watch_s: int,
            guess: bool) -> dict:
    record = {"case": case.name, "trap": case.trap, "run": run, "watch_s": watch_s,
              "source": "model" if use_model else "fixed", "model": config.model if use_model else None,
              "server": admin.execute("SHOW server_version").fetchone()["server_version"],
              "code": os.environ.get("HYBRIDDB_CODE", ""),
              "candidate": None, "verdict": None, "live": None}
    build(admin, case, run)
    seen = observe(case, run, guess)

    if use_model:
        proposals = ask_model(seen, config)
        record["proposals"] = [p.suggested_sql for p in proposals if p.suggested_sql]
        indexes = [p for p in proposals if (a := logic.parse(p.suggested_sql)) and a.kind == "index"
                   and (a.schema, a.table) == ("lab", "t")]
        if not indexes:
            return record
        advice = canonical(indexes[0])
    else:
        advice = canonical(Advice("index", "lab.t(key)", "Index on key", "fixed suggestion for the experiment",
                                  case.suggestion))
    action = logic.parse(advice.suggested_sql)
    record["candidate"] = advice.suggested_sql
    record["estimate"] = round(planner_estimate(case, run, action), 4)

    with connect(DATABASE) as conn:
        number = add_advice(conn, advice)
    program("hybriddb_rehearser", watch_s=watch_s, guess=guess)
    suggested = number
    with connect(DATABASE) as conn:
        rehearsal = conn.execute("SELECT verdict, summary FROM hybriddb.rehearsals WHERE advice_id = %s "
                                 "ORDER BY id DESC LIMIT 1", (number,)).fetchone()
    record["verdict"], record["rehearsal"] = rehearsal["verdict"], rehearsal["summary"]
    verdict, tried = rehearsal["verdict"], action
    if verdict == "redundant":
        # The rehearser found a smaller index that does the job. That is the one a person would apply.
        with connect(DATABASE) as conn:
            winner = conn.execute("SELECT id, suggested_sql FROM hybriddb.open_advice "
                                  "WHERE verdict = 'verified' AND id <> %s LIMIT 1", (number,)).fetchone()
        if winner:
            verdict, number, tried = "verified", winner["id"], logic.parse(winner["suggested_sql"])
            record["tried_instead"] = winner["suggested_sql"]

    second = False
    if verdict == "verified":
        change = apply(case, run, number, watch_s)
        # If the smaller index did not help, a person would follow the applier's hint and try the other one.
        second = (change["status"] == "removed" and tried != action
                  and not change["reason"].startswith("not used once"))
        if second:
            record["first_live_reason"] = change["reason"]
            change = apply(case, run, suggested, watch_s)
        record["live"], record["live_reason"] = change["status"], change["reason"]

    record["truth"] = measure_truth(case, action, run)
    if tried != action:
        record["truth_tried"] = measure_truth(case, tried, run)
    if second:
        record["truth_full"] = record["truth"]        # watching ended on the suggested index itself
    # Last, as it starts the database again.
    if record["verdict"] == "verified":          # the suggestion itself was watched first, so that is the same test
        record["alone"], record["alone_reason"] = record["live"], record["live_reason"]
    else:
        change = live_alone(admin, case, run, advice, watch_s)
        record["alone"], record["alone_reason"] = change["status"], change["reason"]
    record["decisions"] = score.decisions(verdict, record["live"], record["alone"], record["estimate"])
    return record


def gap_study(admin, case: Case, run: int):
    """Only the truth, at several gaps: no rehearsal and no apply. Every other run takes the gaps backwards, so
    that a machine slowly changing speed does not look like the gap's doing."""
    build(admin, case, run)
    action = logic.parse(case.suggestion)
    for gap in (GAPS_MS if run % 2 else GAPS_MS[::-1]):
        say(f"    gap {gap} ms")
        yield {"study": "gap", "case": case.name, "run": run, "gap_ms": gap,
               "server": admin.execute("SHOW server_version").fetchone()["server_version"],
              "code": os.environ.get("HYBRIDDB_CODE", ""),
               "truth": measure_truth(case, action, run, gap / 1000)}


def main() -> int:
    parser = argparse.ArgumentParser(prog="hybriddb_lab")
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--case", action="append", choices=[c.name for c in CASES + GRID + SHAPES])
    parser.add_argument("--grid", action="store_true", help="run the grid of cases instead of the hard cases")
    parser.add_argument("--gaps", action="store_true",
                        help="measure what an index is worth at several gaps between statements")
    parser.add_argument("--guess", action="store_true",
                        help="rehearse with values taken from the table, not the ones the application sent")
    parser.add_argument("--ask-model", action="store_true", help="test the configured model's suggestions")
    parser.add_argument("--watch", type=int, default=10, help="seconds the applier watches, before and after")
    options = parser.parse_args()
    config = Config.from_env()
    if options.ask_model and not config.api_key:
        say("No LLM_API_KEY is set, so there is no model to ask.")
        return 2
    if options.case or options.gaps:
        cases = [c for c in CASES + GRID + SHAPES if c.name in (options.case or GAP_CASES)]
    else:
        cases = GRID if options.grid else CASES
    records = []
    with connect("postgres") as admin:
        if not admin.execute("SELECT pg_try_advisory_lock(hashtext('hybriddb_lab')) AS ok").fetchone()["ok"]:
            say("An experiment is already running.")
            return 1
        # The copies used for rehearsal share one folder, so no other rehearsal may run meanwhile.
        own = connect(config.database)
        if not own.execute("SELECT pg_try_advisory_lock(hashtext('hybriddb_rehearser')) AS ok").fetchone()["ok"]:
            say("A rehearsal or a change is running. Try again when it is done.")
            return 1
        logging = admin.execute(
            "SELECT current_setting('logging_collector') = 'on' AND current_setting('log_destination') "
            "~ 'jsonlog' AND current_setting('log_directory') = %s AS ok", (values.DIRECTORY,)).fetchone()["ok"]
        if not (logging or options.guess or options.gaps):
            say("Real values are not being logged. Run `make values-on` first, or add GUESS=1.")
            own.close()
            return 2
        try:
            for run in range(1, options.runs + 1):
                for case in cases:
                    say(f"run {run}/{options.runs}  {case.name}: {case.trap}")
                    try:
                        found = (gap_study(admin, case, run) if options.gaps
                                 else [one_run(admin, case, run, config, options.ask_model, options.watch,
                                               options.guess)])
                        for record in found:
                            records.append(record)
                            print(json.dumps(record), flush=True)
                    except (psycopg.Error, RuntimeError, OSError) as error:
                        # A failed run is a result too, and is written down.
                        records.append({"case": case.name, "run": run, "error": str(error)[:800]})
                        print(json.dumps(records[-1]), flush=True)
                        say(f"    failed: {error}")
        finally:
            drop_database(admin)
            admin.execute(sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(ROLE)))
            own.close()
    say("\n" + (score.gap_table(records) if options.gaps else score.summarize(records)))
    failed = sum("error" in r for r in records)
    if failed:
        say(f"{failed} run(s) failed; see the records.")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
