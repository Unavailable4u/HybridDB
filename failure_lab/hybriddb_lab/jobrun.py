"""Run with `make job`. The Join Order Benchmark with primary keys only, and every candidate index in job_plan.json,
which was written before any check had run on this benchmark (see jobplan.py).

Each candidate goes through the same checks as the hard cases and TPC-H: the planner's estimate, the real
rehearser, the real applier, and the applier without a rehearsal. It takes many hours, can be stopped, and on
starting again skips what is already recorded. Records go to stdout, one JSON object a line."""
import argparse
import itertools
import json
import os
import statistics
import sys
import time

import psycopg
from psycopg import sql

from hybriddb_agent import collector
from hybriddb_agent.lifecycle import canonical
from hybriddb_agent.rules import Advice
from hybriddb_rehearser import logic, values

from . import job, score
from .jobplan import done_records
from .__main__ import PAUSE_S, ROLE, Traffic, add_advice, connect, pretend_rehearsal, program, say
from .tpch import reset

DATABASE = job.DATABASE
PLAN = os.path.join(os.path.dirname(os.path.abspath(__file__)), "job_plan.json")
GIVE_UP_S = 60          # a statement is stopped after this long, as the rehearser stops one in the copy
ROUNDS = 7              # paired rounds for the truth; one more goes first to warm the cache


def prepare(admin, folder: str) -> None:
    job.build(admin, folder)
    role = sql.Identifier(ROLE)
    if not admin.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (ROLE,)).fetchone():
        admin.execute(sql.SQL("CREATE ROLE {} LOGIN").format(role))
    with connect(DATABASE) as conn:
        conn.execute("CREATE EXTENSION hybriddb CASCADE")
        conn.execute(sql.SQL("GRANT SELECT ON ALL TABLES IN SCHEMA public TO {}").format(role))


def limit(conn, seconds: int = GIVE_UP_S) -> None:
    conn.execute(sql.SQL("SET statement_timeout = {}").format(sql.Literal(f"{seconds}s")))


def send(conn, query: str) -> bool:
    """False if it was stopped for taking too long."""
    try:
        conn.execute(query).fetchall()
        return True
    except psycopg.errors.QueryCanceled:
        return False


def observe(queries: list[str]) -> None:
    """A first snapshot, then each query once, with every statement logged."""
    with connect(DATABASE) as conn:
        reset(conn)
        first = collector.collect(conn)
        conn.execute("INSERT INTO hybriddb.snapshots (tables, indexes, statements) VALUES (%s, %s, %s)",
                     tuple(json.dumps(first[k], default=str) for k in ("tables", "indexes", "statements")))
    with connect(DATABASE) as app:
        app.execute("SET log_min_duration_sample = 0")
        app.execute("SET log_statement_sample_rate = 1")
        app.execute(sql.SQL("SET ROLE {}").format(sql.Identifier(ROLE)))
        limit(app)
        for query in queries:
            send(app, query)
    time.sleep(1)             # let the log be written and the counters arrive


def warm(queries: list[str]) -> None:
    """Copying the database for the rehearsal pushes much of it out of memory. An application that has been
    running has it back, so the watching does not start on a cold cache."""
    with connect(DATABASE, ROLE) as app:
        limit(app)
        for query in queries:
            send(app, query)


class PatientTraffic(Traffic):
    """An application that gives up on a statement after a while and goes on to the next."""

    cancelled = 0

    def send(self):
        try:
            with connect(self.database, ROLE) as app:
                limit(app)
                while not self.stop.is_set():
                    if not send(app, next(self.statements)):
                        self.cancelled += 1
                    time.sleep(PAUSE_S)
        except psycopg.Error as error:
            self.error = error


def watched_apply(queries: list[str], advice_id: int, watch_s: int) -> tuple[dict, int]:
    """The normal apply, while the application's traffic runs. A build the applier gave up on is a result too:
    its status is "failed"."""
    traffic = PatientTraffic(DATABASE, itertools.cycle(queries))
    refused = None
    with traffic:
        try:
            program("hybriddb_applier", "apply", str(advice_id), watch_s=watch_s, database=DATABASE)
        except RuntimeError as error:
            refused = error
    with connect(DATABASE) as conn:
        change = conn.execute("SELECT status, reason FROM hybriddb.changes ORDER BY id DESC LIMIT 1").fetchone()
    if change is None or (refused and change["status"] != "failed"):
        raise refused or RuntimeError("the applier recorded no change")
    return change, traffic.cancelled


