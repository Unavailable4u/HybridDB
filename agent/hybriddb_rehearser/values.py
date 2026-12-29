"""The values the application really sent, read from a sample of statements in the server log.

There is nothing to read unless `make values-on` was run. The values are replayed in the copy and then
forgotten: they are not saved, and the agent and the model never see them."""
import glob
import json
import os
import random
import re
from datetime import datetime, timezone

DIRECTORY = "hybriddb_log"
MIN_VALUES = 5          # fewer than this says too little about what the application asks for

_LITERAL = r"('(?:[^']|'')*'|-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?|true|false)"
_MESSAGE = re.compile(r"duration: [\d.]+ ms  (?:statement|execute [^:]*): (.*)", re.DOTALL)
_PARAMETER = re.compile(r"\$(\d+) = ('(?:[^']|'')*'|NULL)")


def _text(literal: str) -> str:
    return literal[1:-1].replace("''", "'") if literal.startswith("'") else literal


def _plain(statement: str) -> str:
    return " ".join(statement.split()).rstrip("; ")


class Matcher:
    """Finds the values of one recorded query (with $1, $2...) in a line of the log."""

    def __init__(self, query: str):
        self.query, self.order, pattern = _plain(query), [], []
        for part in re.split(r"(\$\d+|\s+)", self.query):
            if re.fullmatch(r"\$\d+", part):
                self.order.append(int(part[1:]))
                pattern.append(_LITERAL)
            else:
                pattern.append(r"\s+" if part.isspace() else re.escape(part))
        self.pattern = re.compile("".join(pattern) + r"[\s;]*", re.IGNORECASE)

    def values(self, entry: dict) -> tuple | None:
        message = _MESSAGE.fullmatch(entry.get("message") or "")
        if not message:
            return None
        sent = message[1].strip()
        if _plain(sent) == self.query:          # sent with parameters: the values are listed apart
            found = {int(n): v for n, v in _PARAMETER.findall(entry.get("detail") or "")}
        else:                                   # sent with the values written into the text
            match = self.pattern.fullmatch(sent)
            if not match:
                return None
            found = dict(zip(self.order, match.groups()))
        numbers = sorted(set(self.order))
        if not numbers or any(found.get(n, "NULL") == "NULL" for n in numbers):
            return None
        return tuple(_text(found[n]) for n in numbers)


def _recent(entry: dict, since: datetime) -> bool:
    stamp = entry.get("timestamp") or ""
    if not stamp.endswith((" UTC", " GMT")):    # `make values-on` sets the log to UTC
        return False
    written = datetime.strptime(stamp[:-4], "%Y-%m-%d %H:%M:%S.%f").replace(tzinfo=timezone.utc)
    return written >= since


def read(data_directory: str, database: str, queries: dict[str, str], since: datetime,
         samples: int) -> dict[str, list[tuple]]:
    """Up to `samples` of the logged values for each query, picked evenly from all those logged since `since`."""
    matchers = {key: Matcher(query) for key, query in queries.items()}
    found = {key: [] for key in queries}
    for path in sorted(glob.glob(os.path.join(data_directory, DIRECTORY, "*.json"))):
        with open(path, encoding="utf-8", errors="replace") as handle:
            for line in handle:
                if "duration:" not in line:
                    continue
                try:
                    entry = json.loads(line)
                except ValueError:              # a line still being written
                    continue
                if entry.get("dbname") != database or not _recent(entry, since):
                    continue
                for key, matcher in matchers.items():
                    values = matcher.values(entry)
                    if values is not None:
                        found[key].append(values)
    return {key: random.Random(42).sample(rows, min(samples, len(rows)))
            for key, rows in found.items() if len(rows) >= MIN_VALUES}
