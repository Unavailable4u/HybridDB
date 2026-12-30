"""Run with `make rehearse`. Nothing here changes the real database except the record of results."""
import os
import statistics
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone

import psycopg
from psycopg import sql
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from . import logic, values
from .clone import PORT, clone, remove_leftovers

SAMPLES = 20
ROUNDS = 3
WRITE_ROUNDS = 5
WRITE_ROWS = 5000

QUERIES = """
SELECT s.queryid::text AS id, s.query, s.calls, r.rolname
  FROM public.pg_stat_statements s
  JOIN pg_roles r ON r.oid = s.userid
 WHERE s.dbid = (SELECT oid FROM pg_database WHERE datname = current_database())
   AND s.query ~* '^\\s*(select|with)\\y'
   AND s.query !~* '\\y(insert|update|delete|merge)\\y|\\yfor\\s+(share|key\\s+share|no\\s+key)\\y'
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


def explain(conn, statement: str, row: tuple, analyze: bool):
    """EXPLAIN of one call: a statement as sent, or one with $1, $2... and the values for them."""
    how = "EXPLAIN (ANALYZE, FORMAT JSON) " if analyze else "EXPLAIN (FORMAT JSON) "
    if not row:
        return conn.execute(how + statement).fetchone()
    conn.execute("PREPARE hybriddb_try AS " + statement.rstrip("; \n"))
    call = sql.SQL(how + "EXECUTE hybriddb_try({})").format(sql.SQL(", ").join(map(sql.Literal, row)))
    plan = conn.execute(call).fetchone()
    conn.execute("DEALLOCATE hybriddb_try")
    return plan


def runs(conn, statement: str, row: tuple) -> bool:
    """Whether a call can be run again here. Planning it runs nothing."""
    try:
        explain(conn, statement, row, analyze=False)
        return True
    except psycopg.Error:
        conn.execute("DEALLOCATE ALL")
        return False


def guess(conn, table: sql.Identifier, columns: list[str]) -> tuple[list, list]:
    """Two samples of values from the table, for a query whose real ones are not known."""
    if not columns:
        return [()], [()]
    wanted = sql.SQL(", ").join(sql.SQL("{} AS {}").format(sql.Identifier(c), sql.Identifier(f"p{i}"))
                                for i, c in enumerate(columns))
    present = sql.SQL(" AND ").join(sql.SQL("{} IS NOT NULL").format(sql.Identifier(c)) for c in set(columns))
    def values(statement: str) -> list:
        sample = conn.execute(sql.SQL(statement).format(wanted, table, present, sql.Literal(SAMPLES))).fetchall()
        return [tuple(r[f"p{i}"] for i in range(len(columns))) for r in sample]
    conn.execute("SELECT setseed(0.42)")
    rows = values("SELECT {} FROM {} WHERE {} ORDER BY random() LIMIT {}")
    # Picking rows favours common values. Picking from distinct values finds the rare ones too.
    return rows, values("SELECT * FROM (SELECT DISTINCT {} FROM {} WHERE {}) d ORDER BY random() LIMIT {}")


def replayable(copy: Copy, action: logic.Action, info: dict, statements: list[dict], real: dict) -> list[dict]:
    """The application's own queries on this table, each with the calls to run: the ones it really sent where
    a sample of them was logged, and otherwise the recorded query with values taken from the table."""
    found = []
    table = sql.Identifier(action.schema, action.table)
    if action.kind == "index":      # those that could use the index go first, as only a few are replayed
        statements = sorted(statements, key=lambda s: not logic.looks_up(s["query"], action.key_names[0]))
    for statement in statements:
        if not logic.reads_table(statement["query"], action.schema, action.table):
            continue
        # Guessing values needs to know which column each one belongs to.
        columns = logic.bind_columns(statement["query"], action.schema, action.table)
        guessable = columns is not None and set(columns) <= set(info["columns"])
        calls = real.get(statement["id"], [])
        if guessable and sum(n for _, _, n in calls) < values.MIN_VALUES:
            calls = []
        try:
            conn = copy.as_role(statement["rolname"])
            if calls and runs(conn, calls[0][0], calls[0][1]):     # any SELECT can be run again as it was sent
                found.append({**statement, "rows": calls, "spread": calls, "real": True})
            elif guessable:
                rows, spread = guess(conn, table, columns)
                if rows:
                    found.append({**statement, "real": False,
                                  "rows": [(statement["query"], row, 1) for row in rows],
                                  "spread": [(statement["query"], row, 1) for row in spread]})
        except psycopg.Error:
            continue          # a role that cannot log in or cannot read the table
        if len(found) == 5:
            break
    return found


def run_times(copy: Copy, query: dict, calls: list) -> float:
    """Execution time of one query over the calls given, in milliseconds. Read-only."""
    conn = copy.as_role(query["rolname"])
    times = [[] for _ in calls]
    with conn.transaction():
        conn.execute("SET TRANSACTION READ ONLY")
        for round_number in range(ROUNDS + 1):
            for number, (statement, row, _) in enumerate(calls):
                plan = explain(conn, statement, row, analyze=True)["QUERY PLAN"]
                if round_number:          # the first round only warms the cache
                    times[number].append(plan[0]["Execution Time"])
    return logic.per_call(times, query["real"], [n for _, _, n in calls])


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
        for _ in range(WRITE_ROUNDS):
            # Clear what the last rolled-back insert left behind, so every timing starts the same way.
            admin.execute(sql.SQL("VACUUM {}").format(sql.Identifier(action.schema, action.table)))
            with conn.transaction(force_rollback=True):
                started = time.perf_counter()
                conn.execute(statement)
                times.append((time.perf_counter() - started) * 1000)
    except psycopg.Error:
        return None
    return statistics.median(times)


def uses(copy: Copy, query: dict, calls: list, index: str) -> bool:
    """Whether the plan of any of the calls reads the index."""
    conn = copy.as_role(query["rolname"])
    return any(logic.plan_uses(explain(conn, statement, row, analyze=False)["QUERY PLAN"][0]["Plan"], index)
               for statement, row, _ in calls)


def try_action(copy: Copy, action: logic.Action, number: int, statements: list[dict],
               real: dict) -> dict:
    owner_info = table_info(copy.as_role("postgres"), action)
    if owner_info is None:
        return {"verdict": "not_tested", "summary": "the table was not found", "ratio": 1.0, "detail": {}}
    queries = replayable(copy, action, owner_info, statements, real)
    if not queries:
        return {"verdict": "not_tested", "summary": "no recorded query on this table can be replayed",
                "ratio": 1.0, "detail": {}}

    admin = copy.as_role("postgres")
    # Guessed values are tried in two samples. Where every query has real ones, there is only one thing to try.
    kinds = ("rows",) if all(q["real"] for q in queries) else ("rows", "spread")
    def timings() -> dict:
        return {kind: [run_times(copy, q, q[kind]) for q in queries] for kind in kinds}

    before = timings()
    index_name = f"hybriddb_try_{number}"
    admin.execute(action.sql(index_name))
    after = timings()
    used = {kind: None for kind in kinds}
    if action.kind == "index":
        used = {kind: [uses(copy, q, q[kind], index_name) for q in queries] for kind in kinds}
        # With the index, with it again, then without it again: a machine that gets faster or slower meanwhile
        # then weighs on both sides alike. ANALYZE cannot be taken back, so it is measured once each way.
        again = timings()
        after = {kind: logic.average(after[kind], again[kind]) for kind in kinds}
        admin.execute(sql.SQL("DROP INDEX {}").format(sql.Identifier(action.schema, index_name)))
        again = timings()
        before = {kind: logic.average(before[kind], again[kind]) for kind in kinds}
    calls = [q["calls"] for q in queries]
    # A query that neither searches by the column nor uses the index only says whether something got slower.
    texts = [q["query"] for q in queries]
    marks = {k: logic.counted(action, texts, used[k]) for k in kinds}
    judged = [logic.judge(before[k], after[k], calls, marks[k], used[k]) for k in kinds]
    kind, verdict, summary, ratio = logic.combine(judged[0], judged[-1])
    before, after, marks, used = before[kind], after[kind], marks[kind], used[kind]
    used_or_all = used if used is not None else [True] * len(queries)
    with_real = sum(q["real"] for q in queries)
    source = ("real values" if with_real == len(queries) else
              "guessed values" if not with_real else "real and guessed values")
    summary += f"; {source}"
    if not all(marks):
        summary += f"; gain of {sum(marks)} of {len(marks)} replayed queries, the ones on this column"
    detail = {"values": kind, "source": source,
              "queries": [{"query": q["query"][:300], "calls": q["calls"], "before_ms": b, "after_ms": a,
                           "counted": m, "used": u}
                          for q, b, a, m, u in zip(queries, before, after, marks, used_or_all)]}
    after_ms = sum(a * c for a, c, m in zip(after, calls, marks) if m) / sum(c for c, m in zip(calls, marks) if m)
    return {"verdict": verdict, "summary": summary, "ratio": ratio, "after_ms": after_ms, "detail": detail,
            "replayed": [{"id": q["id"], "calls": q["calls"], "saved_ms": b - a}
                         for q, b, a, u in zip(queries, before, after, used_or_all) if u]}


def recent_traffic(primary, hours: int) -> dict:
    """Growth of the counters since the agent's earliest usable snapshot in the window."""
    snapshot = primary.execute(
        """SELECT taken_at, tables, statements FROM hybriddb.snapshots
            WHERE taken_at >= now() - make_interval(hours => %s) AND tables -> 0 ? 'relid'
            ORDER BY taken_at LIMIT 1""",
        (hours,)).fetchone()
    if snapshot is None:           # nothing to compare with, so nothing is known about recent traffic
        return {"hours": hours, "since": datetime.now(timezone.utc) - timedelta(hours=hours),
                "written": {}, "calls": {}}
    live = primary.execute(
        "SELECT relid::bigint AS relid, schemaname AS schema, relname AS name, n_tup_ins + n_tup_upd AS written "
        "FROM pg_stat_user_tables").fetchall()
    # Matched by relid, not name: a table that was dropped and created again starts from zero.
    earlier = {t["relid"]: t["n_tup_ins"] + t["n_tup_upd"] for t in snapshot["tables"]}
    return {
        "hours": hours,
        "since": snapshot["taken_at"],
        "written": {(t["schema"], t["name"]): logic.since(t["written"], earlier.get(t["relid"])) for t in live},
        "calls": {q["id"]: q["calls"] for q in snapshot["statements"]},
    }


