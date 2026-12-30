"""The statements the application really sent, read from a sample of them in the server log.

There is nothing to read unless `make values-on` was run. The statements are replayed in the copy and then
forgotten: they are not saved, and the agent and the model never see them."""
import glob
import json
import os
import random
import re
from collections import Counter
from datetime import datetime, timezone

DIRECTORY = "hybriddb_log"
MIN_VALUES = 5          # fewer than this says too little, where values can be guessed instead

_MESSAGE = re.compile(r"duration: [\d.]+ ms  (?:statement|execute [^:]*): (.*)", re.DOTALL)
_PARAMETER = re.compile(r"\$(\d+) = ('(?:[^']|'')*'|NULL)")


def _value(literal: str) -> str | None:
    return None if literal == "NULL" else literal[1:-1].replace("''", "'")


def sent(entry: dict) -> tuple[str, tuple] | None:
    """The statement a log line holds, as the application sent it, and the values sent apart from it."""
    message = _MESSAGE.fullmatch(entry.get("message") or "")
    if not message:
        return None
    statement = message[1].strip().rstrip("; \n\t")
    # A semicolon left inside could mean a second statement, and running that again could do more than read.
    if ";" in statement:
        return None
    found = {int(n): v for n, v in _PARAMETER.findall(entry.get("detail") or "")}
    return statement, tuple(_value(found[n]) for n in sorted(found))


def _recent(entry: dict, since: datetime) -> bool:
    stamp = entry.get("timestamp") or ""
    if not stamp.endswith((" UTC", " GMT")):    # `make values-on` sets the log to UTC
        return False
    written = datetime.strptime(stamp[:-4], "%Y-%m-%d %H:%M:%S.%f").replace(tzinfo=timezone.utc)
    return written >= since


def read(data_directory: str, database: str, ids, since: datetime, samples: int) -> dict[str, list[tuple]]:
    """For each query id, up to `samples` of the calls logged since `since`, picked evenly from all of them.

    Calls that are the same are put together: (statement, values, how many of the picked calls it stands for)."""
    found = {str(key): [] for key in ids}
    for path in sorted(glob.glob(os.path.join(data_directory, DIRECTORY, "*.json"))):
        with open(path, encoding="utf-8", errors="replace") as handle:
            for line in handle:
                if "duration:" not in line:
                    continue
                try:
                    entry = json.loads(line)
                except ValueError:              # a line still being written
                    continue
                calls = found.get(str(entry.get("query_id")))
                if calls is None or entry.get("dbname") != database or not _recent(entry, since):
                    continue
                call = sent(entry)
                if call:
                    calls.append(call)
    result = {}
    for key, calls in found.items():
        if calls:
            picked = random.Random(42).sample(calls, min(samples, len(calls)))
            result[key] = [(statement, values, n) for (statement, values), n in Counter(picked).items()]
    return result
