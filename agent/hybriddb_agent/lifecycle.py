"""Keeps model advice steady: one entry per action, closed for a stated reason and not by chance."""
from hybriddb_rehearser.logic import Action, parse

from .rules import Advice


def target_of(action: Action) -> str:
    target = f"{action.schema}.{action.table}"
    if action.kind == "index":
        target += f"({', '.join(name + order for name, order in action.columns)})"
        if action.include:
            target += f" include ({', '.join(action.include)})"
    return target


def canonical(advice: Advice) -> Advice:
    """Give the same action the same identity and statement, however the model words it."""
    action = parse(advice.suggested_sql)
    if action is None:
        return advice
    name = f"idx_{action.table}_{'_'.join(action.key_names)}"
    if action.include:
        name += f"_incl_{'_'.join(action.include)}"
    statement = action.sql(name[:63])
    if action.kind == "index":
        statement = statement.replace("CREATE INDEX", "CREATE INDEX CONCURRENTLY", 1)
    return Advice(action.kind, target_of(action), advice.title, advice.reason, statement)


def covered(action: Action, definitions: list[str]) -> bool:
    """True if an existing index already does what the suggested one would."""
    for definition in definitions:
        have = parse(definition.replace("CREATE UNIQUE INDEX", "CREATE INDEX", 1))
        if (have and have.kind == "index" and (have.schema, have.table) == (action.schema, action.table)
                and have.columns[:len(action.columns)] == action.columns
                and set(action.include) <= set(have.all_names)):
            return True
    return False


def not_repeated(rows: list[dict], answer: list[Advice]) -> list[int]:
    """Suggestions code cannot match by action, so only the model's own wording identifies them.
    Keeping those would pile up copies, so they last only as long as the model repeats them."""
    repeated = {(a.kind, a.target) for a in answer}
    return [r["id"] for r in rows
            if parse(r["suggested_sql"]) is None and (r["kind"], r["target"]) not in repeated]


def reason_to_close(sql: str | None, tables: set[tuple[str, str]], definitions: list[str],
                    days_unseen: float, max_days: int) -> str | None:
    action = parse(sql)
    if action is not None:
        if (action.schema, action.table) not in tables:
            return "the table is gone"
        if action.kind == "index" and covered(action, definitions):
            return "an index already does this"
    if days_unseen > max_days:
        return f"not suggested again for {max_days} days"
    return None