def add_write_cost(copy: Copy, item: dict, number: int, traffic: dict) -> None:
    """Runs after every read timing, because it vacuums the tables and so changes how reads behave."""
    action = item["action"]
    info = table_info(copy.as_role("postgres"), action)
    admin = copy.as_role("postgres")
    index_name = f"hybriddb_write_{number}"
    admin.execute(action.sql(index_name))
    with_index = write_time(copy, action, info)
    admin.execute(sql.SQL("DROP INDEX {}").format(sql.Identifier(action.schema, index_name)))
    without = write_time(copy, action, info)
    if not (with_index and without):
        item["summary"] += "; insert cost not measured"
        return
    item["summary"] += f"; inserts {(with_index / without - 1) * 100:+.0f}%"
    written = traffic["written"].get((action.schema, action.table))
    calls = [logic.since(q["calls"], traffic["calls"].get(q["id"])) for q in item["replayed"]]
    item["detail"]["write_ms"] = {"rows": WRITE_ROWS, "without": without, "with": with_index}
    if written is None or not sum(calls):
        item["summary"] += f"; no traffic to weigh in the last {traffic['hours']} h"
        return
    saved = sum(c * q["saved_ms"] for c, q in zip(calls, item["replayed"]))
    added = written * max(with_index - without, 0) / WRITE_ROWS
    worth_it, text = logic.weigh_writes(saved, added)
    item["detail"]["window"] = {"hours": traffic["hours"], "rows_written": written, "read_calls": sum(calls),
                                "saved_ms": saved, "added_ms": added}
    item["summary"] += f"; last {traffic['hours']} h: {text}"
    if item["verdict"] == "verified" and not worth_it:
        item["verdict"] = "rejected"
        item["summary"] = "costs more on writes than it saves. " + item["summary"]


