"""Tests for lab_tests.py. Run with: python -m unittest scripts/test_lab_tests.py"""

from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lab_tests  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
PASSING = "import unittest\nclass T(unittest.TestCase):\n    def test_ok(self): pass\n"
FAILING = "import unittest\nclass T(unittest.TestCase):\n    def test_no(self): self.fail('x')\n"


# A unit test is judged on CPU time, so SLOW spends 0.25 s of CPU, and WAITING only waits.
SLOW = (
    "import time, unittest\nclass T(unittest.TestCase):\n    def test_slow(self):\n"
    "        end = time.process_time() + 0.25\n        while time.process_time() < end: pass\n"
)
WAITING = "import time, unittest\nclass T(unittest.TestCase):\n    def test_wait(self): time.sleep(0.25)\n"
SLOW_INTEGRATION = (
    "import time, unittest\nclass T(unittest.TestCase):\n    integration = True\n"
    "    def test_slow(self): time.sleep(0.25)\n"
)
SKIPPED = "import unittest\n@unittest.skip('x')\nclass T(unittest.TestCase):\n    def test_s(self): pass\n"
EMPTY_FILE = "import unittest\n"
IMPORT_SKIP = "import unittest\nraise unittest.SkipTest('x')\n"


def process_alive(pid: int) -> bool:
    if sys.platform == "win32":
        listing = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True).stdout
        return str(pid) in listing.split()
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def kill_pid(pid: int) -> None:
    if sys.platform == "win32":
        subprocess.run(["taskkill", "/F", "/PID", str(pid)], capture_output=True)
    else:
        os.kill(pid, 9)


def run_main(root: Path, allowlist: dict | None = None, times_out: Path | None = None) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with tempfile.TemporaryDirectory() as tmp:
        listing = Path(tmp) / "allowlist.json"
        listing.write_text(json.dumps({sys.platform: allowlist or {}}), encoding="utf-8")
        extra = {} if times_out is None else {"times_out": times_out}
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = lab_tests.main(root, allowlist=listing, **extra)
    return code, out.getvalue(), err.getvalue()


def make_lab(root: Path, folders: dict[str, str]) -> None:
    for name, body in folders.items():
        path = root / "lab" / name / "test_it.py"
        path.parent.mkdir(parents=True)
        path.write_text(body, encoding="utf-8")


class TestFolders(unittest.TestCase):
    def test_it_lists_folders_with_a_test_file_sorted_and_once_each(self):
        with tempfile.TemporaryDirectory() as tmp:
            lab = Path(tmp)
            for name in ("b/test_one.py", "b/test_two.py", "a/test_x.py", "c/helper.py", "d/sub/test_deep.py"):
                path = lab / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("")
            self.assertEqual(lab_tests.test_folders(lab), [lab / "a", lab / "b"])

    def test_it_finds_every_test_file_in_the_real_lab(self):
        # rglob, where the script globs one level: a test file nested deeper fails here
        # instead of being missed.
        found = {p.parent for p in (ROOT / "lab").rglob("test*.py")}
        self.assertEqual(found, set(lab_tests.test_folders()))


class Main(unittest.TestCase):
    def test_all_passing_folders_exit_0_and_say_how_many(self):
        with tempfile.TemporaryDirectory() as tmp:
            make_lab(Path(tmp), {"a": PASSING, "b": PASSING})
            code, out, err = run_main(Path(tmp))
        self.assertEqual(code, 0)
        self.assertIn("--run-folder lab/a\n", out)
        self.assertIn("--run-folder lab/b\n", out)
        self.assertIn("all 2 lab test folders passed\n", out)
        self.assertEqual(err, "")

    def test_a_failing_folder_exits_1_names_it_and_still_runs_the_rest(self):
        with tempfile.TemporaryDirectory() as tmp:
            make_lab(Path(tmp), {"a": FAILING, "b": PASSING, "c": FAILING})
            code, out, err = run_main(Path(tmp))
        self.assertEqual(code, 1)
        self.assertIn("--run-folder lab/b\n", out)
        self.assertIn("--run-folder lab/c\n", out)
        self.assertNotIn("passed", out)
        self.assertEqual(err, "FAILED: lab/a, lab/c\n")

    def test_no_test_folders_exits_1(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "lab").mkdir()
            code, out, err = run_main(Path(tmp))
            lab = Path(tmp) / "lab"
        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertEqual(err, f"no test folders found under {lab}\n")


class HeldOutputFile(unittest.TestCase):
    def test_one_folder_whose_file_a_helper_never_releases_fails_and_the_run_goes_on(self):
        real = os.replace

        def replace(src, dst):
            if Path(src).name == "b.err":
                raise PermissionError(32, "in use")
            return real(src, dst)

        with tempfile.TemporaryDirectory() as tmp:
            make_lab(Path(tmp), {"a": PASSING, "b": PASSING, "c": PASSING})
            with mock.patch.object(lab_tests.sys, "platform", "win32"), \
                    mock.patch.object(lab_tests.os, "replace", replace), \
                    mock.patch.object(lab_tests, "RELEASE_WAIT", 0.1):
                code, out, err = run_main(Path(tmp))
        self.assertEqual(code, 1)
        self.assertIn("FAILED: lab/b\n", err)
        self.assertIn("--run-folder lab/c", out)

    def test_a_file_that_cannot_be_deleted_at_the_end_does_not_hide_the_summary(self):
        real = os.unlink

        def unlink(path, *args, **kwargs):
            if Path(path).name == "b.err":
                raise PermissionError(32, "in use")
            return real(path, *args, **kwargs)

        with tempfile.TemporaryDirectory() as tmp:
            make_lab(Path(tmp), {"a": PASSING, "b": PASSING})
            with mock.patch.object(lab_tests.os, "unlink", unlink):
                code, out, err = run_main(Path(tmp))
        self.assertEqual((code, err), (0, ""))
        self.assertIn("all 2 lab test folders passed", out)


