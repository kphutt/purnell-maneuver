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


def t(test_id: str, seconds: float, integration: bool = False, skipped: bool = False, cpu: float | None = None) -> dict:
    """A timing whose wall time is `seconds` and whose CPU time is `cpu`, or `seconds` too when not given."""
    return {
        "id": test_id, "seconds": seconds, "cpu": seconds if cpu is None else cpu,
        "integration": integration, "skipped": skipped,
    }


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
            ["over budget: lab/x::slow took 0.250 s of CPU (unit budget 0.1 s)"],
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
            ["allowlisted but now under budget (0.020 s of CPU), delete its entry: fixed"],
        )

    def test_an_allowlisted_test_near_its_budget_is_left_alone(self):
        self.assertEqual(tb.check([t("edge", 0.026)], {"edge": 0.12}), [])
        self.assertEqual(tb.check([t("edge", 0.26, integration=True)], {"edge": 1.2}), [])
        self.assertEqual(len(tb.check([t("edge", 0.024)], {"edge": 0.12})), 1)
        self.assertEqual(len(tb.check([t("edge", 0.24, integration=True)], {"edge": 1.2})), 1)

    def test_an_allowlisted_test_exactly_at_a_quarter_of_its_budget_is_not_stale(self):
        self.assertEqual(tb.check([t("edge", 0.5, cpu=tb.UNIT_BUDGET_S * tb.FIXED_BELOW)], {"edge": 0.12}), [])
        quarter = tb.INTEGRATION_BUDGET_S * tb.FIXED_BELOW
        self.assertEqual(tb.check([t("edge", quarter, integration=True)], {"edge": 1.2}), [])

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


class CpuAndWall(unittest.TestCase):
    """A unit test is judged on CPU time with a wall-clock limit; an integration test on wall time."""

    def test_a_unit_test_slow_only_on_the_wall_clock_is_in_budget(self):
        # The worst unit reading under 93 to 99% host load: 0.588 s of wall time, 0.047 s of CPU.
        timing = t("a", 0.588, cpu=0.047)
        self.assertEqual(tb.judged_s(timing), 0.047)
        self.assertFalse(tb.over_budget(timing))
        self.assertEqual(tb.check([timing], {}), [])

    def test_a_unit_test_over_twice_its_budget_in_cpu_fails_whatever_its_wall_time(self):
        self.assertEqual(
            tb.check([t("a", 0.05, cpu=0.201)], {}), ["over budget: a took 0.201 s of CPU (unit budget 0.1 s)"]
        )
        self.assertEqual(tb.check([t("a", 0.05, cpu=0.2)], {}), [])
        self.assertTrue(tb.over_budget(t("a", 0.05, cpu=0.101)))
        self.assertFalse(tb.over_budget(t("a", 0.05, cpu=0.1)))

    def test_a_unit_test_over_its_wall_limit_fails_with_no_cpu_time_at_all(self):
        self.assertEqual(tb.WALL_LIMIT_S, 1.0)
        self.assertEqual(
            tb.check([t("a", 1.001, cpu=0.0)], {}), ["over budget: a took 1.001 s (unit wall limit 1 s)"]
        )
        self.assertEqual(tb.check([t("a", 1.0, cpu=0.0)], {}), [])
        self.assertTrue(tb.over_budget(t("a", 1.001, cpu=0.0)))
        self.assertFalse(tb.over_budget(t("a", 1.0, cpu=0.0)))

    def test_over_its_wall_limit_and_at_its_cpu_fail_line_names_the_wall_time(self):
        self.assertEqual(
            tb.check([t("a", 1.5, cpu=0.2)], {}), ["over budget: a took 1.500 s (unit wall limit 1 s)"]
        )

    def test_over_both_lines_names_the_cpu_time(self):
        self.assertEqual(
            tb.check([t("a", 1.5, cpu=0.3)], {}), ["over budget: a took 0.300 s of CPU (unit budget 0.1 s)"]
        )

    def test_an_integration_test_is_judged_on_wall_time_and_has_no_separate_wall_limit(self):
        self.assertEqual(tb.judged_s(t("a", 0.5, integration=True, cpu=5.0)), 0.5)
        self.assertEqual(tb.check([t("a", 0.5, integration=True, cpu=5.0)], {}), [])
        self.assertEqual(tb.check([t("a", 1.5, integration=True, cpu=0.0)], {}), [])
        self.assertFalse(tb.over_wall_limit(t("a", 1.5, integration=True)))
        self.assertEqual(
            tb.check([t("a", 2.01, integration=True, cpu=0.0)], {}),
            ["over budget: a took 2.010 s (integration budget 1 s)"],
        )

    def test_a_skipped_unit_test_is_never_over_its_wall_limit(self):
        self.assertFalse(tb.over_budget(t("a", 5.0, skipped=True, cpu=0.0)))
        self.assertEqual(tb.check([t("a", 5.0, skipped=True, cpu=0.0)], {}), [])

    def test_a_listed_unit_test_is_stale_on_cpu_time_even_when_its_wall_time_is_over_budget(self):
        self.assertEqual(
            tb.check([t("a", 0.5, cpu=0.0)], {"a": 0.2}),
            ["allowlisted but now under budget (0.000 s of CPU), delete its entry: a"],
        )

    def test_a_listed_unit_test_over_its_wall_limit_is_not_stale(self):
        # Its entry is what keeps the wall limit from failing it.
        self.assertEqual(tb.check([t("a", 1.001, cpu=0.0)], {"a": 1.2}), [])
        self.assertTrue(tb.clearly_under(t("a", 1.0, cpu=0.0)))

    def test_a_listed_integration_test_is_stale_on_wall_time_whatever_its_cpu_time(self):
        self.assertEqual(tb.check([t("a", 0.3, integration=True, cpu=0.0)], {"a": 1.2}), [])
        self.assertEqual(len(tb.check([t("a", 0.2, integration=True, cpu=5.0)], {"a": 1.2})), 1)

    def test_on_windows_cpu_steps_one_step_is_stale_and_two_are_not(self):
        step = 1 / 64  # Windows' CPU clock step, 15.625 ms
        self.assertEqual(len(tb.check([t("a", 0.5, cpu=step)], {"a": 0.2})), 1)
        self.assertEqual(tb.check([t("a", 0.5, cpu=2 * step)], {"a": 0.2}), [])
        self.assertEqual(tb.check([t("a", 0.5, cpu=12 * step)], {}), [])
        self.assertEqual(len(tb.check([t("a", 0.5, cpu=13 * step)], {})), 1)

    def test_the_reading_is_described_with_its_measure(self):
        self.assertEqual(tb.described(t("a", 0.5, cpu=0.25)), "0.250 s of CPU")
        self.assertEqual(tb.described(t("a", 2.5, integration=True, cpu=0.25)), "2.500 s")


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


