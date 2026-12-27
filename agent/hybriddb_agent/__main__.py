import select
import sys
import time
import urllib.error

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from . import collector, model, rules
from .config import Config


def save(conn, source: str, advice: list[rules.Advice]) -> None:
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
    # Advice that is no longer produced is closed.
    keys = [f"{a.kind}|{a.target}" for a in advice]
    conn.execute(
        """UPDATE hybriddb.advice SET status = 'resolved', updated_at = now()
            WHERE source = %s AND status = 'open' AND NOT (kind || '|' || target = ANY(%s::text[]))""",
        (source, keys),
    )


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
            save(conn, "model", proposals)
            event(conn, "model_answered", {"model": config.model, "proposals": len(proposals)})
        except (OSError, ValueError, KeyError, IndexError, TypeError) as exc:
            code = f"HTTP {exc.code}: " if isinstance(exc, urllib.error.HTTPError) else ""
            error = f"{code}{exc}"[:300]
            event(conn, "model_failed", {"model": config.model, "error": error})
            print(f"model call failed: {error}", file=sys.stderr)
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