class HeldFileResult(unittest.TestCase):
    def test_a_folder_that_exits_but_leaves_its_file_held_fails_with_its_own_output_and_the_reason(self):
        talker = [sys.executable, "-c", "import sys; print('OUT'); print('ERR', file=sys.stderr)"]
        real = os.replace

        def replace(src, dst):
            if Path(src).suffix == ".err":
                raise PermissionError(32, "in use")
            return real(src, dst)

        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(lab_tests.sys, "platform", "win32"), \
                mock.patch.object(lab_tests.os, "replace", replace), mock.patch.object(lab_tests, "RELEASE_WAIT", 0.1):
            done = lab_tests.run_with_timeout(talker, Path(tmp), 30, Path(tmp) / "f", "lab/x")
        self.assertEqual(done.returncode, 1)
        self.assertEqual(done.stdout.decode().strip(), "OUT")
        lines = done.stderr.decode().splitlines()
        self.assertEqual(lines[0], "ERR")
        self.assertRegex(lines[1], r"^a helper of the folder process still has .*f\.err open$")


class SharedDeadline(unittest.TestCase):
    def test_two_files_share_one_wait_not_one_each(self):
        started = time.monotonic()
        free_out_at = started + 0.2  # the first file is let go just before the limit

        def is_free(path):
            return path.name == "f.out" and time.monotonic() > free_out_at

        with mock.patch.object(lab_tests.sys, "platform", "win32"), mock.patch.object(lab_tests, "is_free", is_free), \
                mock.patch.object(lab_tests, "RELEASE_WAIT", 0.3):
            with self.assertRaisesRegex(RuntimeError, r"f\.err open$"):
                lab_tests.wait_released(Path("f.out"), Path("f.err"))
        waited = time.monotonic() - started
        self.assertGreaterEqual(waited, 0.3)
        self.assertLess(waited, 0.45, "a second 0.3 s wait for the second file would end near 0.5 s")


class Workers(unittest.TestCase):
    def test_never_more_than_the_cap_or_the_cpus_or_the_folders(self):
        with mock.patch.object(lab_tests.os, "cpu_count", return_value=64):
            self.assertEqual(lab_tests.workers(100), 4)
            self.assertEqual(lab_tests.workers(2), 2)
        with mock.patch.object(lab_tests.os, "cpu_count", return_value=2):
            self.assertEqual(lab_tests.workers(100), 2)

    def test_at_least_one_even_when_the_cpu_count_is_unknown_or_nothing_is_left(self):
        with mock.patch.object(lab_tests.os, "cpu_count", return_value=None):
            self.assertEqual(lab_tests.workers(100), 1)
        with mock.patch.object(lab_tests.os, "cpu_count", return_value=8):
            self.assertEqual(lab_tests.workers(0), 1)

    def test_each_folders_output_prints_whole_and_in_folder_order(self):
        with tempfile.TemporaryDirectory() as tmp:
            make_lab(Path(tmp), {name: PASSING for name in "abcdef"})
            code, out, _ = run_main(Path(tmp))
        self.assertEqual(code, 0)
        heads = [line for line in out.splitlines() if line.startswith("== ")]
        self.assertEqual([h.rsplit("/", 1)[1] for h in heads], list("abcdef"))
        for line, name in zip([l for l in out.splitlines() if "tests timed" in l], "abcdef"):
            self.assertIn("1 tests timed", line, name)


class RunWithTimeout(unittest.TestCase):
    SLEEP = [sys.executable, "-c", "import time; time.sleep(60)"]

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.stem = Path(self.tmp.name) / "f"
        lab_tests.ABORTED.clear()
        self.addCleanup(lab_tests.ABORTED.clear)

    def test_a_timeout_reaps_the_process_reports_code_1_and_leaves_nothing_live(self):
        seen = []
        real = lab_tests.kill_tree
        with mock.patch.object(lab_tests, "kill_tree", side_effect=lambda p: (seen.append(p), real(p))):
            done = lab_tests.run_with_timeout(self.SLEEP, Path(self.tmp.name), 1, self.stem, "lab/x")
        self.assertEqual(done.returncode, 1)
        self.assertEqual(len(seen), 1)
        self.assertIsNotNone(seen[0].returncode, "the killed process is waited for")
        self.assertEqual(lab_tests.LIVE, set())

    @unittest.skipUnless(sys.platform == "win32", "only Windows blocks a delete on an open file")
    def test_the_output_files_are_free_to_delete_when_it_returns_though_a_killed_helper_lets_go_late(self):
        real, held = lab_tests.kill_tree, []

        def kill_and_leave_a_helper_holding_the_files(process):
            real(process)
            for suffix, seconds in ((".out", 1.0), (".err", 0.2)):  # a killed tree's helper not yet gone
                handle = open(self.stem.with_suffix(suffix), "ab")
                held.append(handle)
                threading.Timer(seconds, handle.close).start()

        with mock.patch.object(lab_tests, "kill_tree", side_effect=kill_and_leave_a_helper_holding_the_files):
            lab_tests.run_with_timeout(self.SLEEP, Path(self.tmp.name), 1, self.stem, "lab/x")
        for suffix in (".out", ".err"):
            self.stem.with_suffix(suffix).unlink()

    @unittest.skipUnless(sys.platform == "win32", "only Windows blocks a delete on an open file")
    def test_a_helper_that_never_lets_go_fails_the_folder_with_a_message_naming_the_file(self):
        real, held, killed_at = lab_tests.kill_tree, [], []

        def kill_and_leave_a_helper_holding_the_files(process):
            real(process)
            killed_at.append(time.monotonic())
            held.extend(open(self.stem.with_suffix(s), "ab") for s in (".out", ".err"))

        self.addCleanup(lambda: [h.close() for h in held])
        with mock.patch.object(lab_tests, "kill_tree", side_effect=kill_and_leave_a_helper_holding_the_files), \
                mock.patch.object(lab_tests, "RELEASE_WAIT", 0.3):
            done = lab_tests.run_with_timeout(self.SLEEP, Path(self.tmp.name), 1, self.stem, "lab/x")
        waited = time.monotonic() - killed_at[0]
        self.assertEqual(done.returncode, 1)
        self.assertRegex(done.stderr.decode(), r"(?m)^a helper of the folder process still has .*f\.out open$")
        self.assertGreaterEqual(waited, 0.3, "it waits the whole time before giving up")
        self.assertLess(waited, 0.3 + 5, "it gives up once the limit is up, and does not hang")

    def test_a_folder_that_starts_after_an_abort_is_killed_at_once(self):
        lab_tests.kill_live()
        started = time.monotonic()
        lab_tests.run_with_timeout(self.SLEEP, Path(self.tmp.name), 50, self.stem, "lab/x")
        self.assertLess(time.monotonic() - started, 20)
        self.assertEqual(lab_tests.LIVE, set())

    def test_killing_a_tree_asks_taskkill_for_quiet_output_on_windows(self):
        process = mock.Mock(pid=4242)
        with mock.patch.object(lab_tests.sys, "platform", "win32"), mock.patch.object(
            lab_tests.subprocess, "run"
        ) as run:
            lab_tests.kill_tree(process)
        run.assert_called_once_with(["taskkill", "/T", "/F", "/PID", "4242"], capture_output=True)
        process.kill.assert_called_once_with()


