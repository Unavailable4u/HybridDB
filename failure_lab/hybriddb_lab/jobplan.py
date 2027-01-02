"""What `make job` tries on the Join Order Benchmark, worked out before any check had run on it. No database needed.

`python3 -m hybriddb_lab.jobplan QUERIES_FOLDER PROBE.jsonl` prints the plan kept in job_plan.json. It reads the
query texts, the times `make job-probe` recorded for them with no extra index, and the tables' row counts."""
import ast
import hashlib
import json
import math
import os
import random
import re
import sys

from hybriddb_rehearser import logic

SLOW_MS = 10_000        # queries slower than this without any extra index are left out
SMALL_ROWS = 10_000     # HybridDB's own rule suggests no index for a full read of a table smaller than this
CALLS = 50              # matching reads the live check needs before the build, and again after it
PAUSE_S = 0.05          # the gap the application leaves between statements
SPARE = 1.5             # watch this much longer than those reads should take
SHORTEST_S, LONGEST_S = 120, 600
SEED = 20270101         # the order candidates are tried in, so that a run stopped early is a fair sample


def used_columns(query: str) -> set[tuple[str, str]]:
    """(table, column) for each column the query filters or joins by, with its alias worked out.

    Only for queries shaped as this benchmark's are: `FROM table AS alias, ... WHERE ...`, every column written
    with its alias."""
    text = re.sub(r"'(?:[^']|'')*'", "''", " ".join(query.split())).rstrip("; ")
    parts = re.fullmatch(r".*?\bfrom\b(.*?)\bwhere\b(.*)", text, re.IGNORECASE)
    if not parts:
        raise ValueError("expected a query with FROM and WHERE")
    tables = {}
    for item in parts[1].split(","):
        named = re.fullmatch(r"\s*(\w+)\s+as\s+(\w+)\s*", item, re.IGNORECASE)
        if not named:
            raise ValueError(f"expected `table AS alias`, found: {item.strip()}")
        tables[named[2]] = named[1]
    return {(tables[alias], column) for alias, column in re.findall(r"\b([A-Za-z_]\w*)\.([A-Za-z_]\w*)", parts[2])}


def workload(names: list[str], probe_ms: dict[str, float | None]) -> list[str]:
    """The first query of each family, unless it took too long to be sent over and over."""
    return [n for n in names if n.endswith("a") and probe_ms.get(n) is not None and probe_ms[n] <= SLOW_MS]


def watch_seconds(traffic: list[str], counted: int, probe_ms: dict[str, float]) -> int:
    """Long enough for the live check to see CALLS matching reads, within limits."""
    one_pass = sum(probe_ms[n] / 1000 + PAUSE_S for n in traffic)
    needed = CALLS * one_pass / max(counted, 1)
    return min(LONGEST_S, max(SHORTEST_S, math.ceil(SPARE * needed / 10) * 10))


def done_records(path: str | None) -> list[dict]:
    """The candidates an earlier run finished. A line cut off by stopping it, or a failure, does not count."""
    if not path or not os.path.exists(path):
        return []
    found = {}
    with open(path, encoding="utf-8", errors="replace") as handle:
        for line in handle:
            try:
                record = json.loads(line)
            except ValueError:
                continue
            if "truth" in record:
                found[record["case"]] = record
    return list(found.values())


def make_plan(queries: dict[str, str], probe_ms: dict[str, float | None], rows: dict[str, int]) -> dict:
    """`queries` in the benchmark's order. A candidate is every column some workload query filters or joins by,
    except primary keys (all named id, and already indexed) and columns of small tables."""
    names = workload(list(queries), probe_ms)
    used = {n: used_columns(queries[n]) for n in names}
    columns = sorted({c for n in names for c in used[n] if c[1] != "id" and rows[c[0]] >= SMALL_ROWS})
    candidates = []
    for table, column in columns:
        traffic = [n for n in names if logic.reads_table(queries[n], "public", table)]
        # The frozen checks match a column by its name alone, so they can count more queries than truly use it.
        counted = sum(logic.looks_up(queries[n], column) for n in traffic)
        candidates.append({"table": table, "column": column,
                           "queries": [n for n in names if (table, column) in used[n]],
                           "traffic": traffic, "counted_by_checks": counted,
                           "watch_s": watch_seconds(traffic, counted, probe_ms)})
    random.Random(SEED).shuffle(candidates)
    return {"workload": names, "candidates": candidates}


def plan_shape(plan: dict) -> str:
    """A short name for how a plan runs: its steps, tables and indexes, without costs or row guesses."""
    def steps(node: dict) -> str:
        what = "|".join(str(node.get(k, "")) for k in ("Node Type", "Join Type", "Alias", "Index Name"))
        return f"{what}({','.join(map(steps, node.get('Plans', [])))})"
    return hashlib.sha256(steps(plan).encode()).hexdigest()[:8]


def spreads(records: list[dict]) -> list[dict]:
    """For each query: how far its time, and the planner's cost for it, moved between samples of statistics.
    A query stopped for taking too long counts as taking the limit."""
    found = {}
    for r in records:
        found.setdefault(r["query"], []).append(r)
    result = []
    for query, rows in found.items():
        times = [r["ms"] if r["ms"] is not None else r["limit_s"] * 1000 for r in rows]
        costs = [r["cost"] for r in rows]
        result.append({"query": query, "samples": len(rows), "plans": len({r["plan"] for r in rows}),
                       "fastest_ms": min(times), "slowest_ms": max(times), "times": max(times) / min(times),
                       "cost_spread": max(costs) / min(costs) - 1})
    return sorted(result, key=lambda s: -s["times"])


def plans_that_changed(records: list[dict]) -> list[str]:
    """The queries whose plan without an added index was not the same for every candidate, or within one
    candidate's timings."""
    seen = {}
    for r in records:
        for query, plan in r["baseline"].items():
            seen.setdefault(query, set()).add(plan)
        for query, (without, _) in r["truth"]["plans"].items():
            seen.setdefault(query, set()).update(without)
    return sorted(query for query, plans in seen.items() if len(plans) > 1)


def table_rows() -> dict[str, int]:
    """The row counts `make job-data` checks, read from that program without running it."""
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "job_fetch.py")
    with open(path, encoding="utf-8") as handle:
        tree = ast.parse(handle.read())
    return next(ast.literal_eval(node.value) for node in tree.body
                if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") == "ROWS")


def main(folder: str, probe: str) -> None:
    with open(probe, encoding="utf-8") as handle:
        probe_ms = {r["query"]: r["ms"] for r in map(json.loads, handle)}
    queries = {}
    for name in sorted(probe_ms, key=lambda n: (int(re.match(r"\d+", n)[0]), n)):
        with open(os.path.join(folder, f"{name}.sql"), encoding="utf-8") as handle:
            queries[name] = handle.read().strip().rstrip("; \n")
    plan = make_plan(queries, probe_ms, table_rows())
    plan = {"probe": os.path.basename(probe), **plan}
    lines = [json.dumps(c) for c in plan["candidates"]]
    print('{"probe": %s,\n "workload": %s,\n "candidates": [\n  %s\n ]}'
          % (json.dumps(plan["probe"]), json.dumps(plan["workload"]), ",\n  ".join(lines)))


if __name__ == "__main__":
    main(*sys.argv[1:])
