"""Run with `make rehearse`. Nothing here changes the real database except the record of results."""
import os
import statistics
import subprocess
import sys
import time

import psycopg
from psycopg import sql
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from . import logic
from .clone import PORT, clone

SAMPLES = 20
ROUNDS = 3
WRITE_ROWS = 5000

QUERIES = """
SELECT s.query, s.calls, r.rolname
  FROM public.pg_stat_statements s
  JOIN pg_roles r ON r.oid = s.userid
 WHERE s.dbid = (SELECT oid FROM pg_database WHERE datname = current_database())
   AND s.query ~* '^\\s*select\\y'
   AND r.rolname <> 'hybriddb_agent'
 ORDER BY s.total_exec_time DESC
 LIMIT 200
"""


def connect(database: str, host: str, user: str | None = None, port: int = 5432):
    return psycopg.connect(dbname=database, host=host, port=port, user=user, autocommit=True,
                           row_factory=dict_row, client_encoding="utf8", prepare_threshold=None)


class Copy:
    """Connections into the copy, one per role."""

    def __init__(self, database: str, sockets: str):
        self.database, self.sockets, self.connections = database, sockets, {}

    def as_role(self, role: str):
        if role not in self.connections:
            conn = connect(self.database, self.sockets, user=role, port=PORT)
            conn.execute("SET plan_cache_mode = force_custom_plan")
            conn.execute("SET statement_timeout = '60s'")
            self.connections[role] = conn
        return self.connections[role]

    def close(self):
        for conn in self.connections.values():
            conn.close()


def table_info(conn, action: logic.Action) -> dict | None:
    return conn.execute(
        """SELECT c.oid, pg_get_userbyid(c.relowner) AS owner,
                  (SELECT array_agg(attname::text) FROM pg_attribute
                    WHERE attrelid = c.oid AND attnum > 0 AND NOT attisdropped) AS columns,
                  (SELECT array_agg(attname::text ORDER BY attnum) FROM pg_attribute a
                    WHERE attrelid = c.oid AND attnum > 0 AND NOT attisdropped
                      AND attidentity = '' AND attgenerated = ''
                      AND NOT EXISTS (SELECT 1 FROM pg_attrdef d WHERE d.adrelid = a.attrelid
                                       AND d.adnum = a.attnum
                                       AND pg_get_expr(d.adbin, d.adrelid) LIKE 'nextval(%%')) AS writable,
                  EXISTS (SELECT 1 FROM pg_trigger WHERE tgrelid = c.oid AND NOT tgisinternal) AS has_triggers
             FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = %s AND c.relname = %s AND c.relkind = 'r'""",
        (action.schema, action.table)).fetchone()


def replayable(copy: Copy, action: logic.Action, info: dict, statements: list[dict]) -> list[dict]:
    """The application's own queries on this table, with real values taken from the copy."""
    found = []
    table = sql.Identifier(action.schema, action.table)
    for statement in statements:
        columns = logic.bind_columns(statement["query"], action.schema, action.table)
        if columns is None or not set(columns) <= set(info["columns"]):
            continue
        try:
            conn = copy.as_role(statement["rolname"])
            rows = [()]
            if columns:
                wanted = sql.SQL(", ").join(sql.SQL("{} AS {}").format(sql.Identifier(c), sql.Identifier(f"p{i}"))
                                            for i, c in enumerate(columns))
                present = sql.SQL(" AND ").join(sql.SQL("{} IS NOT NULL").format(sql.Identifier(c))
                                                for c in set(columns))
                conn.execute("SELECT setseed(0.42)")
                sample = conn.execute(sql.SQL("SELECT {} FROM {} WHERE {} ORDER BY random() LIMIT {}").format(
                    wanted, table, present, sql.Literal(SAMPLES))).fetchall()
                rows = [tuple(r[f"p{i}"] for i in range(len(columns))) for r in sample]
            if rows:
                found.append({**statement, "rows": rows})
        except psycopg.Error:
            continue          # a role that cannot log in or cannot read the table
        if len(found) == 5:
            break
    return found


def run_times(copy: Copy, query: dict) -> float:
    """Median execution time of one query, in milliseconds. Read-only."""
    conn = copy.as_role(query["rolname"])
    times = []
    with conn.transaction():
        conn.execute("SET TRANSACTION READ ONLY")
        conn.execute("PREPARE hybriddb_try AS " + query["query"].rstrip("; \n"))
        for round_number in range(ROUNDS + 1):
            for row in query["rows"]:
                call = sql.SQL("EXPLAIN (ANALYZE, FORMAT JSON) EXECUTE hybriddb_try")
                if row:
                    call += sql.SQL("({})").format(sql.SQL(", ").join(map(sql.Literal, row)))
                plan = conn.execute(call).fetchone()["QUERY PLAN"]
                if round_number:          # the first round only warms the cache
                    times.append(plan[0]["Execution Time"])
        conn.execute("DEALLOCATE hybriddb_try")
    return statistics.median(times)


def write_time(copy: Copy, action: logic.Action, info: dict) -> float | None:
    """Time to insert copies of existing rows, then roll back. None if it cannot be measured safely."""
    if info["has_triggers"] or not info["writable"]:
        return None
    columns = sql.SQL(", ").join(map(sql.Identifier, info["writable"]))
    statement = sql.SQL("INSERT INTO {t} ({c}) SELECT {c} FROM {t} LIMIT {n}").format(
        t=sql.Identifier(action.schema, action.table), c=columns, n=sql.Literal(WRITE_ROWS))
    times = []
    try:
        conn = copy.as_role(info["owner"])
        admin = copy.as_role("postgres")
        for _ in range(ROUNDS):
            # Clear what the last rolled-back insert left behind, so every timing starts the same way.
            admin.execute(sql.SQL("VACUUM {}").format(sql.Identifier(action.schema, action.table)))
            with conn.transaction(force_rollback=True):
                started = time.perf_counter()
                conn.execute(statement)
                times.append((time.perf_counter() - started) * 1000)
    except psycopg.Error:
        return None
    return statistics.median(times)


