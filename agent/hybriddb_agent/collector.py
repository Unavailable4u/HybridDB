"""Reads statistics and structure. Never reads rows from user tables."""
import re

TABLES = """
SELECT s.schemaname AS schema, s.relname AS name,
       s.seq_scan, s.seq_tup_read, coalesce(s.idx_scan, 0) AS idx_scan,
       s.n_live_tup, s.n_dead_tup, pg_total_relation_size(s.relid) AS bytes,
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
       i.indisunique AS is_unique, pg_get_indexdef(s.indexrelid) AS definition
  FROM pg_stat_user_indexes s
  JOIN pg_index i ON i.indexrelid = s.indexrelid
 WHERE s.schemaname <> 'hybriddb'
 ORDER BY bytes DESC
 LIMIT 500
"""

STATEMENTS = """
SELECT query, calls, round(total_exec_time::numeric, 2)::float AS total_ms,
       round(mean_exec_time::numeric, 3)::float AS mean_ms, rows
  FROM public.pg_stat_statements
 WHERE dbid = (SELECT oid FROM pg_database WHERE datname = current_database())
   AND userid <> (SELECT oid FROM pg_roles WHERE rolname = current_user)
   AND query ~* '^\\s*(select|insert|update|delete|with)\\y'
   AND query !~* '(pg_catalog|pg_stat|information_schema|hybriddb)'
 ORDER BY total_exec_time DESC
 LIMIT 15
"""

# One pattern, read left to right, so a quote inside a comment cannot hide a later literal.
_SENSITIVE = re.compile(
    r"(?P<comment>/\*.*?\*/|--[^\n]*)"
    r"|(?P<dollar>(?P<tag>\$(?:[A-Za-z_]\w*)?\$).*?(?P=tag))"
    r"|(?P<string>[Ee]'(?:[^'\\]|\\.|'')*'|'(?:[^']|'')*')",
    re.DOTALL,
)


def redact(query: str) -> str:
    """Remove comments and string literals, which could carry user data."""
    query = _SENSITIVE.sub(lambda m: " " if m.group("comment") else "'?'", query)
    return " ".join(query.split())[:600]


def collect(conn) -> dict:
    tables = conn.execute(TABLES).fetchall()
    indexes = conn.execute(INDEXES).fetchall()
    statements = conn.execute(STATEMENTS).fetchall()
    for statement in statements:
        statement["query"] = redact(statement["query"])
    for index in indexes:
        index["definition"] = redact(index["definition"])  # partial indexes can hold literals
    return {"tables": tables, "indexes": indexes, "statements": statements}
