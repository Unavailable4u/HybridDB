import json
import os
import random
import tempfile
import unittest
from datetime import datetime, timezone

from hybriddb_agent.collector import redact
from hybriddb_applier.measure import delta, judge_live, judge_unused, kind_of, pair
from hybriddb_lab.candidates import candidate_columns, searching
from hybriddb_lab.jobplan import (done_records, plan_shape, plans_that_changed, spreads, make_plan, table_rows, used_columns, watch_seconds)
from hybriddb_lab.cases import CASES, GRID, SHAPES, Mix, grid_case, read_sql
from hybriddb_lab.score import (gap_table, built_for_nothing, compare, decisions, interval, judged, label, outcome, relabel,
                               rule, second_cell, stops)
from hybriddb_agent.lifecycle import canonical, not_repeated, reason_to_close
from hybriddb_agent.model import build_prompt
from hybriddb_agent.model import parse
from hybriddb_agent.rules import Advice, check, classify_risk
from hybriddb_rehearser.values import read as read_values, sent
from hybriddb_rehearser.logic import average, plan_uses, counted, looks_up, per_call, reads_table, bind_columns, combine, drop_redundant, judge, parse as parse_action, since, smaller_versions, weigh_writes


def table(**changes):
    row = dict(schema="shop", name="orders", seq_scan=0, seq_tup_read=0, idx_scan=0,
               n_live_tup=200_000, n_dead_tup=0, bytes=1, columns=["id bigint"])
    return {**row, **changes}


class RiskTests(unittest.TestCase):
    def test_levels(self):
        self.assertEqual(classify_risk(None), 0)
        self.assertEqual(classify_risk("CREATE INDEX CONCURRENTLY i ON t (a)"), 1)
        self.assertEqual(classify_risk("DROP INDEX CONCURRENTLY i"), 2)
        self.assertEqual(classify_risk("ALTER TABLE t ADD COLUMN a int"), 3)

    def test_data_loss_is_level_4(self):
        for sql in ("DROP TABLE t", "TRUNCATE t", "DELETE FROM t",
                    "ALTER TABLE t DROP COLUMN a", "alter table t alter column a type int"):
            self.assertEqual(classify_risk(sql), 4, sql)

    def test_other_table_changes_are_level_4(self):
        for sql in ("ALTER TABLE shop.orders SET UNLOGGED", "ALTER TABLE t DISABLE TRIGGER ALL",
                    "ALTER TABLE t ADD COLUMN a int, SET UNLOGGED"):
            self.assertEqual(classify_risk(sql), 4, sql)
        self.assertEqual(classify_risk("ALTER TABLE t ADD COLUMN a numeric(10,2)"), 3)

    def test_an_index_build_that_blocks_writes_is_not_level_1(self):
        self.assertEqual(classify_risk("CREATE INDEX i ON t (a)"), 2)

    def test_a_safe_statement_cannot_hide_a_dangerous_one(self):
        self.assertEqual(classify_risk("ANALYZE t; DROP TABLE t"), 4)
        self.assertEqual(classify_risk("-- create index\nDROP TABLE t"), 4)


class RuleTests(unittest.TestCase):
    def test_full_table_reads(self):
        seen = {"tables": [table(seq_scan=60, seq_tup_read=12_000_000)], "indexes": []}
        self.assertEqual([a.kind for a in check(seen, 0, 7)], ["full_table_reads"])

    def test_small_table_is_ignored(self):
        seen = {"tables": [table(seq_scan=500, seq_tup_read=50_000)], "indexes": []}
        self.assertEqual(check(seen, 0, 7), [])

    def test_unused_index_needs_history(self):
        index = dict(schema="shop", table="orders", name="i", idx_scan=0, bytes=10 ** 8,
                     is_unique=False, definition="")
        seen = {"tables": [], "indexes": [index]}
        self.assertEqual(check(seen, 1, 7), [])
        self.assertEqual(check(seen, 8, 7)[0].risk, 2)


