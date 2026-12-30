"""Run with `make tpch`. TPC-H's tables and queries, and one candidate index for every column a query searches by.

Each candidate goes through the same checks as the hard cases: the planner's estimate, the real rehearser, the real
applier, and the applier without a rehearsal. Records go to stdout, one JSON object a line."""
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

from . import score
from .__main__ import (PAUSE_S, ROLE, add_advice, connect, paired, pretend_rehearsal, program, say,
                       watched_apply)

DATABASE = "hybriddb_tpch"
MARK = "HybridDB TPC-H database"
LEFT_OUT = (17, 20)         # without extra indexes they take about 100 times as long as the others
SCHEMA = {
    "region": "r_regionkey int PRIMARY KEY, r_name char(25) NOT NULL, r_comment varchar(152)",
    "nation": "n_nationkey int PRIMARY KEY, n_name char(25) NOT NULL, n_regionkey int NOT NULL, "
              "n_comment varchar(152)",
    "part": "p_partkey int PRIMARY KEY, p_name varchar(55) NOT NULL, p_mfgr char(25) NOT NULL, "
            "p_brand char(10) NOT NULL, p_type varchar(25) NOT NULL, p_size int NOT NULL, "
            "p_container char(10) NOT NULL, p_retailprice numeric(15,2) NOT NULL, p_comment varchar(23) NOT NULL",
    "supplier": "s_suppkey int PRIMARY KEY, s_name char(25) NOT NULL, s_address varchar(40) NOT NULL, "
                "s_nationkey int NOT NULL, s_phone char(15) NOT NULL, s_acctbal numeric(15,2) NOT NULL, "
                "s_comment varchar(101) NOT NULL",
    "partsupp": "ps_partkey int NOT NULL, ps_suppkey int NOT NULL, ps_availqty int NOT NULL, "
                "ps_supplycost numeric(15,2) NOT NULL, ps_comment varchar(199) NOT NULL, "
                "PRIMARY KEY (ps_partkey, ps_suppkey)",
    "customer": "c_custkey int PRIMARY KEY, c_name varchar(25) NOT NULL, c_address varchar(40) NOT NULL, "
                "c_nationkey int NOT NULL, c_phone char(15) NOT NULL, c_acctbal numeric(15,2) NOT NULL, "
                "c_mktsegment char(10) NOT NULL, c_comment varchar(117) NOT NULL",
    "orders": "o_orderkey int PRIMARY KEY, o_custkey int NOT NULL, o_orderstatus char(1) NOT NULL, "
              "o_totalprice numeric(15,2) NOT NULL, o_orderdate date NOT NULL, o_orderpriority char(15) NOT NULL, "
              "o_clerk char(15) NOT NULL, o_shippriority int NOT NULL, o_comment varchar(79) NOT NULL",
    "lineitem": "l_orderkey int NOT NULL, l_partkey int NOT NULL, l_suppkey int NOT NULL, l_linenumber int NOT NULL, "
                "l_quantity numeric(15,2) NOT NULL, l_extendedprice numeric(15,2) NOT NULL, "
                "l_discount numeric(15,2) NOT NULL, l_tax numeric(15,2) NOT NULL, l_returnflag char(1) NOT NULL, "
                "l_linestatus char(1) NOT NULL, l_shipdate date NOT NULL, l_commitdate date NOT NULL, "
                "l_receiptdate date NOT NULL, l_shipinstruct char(25) NOT NULL, l_shipmode char(10) NOT NULL, "
                "l_comment varchar(44) NOT NULL, PRIMARY KEY (l_orderkey, l_linenumber)",
}


def read_queries(folder: str) -> dict[int, str]:
    queries = {}
    for number in range(1, 23):
        if number not in LEFT_OUT:
            with open(os.path.join(folder, f"q{number:02d}.sql"), encoding="utf-8") as handle:
                queries[number] = handle.read().strip().rstrip("; \n")
    return queries


def searching(queries: dict[int, str], table: str, column: str) -> list[int]:
    """The queries that could use an index beginning with this column."""
    return [n for n, q in queries.items() if logic.reads_table(q, "public", table) and logic.looks_up(q, column)]


