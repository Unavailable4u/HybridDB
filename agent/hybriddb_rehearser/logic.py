"""The decisions, with no database needed."""
import re
import statistics
from dataclasses import dataclass

from hybriddb_agent.rules import quote_ident

_IDENT = r'(?:[A-Za-z_][A-Za-z0-9_$]*|"(?:[^"]|"")+")'
_TABLE = rf'(?:(?P<schema>{_IDENT})\.)?(?P<table>{_IDENT})'
_INDEX = re.compile(
    rf"\s*create\s+index\s+(?:concurrently\s+)?(?:if\s+not\s+exists\s+)?(?:{_IDENT}\s+)?"
    rf"on\s+(?:only\s+)?{_TABLE}\s*(?:using\s+btree\s*)?\((?P<columns>[^()]*)\)"
    rf"\s*(?:include\s*\((?P<include>[^()]*)\))?\s*;?\s*", re.IGNORECASE)
_ANALYZE = re.compile(rf"\s*analyze\s+{_TABLE}\s*;?\s*", re.IGNORECASE)
_COLUMN = re.compile(
    rf"\s*(?P<name>{_IDENT})(?P<order>(?:\s+(?:asc|desc))?(?:\s+nulls\s+(?:first|last))?)\s*", re.IGNORECASE)

MIN_GAIN = 0.20          # verified means at least this much faster
MIN_SAVED_MS = 0.1       # and at least this much per call, so timer noise does not count
MAX_SLOWDOWN = 1.20      # no single query may get slower than this


def _name(identifier: str) -> str:
    if identifier.startswith('"'):
        return identifier[1:-1].replace('""', '"')
    return identifier.lower()


@dataclass(frozen=True)
class Action:
    kind: str                                   # "index" or "analyze"
    schema: str
    table: str
    columns: tuple[tuple[str, str], ...] = ()   # (name, ordering)
    include: tuple[str, ...] = ()

    @property
    def key_names(self) -> list[str]:
        return [name for name, _ in self.columns]

    @property
    def all_names(self) -> list[str]:
        return self.key_names + list(self.include)

    def sql(self, index_name: str) -> str:
        """Built from the parsed parts. The suggested text itself is never run."""
        table = f"{quote_ident(self.schema)}.{quote_ident(self.table)}"
        if self.kind == "analyze":
            return f"ANALYZE {table}"
        columns = ", ".join(quote_ident(name) + order for name, order in self.columns)
        include = ""
        if self.include:
            include = f" INCLUDE ({', '.join(quote_ident(name) for name in self.include)})"
        return f"CREATE INDEX {quote_ident(index_name)} ON {table} ({columns}){include}"


def _columns(text: str) -> list[tuple[str, str]] | None:
    result = []
    for part in text.split(","):
        match = _COLUMN.fullmatch(part)
        if not match:
            return None
        order = " ".join(match["order"].upper().split())
        result.append((_name(match["name"]), f" {order}" if order else ""))
    return result


def parse(sql: str) -> Action | None:
    """Return the action if it is one the rehearser knows, otherwise None."""
    match = _ANALYZE.fullmatch(sql or "")
    if match:
        return Action("analyze", _name(match["schema"] or "public"), _name(match["table"]))
    match = _INDEX.fullmatch(sql or "")
    if not match:
        return None
    columns = _columns(match["columns"])
    include = _columns(match["include"]) if match["include"] is not None else []
    if columns is None or include is None or any(order for _, order in include):
        return None
    return Action("index", _name(match["schema"] or "public"), _name(match["table"]),
                  tuple(columns), tuple(name for name, _ in include))


def bind_columns(query: str, schema: str, table: str) -> list[str] | None:
    """For a one-table SELECT, the column behind each $n. None if the query cannot be replayed."""
    q = " ".join(query.split()).rstrip("; ")
    if ";" in q or not re.match(r"select\b", q, re.IGNORECASE):
        return None
    if len(re.findall(r"\b(?:from|join)\b", q, re.IGNORECASE)) != 1:
        return None
    name = rf'(?:"?{re.escape(schema)}"?\.)?"?{re.escape(table)}"?'
    if not re.search(rf'\bfrom {name}(?![\w."$])(?! ?(?:(?:as )?\w+ ?)?,)', q, re.IGNORECASE):
        return None
    numbers = sorted({int(n) for n in re.findall(r"\$(\d+)", q)})
    if numbers != list(range(1, len(numbers) + 1)):
        return None
    columns = []
    for n in numbers:
        match = re.search(rf"(?<![\w$.])(?:\w+\.)?(\w+) ?= ?\${n}(?!\d)", q)
        if not match:
            return None
        columns.append(match[1].lower())
    return columns


def reads_table(query: str, schema: str, table: str) -> bool:
    """A SELECT that takes rows from the table, alone or with others."""
    q = " ".join(query.split())
    name = rf'(?:"?{re.escape(schema)}"?\.)?"?{re.escape(table)}"?(?![\w."$])'
    return bool(re.match(r"(?:select|with)\b", q, re.IGNORECASE)
                and re.search(rf"(?:\bfrom|\bjoin|,)\s*(?:only\s+)?{name}", q, re.IGNORECASE))


def looks_up(query: str, column: str) -> bool:
    """Whether the query filters, joins, groups or sorts by a column of this name."""
    q = " ".join(query.split())
    return bool(re.search(rf'\b(?:where|on|by)\b.*(?<![\w$])"?{re.escape(column)}"?(?![\w$])', q, re.IGNORECASE))