class PrivacyAndModelTests(unittest.TestCase):
    def test_literals_and_comments_are_removed(self):
        out = redact("SELECT * FROM u WHERE email = 'a@b.com' -- call 017\n AND x = $$secret$$")
        for secret in ("a@b.com", "017", "secret"):
            self.assertNotIn(secret, out)

    def test_a_quote_in_a_comment_does_not_expose_a_literal(self):
        self.assertNotIn("hunter2", redact("SELECT 1 -- don't\n WHERE p = 'hunter2'"))

    def test_numbers_are_removed_but_markers_and_names_stay(self):
        out = redact('SELECT "o\'brien", t2.a FROM t2 WHERE ssn = 987654321 AND n = $1 AND m = \'hunter2\'')
        self.assertNotIn("987654321", out)
        self.assertNotIn("hunter2", out)
        for kept in ('"o\'brien"', "t2.a", "$1"):
            self.assertIn(kept, out)

    def test_the_prompt_has_no_row_values_or_query_ids(self):
        seen = {"tables": [], "indexes": [], "statements": [{"id": "77", "query": "SELECT $1", "calls": 1}]}
        self.assertNotIn("77", build_prompt(seen))

    def test_model_cannot_set_its_own_risk(self):
        reply = ('[{"kind":"k","target":"t","title":"x","reason":"y",'
                 '"suggested_sql":"DROP TABLE t","risk":1}]')
        self.assertEqual(parse(reply)[0].risk, 4)


class RehearsalTests(unittest.TestCase):
    QUERY = "SELECT count(*), sum(total) FROM shop.orders WHERE customer_id = $1"

    def test_only_known_actions_are_run(self):
        action = parse_action("CREATE INDEX CONCURRENTLY i ON shop.orders (customer_id, total)")
        self.assertEqual(action.sql("t"), 'CREATE INDEX "t" ON "shop"."orders" ("customer_id", "total")')
        self.assertEqual(parse_action("ANALYZE shop.orders;").kind, "analyze")
        for text in ("DROP TABLE shop.orders", "ALTER TABLE shop.orders SET UNLOGGED",
                     "CREATE INDEX ON shop.orders (lower(name))", "ANALYZE shop.orders; DROP TABLE shop.orders",
                     "CREATE INDEX ON shop.orders (id) WHERE total > 0"):
            self.assertIsNone(parse_action(text), text)

    def test_which_queries_can_be_replayed(self):
        self.assertEqual(bind_columns(self.QUERY, "shop", "orders"), ["customer_id"])
        for query in ("SELECT * FROM shop.orders WHERE total > $1", "SELECT * FROM shop.orders, t WHERE id = $1",
                      "SELECT * FROM shop.orders o, t WHERE o.id = $1", "SELECT * FROM shop.orders_old WHERE id = $1",
                      "DELETE FROM shop.orders WHERE id = $1"):
            self.assertIsNone(bind_columns(query, "shop", "orders"), query)

    def test_verdicts(self):
        self.assertEqual(judge([10.0], [0.5], [60])[0], "verified")
        self.assertEqual(judge([10.0], [9.5], [60])[0], "rejected")
        self.assertEqual(judge([0.02], [0.01], [60])[0], "rejected")        # noise
        self.assertEqual(judge([10.0, 1.0], [1.0, 5.0], [60, 1])[0], "rejected")

    def test_the_gain_is_judged_on_the_queries_that_search_by_the_column(self):
        index = parse_action("CREATE INDEX ON public.t (mode)")
        queries = ["SELECT count(*) FROM t WHERE mode = $1", "SELECT sum(price) FROM t"]
        self.assertEqual(counted(index, queries), [True, False])
        self.assertEqual(counted(index, queries[1:]), [True])             # none recognised: all count
        self.assertEqual(counted(parse_action("ANALYZE public.t"), queries), [True, True])
        # A large query the index cannot serve must not hide the gain of the one it can.
        self.assertEqual(judge([40.0, 300.0], [20.0, 300.0], [1, 1])[0], "rejected")
        self.assertEqual(judge([40.0, 300.0], [20.0, 300.0], [1, 1], [True, False])[0], "verified")
        # It still counts if the index makes it slower.
        self.assertIn("slower", judge([40.0, 10.0], [20.0, 20.0], [1, 1], [True, False])[1])

    def test_a_query_that_did_not_use_the_index_cannot_have_gained_from_it(self):
        self.assertTrue(plan_uses({"Node Type": "Hash Join", "Plans": [{"Node Type": "Seq Scan"},
                                   {"Node Type": "Bitmap Index Scan", "Index Name": "new"}]}, "new"))
        self.assertFalse(plan_uses({"Node Type": "Index Scan", "Index Name": "old"}, "new"))
        verdict, summary, ratio = judge([178.0], [140.0], [1], [True], [False])
        self.assertEqual((verdict, ratio), ("rejected", 1.0))
        self.assertIn("used the index", summary)
        # Of two searching queries, only the one that used it brings a gain.
        self.assertEqual(judge([100.0, 100.0], [70.0, 70.0], [1, 1], None, [True, False])[2], 0.85)
        self.assertEqual(judge([100.0, 100.0], [50.0, 70.0], [1, 1], None, [True, False])[0], "verified")
        # A query found using the index is counted even if its text does not show it searching by the column.
        index = parse_action("CREATE INDEX ON public.t (mode)")
        self.assertEqual(counted(index, ["SELECT max(x) FROM t WHERE mode = $1", "SELECT 1 FROM t"], [False, True]),
                         [True, True])
        self.assertEqual(average([10.0, 2.0], [20.0, 4.0]), [15.0, 3.0])

    def test_smaller_versions_are_tried(self):
        action = parse_action("CREATE INDEX ON t (a, b) INCLUDE (c)")
        self.assertEqual([x.all_names for x in smaller_versions(action)], [["a"], ["a", "b"]])
        self.assertEqual(smaller_versions(parse_action("CREATE INDEX ON t (a)")), [])

    def test_writes_are_weighed_against_reads(self):
        self.assertTrue(weigh_writes(3000.0, 900.0)[0])
        self.assertFalse(weigh_writes(300.0, 900.0)[0])
        self.assertEqual((since(10, 4), since(3, 10), since(5, None)), (6, 3, 5))

    def test_the_bigger_index_must_earn_its_place(self):
        def result(number, sql, after_ms):
            return {"advice_id": number, "action": parse_action(sql), "verdict": "verified",
                    "after_ms": after_ms, "summary": ""}
        small = result(1, "CREATE INDEX ON t (a)", 0.043)
        big = result(2, "CREATE INDEX ON t (a, b)", 0.030)      # 30% faster, but by too little to matter
        drop_redundant([small, big])
        self.assertEqual((small["verdict"], big["verdict"]), ("verified", "redundant"))
        small, big = result(1, "CREATE INDEX ON t (a)", 5.0), result(2, "CREATE INDEX ON t (a, b)", 0.5)
        drop_redundant([big, small])
        self.assertEqual((small["verdict"], big["verdict"]), ("redundant", "verified"))


