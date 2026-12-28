"""Run by a person: make apply ID=3, make check, make undo ID=3. The only part that changes your database.

It never talks to the model. The agent's role cannot write rehearsal results or the change history.
It can write suggestions, so a suggestion is applied only if it matches a passed rehearsal word for word."""
import os
import shutil
import sys
import time

import psycopg
from psycopg import sql
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from hybriddb_agent.lifecycle import covered
from hybriddb_rehearser import logic

from . import measure

# Shared with the rehearser, so only one of them works at a time.
LOCK = "hybriddb_rehearser"

COUNTERS = """
SELECT s.userid::text || ':' || s.queryid::text AS id, s.query, s.calls, s.total_exec_time AS total_ms, s.rows
  FROM public.pg_stat_statements s
  JOIN pg_roles r ON r.oid = s.userid
 WHERE s.dbid = (SELECT oid FROM pg_database WHERE datname = current_database())
   AND r.rolname <> 'hybriddb_agent'
"""


class Refused(Exception):
    pass


def counters(conn, action: logic.Action) -> dict:
    return {r["id"]: r for r in conn.execute(COUNTERS).fetchall() if measure.kind_of(r["query"], action)}


def finish(conn, number: int, status: str, reason: str) -> None:
    conn.execute("UPDATE hybriddb.changes SET status = %s, reason = %s, updated_at = now() WHERE id = %s",
                 (status, reason[:600], number))
    conn.execute("INSERT INTO hybriddb.events (kind, detail) VALUES (%s, %s)",
                 (f"change_{status}", Jsonb({"change": number, "reason": reason[:600]})))


def drop(conn, schema: str, name: str) -> None:
    conn.execute("SET lock_timeout = '60s'")
    conn.execute(sql.SQL("DROP INDEX CONCURRENTLY IF EXISTS {}").format(sql.Identifier(schema, name)))


def remove(conn, change: dict, reason: str) -> None:
    drop(conn, change["table_schema"], change["index_name"])
    # Not offered again: it was tried on the real database.
    conn.execute("UPDATE hybriddb.advice SET status = 'dismissed', updated_at = now() WHERE id = %s",
                 (change["advice_id"],))
    finish(conn, change["id"], "removed", reason)


def recover(conn) -> None:
    """We hold the lock, so a change still marked as building was cut off. Its index may be half made."""
    for change in conn.execute("SELECT * FROM hybriddb.changes WHERE status = 'building'").fetchall():
        if change["index_name"]:
            drop(conn, change["table_schema"], change["index_name"])
        finish(conn, change["id"], "failed", "the build was interrupted; anything left behind was removed")
        print(f"advice {change['advice_id']}: an earlier build was interrupted and has been cleaned up.")


def checked(conn, advice_id: int) -> tuple[logic.Action, int]:
    """Every reason to refuse, before anything is touched. Returns the action and the table's size."""
    advice = conn.execute("SELECT status, suggested_sql FROM hybriddb.advice WHERE id = %s", (advice_id,)).fetchone()
    if advice is None:
        raise Refused(f"there is no advice {advice_id}")
    if advice["status"] != "open":
        raise Refused(f"advice {advice_id} is {advice['status']}, not open")
    action = logic.parse(advice["suggested_sql"])
    if action is None or action.kind != "index":
        raise Refused("only a plain B-tree index can be applied for now")
    rehearsal = conn.execute(
        """SELECT verdict, detail, at > now() - interval '24 hours' AS fresh FROM hybriddb.rehearsals
            WHERE advice_id = %s AND sql = %s ORDER BY id DESC LIMIT 1""",
        (advice_id, advice["suggested_sql"])).fetchone()
    if rehearsal is None:
        raise Refused("it has not been rehearsed; run `make rehearse` first")
    if rehearsal["verdict"] == "redundant":
        winner = rehearsal["detail"].get("instead")
        if not conn.execute("SELECT 1 FROM hybriddb.changes WHERE advice_id = %s AND status = 'removed'",
                            (winner,)).fetchone():
            raise Refused(f"advice {winner} does the same job; try that one first")
    elif rehearsal["verdict"] != "verified":
        raise Refused(f"its rehearsal verdict is {rehearsal['verdict']}, not verified")
    if not rehearsal["fresh"]:
        raise Refused("its rehearsal is more than 24 hours old; run `make rehearse` again")
    table = conn.execute(
        """SELECT c.oid, pg_table_size(c.oid) AS bytes FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = %s AND c.relname = %s AND c.relkind = 'r'""",
        (action.schema, action.table)).fetchone()
    if table is None:
        raise Refused("the table is not there, or is a kind that cannot be indexed without blocking writes")
    definitions = [r["definition"] for r in conn.execute(
        "SELECT pg_get_indexdef(indexrelid) AS definition FROM pg_index WHERE indrelid = %s AND indisvalid",
        (table["oid"],)).fetchall()]
    if covered(action, definitions):
        raise Refused("an index already does this")
    if conn.execute("SELECT 1 FROM hybriddb.changes WHERE status = 'watching' AND table_schema = %s "
                    "AND table_name = %s", (action.schema, action.table)).fetchone():
        raise Refused("another change to this table is still being watched; run `make check` or `make undo` first")
    return action, table["bytes"]


