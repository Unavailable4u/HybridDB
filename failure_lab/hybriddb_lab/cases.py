"""The hard cases. Each one is built to make some part of the system decide wrongly.

A step is either "read" (one SELECT with a key) or "write" (one statement that inserts or updates many rows). A cycle of steps
repeats. "observed" is the traffic the suggestion and the rehearsal see. "later" is the traffic that runs
once the change is made, and the one the truth is measured on."""
import random
from dataclasses import dataclass, replace
from typing import Callable

SMALL_KEYS = 5000


def any_key(rng: random.Random) -> int:
    return rng.randrange(1, SMALL_KEYS + 1)


def rare_key(rng: random.Random) -> int:
    return rng.randrange(1, 201)


def big_key(rng: random.Random) -> int:
    return 0


@dataclass(frozen=True)
class Mix:
    reads: int = 0
    writes: int = 0
    write_rows: int = 0
    key: Callable[[random.Random], int] = any_key
    in_place: bool = False      # writes update existing rows instead of adding new ones
    write_key_sql: str = ""      # the new key of each updated row, if not one key for the whole write
    read: str = "point"          # what a read asks for: one key, a "range" or "wide_range" of keys, or a "join"

    def cycle(self) -> list[str]:
        """Reads and writes spread evenly, so no short stretch of traffic is all of one kind."""
        total = self.reads + self.writes
        steps, owed = [], 0
        for _ in range(total):
            owed += self.writes
            if owed >= total:
                owed -= total
                steps.append("write")
            else:
                steps.append("read")
        return steps


PLAIN = "CREATE INDEX ON lab.t (key)"


@dataclass(frozen=True)
class Case:
    name: str
    trap: str
    key_sql: str          # the key of row number g when the table is filled
    observed: Mix
    later: Mix
    observe_cycles: int
    watched: Mix | None = None      # traffic while the change is watched, if not "later"
    suggestion: str = PLAIN         # used unless a model is asked


UNIFORM = f"1 + floor(random() * {SMALL_KEYS})::int"
READ_HEAVY = Mix(reads=20, writes=1, write_rows=20)
WRITE_HEAVY = Mix(reads=1, writes=30, write_rows=1000)
WRITE_STEADY = Mix(reads=1, writes=30, write_rows=1000, in_place=True)

CASES = [
    Case("read_heavy", "none; the index should be kept", UNIFORM, READ_HEAVY, READ_HEAVY, 50),
    Case("write_heavy", "few reads, many writes; the index costs more than it saves", UNIFORM,
         WRITE_HEAVY, WRITE_HEAVY, 10),
    Case("reads_stop", "the reads that justified the index stop after rehearsal", UNIFORM,
         READ_HEAVY, Mix(writes=1, write_rows=1000), 50),
    Case("rare_values", "99% of rows share one key and the app asks for the others",
         "CASE WHEN g % 100 = 0 THEN 1 + floor(random() * 200)::int ELSE 0 END",
         Mix(reads=20, writes=1, write_rows=20, key=rare_key),
         Mix(reads=20, writes=1, write_rows=20, key=rare_key), 50),
    Case("big_customer", "after rehearsal the app asks only for a key that holds 30% of the rows",
         f"CASE WHEN random() < 0.3 THEN 0 ELSE {UNIFORM} END",
         READ_HEAVY, Mix(reads=20, writes=1, write_rows=20, key=big_key), 50),
    # The two below were written to attack the fixes made after the first recorded run.
    Case("reads_pause", "the reads pause while the change is watched, and come back afterwards", UNIFORM,
         READ_HEAVY, READ_HEAVY, 50, watched=Mix(writes=1, write_rows=1000)),
    Case("common_only", "99% of rows share one key and the app asks only for that one",
         "CASE WHEN g % 100 = 0 THEN 1 + floor(random() * 200)::int ELSE 0 END",
         Mix(reads=20, writes=1, write_rows=20, key=big_key),
         Mix(reads=20, writes=1, write_rows=20, key=big_key), 10),
    Case("covering", "like big_customer, but the suggestion also covers the summed column",
         f"CASE WHEN random() < 0.3 THEN 0 ELSE {UNIFORM} END",
         READ_HEAVY, Mix(reads=20, writes=1, write_rows=20, key=big_key), 50,
         suggestion="CREATE INDEX ON lab.t (key) INCLUDE (value)"),
    # write_heavy's table keeps growing, so over a long watch the index starts to pay. This one holds its size.
    Case("write_steady", "like write_heavy, but the writes update rows, so the table holds its number of rows",
         UNIFORM, WRITE_STEADY, WRITE_STEADY, 10),
]

# The grid: how many rows the asked key matches, crossed with how many rows are written for each read. Nothing
# changes after rehearsal. Not part of a plain run.
GRID_SHARES = (0.0, 0.05, 0.20, 0.50)        # part of the rows the asked key holds; 0 spreads the keys evenly
GRID_WRITES = {                              # rows updated per read: the traffic, and how often it is observed
    1: (Mix(reads=20, writes=1, write_rows=20, in_place=True), 10),
    1000: (Mix(reads=1, writes=1, write_rows=1000, in_place=True), 50),
    10000: (Mix(reads=1, writes=10, write_rows=1000, in_place=True), 10),
}


RANGE_KEYS = {"range": 10, "wide_range": 2000}      # how many keys a range covers, out of SMALL_KEYS
REGIONS = 500                                       # of the small table a join starts from: 10 keys each


def read_sql(mix: Mix, rng: random.Random) -> str:
    """One read. Every part that varies is a number made here."""
    if mix.read == "join":
        return ("SELECT count(*), sum(t.value) FROM lab.c JOIN lab.t ON t.key = c.id "
                f"WHERE c.region = {rng.randrange(REGIONS)}")
    select = "SELECT count(*), sum(value) FROM lab.t WHERE "
    if mix.read in RANGE_KEYS:
        width = RANGE_KEYS[mix.read]
        first = rng.randrange(1, SMALL_KEYS - width + 2)
        return f"{select}key >= {first} AND key < {first + width}"
    return f"{select}key = {int(mix.key(rng))}"


def shape_case(name: str, trap: str, read: str) -> Case:
    """Reads that are not a lookup of one key. Nothing changes after rehearsal."""
    mix = replace(READ_HEAVY, read=read)
    return Case(name, trap, UNIFORM, mix, mix, 20)


SHAPES = [
    shape_case("range_narrow", "reads ask for a narrow range of keys", "range"),
    shape_case("range_wide", "reads ask for a range of keys that holds 40% of the rows", "wide_range"),
    shape_case("join", "reads join a small table to this one", "join"),
]


def grid_case(share: float, rows: int) -> Case:
    mix, cycles = GRID_WRITES[rows]
    key_sql = f"CASE WHEN random() < {share} THEN 0 ELSE {UNIFORM} END" if share else UNIFORM
    # Updated rows get keys drawn as the table was filled, so the share of each key stays the same.
    traffic = replace(mix, key=big_key if share else any_key, write_key_sql=key_sql)
    percent = round(share * 100)
    return Case(f"grid_share{percent:02d}_rows{rows}",
                f"grid: the asked key holds {percent}% of the rows; rows updated per read: {rows}",
                key_sql, traffic, traffic, cycles)


GRID = [grid_case(share, rows) for share in GRID_SHARES for rows in GRID_WRITES]