class RealValueTests(unittest.TestCase):
    def entry(self, statement, detail=None, stamp="2026-01-02 10:00:00.000 UTC", database="d", query_id=7):
        return {"timestamp": stamp, "dbname": database, "detail": detail, "query_id": query_id,
                "message": f"duration: 1.250 ms  {statement}"}

    def test_a_statement_is_taken_as_it_was_sent(self):
        text = "SELECT 1 FROM t\n  WHERE d < date '1998-12-01' - interval '90' day AND k IN (1, 2)"
        self.assertEqual(sent(self.entry(f"statement: {text};")), (text, ()))

    def test_values_sent_apart_come_with_it(self):
        entry = self.entry("execute <unnamed>: SELECT $1, $2, $3",
                           "Parameters: $1 = '7', $2 = 'a, $1 = ''x'' end', $3 = NULL")
        self.assertEqual(sent(entry), ("SELECT $1, $2, $3", ("7", "a, $1 = 'x' end", None)))

    def test_what_is_not_one_statement_is_left_out(self):
        for statement in ("statement: SELECT 1; DROP TABLE t", "statement: SELECT 1; COMMIT; DELETE FROM t",
                          "parse <unnamed>: SELECT 1", "bind <unnamed>: SELECT 1"):
            self.assertIsNone(sent(self.entry(statement)), statement)

    def test_only_this_query_database_and_window_are_read(self):
        lines = [self.entry(f"statement: SELECT {n}") for n in range(6)]
        lines += [self.entry("statement: SELECT 0")] * 3
        lines.append(self.entry("statement: SELECT 100", database="other"))
        lines.append(self.entry("statement: SELECT 200", stamp="2025-01-01 00:00:00.000 UTC"))
        lines.append(self.entry("statement: SELECT 300", query_id=-8))
        with tempfile.TemporaryDirectory() as data:
            os.mkdir(os.path.join(data, "hybriddb_log"))
            with open(os.path.join(data, "hybriddb_log", "hybriddb-Fri.json"), "w") as log:
                log.write("".join(json.dumps(line) + "\n" for line in lines) + '{"duration: half a li')
            since = datetime(2026, 1, 1, tzinfo=timezone.utc)
            found = read_values(data, "d", ["7", "9"], since, 20)
            self.assertEqual(list(found), ["7"])
            self.assertEqual({statement: n for statement, _, n in found["7"]},
                             {"SELECT 0": 4, **{f"SELECT {n}": 1 for n in range(1, 6)}})
            self.assertEqual(sum(n for _, _, n in read_values(data, "d", ["7"], since, 3)["7"]), 3)

    def test_real_values_count_in_proportion(self):
        times = [[1.0], [1.0], [10.0]]
        self.assertEqual(per_call(times, real=True), 4.0)
        self.assertEqual(per_call(times, real=False), 1.0)
        self.assertEqual(per_call([[1.0], [10.0]], True, [3, 1]), 3.25)


