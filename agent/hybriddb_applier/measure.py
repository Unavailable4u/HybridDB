"""Did a change help the live traffic? No database needed. The rules here were fixed before the first run."""
import re

from hybriddb_rehearser.logic import (Action, bind_columns, judge, looks_up, reads_table, since,
                                     weigh_writes)

MIN_CALLS = 50          # matching reads needed both before and after
MIN_ROWS = 1000         # rows written that make an unused index a real cost


def kind_of(query: str, action: Action) -> str | None:
    """"read" if the new index could serve this query, "write" if the query changes the table."""
    columns = bind_columns(query, action.schema, action.table)
    if columns is not None:
        return "read" if action.key_names[0].lower() in columns else None
    if reads_table(query, action.schema, action.table):     # a range or a join
        return "read" if looks_up(query, action.key_names[0]) else None
    table = rf'(?:"?{re.escape(action.schema)}"?\.)?"?{re.escape(action.table)}"?(?![\w."$])'
    writes = rf'\s*(?:insert\s+into|update(?:\s+only)?|delete\s+from(?:\s+only)?)\s+{table}'
    return "write" if re.match(writes, query, re.IGNORECASE) else None


def delta(now: dict, earlier: dict) -> dict:
    """What the counters gained between two readings."""
    grown = {}
    for key, row in now.items():
        old = earlier.get(key, {})
        grown[key] = {**row, **{field: since(row[field], old.get(field)) for field in ("calls", "total_ms", "rows")}}
    return grown


def read_calls(counters: dict, action: Action) -> int:
    return sum(r["calls"] for r in counters.values() if kind_of(r["query"], action) == "read")


def pair(before: dict, after: dict, action: Action) -> tuple[list, list, int]:
    """Match each statement with itself. Returns reads, writes, and writes that cannot be compared."""
    reads, writes, unmatched = [], [], 0
    for key, new in after.items():
        old = before.get(key)
        if not old or not old["calls"] or not new["calls"]:
            continue
        if kind_of(new["query"], action) == "read":
            reads.append((old["total_ms"] / old["calls"], new["total_ms"] / new["calls"], new["calls"], old["calls"]))
        elif kind_of(new["query"], action) == "write" and old["rows"] and new["rows"]:
            # Time per row is only comparable if each statement still writes about as many rows.
            size = (new["rows"] / new["calls"]) / (old["rows"] / old["calls"])
            if 0.5 <= size <= 2:
                writes.append((old["total_ms"] / old["rows"], new["total_ms"] / new["rows"], new["rows"]))
            else:
                unmatched += 1
    return reads, writes, unmatched


def enough(reads: list) -> bool:
    return sum(r[2] for r in reads) >= MIN_CALLS and sum(r[3] for r in reads) >= MIN_CALLS


def judge_unused(scans: int, rows_written: int, age_s: float, patience_s: int) -> str | None:
    """Why to remove an index that nothing has used, or None to go on waiting."""
    if scans or rows_written < MIN_ROWS or age_s < patience_s:
        return None
    return f"not used once in {age_s:.0f} s, while {rows_written} rows were written to the table"


def judge_live(reads: list, writes: list, used: bool) -> tuple[str | None, str]:
    """"kept", "removed", or None while there is too little traffic to say."""
    if not enough(reads):
        return None, (f"not enough traffic yet: {sum(r[2] for r in reads)} matching reads since the build, "
                      f"{MIN_CALLS} needed, and {MIN_CALLS} before it")
    if not used:
        return "removed", "queries ran but did not use the new index"
    before, after, calls = [r[0] for r in reads], [r[1] for r in reads], [r[2] for r in reads]
    verdict, summary, _ = judge(before, after, calls)
    if verdict != "verified":
        return "removed", summary
    if not writes:
        return "kept", f"{summary}; write cost was not measured, as no comparable writes were seen"
    saved = sum((b - a) * c for b, a, c in zip(before, after, calls))
    added = sum(max(new - old, 0) * rows for old, new, rows in writes)
    worth_it, text = weigh_writes(saved, added)
    if not worth_it:
        return "removed", f"costs more on writes than it saves: {text}"
    return "kept", f"{summary}; {text}"
