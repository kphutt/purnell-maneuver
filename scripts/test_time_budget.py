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

    def test_a_new_test_within_twice_its_budget_is_noise_and_passes(self):
        self.assertEqual(tb.check([t("a", 0.199)], {}), [])
        self.assertEqual(len(tb.check([t("a", 0.201)], {})), 1)
        self.assertEqual(tb.check([t("a", 1.99, integration=True)], {}), [])
        self.assertEqual(len(tb.check([t("a", 2.01, integration=True)], {})), 1)

    def test_an_allowlisted_over_budget_test_passes(self):
        self.assertEqual(tb.check([t("slow", 0.25)], {"slow": 0.25}), [])

    def test_an_allowlisted_test_now_well_under_budget_fails_so_the_list_only_shrinks(self):
        self.assertEqual(
            tb.check([t("fixed", 0.02)], {"fixed": 0.25}),
            ["allowlisted but now under budget (0.020 s), delete its entry: fixed"],
        )

    def test_an_allowlisted_test_near_its_budget_is_left_alone(self):
        self.assertEqual(tb.check([t("edge", 0.026)], {"edge": 0.12}), [])
        self.assertEqual(tb.check([t("edge", 0.26, integration=True)], {"edge": 1.2}), [])
        self.assertEqual(len(tb.check([t("edge", 0.024)], {"edge": 0.12})), 1)
        self.assertEqual(len(tb.check([t("edge", 0.24, integration=True)], {"edge": 1.2})), 1)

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
    def write(self, data) -> Path:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        p = Path(tmp.name) / "a.json"
        p.write_text(json.dumps(data), encoding="utf-8")
        return p

    def test_a_listed_platform_gets_its_own_list_and_the_shrink_rules(self):
        p = self.write({"linux": {"x": 0.5}, "win32": {"y": 2}})
        self.assertEqual(tb.load_allowlist(p, "win32"), ({"y": 2}, True))
        self.assertEqual(tb.load_allowlist(p, "linux"), ({"x": 0.5}, True))

    def test_an_unlisted_platform_gets_every_list_joined_and_no_shrink_rules(self):
        p = self.write({"linux": {"x": 0.5}, "win32": {"y": 2}})
        self.assertEqual(tb.load_allowlist(p, "darwin"), ({"x": 0.5, "y": 2}, False))

    def test_it_defaults_to_this_platform(self):
        p = self.write({sys.platform: {"x": 0.5}})
        self.assertEqual(tb.load_allowlist(p), ({"x": 0.5}, True))

    def test_it_refuses_a_flat_list_or_a_non_number(self):
        for bad in ([], {"x": 0.5}, {"linux": {"x": "slow"}}, {"linux": []}):
            with self.assertRaisesRegex(
                ValueError, r"a\.json must be a JSON object of platform to an object of test id to seconds$"
            ):
                tb.load_allowlist(self.write(bad), "linux")

    def test_the_committed_allowlist_loads(self):
        listed, _ = tb.load_allowlist()
        self.assertIsInstance(listed, dict)

    def test_with_the_shrink_rules_off_only_new_tests_are_judged(self):
        timings = [t("fixed", 0.01), t("new", 0.5)]
        self.assertEqual(len(tb.check(timings, {"fixed": 0.5, "gone": 0.5}, shrink=False)), 1)
        self.assertEqual(len(tb.check(timings, {"fixed": 0.5, "gone": 0.5})), 3)


if __name__ == "__main__":
    unittest.main()


class CiReadings(unittest.TestCase):
    """The durations that failed a push on CI at random, replayed through the committed list."""

    ACCESS = "lab/test_api::test_server.AccessLog.test_integration_lines_from_many_calls_at_once_never_interleave"
    GRADER = "lab/grader::test_grader.ScriptedAgents.test_a_miss_an_unprompted_run_and_no_verdict"

    def problems(self, test_id: str, seconds: float, integration: bool) -> list[str]:
        listed, _ = tb.load_allowlist(platform="linux")
        return tb.check([t(test_id, seconds, integration)], {k: v for k, v in listed.items() if k == test_id})

    def test_the_access_log_test_passes_at_each_fast_reading_it_gave_on_ci(self):
        for seconds in (0.025, 0.026, 0.041):
            self.assertEqual(self.problems(self.ACCESS, seconds, True), [], seconds)

    def test_the_access_log_test_is_not_listed_as_slow_on_linux(self):
        listed, _ = tb.load_allowlist(platform="linux")
        self.assertNotIn(self.ACCESS, listed)

    def test_the_grader_test_passes_at_each_slow_reading_it_gave_on_ci(self):
        for seconds in (0.256, 0.353):
            self.assertEqual(self.problems(self.GRADER, seconds, False), [], seconds)