def try_action(copy: Copy, action: logic.Action, number: int, statements: list[dict]) -> dict:
    owner_info = table_info(copy.as_role("postgres"), action)
    if owner_info is None:
        return {"verdict": "not_tested", "summary": "the table was not found", "ratio": 1.0, "detail": {}}
    queries = replayable(copy, action, owner_info, statements)
    if not queries:
        return {"verdict": "not_tested", "summary": "no recorded query on this table can be replayed",
                "ratio": 1.0, "detail": {}}

    admin = copy.as_role("postgres")
    before = [run_times(copy, q) for q in queries]
    index_name = f"hybriddb_try_{number}"
    admin.execute(action.sql(index_name))
    after = [run_times(copy, q) for q in queries]
    if action.kind == "index":
        admin.execute(sql.SQL("DROP INDEX {}").format(sql.Identifier(action.schema, index_name)))
    calls = [q["calls"] for q in queries]
    detail = {"queries": [{"query": q["query"][:300], "calls": q["calls"], "before_ms": b, "after_ms": a}
                          for q, b, a in zip(queries, before, after)]}
    verdict, summary, ratio = logic.judge(before, after, calls)
    after_ms = sum(t * c for t, c in zip(after, calls)) / sum(calls)
    return {"verdict": verdict, "summary": summary, "ratio": ratio, "after_ms": after_ms, "detail": detail}


def add_write_cost(copy: Copy, item: dict, number: int) -> None:
    """Runs after every read timing, because it vacuums the tables and so changes how reads behave."""
    action = item["action"]
    info = table_info(copy.as_role("postgres"), action)
    admin = copy.as_role("postgres")
    index_name = f"hybriddb_write_{number}"
    admin.execute(action.sql(index_name))
    with_index = write_time(copy, action, info)
    admin.execute(sql.SQL("DROP INDEX {}").format(sql.Identifier(action.schema, index_name)))
    without = write_time(copy, action, info)
    if with_index and without:
        item["detail"]["write_ms"] = {"rows": WRITE_ROWS, "without": without, "with": with_index}
        item["summary"] += f"; inserts {(with_index / without - 1) * 100:+.0f}%"
    else:
        item["summary"] += "; insert cost not measured"


def record(primary, result: dict) -> None:
    primary.execute(
        """INSERT INTO hybriddb.rehearsals (advice_id, sql, verdict, summary, detail)
           VALUES (%s, %s, %s, %s, %s)""",
        (result["advice_id"], result["sql"], result["verdict"], result["summary"], Jsonb(result["detail"])))
    print(f"advice {result['advice_id']:>3}  {result['verdict']:<10}  {result['summary']}")


def main() -> int:
    database = os.environ.get("HYBRIDDB_DATABASE") or os.environ.get("POSTGRES_DB") or "hybriddb"
    with connect(database, "/var/run/postgresql") as primary:
        advice = primary.execute(
            "SELECT id, suggested_sql FROM hybriddb.advice WHERE status = 'open' AND suggested_sql IS NOT NULL "
            "ORDER BY id").fetchall()
        if not advice:
            print("No open advice with a statement to try.")
            return 0
        results, todo = [], []
        for row in advice:
            base = {"advice_id": row["id"], "sql": row["suggested_sql"], "ratio": 1.0, "detail": {}}
            action = logic.parse(row["suggested_sql"])
            if action is None:
                results.append({**base, "action": None, "verdict": "not_tested",
                                "summary": "not an action the rehearser is allowed to run"})
            else:
                todo.append({**base, "action": action})

        if todo:
            statements = primary.execute(QUERIES).fetchall()
            size = primary.execute("SELECT sum(pg_database_size(oid))::bigint AS n FROM pg_database").fetchone()["n"]
            if primary.execute("SELECT count(*) AS n FROM pg_tablespace "
                               "WHERE spcname NOT IN ('pg_default', 'pg_global')").fetchone()["n"]:
                print("Rehearsal does not support extra tablespaces yet.", file=sys.stderr)
                return 1
            print(f"Copying the database ({size >> 20} MB)...", flush=True)
            # ANALYZE goes last: it changes planner statistics and cannot be undone in the copy.
            todo.sort(key=lambda item: item["action"].kind == "analyze")
            with clone(size) as sockets:
                copy = Copy(database, sockets)
                try:
                    for number, item in enumerate(todo):
                        try:
                            item.update(try_action(copy, item["action"], number, statements))
                        except psycopg.Error as error:
                            item.update(verdict="not_tested", summary=f"failed in the copy: {error}"[:300])
                            copy.close()
                            copy.connections.clear()
                        results.append(item)
                    for number, item in enumerate(todo):
                        if item["action"].kind == "index" and "after_ms" in item:
                            try:
                                add_write_cost(copy, item, number)
                            except psycopg.Error:
                                item["summary"] += "; insert cost not measured"
                finally:
                    copy.close()

        logic.drop_redundant([r for r in results if r["action"] is not None])
        for result in sorted(results, key=lambda r: r["advice_id"]):
            record(primary, result)
        primary.execute("INSERT INTO hybriddb.events (kind, detail) VALUES ('rehearsed', %s)",
                        (Jsonb({str(r["advice_id"]): r["verdict"] for r in results}),))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (psycopg.Error, OSError, RuntimeError, subprocess.CalledProcessError) as error:
        print(f"rehearsal failed: {error}", file=sys.stderr)
        sys.exit(1)
