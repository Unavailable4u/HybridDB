"""Reads statistics and structure. Never reads rows from user tables."""
import re

TABLES = """
SELECT s.relid::bigint AS relid, s.schemaname AS schema, s.relname AS name,
       s.seq_scan, s.seq_tup_read, coalesce(s.idx_scan, 0) AS idx_scan,
       s.n_live_tup, s.n_dead_tup, s.n_tup_ins, s.n_tup_upd, pg_total_relation_size(s.relid) AS bytes,
       has_schema_privilege(s.schemaname, 'USAGE') AND has_table_privilege(s.relid, 'SELECT') AS agent_can_read,
       (SELECT jsonb_agg(a.attname || ' ' || format_type(a.atttypid, a.atttypmod) ORDER BY a.attnum)
          FROM pg_attribute a
         WHERE a.attrelid = s.relid AND a.attnum > 0 AND NOT a.attisdropped) AS columns
  FROM pg_stat_user_tables s
 WHERE s.schemaname <> 'hybriddb'
 ORDER BY s.seq_tup_read DESC
 LIMIT 200
"""

INDEXES = """
SELECT s.schemaname AS schema, s.relname AS table, s.indexrelname AS name,
       s.idx_scan, pg_relation_size(s.indexrelid) AS bytes,
       i.indisunique AS is_unique, i.indisvalid AS is_valid, pg_get_indexdef(s.indexrelid) AS definition
  FROM pg_stat_user_indexes s
  JOIN pg_index i ON i.indexrelid = s.indexrelid
 WHERE s.schemaname <> 'hybriddb'
 ORDER BY bytes DESC
 LIMIT 500
"""

STATEMENTS = """
SELECT queryid::text AS id, query, calls, round(total_ms::numeric, 2)::float AS total_ms,
       round(mean_ms::numeric, 3)::float AS mean_ms, rows
  FROM hybriddb.statement_stats()
 WHERE query ~* '^\\s*(select|insert|update|delete|with)\\y'
   AND query !~* '(\\ypg_|information_schema|hybriddb)'
 ORDER BY total_ms DESC
 LIMIT 15
"""

# One pattern, read left to right, so a quote inside a comment cannot hide a later literal.
_SENSITIVE = re.compile(
    r"(?P<comment>/\*.*?\*/|--[^\n]*)"
    r'|(?P<name>"(?:[^"]|"")*")'
    r"|(?P<dollar>(?P<tag>\$(?:[A-Za-z_]\w*)?\$).*?(?P=tag))"
    r"|(?P<string>[Ee]'(?:[^'\\]|\\.|'')*'|'(?:[^']|'')*')"
    r"|(?P<number>(?<![\w$.])(?:0[xXoObB][0-9A-Fa-f_]+|\d[\d_]*(?:\.\d*)?(?:[eE][+-]?\d+)?))",
    re.DOTALL,
)


def _replace(match: re.Match) -> str:
    if match.group("name"):
        return match.group("name")
    if match.group("comment"):
        return " "
    return "?" if match.group("number") else "'?'"


def redact(query: str) -> str:
    """Remove comments, strings and numbers, which could carry user data. $1-style markers stay."""
    return " ".join(_SENSITIVE.sub(_replace, query).split())[:600]


def collect(conn) -> dict:
    tables = conn.execute(TABLES).fetchall()
    indexes = conn.execute(INDEXES).fetchall()
    statements = conn.execute(STATEMENTS).fetchall()
    for statement in statements:
        statement["query"] = redact(statement["query"])
    for index in indexes:
        index["definition"] = redact(index["definition"])  # partial indexes can hold literals
    return {"tables": tables, "indexes": indexes, "statements": statements}