class RangeAndJoinTests(unittest.TestCase):
    JOIN = "SELECT count(*) FROM lab.c JOIN lab.t ON t.key = c.id WHERE c.region = $1"
    RANGE = "SELECT count(*) FROM lab.t\n WHERE key >= $1 AND key < $2"

    def test_which_queries_read_the_table(self):
        for query in (self.JOIN, self.RANGE, "SELECT 1 FROM lab.c, lab.t WHERE t.key = c.id", "select * from t",
                      "WITH x AS (SELECT key FROM lab.t) SELECT * FROM x"):
            self.assertTrue(reads_table(query, "lab", "t"), query)
        for query in ("SELECT 1 FROM lab.t2", "SELECT 1 FROM other.t", "DELETE FROM lab.t", "SELECT 1 FROM lab.c"):
            self.assertFalse(reads_table(query, "lab", "t"), query)

    def test_the_column_must_be_searched_by(self):
        self.assertTrue(looks_up(self.JOIN, "key"))
        self.assertTrue(looks_up("SELECT * FROM t ORDER BY key LIMIT $1", "key"))
        self.assertFalse(looks_up("SELECT key FROM t WHERE id = $1", "key"))
        self.assertFalse(looks_up("SELECT * FROM t WHERE monkey = $1", "key"))

    def test_the_live_check_counts_ranges_and_joins(self):
        action = parse_action("CREATE INDEX ON lab.t (key)")
        self.assertEqual(kind_of(self.JOIN, action), "read")
        self.assertEqual(kind_of(self.RANGE, action), "read")
        self.assertIsNone(kind_of("SELECT count(*) FROM lab.t WHERE value > $1", action))

    def test_the_new_cases_send_what_they_say(self):
        texts = {case.name: read_sql(case.observed, random.Random(1)) for case in SHAPES}
        self.assertIn("JOIN lab.t", texts["join"])
        self.assertIn("key >= ", texts["range_narrow"])
        self.assertIn("key >= ", texts["range_wide"])


class BenchmarkTests(unittest.TestCase):
    QUERIES = {1: "SELECT sum(l_tax) FROM\n    lineitem\nWHERE\n    l_shipdate <= CAST('1998-09-02' AS date)",
               4: "SELECT count(*) FROM orders WHERE o_orderdate >= '1993-07-01' AND EXISTS "
                  "(SELECT * FROM lineitem WHERE l_orderkey = o_orderkey)"}

    def test_candidates_are_the_searched_columns_without_an_index(self):
        columns = [("lineitem", "l_orderkey"), ("lineitem", "l_tax"), ("lineitem", "l_shipdate"),
                   ("orders", "o_orderkey"), ("orders", "o_orderdate")]
        indexed = {("lineitem", "l_orderkey"), ("orders", "o_orderkey")}
        self.assertEqual(candidate_columns(columns, indexed, self.QUERIES),
                         [("lineitem", "l_shipdate"), ("orders", "o_orderdate")])
        self.assertEqual(searching(self.QUERIES, "orders", "o_orderdate"), [4])