class Classify(unittest.TestCase):
    def test_a_class_flag_or_a_method_name_prefix_marks_integration(self):
        class Plain(unittest.TestCase):
            def test_a(self): pass
            def test_integration_b(self): pass

        class Flagged(unittest.TestCase):
            integration = True

            def test_c(self): pass

        self.assertFalse(lab_tests.is_integration(Plain("test_a")))
        self.assertTrue(lab_tests.is_integration(Plain("test_integration_b")))
        self.assertTrue(lab_tests.is_integration(Flagged("test_c")))


def timed_run(case_class: type) -> "lab_tests.TimedResult":
    result = lab_tests.TimedResult(io.StringIO(), descriptions=False, verbosity=0)
    unittest.TestLoader().loadTestsFromTestCase(case_class).run(result)
    return result


def readings(timing: dict) -> tuple[float, float]:
    """A timing's (wall, cpu), rounded past the float error of subtracting fake clock readings."""
    return round(timing["seconds"], 9), round(timing["cpu"], 9)


class FakeClocks:
    """Stand-ins for the wall and CPU clocks `TimedResult` reads; a test body moves them with `spend`."""

    def __init__(self, test: unittest.TestCase):
        self.wall = self.cpu = 0.0
        for name, read in (("_wall", lambda: self.wall), ("_cpu", lambda: self.cpu)):
            patch = mock.patch.object(lab_tests, name, read)
            patch.start()
            test.addCleanup(patch.stop)

    def spend(self, wall: float, cpu: float | None = None) -> None:
        """Move the wall clock by `wall` and the CPU clock by `cpu` (by `wall` when not given)."""
        self.wall += wall
        self.cpu += wall if cpu is None else cpu


class Clocks(unittest.TestCase):
    def test_the_real_clocks_are_wall_time_and_this_processs_cpu_time(self):
        self.assertIs(lab_tests._wall, time.perf_counter)
        self.assertIs(lab_tests._cpu, time.process_time)

    def test_each_test_records_its_wall_and_cpu_time_apart(self):
        clocks = FakeClocks(self)

        class Case(unittest.TestCase):
            def test_it(self):
                clocks.spend(0.5, cpu=0.03)

        clocks.spend(7.0, cpu=3.0)  # time before the test starts is not counted
        timing = timed_run(Case).timings[0]
        self.assertEqual(readings(timing), (0.5, 0.03))