def smaller_candidates(todo: list[dict]) -> list[dict]:
    seen = {(i["action"].schema, i["action"].table, i["action"].columns, i["action"].include) for i in todo}
    extra = []
    for item in todo:
        for action in logic.smaller_versions(item["action"]):
            key = (action.schema, action.table, action.columns, action.include)
            if key not in seen:
                seen.add(key)
                extra.append({"advice_id": None, "parent": item["advice_id"], "action": action,
                              "sql": action.sql("x"), "ratio": 1.0, "detail": {}})
    return extra


def save_smaller(primary, item: dict) -> None:
    """A smaller version that passed becomes a suggestion of its own."""
    action = item["action"]
    columns = "_".join(action.key_names)
    name = f"idx_{action.table}_{columns}"[:63]
    statement = action.sql(name).replace("CREATE INDEX", "CREATE INDEX CONCURRENTLY", 1)
    table = f"{action.schema}.{action.table}"
    row = primary.execute(
        """INSERT INTO hybriddb.advice (source, kind, target, title, reason, suggested_sql, risk)
           VALUES ('rehearsal', 'smaller_index', %s, %s, %s, %s, 1)
           ON CONFLICT (source, kind, target) DO UPDATE SET
             suggested_sql = excluded.suggested_sql, updated_at = now(),
             status = CASE WHEN hybriddb.advice.status = 'dismissed' THEN 'dismissed' ELSE 'open' END
           RETURNING id""",
        (f"{table}({columns})", f"Smaller index on {table} ({', '.join(action.key_names)})",
         f"A cheaper version of advice {item['parent']}, found by trying it.", statement)).fetchone()
    item["advice_id"], item["sql"] = row["id"], statement