def activity(conn, schema: str, table: str) -> dict:
    """Rows written to the table so far, and the database's clock."""
    return conn.execute(
        """SELECT n_tup_ins + n_tup_upd AS written, extract(epoch FROM clock_timestamp())::float AS at
             FROM pg_stat_user_tables WHERE schemaname = %s AND relname = %s""", (schema, table)).fetchone()


def apply(conn, advice_id: int, watch_s: int, patience_s: int) -> None:
    action, table_bytes = checked(conn, advice_id)
    data = conn.execute("SHOW data_directory").fetchone()["data_directory"]
    free = shutil.disk_usage(data).free
    if free < table_bytes + 512 * 1024 * 1024:
        raise Refused(f"not enough free disk to build safely: {free >> 20} MB free")

    print(f"Watching the traffic for {watch_s} s before changing anything...", flush=True)
    first = counters(conn, action)
    time.sleep(watch_s)
    second = counters(conn, action)
    window = measure.delta(second, first)
    if measure.read_calls(window, action) >= measure.MIN_CALLS:
        before, source = window, f"the {watch_s} s before the build"
    else:
        before, source = second, "all recorded history, as there was little traffic just before the build"

    number = conn.execute(
        """INSERT INTO hybriddb.changes (advice_id, table_schema, table_name, index_name, statement, status)
           VALUES (%s, %s, %s, '', '', 'building') RETURNING id""",
        (advice_id, action.schema, action.table)).fetchone()["id"]
    # The number makes the name ours alone, so removing it can never remove someone else's index.
    name = f"hybriddb_{number}_{action.table}_{'_'.join(action.key_names)}"[:63]
    statement = action.sql(name).replace("CREATE INDEX", "CREATE INDEX CONCURRENTLY", 1)
    conn.execute("UPDATE hybriddb.changes SET index_name = %s, statement = %s WHERE id = %s",
                 (name, statement, number))

    print(f"Building without blocking writes:\n  {statement}", flush=True)
    try:
        conn.execute("SET lock_timeout = '10s'")     # give up rather than wait behind a long transaction
        conn.execute("SET statement_timeout = 0")
        conn.execute(statement)
    except psycopg.Error as error:
        drop(conn, action.schema, name)
        finish(conn, number, "failed", str(error))
        raise Refused(f"the index could not be built, and nothing was left behind: {error}")
    conn.execute("UPDATE hybriddb.changes SET status = 'watching', baseline = %s, updated_at = now() WHERE id = %s",
                 (Jsonb({"before": before, "start": counters(conn, action), "source": source,
                         "built": activity(conn, action.schema, action.table)}), number))
    conn.execute("INSERT INTO hybriddb.events (kind, detail) VALUES ('change_built', %s)",
                 (Jsonb({"change": number, "statement": statement}),))

    print(f"Built. Watching for {watch_s} s...", flush=True)
    time.sleep(watch_s)
    evaluate(conn, conn.execute("SELECT * FROM hybriddb.changes WHERE id = %s", (number,)).fetchone(), patience_s)


def index_scans(conn, change: dict) -> int | None:
    row = conn.execute(
        """SELECT s.idx_scan FROM pg_stat_user_indexes s JOIN pg_index i ON i.indexrelid = s.indexrelid
            WHERE s.schemaname = %s AND s.indexrelname = %s AND i.indisvalid""",
        (change["table_schema"], change["index_name"])).fetchone()
    return None if row is None else row["idx_scan"]