class Retime(unittest.TestCase):
    def setUp(self):
        self.clocks = FakeClocks(self)

    def case(self, readings: list[tuple[float, float]], integration: bool = False, fails_after: int = 0) -> tuple:
        """A test that spends its next (wall, cpu) reading each run, then repeats the last; and its call list.

        With `fails_after`, every run after that many fails.
        """
        clocks, calls = self.clocks, []

        class Case(unittest.TestCase):
            def test_it(self):
                calls.append(1)
                clocks.spend(*readings[min(len(calls), len(readings)) - 1])
                if fails_after and len(calls) > fails_after:
                    self.fail("only the first runs pass")

        Case.integration = integration
        return Case, calls

    def test_a_slow_first_reading_is_replaced_by_a_faster_rerun(self):
        Case, calls = self.case([(0.15, 0.15), (0.01, 0.01)])
        result = timed_run(Case)
        lab_tests.retime(result)
        self.assertEqual(readings(result.timings[0]), (0.01, 0.01))
        self.assertEqual(len(calls), 2)

    def test_a_test_that_stays_slow_is_run_three_times_in_all_and_keeps_its_best_reading(self):
        Case, calls = self.case([(0.3, 0.13), (0.2, 0.12), (0.25, 0.14)])
        result = timed_run(Case)
        lab_tests.retime(result)
        self.assertEqual(len(calls), 3)
        self.assertEqual(lab_tests.RETIMES, 2)
        self.assertEqual(readings(result.timings[0]), (0.2, 0.12))

    def test_wall_and_cpu_each_keep_their_own_best_reading(self):
        Case, _ = self.case([(1.2, 0.05), (0.2, 0.15), (1.1, 0.3)])
        result = timed_run(Case)
        lab_tests.retime(result)
        self.assertEqual(readings(result.timings[0]), (0.2, 0.05))

    def test_a_unit_test_slow_only_on_the_wall_clock_is_not_rerun(self):
        Case, calls = self.case([(0.9, 0.05)])
        lab_tests.retime(timed_run(Case))
        self.assertEqual(len(calls), 1)

    def test_a_unit_test_over_its_wall_limit_is_rerun(self):
        Case, calls = self.case([(1.2, 0.0), (0.3, 0.0)])
        result = timed_run(Case)
        lab_tests.retime(result)
        self.assertEqual(len(calls), 2)
        self.assertEqual(readings(result.timings[0])[0], 0.3)

    def test_an_integration_test_slow_on_the_wall_clock_is_rerun_whatever_its_cpu_time(self):
        Case, calls = self.case([(1.2, 0.5), (0.3, 0.1)], integration=True)
        result = timed_run(Case)
        lab_tests.retime(result)
        self.assertEqual((len(calls), readings(result.timings[0])), (2, (0.3, 0.1)))
        Case, calls = self.case([(0.9, 5.0)], integration=True)
        lab_tests.retime(timed_run(Case))
        self.assertEqual(len(calls), 1)

    def test_a_rerun_that_fails_is_ignored(self):
        Case, _ = self.case([(0.15, 0.15), (0.01, 0.01)], fails_after=1)
        result = timed_run(Case)
        lab_tests.retime(result)
        self.assertEqual(readings(result.timings[0])[1], 0.15)

    def test_fast_tests_are_not_rerun(self):
        Case, calls = self.case([(0.01, 0.01)])
        lab_tests.retime(timed_run(Case))
        self.assertEqual(len(calls), 1)

    def test_a_listed_test_that_reads_fast_once_is_rerun_and_keeps_its_slowest_reading(self):
        Case, calls = self.case([(0.01, 0.01), (0.15, 0.15), (0.01, 0.01)])
        result = timed_run(Case)
        lab_tests.retime(result, frozenset({result.timings[0]["id"]}))
        self.assertEqual(readings(result.timings[0]), (0.15, 0.15))
        self.assertEqual(len(calls), 2)

    def test_a_listed_test_that_reads_fast_every_time_is_run_three_times_and_stays_fast(self):
        Case, calls = self.case([(0.5, 0.01), (0.6, 0.0), (0.4, 0.02)])
        result = timed_run(Case)
        lab_tests.retime(result, frozenset({result.timings[0]["id"]}))
        self.assertEqual(len(calls), 3)
        self.assertEqual(readings(result.timings[0]), (0.6, 0.02))

    def test_a_listed_test_that_reads_slow_is_not_rerun_and_keeps_its_reading(self):
        Case, calls = self.case([(0.5, 0.5), (0.01, 0.01)])
        result = timed_run(Case)
        lab_tests.retime(result, frozenset({result.timings[0]["id"]}))
        self.assertEqual((readings(result.timings[0])[1], len(calls)), (0.5, 1))

    def test_a_fast_test_that_is_not_listed_is_not_rerun(self):
        Case, calls = self.case([(0.01, 0.01)])
        lab_tests.retime(timed_run(Case), frozenset({"another.id"}))
        self.assertEqual(len(calls), 1)

    def test_a_fast_listed_rerun_that_fails_is_ignored(self):
        Case, _ = self.case([(0.01, 0.01), (0.15, 0.15)], fails_after=1)
        result = timed_run(Case)
        lab_tests.retime(result, frozenset({result.timings[0]["id"]}))
        self.assertEqual(readings(result.timings[0])[1], 0.01)

    def test_a_rerun_is_matched_to_its_test_by_id_not_by_position(self):
        clocks, calls = self.clocks, []

        class A(unittest.TestCase):
            @classmethod
            def setUpClass(cls):
                calls.append(1)
                if len(calls) > 1:
                    raise RuntimeError("fails on the rerun")

            def test_a(self):
                clocks.spend(0.3)

        class B(unittest.TestCase):
            def test_b(self):
                clocks.spend(0.15)

        result = lab_tests.TimedResult(io.StringIO(), descriptions=False, verbosity=0)
        loader = unittest.TestLoader()
        unittest.TestSuite([loader.loadTestsFromTestCase(A), loader.loadTestsFromTestCase(B)]).run(result)
        lab_tests.retime(result)
        a = next(t for t in result.timings if t["id"].endswith("A.test_a"))
        self.assertEqual(readings(a)[1], 0.3)

    # The recorded readings PM-215 names, replayed through the rerun and the check.

    def replay(self, readings, listed: bool, integration: bool) -> list[str]:
        """Run a test that gives `readings` as (wall, cpu) in turn; return the problems the check finds."""
        Case, _ = self.case(readings, integration=integration)
        result = timed_run(Case)
        tid = result.timings[0]["id"]
        lab_tests.retime(result, frozenset({tid}) if listed else frozenset())
        return lab_tests.time_budget.check(result.timings, {tid: 0.5} if listed else {})

    def test_each_recorded_slow_wall_reading_of_an_unlisted_unit_test_passes_with_no_rerun(self):
        # 0.256 s and 0.353 s were CI wall readings of the grader test; its CPU time is the work.
        for wall in (0.256, 0.353):
            with self.subTest(wall=wall):
                Case, calls = self.case([(wall, 0.05)])
                result = timed_run(Case)
                lab_tests.retime(result)
                self.assertEqual((lab_tests.time_budget.check(result.timings, {}), len(calls)), ([], 1))

    def test_a_unit_test_over_twice_its_budget_in_cpu_on_every_reading_still_fails(self):
        self.assertEqual(len(self.replay([(0.3, 0.256)], False, False)), 1)
        self.assertEqual(self.replay([(0.3, 0.256), (0.3, 0.05)], False, False), [])

    def test_each_recorded_fast_reading_of_a_listed_integration_test_passes_the_gate(self):
        # Fast first (0.025 s, 0.041 s of a 1 s budget), then slow on a later run: not stale.
        for first in (0.025, 0.041):
            with self.subTest(first=first):
                self.assertEqual(self.replay([(first, 0.0), (0.3, 0.0)], True, True), [])

    def test_a_listed_test_fast_on_every_reading_is_still_stale(self):
        self.assertEqual(len(self.replay([(0.025, 0.0)], True, True)), 1)
        self.assertEqual(len(self.replay([(0.5, 0.0)], True, False)), 1)