def planner_estimate(action: logic.Action, batch: list[str]) -> float:
    with connect(DATABASE) as conn:
        def cost() -> float:
            return sum(conn.execute("EXPLAIN (FORMAT JSON) " + q).fetchone()["QUERY PLAN"][0]["Plan"]["Total Cost"]
                       for q in batch)
        without = cost()
        conn.execute(action.sql("lab_estimate"))
        with_index = cost()
        conn.execute("DROP INDEX public.lab_estimate")
    return with_index / without


def truth(conn, table: str, action: logic.Action, batch: dict[str, str]) -> dict:
    """The queries that use the column, with and without the index, in pairs taken one right after the other,
    sent with the application's gaps. A statement stopped for taking too long counts as that long, which is less
    than it really takes, and is not sent again on that side."""
    paced = {False: [], True: []}
    each = {False: {n: [] for n in batch}, True: {n: [] for n in batch}}
    given_up = {False: set(), True: set()}
    conn.execute("CHECKPOINT")      # so writing out what was just built does not fall inside some timings only
    for round_number in range(ROUNDS + 1):
        for indexed in ((False, True) if round_number % 2 else (True, False)):
            limit(conn, 0)
            if indexed:
                conn.execute(action.sql("lab_truth"))
            conn.execute(f"VACUUM ANALYZE {table}")
            limit(conn)
            total = 0.0
            for name, query in batch.items():
                ms = GIVE_UP_S * 1000.0
                if name not in given_up[indexed]:
                    time.sleep(PAUSE_S)
                    started = time.perf_counter()
                    if send(conn, query):
                        ms = (time.perf_counter() - started) * 1000
                    else:
                        given_up[indexed].add(name)
                total += ms
                if round_number:              # the first round only warms the cache
                    each[indexed][name].append(ms)
            if round_number:
                paced[indexed].append(total)
            limit(conn, 0)
            if indexed:
                conn.execute(f"DROP INDEX {action.schema}.lab_truth")
    return {"without_ms": round(statistics.median(paced[False]), 2),
            "with_ms": round(statistics.median(paced[True]), 2),
            "statements": len(batch), "rounds": ROUNDS,
            **score.compare(paced[False], paced[True]),
            "queries": {n: [round(statistics.median(each[side][n]), 2) for side in (False, True)] for n in batch},
            "given_up_without": sorted(given_up[False]), "given_up_with": sorted(given_up[True])}


def one_candidate(entry: dict, queries: dict[str, str], watch_s: int) -> dict:
    table, column = entry["table"], entry["column"]
    traffic = [queries[n] for n in entry["traffic"]]
    batch = {n: queries[n] for n in entry["queries"]}
    observe(traffic)
    advice = canonical(Advice("index", f"public.{table}({column})", f"Index on {column}", "a column queries use",
                              f"CREATE INDEX ON public.{table} ({column})"))
    action = logic.parse(advice.suggested_sql)
    record = {"study": "job", "case": f"{table}({column})", "run": 1, "queries": entry["queries"],
              "traffic": entry["traffic"], "counted_by_checks": entry["counted_by_checks"], "watch_s": watch_s,
              "candidate": advice.suggested_sql, "live": None,
              "estimate": round(planner_estimate(action, list(batch.values())), 4)}

    with connect(DATABASE) as conn:
        number = add_advice(conn, advice)
    program("hybriddb_rehearser", watch_s=watch_s, database=DATABASE)
    with connect(DATABASE) as conn:
        rehearsal = conn.execute("SELECT verdict, summary, detail FROM hybriddb.rehearsals WHERE advice_id = %s "
                                 "ORDER BY id DESC LIMIT 1", (number,)).fetchone()
        record["verdict"], record["rehearsal"] = rehearsal["verdict"], rehearsal["summary"]
        record["replayed"] = (rehearsal["detail"] or {}).get("queries", [])
        if record["verdict"] != "verified":      # the live check is tried on its own all the same
            pretend_rehearsal(conn, number, advice.suggested_sql)

    warm(traffic)
    change, record["stopped_in_traffic"] = watched_apply(traffic, number, watch_s)
    record["alone"], record["alone_reason"] = change["status"], change["reason"]
    if record["verdict"] == "verified":
        record["live"], record["live_reason"] = change["status"], change["reason"]

    with connect(DATABASE) as conn:
        reset(conn)
        record["truth"] = truth(conn, f"public.{table}", action, batch)
    record["decisions"] = score.decisions(record["verdict"], record["live"], record["alone"], record["estimate"])
    return record