class AdviceLifecycleTests(unittest.TestCase):
    TABLES = {("shop", "orders")}

    def test_the_same_action_is_one_entry(self):
        a = canonical(Advice("missing_index", "orders", "x", "y", "CREATE INDEX a ON shop.orders (customer_id);"))
        b = canonical(Advice("index_needed", "shop.orders", "p", "q",
                             "create index concurrently b on shop.orders(customer_id)"))
        self.assertEqual((a.kind, a.target, a.suggested_sql), (b.kind, b.target, b.suggested_sql))
        self.assertEqual(a.risk, 1)

    def test_other_suggestions_are_left_as_they_are(self):
        advice = Advice("k", "t", "x", "y", "DROP TABLE t")
        self.assertEqual(canonical(advice), advice)

    def test_unmatched_suggestions_do_not_pile_up(self):
        rows = [{"id": 1, "kind": "k", "target": "t", "suggested_sql": None},
                {"id": 2, "kind": "k", "target": "u", "suggested_sql": "VACUUM shop.orders"},
                {"id": 3, "kind": "index", "target": "v", "suggested_sql": "CREATE INDEX ON shop.orders (id)"}]
        self.assertEqual(not_repeated(rows, [Advice("k", "t", "x", "y")]), [2])

    def test_advice_closes_only_for_a_reason(self):
        sql = "CREATE INDEX ON shop.orders (customer_id)"
        longer = "CREATE INDEX i ON shop.orders USING btree (customer_id, total)"
        self.assertIsNone(reason_to_close(sql, self.TABLES, [], 1, 7))
        self.assertIn("index", reason_to_close(sql, self.TABLES, [longer], 1, 7))
        self.assertIn("gone", reason_to_close(sql, set(), [], 1, 7))
        self.assertIn("7 days", reason_to_close(sql, self.TABLES, [], 8, 7))
        other = "CREATE INDEX i ON shop.orders USING btree (total, customer_id)"
        self.assertIsNone(reason_to_close(sql, self.TABLES, [other], 1, 7))


class ApplyTests(unittest.TestCase):
    ACTION = parse_action("CREATE INDEX ON shop.orders (customer_id)")
    READ = "SELECT sum(total) FROM shop.orders WHERE customer_id = $1"
    WRITE = "INSERT INTO shop.orders (customer_id) VALUES ($1)"

    def row(self, query, calls, total_ms, rows=None):
        return {"query": query, "calls": calls, "total_ms": total_ms, "rows": calls if rows is None else rows}

    def judge(self, after_read_ms, after_write_ms=0.1, used=True, calls=100):
        before = {"r": self.row(self.READ, 100, 600.0), "w": self.row(self.WRITE, 100, 10.0)}
        after = {"r": self.row(self.READ, calls, after_read_ms * calls),
                 "w": self.row(self.WRITE, 100, after_write_ms * 100)}
        reads, writes, _ = pair(before, after, self.ACTION)
        return judge_live(reads, writes, used)[0]

    def test_which_statements_count(self):
        self.assertEqual(kind_of(self.READ, self.ACTION), "read")
        self.assertEqual(kind_of(self.WRITE, self.ACTION), "write")
        self.assertIsNone(kind_of("SELECT * FROM shop.orders WHERE total = $1", self.ACTION))
        self.assertIsNone(kind_of("INSERT INTO shop.orders_old VALUES ($1)", self.ACTION))

    def test_kept_only_if_it_helps_the_real_traffic(self):
        self.assertEqual(self.judge(0.1), "kept")
        self.assertEqual(self.judge(5.9), "removed")
        self.assertEqual(self.judge(9.0), "removed")
        self.assertEqual(self.judge(0.1, used=False), "removed")
        self.assertEqual(self.judge(0.1, after_write_ms=20.0), "removed")

    def test_too_little_traffic_decides_nothing(self):
        self.assertIsNone(self.judge(0.1, calls=10))

    def test_an_unused_index_goes_only_after_writes_and_time(self):
        self.assertIn("not used once", judge_unused(0, 5000, 100, 60))
        self.assertIsNone(judge_unused(1, 5000, 100, 60))     # used
        self.assertIsNone(judge_unused(0, 10, 100, 60))       # hardly any writes
        self.assertIsNone(judge_unused(0, 5000, 30, 60))      # too soon

    def test_a_gain_on_rare_values_counts_and_any_slowdown_rejects(self):
        none, fast = judge([10], [9.9], [1]), judge([10], [1], [1])
        slow = judge([1], [9], [1])
        self.assertEqual(combine(none, fast)[:2], ("spread", "verified"))
        self.assertEqual(combine(fast, fast)[:2], ("rows", "verified"))
        self.assertEqual(combine(none, none)[:2], ("rows", "rejected"))
        self.assertEqual(combine(fast, slow)[1], "rejected")

    def test_counters_are_compared_as_growth(self):
        grown = delta({"a": self.row("q", 15, 30.0)}, {"a": self.row("q", 10, 20.0)})
        self.assertEqual((grown["a"]["calls"], grown["a"]["total_ms"]), (5, 10.0))

    def test_writes_of_a_different_size_are_not_compared(self):
        before = {"w": self.row(self.WRITE, 1, 900.0, rows=200_000)}
        after = {"w": self.row(self.WRITE, 50, 20.0, rows=1000)}
        self.assertEqual(pair(before, after, self.ACTION)[1:], ([], 1))


