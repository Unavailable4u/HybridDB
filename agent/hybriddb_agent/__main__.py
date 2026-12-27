import select
import sys
import time
import urllib.error

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from . import collector, lifecycle, model, rules
from .config import Config


def save(conn, source: str, advice: list[rules.Advice], close_missing: bool = True) -> None:
    for a in advice:
        conn.execute(
            """INSERT INTO hybriddb.advice (source, kind, target, title, reason, suggested_sql, risk)
               VALUES (%s, %s, %s, %s, %s, %s, %s)
               ON CONFLICT (source, kind, target) DO UPDATE SET
                 title = excluded.title, reason = excluded.reason,
                 suggested_sql = excluded.suggested_sql, risk = excluded.risk, updated_at = now(),
                 status = CASE WHEN hybriddb.advice.status = 'dismissed' THEN 'dismissed' ELSE 'open' END""",
            (source, a.kind, a.target, a.title, a.reason, a.suggested_sql, a.risk),
        )
    if not close_missing:
        return
    # Advice that is no longer produced is closed.
    keys = [f"{a.kind}|{a.target}" for a in advice]
    conn.execute(
        """UPDATE hybriddb.advice SET status = 'resolved', updated_at = now()
            WHERE source = %s AND status = 'open' AND NOT (kind || '|' || target = ANY(%s::text[]))""",
        (source, keys),
    )


def save_answer(conn, proposals: list[rules.Advice]) -> None:
    answer = [lifecycle.canonical(p) for p in proposals]
    save(conn, "model", answer, close_missing=False)
    rows = conn.execute("SELECT id, kind, target, suggested_sql FROM hybriddb.advice "
                        "WHERE source = 'model' AND status = 'open'").fetchall()
    for number in lifecycle.not_repeated(rows, answer):
        resolve(conn, number, "not repeated, and not an action that can be matched")


def resolve(conn, number: int, why: str) -> None:
    conn.execute("UPDATE hybriddb.advice SET status = 'resolved', updated_at = now() WHERE id = %s", (number,))
    event(conn, "advice_closed", {"id": number, "why": why})


def tidy(conn, seen: dict, max_days: int) -> None:
    """Close advice from the model or the rehearser only when there is a reason to."""
    tables = {(r["nspname"], r["relname"]) for r in conn.execute(
        "SELECT n.nspname, c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
        "WHERE c.relkind IN ('r', 'p', 'm')").fetchall()}
    # An index left invalid by a failed concurrent build does no job yet.
    definitions = [i["definition"] for i in seen["indexes"] if i["is_valid"]]
    rows = conn.execute(
        """SELECT id, source, kind, target, title, reason, suggested_sql,
                  extract(epoch FROM now() - updated_at)::float / 86400 AS days
             FROM hybriddb.advice WHERE status = 'open' AND source IN ('model', 'rehearsal')""").fetchall()
    for row in rows:
        # Only model suggestions age. The rehearser rebuilds its own entries on every run.
        days = row["days"] if row["source"] == "model" else 0
        why = lifecycle.reason_to_close(row["suggested_sql"], tables, definitions, days, max_days)
        if why is None and row["source"] == "model":
            # Entries saved by an earlier version are moved to the steady identity.
            same = lifecycle.canonical(rules.Advice(
                row["kind"], row["target"], row["title"], row["reason"], row["suggested_sql"]))
            if (same.kind, same.target) != (row["kind"], row["target"]):
                save(conn, "model", [same], close_missing=False)
                why = "replaced by a steady entry"
        if why:
            resolve(conn, row["id"], why)


def event(conn, kind: str, detail: dict) -> None:
    conn.execute("INSERT INTO hybriddb.events (kind, detail) VALUES (%s, %s)", (kind, Jsonb(detail)))


def cycle(conn, config: Config, ask_model: bool) -> str | None:
    """One observation. Returns the model error, if the model was asked and failed."""
    seen = collector.collect(conn)
    conn.execute(
        "INSERT INTO hybriddb.snapshots (tables, indexes, statements) VALUES (%s, %s, %s)",
        (Jsonb(seen["tables"]), Jsonb(seen["indexes"]), Jsonb(seen["statements"])),
    )
    days = conn.execute(
        "SELECT extract(epoch FROM now() - min(taken_at))::float / 86400 AS d FROM hybriddb.snapshots"
    ).fetchone()["d"]
    save(conn, "rules", rules.check(seen, days or 0.0, config.unused_index_days))

    error = None
    if ask_model and config.api_key and seen["statements"]:
        try:
            proposals = model.propose(seen, config.api_key, config.base_url, config.model)
            save_answer(conn, proposals)
            event(conn, "model_answered", {"model": config.model, "proposals": len(proposals)})
        except (OSError, ValueError, KeyError, IndexError, TypeError) as exc:
            code = f"HTTP {exc.code}: " if isinstance(exc, urllib.error.HTTPError) else ""
            error = f"{code}{exc}"[:300]
            event(conn, "model_failed", {"model": config.model, "error": error})
            print(f"model call failed: {error}", file=sys.stderr)
    tidy(conn, seen, config.advice_days)
    return error


def run(config: Config) -> None:
    with psycopg.connect(dbname=config.database, user="hybriddb_agent", host="/var/run/postgresql",
                         autocommit=True, row_factory=dict_row, client_encoding="utf8") as conn:
        asked: list[bool] = []
        conn.add_notify_handler(lambda _note: asked.append(True))
        conn.execute("LISTEN hybriddb_run")
        event(conn, "agent_started", {"model_enabled": bool(config.api_key)})
        last_model_call = 0.0
        model_error = None
        while True:
            forced = bool(asked)
            asked.clear()
            due = forced or not last_model_call or time.monotonic() - last_model_call >= config.model_interval_s
            error = cycle(conn, config, ask_model=due)
            if due:
                model_error = error
                # Count the call only if one could have been made.
                if config.api_key and conn.execute(
                        "SELECT jsonb_array_length(statements) > 0 AS any FROM hybriddb.snapshots "
                        "ORDER BY id DESC LIMIT 1").fetchone()["any"]:
                    last_model_call = time.monotonic()
            conn.execute(
                """INSERT INTO hybriddb.agent_state (key, value) VALUES ('last_cycle', %s)
                   ON CONFLICT (key) DO UPDATE SET value = excluded.value, updated_at = now()""",
                (Jsonb({"model_enabled": bool(config.api_key), "model_error": model_error}),),
            )
            if not asked:
                select.select([conn.fileno()], [], [], config.interval_s)
                conn.execute("SELECT 1")  # delivers any pending notification


if __name__ == "__main__":
    try:
        run(Config.from_env())
    except (psycopg.Error, OSError) as exc:
        print(f"agent stopped, will restart: {exc}", file=sys.stderr)
        sys.exit(1)