def make_folder(tmp: str, body: str, test: unittest.TestCase) -> str:
    """A folder with one test file under a module name no other test here uses."""
    folder = Path(tmp)
    name = f"test_rf_{abs(hash(test.id()))}"
    (folder / f"{name}.py").write_text(body, encoding="utf-8")
    test.addCleanup(sys.modules.pop, name, None)
    test.addCleanup(lambda: sys.path.remove(str(folder)) if str(folder) in sys.path else None)
    return str(folder)


class RunFolder(unittest.TestCase):
    def run_it(self, body: str) -> tuple[int, str, list[dict]]:
        with tempfile.TemporaryDirectory() as tmp:
            folder = make_folder(tmp, body, self)
            out = Path(tmp) / "times.json"
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                code = lab_tests.run_folder(folder, out)
            return code, err.getvalue(), json.loads(out.read_text(encoding="utf-8"))

    def test_a_passing_folder_exits_0_and_writes_each_tests_time(self):
        code, err, times = self.run_it(PASSING)
        self.assertEqual(code, 0)
        self.assertEqual(len(times), 1)
        self.assertTrue(times[0]["id"].endswith(".T.test_ok"))
        self.assertEqual((times[0]["integration"], times[0]["skipped"], times[0]["passed"]), (False, False, True))
        self.assertIn("Ran 1 test", err)

    def test_a_failing_folder_exits_1(self):
        code, _, times = self.run_it(FAILING)
        self.assertEqual(code, 1)
        self.assertFalse(times[0]["passed"])

    def test_a_folder_with_no_tests_exits_5_like_unittest_discover(self):
        self.assertEqual(self.run_it(EMPTY_FILE)[0], 5)

    def test_a_folder_that_only_skips_exits_0(self):
        code, _, times = self.run_it(SKIPPED)
        self.assertEqual(code, 0)
        self.assertTrue(times[0]["skipped"])
        self.assertFalse(times[0]["passed"])

    def test_a_class_that_skips_in_setup_class_has_its_tests_recorded_as_skipped(self):
        body = (
            "import unittest\nclass T(unittest.TestCase):\n    @classmethod\n    def setUpClass(cls):\n"
            "        raise unittest.SkipTest('no tool')\n    def test_s(self): pass\n"
            "    def test_integration_t(self): pass\n"
        )
        code, _, times = self.run_it(body)
        self.assertEqual(code, 0)
        by = {t["id"].rsplit(".", 1)[1]: t for t in times}
        self.assertEqual(sorted(by), ["test_integration_t", "test_s"])
        self.assertTrue(all(t["skipped"] and not t["passed"] for t in by.values()))
        self.assertTrue(all(t["seconds"] == 0.0 and t["cpu"] == 0.0 for t in by.values()))
        self.assertEqual(set(by["test_s"]), {"id", "seconds", "cpu", "integration", "skipped", "passed"})
        self.assertTrue(by["test_integration_t"]["integration"])
        self.assertFalse(by["test_s"]["integration"])

    def test_a_listed_fast_test_is_run_three_times_under_main(self):
        with tempfile.TemporaryDirectory() as tmp:
            count = Path(tmp) / "count.txt"
            body = (
                "import unittest\nclass T(unittest.TestCase):\n    def test_it(self):\n"
                f"        open({str(count)!r}, 'a').write('x')\n"
            )
            make_lab(Path(tmp), {"a": body})
            code, _, err = run_main(Path(tmp), {"lab/a::test_it.T.test_it": 0.5})
            runs = len(count.read_text())
        self.assertEqual(runs, 3)
        self.assertEqual(code, 1)
        self.assertIn("allowlisted but now under budget", err)

    def test_a_folder_stopped_while_writing_its_times_leaves_no_times_file(self):
        def stopped(path, text, encoding):
            path.touch()
            raise KeyboardInterrupt

        with tempfile.TemporaryDirectory() as tmp:
            folder = make_folder(tmp, PASSING, self)
            out = Path(tmp) / "times.json"
            with mock.patch.object(Path, "write_text", stopped), contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(KeyboardInterrupt):
                    lab_tests.run_folder(folder, out)
            self.assertFalse(out.exists())

    def test_the_folders_own_allowlisted_ids_are_passed_to_the_retiming(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = make_folder(tmp, PASSING, self)
            listed = {f"{folder}::a.T.x": 0.5, "elsewhere::b.T.y": 0.5}
            with mock.patch.object(lab_tests.time_budget, "load_allowlist", return_value=(listed, True)),                     mock.patch.object(lab_tests, "retime") as retime, contextlib.redirect_stderr(io.StringIO()):
                lab_tests.run_folder(folder, Path(tmp) / "times.json")
        self.assertEqual(retime.call_args.args[1], frozenset({"a.T.x"}))

    def test_a_platform_with_no_list_passes_no_ids_to_the_retiming(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = make_folder(tmp, PASSING, self)
            listed = {f"{folder}::a.T.x": 0.5}
            with mock.patch.object(lab_tests.time_budget, "load_allowlist", return_value=(listed, False)),                     mock.patch.object(lab_tests, "retime") as retime, contextlib.redirect_stderr(io.StringIO()):
                lab_tests.run_folder(folder, Path(tmp) / "times.json")
        self.assertEqual(retime.call_args.args[1], frozenset())

    def test_a_slow_first_reading_is_retimed_before_the_times_are_written(self):
        # The clocks are read at each test's start and stop: 0.3 s of CPU on the first run, none on the rerun.
        cpu = iter([0.0, 0.3, 1.0, 1.0])
        with mock.patch.object(lab_tests, "_cpu", lambda: next(cpu)):
            _, _, times = self.run_it(PASSING)
        self.assertEqual(times[0]["cpu"], 0.0)


class Cli(unittest.TestCase):
    def test_run_folder_without_times_out_is_a_usage_error(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as raised:
            lab_tests.cli(["--run-folder", "lab/x"])
        self.assertEqual(raised.exception.code, 2)
        self.assertRegex(err.getvalue(), r"error: --run-folder needs --times-out\n\Z")

    def test_no_arguments_runs_the_whole_lab(self):
        with mock.patch.object(lab_tests, "main", return_value=7) as main:
            self.assertEqual(lab_tests.cli([]), 7)
        main.assert_called_once_with(times_out=None, folder_timeout=lab_tests.FOLDER_TIMEOUT)

    def test_times_out_is_passed_on(self):
        with mock.patch.object(lab_tests, "main", return_value=0) as main:
            lab_tests.cli(["--times-out", "t.json"])
        main.assert_called_once_with(times_out=Path("t.json"), folder_timeout=lab_tests.FOLDER_TIMEOUT)


    def test_folder_timeout_is_passed_on(self):
        with mock.patch.object(lab_tests, "main", return_value=0) as main:
            lab_tests.cli(["--folder-timeout", "7.5"])
        main.assert_called_once_with(times_out=None, folder_timeout=7.5)

    def test_the_default_timeout_is_120_s(self):
        self.assertEqual(lab_tests.FOLDER_TIMEOUT, 120)


class Reporting(unittest.TestCase):
    def test_the_summary_line_counts_timed_skipped_total_and_over_budget(self):
        timings = [
            {"id": "a", "seconds": 0.05, "cpu": 0.04, "integration": False, "skipped": False},
            {"id": "b", "seconds": 0.25, "cpu": 0.15, "integration": False, "skipped": False},
            {"id": "c", "seconds": 9.0, "cpu": 9.0, "integration": False, "skipped": True},
        ]
        self.assertEqual(
            lab_tests.summary_line(timings),
            "   2 tests timed, 1 skipped, 0.30 s total (0.19 s CPU), 1 over budget\n     0.250 s  (0.150 s CPU)  b",
        )

    def test_the_summary_names_each_over_budget_test_in_id_order(self):
        timings = [
            {"id": "z", "seconds": 0.5, "cpu": 0.5, "integration": False, "skipped": False},
            {"id": "a", "seconds": 0.2, "cpu": 0.2, "integration": False, "skipped": False},
            {"id": "m", "seconds": 0.5, "cpu": 0.5, "integration": True, "skipped": False},
            {"id": "w", "seconds": 0.9, "cpu": 0.01, "integration": False, "skipped": False},
        ]
        self.assertEqual(
            lab_tests.summary_line(timings).splitlines(),
            [
                "   4 tests timed, 0 skipped, 2.10 s total (1.21 s CPU), 2 over budget",
                "     0.200 s  (0.200 s CPU)  a",
                "     0.500 s  (0.500 s CPU)  z",
            ],
        )

    def test_the_progress_output_still_shows_ok_and_skipped(self):
        stream = io.StringIO()
        suite = unittest.TestSuite(
            [unittest.FunctionTestCase(lambda: None), unittest.FunctionTestCase(lambda: unittest.TestCase().skipTest("x"))]
        )
        unittest.TextTestRunner(stream=stream, resultclass=lab_tests.TimedResult, verbosity=2).run(suite)
        self.assertIn("ok", stream.getvalue())
        self.assertIn("skipped 'x'", stream.getvalue())


class TimeBudget(unittest.TestCase):
    def test_a_unit_test_over_100_ms_fails_the_run_and_is_named(self):
        with tempfile.TemporaryDirectory() as tmp:
            make_lab(Path(tmp), {"a": SLOW})
            code, out, err = run_main(Path(tmp))
        self.assertEqual(code, 1)
        self.assertRegex(
            err,
            r"\ATIME BUDGET FAILED:\n  over budget: lab/a::test_it\.T\.test_slow took 0\.\d{3} s of CPU "
            r"\(unit budget 0\.1 s\)\n\Z",
        )
        self.assertNotIn("FAILED: lab", err)
        self.assertNotIn("passed", out)

    def test_a_unit_test_that_only_waits_is_judged_on_cpu_time_and_passes(self):
        with tempfile.TemporaryDirectory() as tmp:
            make_lab(Path(tmp), {"a": WAITING})
            times = Path(tmp) / "times.json"
            code, _, err = run_main(Path(tmp), times_out=times)
            timing = json.loads(times.read_text(encoding="utf-8"))[0]
        self.assertEqual((code, err), (0, ""))
        self.assertGreaterEqual(timing["seconds"], 0.25)
        self.assertLess(timing["cpu"], 0.2)

    def test_the_same_test_marked_integration_is_in_budget(self):
        with tempfile.TemporaryDirectory() as tmp:
            make_lab(Path(tmp), {"a": SLOW_INTEGRATION})
            code, out, err = run_main(Path(tmp))
        self.assertEqual((code, err), (0, ""))

    def test_an_allowlisted_slow_test_passes(self):
        with tempfile.TemporaryDirectory() as tmp:
            make_lab(Path(tmp), {"a": SLOW})
            code, _, err = run_main(Path(tmp), {"lab/a::test_it.T.test_slow": 0.25})
        self.assertEqual((code, err), (0, ""))

    def test_an_allowlisted_test_that_is_now_fast_fails(self):
        # It does no work, so it reads under the 0.025 s stale line in CPU time however busy the
        # machine is (on Windows, 0 or one 15.6 ms step of the CPU clock).
        with tempfile.TemporaryDirectory() as tmp:
            make_lab(Path(tmp), {"a": PASSING})
            code, _, err = run_main(Path(tmp), {"lab/a::test_it.T.test_ok": 0.5})
        self.assertEqual(code, 1)
        self.assertIn("allowlisted but now under budget", err)

    def test_each_problem_is_on_its_own_indented_line(self):
        with tempfile.TemporaryDirectory() as tmp:
            make_lab(Path(tmp), {"a": PASSING})
            _, _, err = run_main(Path(tmp), {"lab/gone::a": 0.5, "lab/gone::b": 0.5})
        self.assertEqual(
            err,
            "TIME BUDGET FAILED:\n"
            "  allowlisted but not found, delete its entry: lab/gone::a\n"
            "  allowlisted but not found, delete its entry: lab/gone::b\n",
        )

    def test_a_skipped_folder_still_passes(self):
        with tempfile.TemporaryDirectory() as tmp:
            make_lab(Path(tmp), {"a": SKIPPED})
            code, out, err = run_main(Path(tmp))
        self.assertEqual((code, err), (0, ""))
        self.assertIn("0 tests timed, 1 skipped", out)

    def test_a_folder_that_skips_at_import_passes_and_one_with_no_tests_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            make_lab(Path(tmp), {"a": IMPORT_SKIP})
            self.assertEqual(run_main(Path(tmp))[0], 0)
        with tempfile.TemporaryDirectory() as tmp:
            make_lab(Path(tmp), {"a": EMPTY_FILE})
            self.assertEqual(run_main(Path(tmp))[0], 1)

    def test_times_out_writes_every_test_with_its_folder_in_the_id(self):
        with tempfile.TemporaryDirectory() as tmp:
            make_lab(Path(tmp), {"a": PASSING, "b": SLOW_INTEGRATION})
            out_file = Path(tmp) / "times.json"
            run_main(Path(tmp), times_out=out_file)
            got = {t["id"]: t for t in json.loads(out_file.read_text(encoding="utf-8"))}
        self.assertEqual(set(got), {"lab/a::test_it.T.test_ok", "lab/b::test_it.T.test_slow"})
        self.assertTrue(got["lab/b::test_it.T.test_slow"]["integration"])
        self.assertFalse(got["lab/a::test_it.T.test_ok"]["integration"])
        self.assertGreaterEqual(got["lab/b::test_it.T.test_slow"]["seconds"], 0.25)


class RunAsAScript(unittest.TestCase):
    """The hook and CI run the file itself, so its exit status is what they see."""

    def copy_scripts(self, root: Path) -> None:
        (root / "scripts").mkdir(exist_ok=True)
        for name in ("lab_tests.py", "time_budget.py"):
            shutil.copy(ROOT / "scripts" / name, root / "scripts")
        (root / "scripts" / "time_budget_allowlist.json").write_text(json.dumps({sys.platform: {}}), encoding="utf-8")

    def run_copy(self, body: str) -> int:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.copy_scripts(root)
            make_lab(root, {"a": body})
            return subprocess.run(
                [sys.executable, str(root / "scripts" / "lab_tests.py")], capture_output=True
            ).returncode

    def test_the_header_and_summary_come_out_in_order_with_the_folders_own_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.copy_scripts(root)
            make_lab(root, {"a": FAILING})
            out = subprocess.run(
                [sys.executable, str(root / "scripts" / "lab_tests.py")],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
            )
        text = out.stdout
        order = [text.index(m) for m in ("--run-folder lab/a", "Ran 1 test", "tests timed", "FAILED: lab/a")]
        self.assertEqual(order, sorted(order))

    def test_a_folders_stdout_and_stderr_stay_on_their_own_streams_after_the_header(self):
        talker = (
            "import sys, unittest\n"
            "class T(unittest.TestCase):\n"
            "    def test_talk(self):\n"
            "        print('CHILD_OUT'); print('CHILD_ERR', file=sys.stderr)\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.copy_scripts(root)
            make_lab(root, {"a": talker})
            done = subprocess.run(
                [sys.executable, str(root / "scripts" / "lab_tests.py")], capture_output=True, text=True
            )
        self.assertIn("CHILD_OUT", done.stdout)
        self.assertNotIn("CHILD_ERR", done.stdout)
        self.assertIn("CHILD_ERR", done.stderr)
        self.assertNotIn("CHILD_OUT", done.stderr)
        self.assertLess(done.stdout.index("--run-folder lab/a"), done.stdout.index("CHILD_OUT"))

    def test_a_folder_over_the_timeout_prints_its_partial_output_and_fails_the_run(self):
        hang = (
            "import sys, time, unittest\n"
            "class T(unittest.TestCase):\n"
            "    def test_hang(self):\n"
            "        print('PARTIAL_OUT', flush=True); print('PARTIAL_ERR', file=sys.stderr, flush=True)\n"
            "        time.sleep(60)\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.copy_scripts(root)
            make_lab(root, {"a": hang, "b": PASSING})
            done = subprocess.run(
                [sys.executable, str(root / "scripts" / "lab_tests.py"), "--folder-timeout", "1.5"],
                capture_output=True, text=True, timeout=50,
            )
        self.assertEqual(done.returncode, 1)
        self.assertIn("PARTIAL_OUT", done.stdout)
        self.assertIn("PARTIAL_ERR", done.stderr)
        self.assertIn("TIMED OUT: lab/a ran over 1.5 s and was stopped\n", done.stderr)
        self.assertIn("FAILED: lab/a\n", done.stderr)
        self.assertIn("--run-folder lab/b", done.stdout)

    def test_a_failing_folder_beside_a_timed_out_one_is_named_too(self):
        hang = (
            "import time, unittest\n"
            "class T(unittest.TestCase):\n"
            "    def test_hang(self): time.sleep(60)\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.copy_scripts(root)
            make_lab(root, {"a": hang, "b": FAILING})
            done = subprocess.run(
                [sys.executable, str(root / "scripts" / "lab_tests.py"), "--folder-timeout", "1"],
                capture_output=True, text=True, timeout=50,
            )
        self.assertIn("FAILED: lab/a, lab/b\n", done.stderr)

    def test_a_helper_a_hung_test_started_cannot_hold_the_run_up_and_is_killed(self):
        hang = (
            "import subprocess, sys, time, unittest\n"
            "class T(unittest.TestCase):\n"
            "    def test_hang(self):\n"
            "        helper = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)'])\n"
            "        open(sys.argv[0] + '.pid', 'w').write(str(helper.pid))\n"
            "        time.sleep(120)\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.copy_scripts(root)
            make_lab(root, {"a": hang})
            started = time.monotonic()
            done = subprocess.run(
                [sys.executable, str(root / "scripts" / "lab_tests.py"), "--folder-timeout", "1.5"],
                capture_output=True, text=True, timeout=60,
            )
            took = time.monotonic() - started
            pid_files = list((root / "lab" / "a").glob("*.pid")) + list(root.glob("**/*.pid"))
            self.assertTrue(pid_files, done.stderr)
            pid = int(pid_files[0].read_text())
            try:
                self.assertEqual(done.returncode, 1)
                self.assertLess(took, 30)
                for _ in range(50):
                    if not process_alive(pid):
                        break
                    time.sleep(0.1)
                self.assertFalse(process_alive(pid), "the helper is still running")
            finally:
                if process_alive(pid):
                    kill_pid(pid)

    def test_an_interrupt_while_folders_run_kills_their_process_trees(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, pids = Path(tmp), Path(tmp) / "pids"
            pids.mkdir()
            hang = (
                "import os, subprocess, sys, time, unittest\n"
                "class T(unittest.TestCase):\n"
                "    def test_hang(self):\n"
                f"        helper = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)'])\n"
                f"        open(os.path.join({str(pids)!r}, str(os.getpid())), 'w').write(str(helper.pid))\n"
                "        time.sleep(120)\n"
            )
            make_lab(root, {"a": PASSING, "b": hang, "c": hang})

            def interrupt_once_both_hang(_timings):
                for _ in range(300):
                    if len(list(pids.iterdir())) == 2:
                        break
                    time.sleep(0.1)
                raise KeyboardInterrupt

            started = time.monotonic()
            with mock.patch.object(lab_tests, "summary_line", interrupt_once_both_hang), contextlib.redirect_stdout(
                io.StringIO()
            ), contextlib.redirect_stderr(io.StringIO()), mock.patch.object(lab_tests.os, "cpu_count", return_value=4):
                listing = root / "allowlist.json"
                listing.write_text(json.dumps({sys.platform: {}}), encoding="utf-8")
                with self.assertRaises(KeyboardInterrupt):
                    lab_tests.main(root, allowlist=listing, folder_timeout=100)
            took = time.monotonic() - started
            found = [int(p.name) for p in pids.iterdir()] + [int(p.read_text()) for p in pids.iterdir()]
            try:
                self.assertEqual(len(found), 4, "both hung folders should have started a helper")
                self.assertLess(took, 40)
                for _ in range(50):
                    if not any(process_alive(pid) for pid in found):
                        break
                    time.sleep(0.1)
                self.assertEqual([pid for pid in found if process_alive(pid)], [])
            finally:
                for pid in found:
                    if process_alive(pid):
                        kill_pid(pid)

    def test_a_stop_signal_becomes_a_system_exit_with_the_conventional_status(self):
        stops = [getattr(signal, name) for name in ("SIGTERM", "SIGHUP") if hasattr(signal, name)]
        for number in stops:
            self.addCleanup(signal.signal, number, signal.getsignal(number))
        with mock.patch.object(lab_tests, "main", return_value=0):
            lab_tests.cli([])
        for number in stops:
            with self.subTest(signal=number), self.assertRaises(SystemExit) as raised:
                signal.getsignal(number)(number, None)
            self.assertEqual(raised.exception.code, 128 + number)

    def test_a_stop_signal_the_caller_ignores_stays_ignored(self):
        stops = [getattr(signal, name) for name in ("SIGTERM", "SIGHUP") if hasattr(signal, name)]
        for number in stops:
            self.addCleanup(signal.signal, number, signal.getsignal(number))
            signal.signal(number, signal.SIG_IGN)
        with mock.patch.object(lab_tests, "main", return_value=0):
            lab_tests.cli([])
        for number in stops:
            self.assertEqual(signal.getsignal(number), signal.SIG_IGN, number)

    @unittest.skipIf(sys.platform == "win32", "needs POSIX process groups")
    @unittest.skipIf((os.cpu_count() or 1) < 2, "needs two CPUs so both hanging folders run at once")
    def test_sigint_or_sigterm_sent_to_the_runner_kills_the_folders_it_started(self):
        for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            with self.subTest(sig=sig.name), tempfile.TemporaryDirectory() as tmp:
                root, pids = Path(tmp), Path(tmp) / "pids"
                pids.mkdir()
                self.copy_scripts(root)
                hang = (
                    "import os, time, unittest\n"
                    "class T(unittest.TestCase):\n"
                    "    def test_hang(self):\n"
                    f"        open(os.path.join({str(pids)!r}, str(os.getpid())), 'w').write('x')\n"
                    "        time.sleep(120)\n"
                )
                make_lab(root, {"a": hang, "b": hang})
                runner = subprocess.Popen(
                    [sys.executable, str(root / "scripts" / "lab_tests.py")],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True,
                )
                try:
                    for _ in range(300):
                        if len(list(pids.iterdir())) == 2:
                            break
                        time.sleep(0.1)
                    found = [int(p.name) for p in pids.iterdir()]
                    self.assertEqual(len(found), 2)
                    os.kill(runner.pid, sig)  # the runner only, as a hard stop of one process would
                    runner.wait(timeout=30)
                    for _ in range(50):
                        if not any(process_alive(pid) for pid in found):
                            break
                        time.sleep(0.1)
                    self.assertEqual([pid for pid in found if process_alive(pid)], [])
                finally:
                    if runner.poll() is None:
                        runner.kill()

    def test_exit_status_is_0_for_a_passing_lab(self):
        self.assertEqual(self.run_copy(PASSING), 0)

    def test_exit_status_is_1_for_a_failing_lab(self):
        self.assertEqual(self.run_copy(FAILING), 1)


if __name__ == "__main__":
    unittest.main()