def per_call(times: list[list[float]], real: bool, weights: list[int] | None = None) -> float:
    """One query's time, from the timings of each value tried.

    Real values come in the proportion the application sends them, so the average over them is what a call costs.
    Guessed values do not, and one slow value among them should not decide, so there the middle timing is taken."""
    if real:
        weights = weights or [1] * len(times)
        return sum(statistics.median(t) * w for t, w in zip(times, weights)) / sum(weights)
    return statistics.median(t for value in times for t in value)


def plan_uses(plan: dict, index: str) -> bool:
    """Whether a plan from EXPLAIN reads the index anywhere."""
    return plan.get("Index Name") == index or any(plan_uses(p, index) for p in plan.get("Plans", []))


def average(first: list[float], second: list[float]) -> list[float]:
    """Each query's two timings, taken at different moments, as one."""
    return [(a + b) / 2 for a, b in zip(first, second)]


def counted(action: Action, queries: list[str], used: list[bool] | None = None) -> list[bool]:
    """Which replayed queries the gain is judged on: those that search by the index's first column or whose plan
    used the index. For ANALYZE, or if there are none, all of them."""
    if action.kind == "index":
        marks = [looks_up(q, action.key_names[0]) or bool(used and used[i]) for i, q in enumerate(queries)]
        if any(marks):
            return marks
    return [True] * len(queries)


def judge(before: list[float], after: list[float], calls: list[int], marks: list[bool] | None = None,
          used: list[bool] | None = None) -> tuple[str, str, float]:
    """Compare median times per query, weighted by how often each query runs.

    The gain is that of the marked queries, or of all without marks. "used" says whose plan read the new index:
    a query that did not cannot have gained from it, whatever its timing says. Every query is checked for getting
    slower."""
    marks = marks or [True] * len(calls)
    gains = after if used is None else [a if u else b for b, a, u in zip(before, after, used)]
    chosen = [(b, a, c) for b, a, c, m in zip(before, gains, calls, marks) if m]
    total_before = sum(b * c for b, _, c in chosen)
    total_after = sum(a * c for _, a, c in chosen)
    runs = sum(c for _, _, c in chosen)
    ratio = total_after / total_before if total_before else 1.0
    summary = f"{total_before / runs:.3f} ms to {total_after / runs:.3f} ms per call"
    if any(a > b * MAX_SLOWDOWN and a - b > 0.5 for b, a in zip(before, after)):
        return "rejected", f"a query got slower; average {summary}", ratio
    if used is not None and not any(used):
        return "rejected", f"no replayed query used the index; {summary}", 1.0
    saved = (total_before - total_after) / runs
    if ratio <= 1 - MIN_GAIN and saved >= MIN_SAVED_MS:
        return "verified", summary, ratio
    return "rejected", f"no clear gain: {summary}", ratio


def combine(by_rows: tuple, by_values: tuple) -> tuple[str, str, str, float]:
    """One verdict from two samples: values picked from rows, and values picked from the distinct ones.

    The application's real values are unknown, so a gain in either sample is enough to go on to the live
    check. A query getting slower in either sample rejects. Returns which sample the figures come from."""
    for kind, (verdict, summary, ratio) in (("rows", by_rows), ("spread", by_values)):
        if summary.startswith("a query got slower"):
            return kind, verdict, summary, ratio
    if by_rows[0] != "verified" and by_values[0] == "verified":
        return "spread", "verified", f"only for less common values: {by_values[1]}", by_values[2]
    return "rows", *by_rows


def smaller_versions(action: Action) -> list[Action]:
    """Cheaper indexes worth trying beside a suggested one: leading key columns, and no INCLUDE."""
    if action.kind != "index":
        return []
    lengths = list(range(1, len(action.columns)))
    if action.include:
        lengths.append(len(action.columns))
    return [Action("index", action.schema, action.table, action.columns[:n]) for n in lengths]


def weigh_writes(saved_ms: float, added_ms: float) -> tuple[bool, str]:
    """Compare read time saved with write time added over the same window."""
    text = f"reads save {saved_ms:.0f} ms, writes add {added_ms:.0f} ms"
    return saved_ms > added_ms, text


def since(current: int, earlier: int | None) -> int:
    """Growth of a counter. A counter that went down was reset, so all of it is new."""
    if earlier is None or current < earlier:
        return current
    return current - earlier


def drop_redundant(results: list[dict]) -> None:
    """Of two verified indexes where one covers the other, keep the bigger only if it is clearly faster."""
    verified = [r for r in results if r["verdict"] == "verified" and r["action"].kind == "index"]
    verified.sort(key=lambda r: len(r["action"].all_names))
    for i, small in enumerate(verified):
        for big in verified[i + 1:]:
            s, b = small["action"], big["action"]
            if small["verdict"] != "verified" or big["verdict"] != "verified":
                continue
            if (s.schema, s.table) != (b.schema, b.table) or b.all_names[:len(s.key_names)] != s.key_names:
                continue
            faster = (big["after_ms"] < small["after_ms"] * (1 - MIN_GAIN)
                      and small["after_ms"] - big["after_ms"] >= MIN_SAVED_MS)
            loser, winner = (small, big) if faster else (big, small)
            loser["verdict"] = "redundant"
            # The applier lets this one be tried if the winner fails on the live database.
            loser.setdefault("detail", {})["instead"] = winner["advice_id"]
            loser["summary"] = f"advice {winner['advice_id']} does the same job; {loser['summary']}"
