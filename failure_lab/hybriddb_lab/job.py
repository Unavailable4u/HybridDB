"""Run with `make job-probe`. Loads the Join Order Benchmark with primary keys only and times each of its 113
queries once, to learn what an experiment on it would cost. It tries no index and no check.

Records go to stdout, one JSON object a line; the summary goes to stderr."""
import argparse
import json
import os
import re
import shutil
import statistics
import sys
import time

import psycopg
from psycopg import sql

from .__main__ import connect, say

DATABASE = "hybriddb_job"
MARK = "HybridDB Join Order Benchmark database"
NOT_QUERIES = ("schema.sql", "fkindexes.sql")


def query_names(folder: str) -> list[str]:
    """1a, 1b ... 33c, in the benchmark's order."""
    names = [f[:-4] for f in os.listdir(folder) if f.endswith(".sql") and f not in NOT_QUERIES]
    return sorted(names, key=lambda n: (int(re.match(r"\d+", n).group()), n))


def read(folder: str, name: str) -> str:
    with open(os.path.join(folder, name), encoding="utf-8") as handle:
        return handle.read().strip().rstrip("; \n")


def note_on(admin, database: str) -> str | None:
    """The comment on a database, "" if it has none, None if there is no such database."""
    row = admin.execute("SELECT shobj_description(oid, 'pg_database') AS note FROM pg_database WHERE datname = %s",
                        (database,)).fetchone()
    return None if row is None else row["note"] or ""


def drop_database(admin, database: str = DATABASE) -> None:
    note = note_on(admin, database)
    if note is None:
        return
    if not note.startswith(MARK):
        raise RuntimeError(f"a database called {database} exists and was not made by this program")
    admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(database)))


def build(admin, folder: str, database: str = DATABASE) -> None:
    drop_database(admin, database)
    name = sql.Identifier(database)
    admin.execute(sql.SQL("CREATE DATABASE {}").format(name))
    admin.execute(sql.SQL("COMMENT ON DATABASE {} IS {}").format(name, sql.Literal(MARK)))
    admin.execute(sql.SQL("ALTER DATABASE {} SET log_min_duration_sample = -1").format(name))
    with connect(database) as conn:
        conn.execute(read(folder, "schema.sql"))
        tables = [r["tablename"] for r in conn.execute(
            "SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY tablename").fetchall()]
        for number, table in enumerate(tables, 1):
            say(f"loading {number}/{len(tables)}  {table}")
            statement = sql.SQL("COPY public.{} FROM STDIN (FORMAT csv)").format(sql.Identifier(table))
            with conn.cursor().copy(statement) as copy, open(os.path.join(folder, f"{table}.csv"), "rb") as rows:
                while chunk := rows.read(1 << 20):
                    copy.write(chunk)
        conn.execute("VACUUM ANALYZE")


def timed(conn, query: str) -> float | None:
    """Milliseconds for the second of two runs, so the first can fill the cache. None if it ran too long."""
    try:
        for _ in range(2):
            started = time.perf_counter()
            conn.execute(query).fetchall()
        return (time.perf_counter() - started) * 1000
    except psycopg.errors.QueryCanceled:
        return None


def machine() -> dict:
    with open("/proc/meminfo") as handle:
        memory = {line.split(":")[0]: int(line.split()[1]) for line in handle}
    return {"cores": os.cpu_count(), "memory_gb": round(memory["MemTotal"] / 1e6, 1),
            "disk_free_gb": round(shutil.disk_usage("/tmp").free / 1e9)}


def summary(records: list[dict], facts: dict, limit_s: int) -> str:
    done = [r for r in records if r["ms"] is not None]
    times = sorted(r["ms"] for r in done)
    first = [r for r in records if r["query"].endswith("a")]
    lines = [f"machine: {facts['cores']} cores, {facts['memory_gb']} GB memory, {facts['disk_free_gb']} GB free",
             f"database: {facts['database_gb']} GB",
             f"queries: {len(records)}, of which {len(records) - len(done)} ran longer than {limit_s} s"]
    if times:
        lines += [f"time of one pass over all that finished: {sum(times) / 1000:.0f} s",
                  f"one query: median {statistics.median(times):.0f} ms, "
                  f"nine in ten under {times[int(len(times) * 0.9)]:.0f} ms, slowest {times[-1]:.0f} ms",
                  f"one pass over the first query of each family ({len(first)}): "
                  f"{sum(r['ms'] or 0 for r in first) / 1000:.0f} s"]
        lines.append("slowest: " + ", ".join(
            f"{r['query']} {r['ms'] / 1000:.1f} s" for r in sorted(done, key=lambda r: -r["ms"])[:8]))
    return "\n".join(lines)


def main() -> None:
    args = argparse.ArgumentParser()
    args.add_argument("--data", default="/tmp/job")
    args.add_argument("--limit", type=int, default=120, help="seconds before a query is given up")
    options = args.parse_args()
    code = os.environ.get("HYBRIDDB_CODE", "")
    records = []
    with connect("postgres") as admin:
        server = admin.execute("SHOW server_version").fetchone()["server_version"]
        say(f"code {code or 'unknown'}; loading the Join Order Benchmark...")
        try:
            build(admin, options.data)
            names = query_names(options.data)
            with connect(DATABASE) as conn:
                conn.execute(sql.SQL("SET statement_timeout = {}").format(sql.Literal(f"{options.limit}s")))
                size = conn.execute("SELECT pg_database_size(current_database()) AS b").fetchone()["b"]
                facts = {**machine(), "database_gb": round(size / 1e9, 1)}
                for number, name in enumerate(names, 1):
                    ms = timed(conn, read(options.data, name + ".sql"))
                    say(f"query {number}/{len(names)}  {name}  "
                        + ("too long" if ms is None else f"{ms:.0f} ms"))
                    record = {"study": "job-probe", "query": name, "ms": None if ms is None else round(ms, 1),
                              "limit_s": options.limit, "server": server, "code": code, **facts}
                    records.append(record)
                    print(json.dumps(record), flush=True)
        finally:
            drop_database(admin)
    say("\n" + summary(records, facts, options.limit))


if __name__ == "__main__":
    sys.exit(main())