def candidate_columns(columns: list[tuple[str, str]], indexed: set[tuple[str, str]],
                      queries: dict[int, str]) -> list[tuple[str, str]]:
    """Every column some query searches by, unless an index already begins with it. No choosing by hand."""
    return [(t, c) for t, c in columns if (t, c) not in indexed and searching(queries, t, c)]


def drop_database(admin) -> None:
    row = admin.execute("SELECT shobj_description(oid, 'pg_database') AS note FROM pg_database WHERE datname = %s",
                        (DATABASE,)).fetchone()
    if row is None:
        return
    if row["note"] != MARK:
        raise RuntimeError(f"a database called {DATABASE} exists and was not made by this program")
    admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(DATABASE)))


def build(admin, folder: str) -> None:
    drop_database(admin)
    name, role = sql.Identifier(DATABASE), sql.Identifier(ROLE)
    admin.execute(sql.SQL("CREATE DATABASE {}").format(name))
    admin.execute(sql.SQL("COMMENT ON DATABASE {} IS {}").format(name, sql.Literal(MARK)))
    if not admin.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (ROLE,)).fetchone():
        admin.execute(sql.SQL("CREATE ROLE {} LOGIN").format(role))
    with connect(DATABASE) as conn:
        conn.execute(sql.SQL("ALTER DATABASE {} SET log_min_duration_sample = -1").format(name))
        conn.execute("CREATE EXTENSION hybriddb CASCADE")
        for table, columns in SCHEMA.items():
            conn.execute(f"CREATE TABLE public.{table} ({columns})")
            with conn.cursor().copy(f"COPY public.{table} FROM STDIN (FORMAT csv, DELIMITER '|')") as copy:
                with open(os.path.join(folder, f"{table}.tbl"), encoding="utf-8") as rows:
                    for line in rows:
                        copy.write(line.rstrip("\n").removesuffix("|") + "\n")
        conn.execute("VACUUM ANALYZE")
        conn.execute(sql.SQL("GRANT SELECT ON ALL TABLES IN SCHEMA public TO {}").format(role))


def reset(conn) -> None:
    """Back to the start between candidates: no extra index, and nothing remembered about the last one."""
    for row in conn.execute("SELECT indexrelid::regclass::text AS name FROM pg_index i JOIN pg_class c "
                            "ON c.oid = i.indrelid WHERE c.relnamespace = 'public'::regnamespace "
                            "AND NOT i.indisprimary").fetchall():
        conn.execute(f"DROP INDEX {row['name']}")
    for table in ("changes", "rehearsals", "advice", "snapshots"):
        conn.execute(f"DELETE FROM hybriddb.{table}")
    conn.execute("SELECT pg_stat_statements_reset()")


def observe(queries: dict[int, str]) -> None:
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
        for query in queries.values():
            app.execute(query)
    time.sleep(1)             # let the log be written and the counters arrive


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


def one_candidate(table: str, column: str, run: int, queries: dict[int, str], watch_s: int) -> dict:
    numbers = searching(queries, table, column)
    batch = [queries[n] for n in numbers]
    observe(queries)
    advice = canonical(Advice("index", f"public.{table}({column})", f"Index on {column}", "a searched column",
                              f"CREATE INDEX ON public.{table} ({column})"))
    action = logic.parse(advice.suggested_sql)
    record = {"study": "tpch", "case": f"{table}({column})", "run": run, "queries": numbers, "watch_s": watch_s,
              "candidate": advice.suggested_sql, "live": None,
              "estimate": round(planner_estimate(action, batch), 4)}

    with connect(DATABASE) as conn:
        number = add_advice(conn, advice)
    program("hybriddb_rehearser", watch_s=watch_s, database=DATABASE)
    with connect(DATABASE) as conn:
        rehearsal = conn.execute("SELECT verdict, summary FROM hybriddb.rehearsals WHERE advice_id = %s "
                                 "ORDER BY id DESC LIMIT 1", (number,)).fetchone()
        record["verdict"], record["rehearsal"] = rehearsal["verdict"], rehearsal["summary"]
        if record["verdict"] != "verified":      # the live check is tried on its own all the same
            pretend_rehearsal(conn, number, advice.suggested_sql)

    # The application goes on sending every query that reads this table.
    traffic = [q for q in queries.values() if logic.reads_table(q, "public", table)]
    change = watched_apply(DATABASE, itertools.cycle(traffic), number, watch_s)
    record["alone"], record["alone_reason"] = change["status"], change["reason"]
    if record["verdict"] == "verified":
        record["live"], record["live_reason"] = change["status"], change["reason"]

    with connect(DATABASE) as conn:
        reset(conn)
        record["truth"] = paired(conn, f"public.{table}", action, batch, PAUSE_S)
    record["truth"]["queries"] = dict(zip(numbers, record["truth"].pop("per_statement")))
    record["decisions"] = score.decisions(record["verdict"], record["live"], record["alone"], record["estimate"])
    return record