def record(primary, result: dict) -> None:
    primary.execute(
        """INSERT INTO hybriddb.rehearsals (advice_id, sql, verdict, summary, detail)
           VALUES (%s, %s, %s, %s, %s)""",
        (result["advice_id"], result["sql"], result["verdict"], result["summary"], Jsonb(result["detail"])))
    print(f"advice {result['advice_id']:>3}  {result['verdict']:<10}  {result['summary']}")


def main() -> int:
    database = os.environ.get("HYBRIDDB_DATABASE") or os.environ.get("POSTGRES_DB") or "hybriddb"
    hours = int(os.environ.get("HYBRIDDB_WINDOW_HOURS") or "24")
    with connect(database, "/var/run/postgresql") as primary:
        # One rehearsal at a time, so anything left over from a killed run is safe to delete.
        if not primary.execute("SELECT pg_try_advisory_lock(hashtext('hybriddb_rehearser')) AS ok").fetchone()["ok"]:
            print("A rehearsal is already running.", file=sys.stderr)
            return 1
        remove_leftovers()
        # Smaller versions are worked out afresh each time.
        primary.execute("UPDATE hybriddb.advice SET status = 'resolved', updated_at = now() "
                        "WHERE source = 'rehearsal' AND status = 'open'")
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
            todo += smaller_candidates(todo)
            todo.sort(key=lambda item: item["action"].kind == "analyze")
            traffic = recent_traffic(primary, hours)
            real = {}
            if not os.environ.get("HYBRIDDB_GUESS"):
                folder = primary.execute("SHOW data_directory").fetchone()["data_directory"]
                real = values.read(folder, database, [s["id"] for s in statements], traffic["since"], SAMPLES)
            with clone(size) as sockets:
                copy = Copy(database, sockets)
                try:
                    for number, item in enumerate(todo):
                        try:
                            item.update(try_action(copy, item["action"], number, statements, real))
                        except psycopg.Error as error:
                            item.update(verdict="not_tested", summary=f"failed in the copy: {error}"[:300])
                            copy.close()
                            copy.connections.clear()
                        results.append(item)
                    for number, item in enumerate(todo):
                        if item["action"].kind == "index" and "after_ms" in item:
                            try:
                                add_write_cost(copy, item, number, traffic)
                            except psycopg.Error:
                                item["summary"] += "; insert cost not measured"
                finally:
                    copy.close()

        # Smaller versions are kept only if they pass.
        for item in [r for r in results if r["advice_id"] is None]:
            if item["verdict"] == "verified":
                save_smaller(primary, item)
            else:
                results.remove(item)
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
