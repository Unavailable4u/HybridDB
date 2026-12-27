"""Cheap, deterministic checks. These run with or without a model."""
import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Advice:
    kind: str
    target: str
    title: str
    reason: str
    suggested_sql: str | None = None

    @property
    def risk(self) -> int:
        return classify_risk(self.suggested_sql)


def quote_ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def classify_risk(sql: str | None) -> int:
    """Risk is decided here, in code, never by the model. Unknown statements are the riskiest."""
    if not sql or not sql.strip():
        return 0
    statements = [s for s in (part.strip() for part in sql.split(";")) if s]
    return max((_classify_one(" ".join(s.lower().split())) for s in statements), default=0)


def _outside_brackets(s: str) -> str:
    """Drop bracketed text, so the commas that remain separate whole actions."""
    previous = None
    while previous != s:
        previous, s = s, re.sub(r"\([^()]*\)", "", s)
    return s


def _classify_one(s: str) -> int:
    if "--" in s or "/*" in s:
        return 4
    if re.match(r"(vacuum \(analyze\)|vacuum analyze|analyze)\b", s):
        return 1
    if re.match(r"create index concurrently\b", s):
        return 1
    if re.search(r"\bcascade\b", s):
        return 4
    # A plain CREATE INDEX blocks writes while it builds.
    if re.match(r"(create index|create unique index|create materialized view|create view|create table|drop index)\b", s):
        return 2
    # Adding one column is the only table change known to be safe. SET UNLOGGED, for one, can lose every row.
    if re.match(r"alter table\b", s):
        outer = _outside_brackets(s)
        adds_column = re.match(r"alter table (if exists )?(only )?[\w.\"]+ add column\b", outer)
        return 3 if adds_column and "," not in outer else 4
    return 4


def check(observation: dict, history_days: float, unused_index_days: int) -> list[Advice]:
    found: list[Advice] = []

    for t in observation["tables"]:
        full = f'{quote_ident(t["schema"])}.{quote_ident(t["name"])}'
        target = f'{t["schema"]}.{t["name"]}'
        scans = t["seq_scan"] or 0
        if scans >= 20 and scans > t["idx_scan"] and t["seq_tup_read"] / scans >= 10_000:
            found.append(Advice(
                "full_table_reads", target, f"{target} is often read in full",
                f"{scans} full scans, about {t['seq_tup_read'] // scans} rows each, against "
                f"{t['idx_scan']} index scans. Look for a filter column that needs an index.",
            ))
        if t.get("agent_can_read"):
            found.append(Advice(
                "agent_can_read", target, f"The agent's role is able to read {target}",
                "A grant to PUBLIC or to the role allows it. The agent does not read rows, "
                "but revoke the grant if it should not be able to.",
            ))
        if t["n_dead_tup"] >= 10_000 and t["n_dead_tup"] > 0.2 * max(t["n_live_tup"], 1):
            found.append(Advice(
                "dead_rows", target, f"{target} has many dead rows",
                f"{t['n_dead_tup']} dead rows against {t['n_live_tup']} live ones.",
                f"VACUUM (ANALYZE) {full}",
            ))

    if history_days >= unused_index_days:
        for i in observation["indexes"]:
            if i["idx_scan"] == 0 and not i["is_unique"] and i["bytes"] >= 8 * 1024 * 1024:
                name = f'{quote_ident(i["schema"])}.{quote_ident(i["name"])}'
                target = f'{i["schema"]}.{i["name"]}'
                found.append(Advice(
                    "unused_index", target, f"Index {target} has not been used",
                    f"No scans recorded and it takes {i['bytes'] // (1024 * 1024)} MB. "
                    "Check read replicas and rare jobs before removing it.",
                    f"DROP INDEX CONCURRENTLY {name}",
                ))
    return found