class ExperimentTests(unittest.TestCase):
    def test_truth_needs_a_clear_difference(self):
        self.assertEqual([label(0.7, 0.85), label(0.95, 1.05), label(1.2, 1.4), label(0.82, 0.99)],
                         ["helps", "no difference", "hurts", "unclear"])
        self.assertEqual(interval([1.2] * 11), (1.2, 1.2, 1.2))
        middle, low, high = interval([0.8, 0.82, 0.85, 0.9, 0.95, 0.99, 1.0])
        self.assertTrue(low <= middle == 0.9 <= high)
        self.assertEqual(outcome(True, "unclear"), "unclear")

    def test_policies_are_scored_against_the_truth(self):
        kept = decisions("verified", "watching")
        self.assertEqual(kept, {"do nothing": False, "apply directly": True, "rehearse only": True,
                                "rehearse and watch": True})
        self.assertFalse(decisions("verified", "removed")["rehearse and watch"])
        self.assertFalse(decisions("rejected", None)["rehearse only"])
        self.assertEqual(outcome(True, "no difference"), "kept a useless or harmful index")
        self.assertEqual(outcome(False, "helps"), "missed a helpful index")
        self.assertEqual(outcome(False, "hurts"), "right")

    def test_a_smaller_index_is_judged_on_its_own_truth(self):
        record = {"decisions": decisions("verified", "kept"), "truth": {"label": "hurts"},
                  "truth_tried": {"label": "helps"}}
        self.assertEqual(judged(record, "rehearse and watch"), "right")
        self.assertEqual(judged(record, "apply directly"), "kept a useless or harmful index")
        record["truth_full"] = {"label": "hurts"}        # watching moved on to the suggested index
        self.assertEqual(judged(record, "rehearse and watch"), "kept a useless or harmful index")
        self.assertEqual(judged(record, "rehearse only"), "right")

    def test_live_check_alone_is_its_own_policy(self):
        got = decisions("rejected", None, "watching")
        self.assertEqual((got["rehearse only"], got["apply and watch"], got["rehearse and watch"]),
                         (False, True, False))

    def test_the_planner_estimate_is_a_policy_of_its_own(self):
        kept = {"decisions": decisions("rejected", None, "removed", 0.01), "truth": {"label": "hurts"}}
        self.assertTrue(kept["decisions"]["planner estimate"])
        self.assertTrue(built_for_nothing(kept, "planner estimate"))
        refused = {"decisions": decisions("verified", "kept", "kept", 0.95), "truth": {"label": "hurts"}}
        self.assertFalse(built_for_nothing(refused, "planner estimate"))
        self.assertEqual(judged(refused, "planner estimate"), "right")

    def test_two_ways_of_timing_are_set_side_by_side(self):
        near = compare([100.0] * 11, [88.0] * 11)
        self.assertEqual((near["ratio"], near["label"]), (0.88, "helps"))
        self.assertEqual(second_cell({"label": "helps", "back_to_back": compare([100.0] * 11, [97.0] * 11)}), "0.97 *")
        self.assertEqual(second_cell({"label": "helps", "back_to_back": near}), "0.88")
        self.assertEqual(second_cell({"label": "helps"}), "-")

    def test_grid_updates_keep_the_share_of_each_key(self):
        case = grid_case(0.2, 1000)
        self.assertEqual(case.name, "grid_share20_rows1000")
        self.assertEqual(case.later.write_key_sql, case.key_sql)
        self.assertEqual(case.later.key(None), 0)

    def test_a_label_worked_out_again_is_the_same_label(self):
        got = compare([100.0] * 11, [90.04] * 11)
        self.assertEqual(got["label"], label(got["low"], got["high"]))

    def test_the_gap_table_shows_each_run(self):
        truth = {"without_ms": 400.0, "with_ms": 200.0, "statements": 40, "ratio": 0.5}
        records = [{"study": "gap", "case": "big_customer", "run": r, "gap_ms": 5, "truth": truth} for r in (1, 2)]
        line = gap_table(records).splitlines()[1].split()
        self.assertEqual(line, ["big_customer", "5", "10.00", "5.00", "0.50", "0.50"])

    def test_results_are_given_at_both_lines(self):
        record = {"truth": {"low": 0.82, "high": 0.88, "label": "helps"}}
        self.assertEqual(relabel(record, 0.20)["truth"]["label"], "no difference")
        self.assertEqual(record["truth"]["label"], "helps")

    def test_a_useless_build_counts_even_if_removed_later(self):
        record = {"decisions": decisions("rejected", None, "removed"), "truth": {"label": "hurts"}}
        self.assertTrue(built_for_nothing(record, "apply and watch"))
        self.assertFalse(built_for_nothing(record, "rehearse and watch"))
        self.assertFalse(built_for_nothing(record, "do nothing"))

    def test_stops_are_counted_by_rule(self):
        record = {"verdict": "rejected", "rehearsal": "costs more on writes than it saves. 7 ms to 1 ms",
                  "alone": "removed", "alone_reason": "no clear gain: 12 ms to 12 ms", "truth": {"label": "helps"}}
        counts = stops([record])
        self.assertEqual(counts[("rehearsal", "writes cost more")]["wrongly"], 1)
        self.assertEqual(counts[("live check", "too little gain")]["wrongly"], 1)
        self.assertEqual(rule("not used once in 21 s"), "unused while written")
        self.assertEqual(rule("no replayed query used the index; 79 ms to 79 ms per call"), "index not used")

    def test_traffic_is_mixed_evenly(self):
        self.assertEqual(Mix(reads=2, writes=2).cycle(), ["read", "write", "read", "write"])
        self.assertEqual(Mix(reads=20, writes=1).cycle().count("write"), 1)
        self.assertEqual(len({c.name for c in CASES + GRID}), len(CASES) + len(GRID))
        self.assertEqual(len(GRID), 12)