def evaluate(conn, change: dict, patience_s: int) -> None:
    label = f"advice {change['advice_id']}"
    action = logic.parse(change["statement"].replace("CONCURRENTLY ", "", 1))
    scans = index_scans(conn, change)
    if scans is None:
        finish(conn, change["id"], "removed", "the index was no longer there")
        print(f"{label}: removed: the index was no longer there")
        return
    baseline = change["baseline"]
    reads, writes, unmatched = measure.pair(
        baseline["before"], measure.delta(counters(conn, action), baseline["start"]), action)
    built = baseline.get("built")

    def unused() -> str | None:
        if not built:
            return None
        now = activity(conn, action.schema, action.table)
        return measure.judge_unused(scans, now["written"] - built["written"], now["at"] - built["at"], patience_s)

    if not scans and (measure.enough(reads) or unused()):
        time.sleep(11)          # index counters can arrive late from an idle session
        scans = index_scans(conn, change) or 0
    decision, text = measure.judge_live(reads, writes, bool(scans))
    if decision is None and (why := unused()):
        remove(conn, change, why)
        print(f"{label}: removed: {why}")
        return
    if decision is None:
        conn.execute("UPDATE hybriddb.changes SET reason = %s, updated_at = now() WHERE id = %s", (text, change["id"]))
        print(f"{label}: still watching: {text}.\n"
              f"The index stays for now. Run `make check` later, or `make undo ID={change['advice_id']}`.")
        return
    if unmatched:
        text += f"; {unmatched} write statement(s) not compared, as their batch size changed"
    text += f"; compared with {baseline['source']}"
    if decision == "removed":
        remove(conn, change, text)
    else:
        finish(conn, change["id"], "kept", text)
    print(f"{label}: {decision}: {text}")
    if decision == "removed" and (other := alternative(conn, change["advice_id"])):
        print(f"Advice {other} also passed rehearsal and may help where this one did not: `make apply ID={other}`")


def alternative(conn, advice_id: int) -> int | None:
    """An index that rehearsal set aside in favour of this one, and that is still open."""
    row = conn.execute(
        """SELECT r.advice_id FROM hybriddb.rehearsals r
             JOIN hybriddb.advice a ON a.id = r.advice_id AND a.status = 'open' AND a.suggested_sql = r.sql
            WHERE r.verdict = 'redundant' AND r.detail ->> 'instead' = %s ORDER BY r.id DESC LIMIT 1""",
        (str(advice_id),)).fetchone()
    return None if row is None else row["advice_id"]


def check(conn, patience_s: int) -> None:
    watching = conn.execute("SELECT * FROM hybriddb.changes WHERE status = 'watching' ORDER BY id").fetchall()
    if not watching:
        print("Nothing is being watched.")
    for change in watching:
        evaluate(conn, change, patience_s)


def undo(conn, advice_id: int) -> None:
    change = conn.execute("SELECT * FROM hybriddb.changes WHERE advice_id = %s AND status IN ('watching', 'kept') "
                          "ORDER BY id DESC LIMIT 1", (advice_id,)).fetchone()
    if change is None:
        raise Refused(f"there is no applied change for advice {advice_id}")
    remove(conn, change, "undone by you")
    print(f"advice {advice_id}: removed {change['index_name']}")


def main(arguments: list[str]) -> int:
    command, rest = (arguments[0], arguments[1:]) if arguments else ("", [])
    if command not in ("apply", "check", "undo") or len(rest) != (command != "check") or not all(map(str.isdigit, rest)):
        print("usage: apply ID | check | undo ID", file=sys.stderr)
        return 2
    database = os.environ.get("HYBRIDDB_DATABASE") or os.environ.get("POSTGRES_DB") or "hybriddb"
    watch_s = int(os.environ.get("HYBRIDDB_WATCH_S") or "30")
    patience_s = int(os.environ.get("HYBRIDDB_PATIENCE_S") or "86400")
    with psycopg.connect(dbname=database, host="/var/run/postgresql", autocommit=True, row_factory=dict_row,
                         client_encoding="utf8", prepare_threshold=None) as conn:
        if not conn.execute("SELECT pg_try_advisory_lock(hashtext(%s)) AS ok", (LOCK,)).fetchone()["ok"]:
            print("A rehearsal or another change is running. Try again when it is done.", file=sys.stderr)
            return 1
        try:
            recover(conn)
            if command == "apply":
                apply(conn, int(rest[0]), watch_s, patience_s)
            elif command == "undo":
                undo(conn, int(rest[0]))
            else:
                check(conn, patience_s)
        except Refused as reason:
            print(f"Not done: {reason}", file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except (psycopg.Error, OSError) as error:
        print(f"failed: {error}", file=sys.stderr)
        sys.exit(1)
