"""Which indexes the benchmark tries. No database needed."""
from hybriddb_rehearser import logic


def searching(queries: dict[int, str], table: str, column: str) -> list[int]:
    """The queries that could use an index beginning with this column."""
    return [n for n, q in queries.items() if logic.reads_table(q, "public", table) and logic.looks_up(q, column)]


def candidate_columns(columns: list[tuple[str, str]], indexed: set[tuple[str, str]],
                      queries: dict[int, str]) -> list[tuple[str, str]]:
    """Every column some query searches by, unless an index already begins with it. No choosing by hand."""
    return [(t, c) for t, c in columns if (t, c) not in indexed and searching(queries, t, c)]