class JoinOrderPlanTests(unittest.TestCase):
    QUERY = ("SELECT MIN(mc.note) FROM company_type AS ct, movie_companies AS mc, title AS t "
             "WHERE ct.kind = 'a.b from where' AND mc.note NOT LIKE '%(it''s x.y)%' "
             "AND t.id = mc.movie_id AND ct.id = mc.company_type_id;")

    def test_columns_are_found_through_their_aliases(self):
        self.assertEqual(used_columns(self.QUERY), {("company_type", "kind"), ("company_type", "id"),
                                                    ("movie_companies", "note"), ("title", "id"),
                                                    ("movie_companies", "movie_id"),
                                                    ("movie_companies", "company_type_id")})
        with self.assertRaises(ValueError):
            used_columns("SELECT 1 FROM title t WHERE t.id = 1")

    def test_the_plan_leaves_out_keys_small_tables_and_slow_queries(self):
        queries = {"1a": self.QUERY, "1b": self.QUERY, "2a": self.QUERY}
        rows = {"company_type": 4, "movie_companies": 2_609_129, "title": 2_528_312}
        plan = make_plan(queries, {"1a": 200.0, "1b": 100.0, "2a": None}, rows)
        self.assertEqual(plan["workload"], ["1a"])
        self.assertEqual(sorted((c["table"], c["column"]) for c in plan["candidates"]),
                         [("movie_companies", "company_type_id"), ("movie_companies", "movie_id"),
                          ("movie_companies", "note")])

    def test_slow_traffic_is_watched_longer_within_limits(self):
        self.assertEqual(watch_seconds(["1a"], 1, {"1a": 10.0}), 120)
        self.assertEqual(watch_seconds(["1a"], 1, {"1a": 3950.0}), 300)
        self.assertEqual(watch_seconds(["1a"], 1, {"1a": 60_000.0}), 600)

    def test_the_kept_plan_follows_its_own_rules(self):
        root = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
        with open(os.path.join(root, "failure_lab", "hybriddb_lab", "job_plan.json"), encoding="utf-8") as handle:
            plan = json.load(handle)
        with open(os.path.join(root, "paper", "results", plan["probe"]), encoding="utf-8") as handle:
            probe = {r["query"]: r["ms"] for r in map(json.loads, handle)}
        candidates = plan["candidates"]
        self.assertEqual(len({(c["table"], c["column"]) for c in candidates}), len(candidates))
        self.assertEqual((len(plan["workload"]), len(candidates)), (31, 41))
        for c in candidates:
            self.assertGreaterEqual(table_rows()[c["table"]], 10_000)
            self.assertTrue(set(c["queries"]) <= set(c["traffic"]) <= set(plan["workload"]), c)
            self.assertEqual(c["watch_s"], watch_seconds(c["traffic"], c["counted_by_checks"], probe), c)

    def test_a_plan_is_named_by_its_steps_not_its_costs(self):
        scan = {"Node Type": "Seq Scan", "Alias": "t", "Total Cost": 10}
        self.assertEqual(plan_shape(scan), plan_shape({**scan, "Total Cost": 99, "Plan Rows": 5}))
        self.assertNotEqual(plan_shape(scan), plan_shape({**scan, "Node Type": "Index Scan"}))
        join = {"Node Type": "Hash Join", "Plans": [scan, {**scan, "Alias": "u"}]}
        self.assertNotEqual(plan_shape(join), plan_shape({**join, "Plans": join["Plans"][::-1]}))

    def test_movement_between_samples_is_summed_up_by_query(self):
        row = {"query": "1a", "plan": "a", "cost": 100.0, "ms": 2000.0, "limit_s": 120}
        found = spreads([row, {**row, "plan": "b", "cost": 101.0, "ms": None}, {**row, "query": "2a"}])
        self.assertEqual([s["query"] for s in found], ["1a", "2a"])
        self.assertEqual((found[0]["plans"], found[0]["times"]), (2, 60.0))
        self.assertAlmostEqual(found[0]["cost_spread"], 0.01)

    def test_a_plan_that_moved_without_an_index_is_named(self):
        def record(baseline, without, with_index):
            return {"baseline": {"1a": baseline, "2a": "x"}, "truth": {"plans": {"1a": [without, with_index]}}}
        self.assertEqual(plans_that_changed([record("p", ["p"], ["i"]), record("p", ["p"], ["j"])]), [])
        self.assertEqual(plans_that_changed([record("p", ["p"], ["i"]), record("q", ["q"], ["i"])]), ["1a"])
        self.assertEqual(plans_that_changed([record("p", ["p", "q"], ["i"])]), ["1a"])

    def test_only_finished_candidates_are_skipped_on_starting_again(self):
        with tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False) as handle:
            handle.write('{"case": "a(x)", "truth": {}}\n{"case": "b(y)", "error": "x"}\n{"case": "c(z)", "tru')
        try:
            self.assertEqual([r["case"] for r in done_records(handle.name)], ["a(x)"])
        finally:
            os.unlink(handle.name)
        self.assertEqual(done_records(None), [])


if __name__ == "__main__":
    unittest.main()