class CiReadings(unittest.TestCase):
    """The fast readings that failed a push on CI at random, replayed through the committed list."""

    ACCESS = "lab/test_api::test_server.AccessLog.test_integration_lines_from_many_calls_at_once_never_interleave"

    def problems(self, test_id: str, seconds: float, integration: bool) -> list[str]:
        listed, _ = tb.load_allowlist(platform="linux")
        return tb.check([t(test_id, seconds, integration)], {k: v for k, v in listed.items() if k == test_id})

    def test_the_access_log_test_passes_at_each_fast_reading_it_gave_on_ci(self):
        for seconds in (0.025, 0.026, 0.041):
            self.assertEqual(self.problems(self.ACCESS, seconds, True), [], seconds)

    def test_the_access_log_test_is_not_listed_as_slow_on_linux(self):
        listed, _ = tb.load_allowlist(platform="linux")
        self.assertNotIn(self.ACCESS, listed)

    GRADER = "lab/grader::test_grader.ScriptedAgents.test_a_miss_an_unprompted_run_and_no_verdict"

    def test_the_grader_test_passes_at_each_slow_wall_reading_it_gave_on_ci(self):
        # 0.256 s and 0.353 s were wall times; CI did not record CPU. Either passes at any CPU
        # time up to twice the budget, and fails only past it.
        listed, _ = tb.load_allowlist(platform="linux")
        self.assertNotIn(self.GRADER, listed)
        for seconds in (0.256, 0.353):
            for cpu in (0.0, 0.2):
                self.assertEqual(tb.check([t(self.GRADER, seconds, cpu=cpu)], {}), [], (seconds, cpu))
            self.assertEqual(len(tb.check([t(self.GRADER, seconds, cpu=0.201)], {})), 1, seconds)


if __name__ == "__main__":
    unittest.main()