def main() -> int:
    parser = argparse.ArgumentParser(prog="hybriddb_lab.jobrun")
    parser.add_argument("--data", default="/tmp/job", help="the folder made by `make job-data`")
    parser.add_argument("--done", help="the records of earlier runs; their candidates are not run again")
    parser.add_argument("--only", action="append", help="a candidate as table.column; repeat for more")
    parser.add_argument("--watch", type=int, help="override the plan's watch times, for trying the program only")
    options = parser.parse_args()
    with open(PLAN, encoding="utf-8") as handle:
        plan = json.load(handle)
    try:
        queries = {n: job.read(options.data, n + ".sql") for n in plan["workload"]}
    except OSError as error:
        say(f"The benchmark's files are not there ({error}). Run `make job-data` first.")
        return 2
    records = done_records(options.done)
    done = {r["case"] for r in records}
    waiting = [(i, e) for i, e in enumerate(plan["candidates"], 1) if f"{e['table']}({e['column']})" not in done]
    if options.only:
        waiting = [(i, e) for i, e in waiting if f"{e['table']}.{e['column']}" in options.only]
    total = len(plan["candidates"])
    say(f"{len(done)} of {total} candidates already recorded; {len(waiting)} to run now.")
    failed = 0
    with connect("postgres") as admin:
        logging = admin.execute(
            "SELECT current_setting('logging_collector') = 'on' AND current_setting('log_destination') "
            "~ 'jsonlog' AND current_setting('log_directory') = %s AS ok", (values.DIRECTORY,)).fetchone()["ok"]
        if not logging:
            say("Statements are not being logged. Run `make values-on` first.")
            return 2
        if not admin.execute("SELECT pg_try_advisory_lock(hashtext('hybriddb_lab')) AS ok").fetchone()["ok"]:
            say("An experiment is already running. `make job-stop` stops a job left running.")
            return 1
        server = admin.execute("SHOW server_version").fetchone()["server_version"]
        if waiting:
            try:
                say(f"code {os.environ.get('HYBRIDDB_CODE') or 'unknown'}; loading the Join Order Benchmark...")
                prepare(admin, options.data)
                started = time.monotonic()
                for position, entry in waiting:
                    watch_s = options.watch or entry["watch_s"]
                    say(f"candidate {position}/{total}  {entry['table']}({entry['column']})  watching "
                        f"2 x {watch_s} s  ({(time.monotonic() - started) / 60:.0f} min so far)")
                    try:
                        record = one_candidate(entry, queries, watch_s)
                    except (psycopg.Error, RuntimeError, OSError) as error:
                        record = {"study": "job", "case": f"{entry['table']}({entry['column']})", "run": 1,
                                  "error": str(error)[:800]}
                        failed += 1
                        say(f"    failed: {error}")
                    record.update(position=position, server=server, code=os.environ.get("HYBRIDDB_CODE", ""))
                    records.append(record)
                    print(json.dumps(record), flush=True)
            finally:
                job.drop_database(admin)
                admin.execute(sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(ROLE)))
    finished = [r for r in records if "truth" in r]
    say("\n" + score.summarize(finished))
    say(f"\n{len(finished)} of {total} candidates done.")
    if finished:
        helped = sum(r["truth"]["label"] == "helps" for r in finished)
        hurt = sum(r["truth"]["label"] == "hurts" for r in finished)
        say(f"{helped} helped, {hurt} hurt. Median share of the time with the index: "
            f"{statistics.median(r['truth']['ratio'] for r in finished):.2f}")
    if failed:
        say(f"{failed} candidate(s) failed; `make job` again retries them.")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
