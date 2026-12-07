"""Tests for time_budget.py. Run with: python -m unittest scripts/test_time_budget.py

Each test here is a unit test, so each stays under the 100 ms budget it enforces.
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import time_budget as tb  # noqa: E402


def t(test_id: str, seconds: float, integration: bool = False, skipped: bool = False) -> dict:
    return {"id": test_id, "seconds": seconds, "integration": integration, "skipped": skipped}


class Budgets(unittest.TestCase):
    def test_a_unit_test_gets_100_ms_and_an_integration_test_1_s(self):
        self.assertEqual(tb.budget_s(False), 0.1)
        self.assertEqual(tb.budget_s(True), 1.0)

    def test_the_budget_itself_is_in_budget_and_one_tick_past_it_is_not(self):
        self.assertFalse(tb.over_budget(t("a", 0.1)))
        self.assertTrue(tb.over_budget(t("a", 0.1001)))
        self.assertFalse(tb.over_budget(t("a", 1.0, integration=True)))
        self.assertTrue(tb.over_budget(t("a", 1.0001, integration=True)))

    def test_a_unit_test_that_would_pass_as_integration_is_still_over(self):
        self.assertTrue(tb.over_budget(t("a", 0.5)))
        self.assertFalse(tb.over_budget(t("a", 0.5, integration=True)))

    def test_a_skipped_test_is_never_over_budget(self):
        self.assertFalse(tb.over_budget(t("a", 9.0, skipped=True)))


class Check(unittest.TestCase):
    def test_all_in_budget_and_an_empty_allowlist_is_clean(self):
        self.assertEqual(tb.check([t("a", 0.01), t("b", 0.9, integration=True)], {}), [])

    def test_a_new_over_budget_unit_test_is_named_with_its_time_and_budget(self):
        self.assertEqual(
            tb.check([t("a", 0.01), t("lab/x::slow", 0.25)], {}),
            ["over budget: lab/x::slow took 0.250 s (unit budget 0.1 s)"],
        )

    def test_a_new_over_budget_integration_test_is_named_too(self):
        self.assertEqual(
            tb.check([t("slow", 2.5, integration=True)], {}),
            ["over budget: slow took 2.500 s (integration budget 1 s)"],
        )

    def test_a_new_test_within_25_percent_of_its_budget_is_noise_and_passes(self):
        self.assertEqual(tb.check([t("a", 0.124)], {}), [])
        self.assertEqual(len(tb.check([t("a", 0.126)], {})), 1)
        self.assertEqual(tb.check([t("a", 1.24, integration=True)], {}), [])
        self.assertEqual(len(tb.check([t("a", 1.26, integration=True)], {})), 1)

    def test_an_allowlisted_over_budget_test_passes(self):
        self.assertEqual(tb.check([t("slow", 0.25)], {"slow": 0.25}), [])

    def test_an_allowlisted_test_now_well_under_budget_fails_so_the_list_only_shrinks(self):
        self.assertEqual(
            tb.check([t("fixed", 0.04)], {"fixed": 0.25}),
            ["allowlisted but now under budget (0.040 s), delete its entry: fixed"],
        )

    def test_an_allowlisted_test_near_its_budget_is_left_alone(self):
        self.assertEqual(tb.check([t("edge", 0.051)], {"edge": 0.12}), [])
        self.assertEqual(tb.check([t("edge", 0.6, integration=True)], {"edge": 1.2}), [])
        self.assertEqual(len(tb.check([t("edge", 0.049)], {"edge": 0.12})), 1)
        self.assertEqual(len(tb.check([t("edge", 0.49, integration=True)], {"edge": 1.2})), 1)

    def test_an_allowlisted_id_with_no_test_is_stale(self):
        self.assertEqual(
            tb.check([t("a", 0.01)], {"gone": 0.5}),
            ["allowlisted but not found, delete its entry: gone"],
        )

    def test_a_skipped_test_is_never_reported_as_new(self):
        self.assertEqual(tb.check([t("slow", 9.0, skipped=True)], {}), [])

    def test_a_skipped_allowlisted_test_is_left_alone(self):
        self.assertEqual(tb.check([t("slow", 0.0, skipped=True)], {"slow": 0.5}), [])

    def test_problems_come_out_sorted_by_id_new_ones_before_allowlist_ones(self):
        got = tb.check([t("b", 0.5), t("a", 0.5), t("c", 0.01)], {"c": 0.5})
        self.assertEqual([p.split()[2] for p in got[:2]], ["a", "b"])
        self.assertTrue(got[2].startswith("allowlisted but now under budget"))


class Slowest(unittest.TestCase):
    def test_it_lists_the_slowest_first_and_leaves_out_skipped_tests(self):
        ts = [t("a", 0.1), t("b", 0.3), t("c", 0.2), t("d", 5.0, skipped=True)]
        self.assertEqual([x["id"] for x in tb.slowest(ts, 2)], ["b", "c"])

    def test_it_defaults_to_15(self):
        self.assertEqual(len(tb.slowest([t(str(i), i) for i in range(40)])), 15)


class Allowlist(unittest.TestCase):
    def test_it_reads_a_json_object_of_seconds(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "a.json"
            p.write_text(json.dumps({"x": 0.5, "y": 2}), encoding="utf-8")
            self.assertEqual(tb.load_allowlist(p), {"x": 0.5, "y": 2})

    def test_it_refuses_a_list_or_a_non_number(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "a.json"
            for bad in ("[]", '{"x": "slow"}'):
                p.write_text(bad, encoding="utf-8")
                with self.assertRaisesRegex(ValueError, r"a\.json must be a JSON object of test id to seconds$"):
                    tb.load_allowlist(p)

    def test_the_committed_allowlist_loads(self):
        self.assertIsInstance(tb.load_allowlist(), dict)


if __name__ == "__main__":
    unittest.main()