def main() -> int:
    parser = argparse.ArgumentParser(prog="hybriddb_lab.tpch")
    parser.add_argument("--data", default="/tmp/tpch", help="the folder made by `make tpch-data`")
    parser.add_argument("--runs", type=int, default=1)
    parser.add_argument("--only", action="append", help="a candidate as table.column; repeat for more")
    parser.add_argument("--watch", type=int, default=120, help="seconds the applier watches, before and after")
    options = parser.parse_args()
    try:
        queries = read_queries(options.data)
        with open(os.path.join(options.data, "scale"), encoding="utf-8") as handle:
            scale = handle.read().strip()
    except OSError as error:
        say(f"The TPC-H data is not there ({error}). Run `make tpch-data` first.")
        return 2
    records = []
    with connect("postgres") as admin:
        logging = admin.execute(
            "SELECT current_setting('logging_collector') = 'on' AND current_setting('log_destination') "
            "~ 'jsonlog' AND current_setting('log_directory') = %s AS ok", (values.DIRECTORY,)).fetchone()["ok"]
        if not logging:
            say("Statements are not being logged. Run `make values-on` first.")
            return 2
        if not admin.execute("SELECT pg_try_advisory_lock(hashtext('hybriddb_lab')) AS ok").fetchone()["ok"]:
            say("An experiment is already running.")
            return 1
        server = admin.execute("SHOW server_version").fetchone()["server_version"]
        try:
            say(f"loading TPC-H at scale {scale}...")
            build(admin, options.data)
            with connect(DATABASE) as conn:
                columns = [(r["table"], r["column"]) for r in conn.execute(
                    "SELECT c.relname AS table, a.attname AS column FROM pg_attribute a "
                    "JOIN pg_class c ON c.oid = a.attrelid WHERE c.relnamespace = 'public'::regnamespace "
                    "AND c.relkind = 'r' AND a.attnum > 0 AND NOT a.attisdropped "
                    "ORDER BY c.relname, a.attnum").fetchall()]
                indexed = {(r["table"], r["column"]) for r in conn.execute(
                    "SELECT c.relname AS table, a.attname AS column FROM pg_index i "
                    "JOIN pg_class c ON c.oid = i.indrelid "
                    "JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum = i.indkey[0] "
                    "WHERE c.relnamespace = 'public'::regnamespace").fetchall()}
            candidates = candidate_columns(columns, indexed, queries)
            if options.only:
                candidates = [(t, c) for t, c in candidates if f"{t}.{c}" in options.only]
            for run in range(1, options.runs + 1):
                started = time.monotonic()
                for position, (table, column) in enumerate(candidates, 1):
                    say(f"run {run}/{options.runs}  candidate {position}/{len(candidates)}  {table}({column})  "
                        f"{(time.monotonic() - started) / 60:.0f} min so far")
                    try:
                        record = one_candidate(table, column, run, queries, options.watch)
                    except (psycopg.Error, RuntimeError, OSError) as error:
                        record = {"study": "tpch", "case": f"{table}({column})", "run": run,
                                  "error": str(error)[:800]}
                        say(f"    failed: {error}")
                    record.update(server=server, scale=scale)
                    records.append(record)
                    print(json.dumps(record), flush=True)
        finally:
            drop_database(admin)
            admin.execute(sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(ROLE)))
    say("\n" + score.summarize(records))
    done = [r for r in records if "truth" in r]
    if done:
        helped = sum(r["truth"]["label"] == "helps" for r in done)
        say(f"\n{helped} of {len(done)} candidates helped. Median share of the time with the index: "
            f"{statistics.median(r['truth']['ratio'] for r in done):.2f}")
    failed = sum("error" in r for r in records)
    if failed:
        say(f"{failed} candidate(s) failed; see the records.")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
