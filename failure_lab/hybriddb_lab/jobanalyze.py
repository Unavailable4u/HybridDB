"""Run with `make job-analyze`. The Join Order Benchmark with primary keys only: run ANALYZE again, change nothing
else, and time the workload's queries; several times over. No index and no check is tried.

Records go to stdout, one JSON object a line; the summary goes to stderr."""
import argparse
import json
import os
import sys

from psycopg import sql

from . import job
from .__main__ import connect, say
from .jobplan import plan_shape, spreads

PLAN = os.path.join(os.path.dirname(os.path.abspath(__file__)), "job_plan.json")
SAMPLES = 10


def summary(records: list[dict], samples: int) -> str:
    found = spreads(records)
    lines = [f"{'query':<7}{'plans':>6}{'fastest s':>11}{'slowest s':>11}{'times':>8}{'planner cost moved':>20}"]
    lines += [f"{s['query']:<7}{s['plans']:>6}{s['fastest_ms'] / 1000:>11.2f}{s['slowest_ms'] / 1000:>11.2f}"
              f"{s['times']:>8.1f}{s['cost_spread']:>19.1%}" for s in found]
    lines.append(f"\n{sum(s['times'] >= 3 for s in found)} of {len(found)} queries differ 3 times or more "
                 f"between {samples} samples of the statistics.")
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(prog="hybriddb_lab.jobanalyze")
    parser.add_argument("--data", default="/tmp/job", help="the folder made by `make job-data`")
    parser.add_argument("--samples", type=int, default=SAMPLES)
    parser.add_argument("--limit", type=int, default=120, help="seconds before a query is given up")
    options = parser.parse_args()
    code = os.environ.get("HYBRIDDB_CODE", "")
    with open(PLAN, encoding="utf-8") as handle:
        names = json.load(handle)["workload"]
    queries = {n: job.read(options.data, n + ".sql") for n in names}
    records = []
    with connect("postgres") as admin:
        server = admin.execute("SHOW server_version").fetchone()["server_version"]
        say(f"code {code or 'unknown'}; loading the Join Order Benchmark...")
        try:
            job.build(admin, options.data)
            with connect(job.DATABASE) as conn:
                conn.execute(sql.SQL("SET statement_timeout = {}").format(sql.Literal(f"{options.limit}s")))
                for sample in range(1, options.samples + 1):
                    conn.execute("SET statement_timeout = 0")
                    conn.execute("ANALYZE")
                    conn.execute(sql.SQL("SET statement_timeout = {}").format(sql.Literal(f"{options.limit}s")))
                    for name, query in queries.items():
                        plan = conn.execute("EXPLAIN (FORMAT JSON) " + query).fetchone()["QUERY PLAN"][0]["Plan"]
                        ms = job.timed(conn, query)
                        record = {"study": "job-analyze", "sample": sample, "query": name,
                                  "ms": None if ms is None else round(ms, 1), "cost": plan["Total Cost"],
                                  "plan": plan_shape(plan), "limit_s": options.limit, "server": server,
                                  "code": code}
                        records.append(record)
                        print(json.dumps(record), flush=True)
                        say(f"sample {sample}/{options.samples}  {name}  "
                            + ("too long" if ms is None else f"{ms:.0f} ms"))
        finally:
            job.drop_database(admin)
    say("\n" + summary(records, options.samples))


if __name__ == "__main__":
    sys.exit(main())
