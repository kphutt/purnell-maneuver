"""Run every Python test under lab/, one process per folder, and time each test.

Usage: python scripts/lab_tests.py [--times-out FILE]

The lab's folders are not packages, so one `unittest discover` run cannot reach them all.
This runs the equivalent of `python -m unittest discover -s lab/<folder>` for each folder that
holds a `test*.py` file (up to four folders at a time, each output printed whole), and keeps
going after a failure so one run lists every broken folder.
It also times every test, in wall-clock and CPU time: each folder prints a summary line, and
`--times-out FILE` writes every test's times as JSON. Then it holds each test to the time budget in
`scripts/time_budget.py`. It exits 1 if any folder failed or the budget check failed. The
manual hook and the CI step both run this one script, so they cannot drift apart, and a new
test folder needs no edit here.

A test that needs WSL, Linux or srt skips itself where they are missing; nothing is excluded
here.
"""

from __future__ import annotations

import argparse
import os
import signal
import io
import json
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import time_budget

ROOT = Path(__file__).resolve().parent.parent
LAB = ROOT / "lab"


# Folders run side by side, since each is its own process and shares nothing with the others.
# Four is a Dial: more workers inflate each test's wall time (the time budget reads it for an
# integration test, and for a unit test's wall limit) faster than they shorten the run.
MAX_WORKERS = 4

# A folder that runs longer than this many seconds is killed and counted as failed, with the
# output it had printed so far. Output is held until a folder exits, so a hung folder would
# otherwise leave the log empty. The slowest folder takes 18 s on CI and 15 s on the Windows
# host; 24 folders at four a time make six rounds, so six hung folders in a row cost 12 minutes,
# inside CI's 30.
FOLDER_TIMEOUT = 120


def workers(folders: int) -> int:
    """How many folders to run at once: at most MAX_WORKERS, the CPU count, or the folder count."""
    return max(1, min(MAX_WORKERS, os.cpu_count() or 1, folders))


# The folder processes running now. A folder is started in its own session on POSIX, so a
# terminal's Ctrl-C does not reach it; the runner kills these itself when it is interrupted.
LIVE: set[subprocess.Popen] = set()
LIVE_LOCK = threading.Lock()
ABORTED = threading.Event()


def kill_live() -> None:
    """Stop the runner's folders: mark the run aborted, then kill every live process tree."""
    ABORTED.set()
    with LIVE_LOCK:
        live = list(LIVE)
    for process in live:
        kill_tree(process)


def kill_tree(process: subprocess.Popen) -> None:
    """Kill a process and everything it started: `taskkill /T` on Windows, its own process group
    elsewhere (the process was started in a new session)."""
    if sys.platform == "win32":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(process.pid)], capture_output=True)
    else:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    process.kill()


# How long to wait for a finished folder's helpers to let go of its output files.
RELEASE_WAIT = 30.0


def wait_released(*paths: Path) -> None:
    """Wait, within one shared RELEASE_WAIT, until nothing else has any of `paths` open.

    Windows refuses to delete or rename an open file, and a killed folder's helpers (children of the test that were not the folder process itself) can
    outlive `process.wait()` for a moment: `taskkill` only asks for the exit, and under load the
    helper still holds the folder's inherited output handle when the temp folder is cleaned up.
    Renaming a file onto itself changes nothing and fails exactly while another handle is open.
    Elsewhere an open file can be deleted, so there is nothing to wait for."""
    if sys.platform != "win32":
        return
    deadline = time.monotonic() + RELEASE_WAIT
    for path in paths:
        while not is_free(path):
            if time.monotonic() > deadline:
                raise RuntimeError(f"a helper of the folder process still has {path} open")
            time.sleep(0.02)


def is_free(path: Path) -> bool:
    try:
        os.replace(path, path)
    except PermissionError:
        return False
    return True


def run_with_timeout(
    command: list[str], cwd: Path, timeout: float, stem: Path, name: str
) -> subprocess.CompletedProcess:
    """Run a folder's process, with its output going to files instead of pipes.

    A pipe stays open while any process that inherited it lives, so a test's helper process
    could keep a read on a killed folder waiting forever. Files cannot block. On a timeout the
    whole process tree is killed, and the output so far comes back with a TIMED OUT line and
    return code 1.
    """
    out_file, err_file = stem.with_suffix(".out"), stem.with_suffix(".err")
    with open(out_file, "wb") as out, open(err_file, "wb") as err:
        process = subprocess.Popen(
            command, cwd=cwd, stdout=out, stderr=err, start_new_session=sys.platform != "win32"
        )
        with LIVE_LOCK:
            LIVE.add(process)
        timed_out = False
        try:
            if ABORTED.is_set():  # the run was interrupted while this folder was starting
                kill_tree(process)
            process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            kill_tree(process)
            process.wait()
        finally:
            with LIVE_LOCK:
                LIVE.discard(process)
    held = None
    try:
        wait_released(out_file, err_file)
    except RuntimeError as error:  # fail this folder, with what it printed, and let the run go on
        held = error
    stdout, stderr = out_file.read_bytes(), err_file.read_bytes()
    code = process.returncode
    if held is not None:
        stderr += f"{held}{chr(10)}".encode()
        code = 1
    if timed_out:
        stderr += f"TIMED OUT: {name} ran over {timeout:g} s and was stopped{chr(10)}".encode()
        code = 1
    return subprocess.CompletedProcess(command, code, stdout, stderr)


def test_folders(lab: Path = LAB) -> list[Path]:
    """The folders directly under `lab` that hold a test*.py file, sorted by name."""
    return sorted({p.parent for p in lab.glob("*/test*.py")})


def is_integration(test: unittest.TestCase) -> bool:
    """A test is integration when its class sets `integration = True` or its name starts
    with `test_integration_`. Everything else is a unit test."""
    return bool(getattr(test, "integration", False)) or test._testMethodName.startswith("test_integration_")


# The two clocks each test is read with: wall-clock time, and the CPU time of this process (all its
# threads, not its child processes). Named here so a test can stand in a fake clock.
_wall = time.perf_counter
_cpu = time.process_time


class TimedResult(unittest.TextTestResult):
    """The standard text result, plus one record per test: id, seconds (wall), cpu, integration,
    skipped and passed."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.timings: list[dict] = []
        self.tests: list[unittest.TestCase] = []

    def startTest(self, test):
        super().startTest(test)
        self._skipped = False
        self._passed = False
        self._start = _wall()
        self._start_cpu = _cpu()

    def addSuccess(self, test):
        self._passed = True
        super().addSuccess(test)

    def addSkip(self, test, reason):
        self._skipped = True
        super().addSkip(test, reason)

    def stopTest(self, test):
        seconds = _wall() - self._start
        cpu = _cpu() - self._start_cpu
        super().stopTest(test)
        self.timings.append(
            {
                "id": test.id(),
                "seconds": seconds,
                "cpu": cpu,
                "integration": is_integration(test),
                "skipped": self._skipped,
                "passed": self._passed,
            }
        )
        self.tests.append(test)


RETIMES = 2


def retime(result: TimedResult, listed: frozenset[str] = frozenset()) -> None:
    """Run again each test whose reading may be noise, up to RETIMES times.

    A noisy reading goes both ways, and one reading alone never fails a push:
    - A test over its budget, and not in `listed`, is run again and keeps its best (lowest)
      times, since a busy machine only ever adds time. A listed test is never judged for being
      slow, so a slow reading of it is kept for the stale check below.
    - A test in `listed` (the allowlisted ids, as the folder's own test ids) that read well
      under its budget is run again and keeps its worst (highest) times, since a test that is
      sometimes fast and sometimes slow is not stale. The stale-entry rule fires only when
      every reading is fast.
    Wall time and CPU time are each kept on their own, so a rerun can lower (or raise) either.
    A rerun that did not pass (it failed, or skipped) is ignored, since it may have stopped early.
    """
    for _ in range(RETIMES):
        timings = result.timings
        slow = [i for i, t in enumerate(timings)
                if time_budget.over_budget(t) and t["passed"] and t["id"] not in listed]
        fast = [i for i, t in enumerate(timings)
                if t["id"] in listed and time_budget.clearly_under(t) and t["passed"]]
        if not slow and not fast:
            return
        suite = unittest.TestSuite(result.tests[i] for i in slow + fast)
        again = unittest.TextTestRunner(stream=io.StringIO(), resultclass=TimedResult).run(suite)
        by_id = {t["id"]: t for t in again.timings}
        for i in slow + fast:
            t = by_id.get(timings[i]["id"])
            if t is not None and t["passed"]:
                pick = min if i in slow else max
                for key in ("seconds", "cpu"):
                    timings[i][key] = pick(timings[i][key], t[key])


def flatten(suite) -> list[unittest.TestCase]:
    """Every test in a suite, nested suites opened."""
    found = []
    for item in suite:
        found += flatten(item) if isinstance(item, unittest.TestSuite) else [item]
    return found


def add_unrun(result: TimedResult, tests: list[unittest.TestCase]) -> None:
    """Record as skipped each test that never started.

    When a class's `setUpClass` skips, `unittest` reports one skip on a holder and never calls
    `startTest` for the class's tests, so they would have no record and an allowlisted one
    would be called "not found".
    """
    seen = {t["id"] for t in result.timings}
    for test in tests:
        if test.id() not in seen:
            result.timings.append(
                {"id": test.id(), "seconds": 0.0, "cpu": 0.0, "integration": is_integration(test), "skipped": True,
                 "passed": False}
            )


def run_folder(rel: str, times_out: Path, allowlist: Path = time_budget.ALLOWLIST) -> int:
    """Discover and run one folder's tests the way `unittest discover -s` does; write the times."""
    suite = unittest.TestLoader().discover(rel)
    tests = flatten(suite)  # a run empties the suite, so list the tests first
    runner = unittest.TextTestRunner(resultclass=TimedResult, stream=sys.stderr)
    result = runner.run(suite)
    prefix = f"{rel}::"
    listed, shrink = time_budget.load_allowlist(allowlist)
    retime(result, frozenset(i[len(prefix):] for i in listed if i.startswith(prefix)) if shrink else frozenset())
    add_unrun(result, tests)
    # Written beside it and moved in whole, so a folder stopped here leaves no half-written times to read.
    partial = times_out.with_suffix(".partial")
    partial.write_text(json.dumps(result.timings), encoding="utf-8")
    partial.replace(times_out)
    if result.testsRun == 0 and not result.skipped:
        return 5  # what `unittest discover` exits when it finds nothing to run
    return 0 if result.wasSuccessful() else 1


def summary_line(timings: list[dict]) -> str:
    """A folder's summary: wall-clock times, which is what a developer waits for, with CPU time beside
    them. An over-budget test is listed whether or not the allowlist names it."""
    ran = [t for t in timings if not t["skipped"]]
    total = sum(t["seconds"] for t in ran)
    cpu = sum(t["cpu"] for t in ran)
    over = [t for t in sorted(ran, key=lambda t: t["id"]) if time_budget.over_budget(t)]
    head = (
        f"   {len(ran)} tests timed, {len(timings) - len(ran)} skipped, {total:.2f} s total "
        f"({cpu:.2f} s CPU), {len(over)} over budget"
    )
    lines = [f"     {t['seconds']:.3f} s  ({t['cpu']:.3f} s CPU)  {t['id']}" for t in over]
    return "\n".join([head, *lines])


def main(
    root: Path = ROOT,
    times_out: Path | None = None,
    allowlist: Path | None = None,
    folder_timeout: float = FOLDER_TIMEOUT,
) -> int:
    lab = root / "lab"
    folders = test_folders(lab)
    if not folders:
        print(f"no test folders found under {lab}", file=sys.stderr)
        return 1
    ABORTED.clear()
    failed = []
    timings: list[dict] = []
    # A file a helper still holds cannot be deleted on Windows; leave it, so the summary still prints.
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:

        def run(folder: Path) -> tuple[Path, str, subprocess.CompletedProcess, Path]:
            rel = folder.relative_to(root).as_posix()
            out = Path(tmp) / f"{folder.name}.json"
            command = [sys.executable, str(Path(__file__).resolve()), "--run-folder", rel, "--times-out", str(out)]
            if allowlist is not None:
                command += ["--allowlist", str(allowlist)]
            # Each folder's output is held and printed whole, so folders running side by side
            # never mix their lines.
            done = run_with_timeout(command, root, folder_timeout, Path(tmp) / folder.name, rel)
            return folder, rel, done, out

        with ThreadPoolExecutor(max_workers=workers(len(folders))) as pool:
            try:
                for folder, rel, done, out in pool.map(run, folders):
                    print(f"== python scripts/lab_tests.py --run-folder {rel}", flush=True)
                    # Straight to the process's own descriptors, as a child sharing them would write.
                    # The header above is flushed first, so it stays ahead.
                    os.write(1, done.stdout)
                    os.write(2, done.stderr)
                    if out.exists():
                        got = json.loads(out.read_text(encoding="utf-8"))
                        for t in got:
                            t["id"] = f"{rel}::{t['id']}"
                        timings += got
                        print(summary_line(got), flush=True)
                    if done.returncode != 0:
                        failed.append(rel)
            except BaseException:
                # An interrupt (Ctrl-C, SIGTERM turned into SystemExit) lands here, inside the `with`,
                # because leaving it waits for the folder threads, which are waiting on their processes.
                # Folders still queued are cancelled when the pool.map iterator is dropped (its `finally`
                # cancels the futures); one a worker already picked up sees ABORTED and is killed at once.
                kill_live()
                raise
    if times_out is not None:
        times_out.write_text(json.dumps(timings), encoding="utf-8")
    listed, shrink = time_budget.load_allowlist(allowlist or time_budget.ALLOWLIST)
    problems = time_budget.check(timings, listed, shrink)
    if failed:
        print("FAILED: " + ", ".join(failed), file=sys.stderr)
    if problems:
        print("TIME BUDGET FAILED:\n  " + "\n  ".join(problems), file=sys.stderr)
    if failed or problems:
        return 1
    print(f"all {len(folders)} lab test folders passed")
    return 0


def cli(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--times-out", type=Path)
    parser.add_argument("--folder-timeout", type=float, default=FOLDER_TIMEOUT)
    parser.add_argument("--run-folder")  # internal: run one folder and write its times
    parser.add_argument("--allowlist", type=Path, default=time_budget.ALLOWLIST)  # internal: with --run-folder
    args = parser.parse_args(argv)
    if args.run_folder:
        if args.times_out is None:
            parser.error("--run-folder needs --times-out")
        return run_folder(args.run_folder, args.times_out, args.allowlist)
    # Turn a stop signal into SystemExit, so main's cleanup kills the folders' process trees.
    # SIGHUP is what a closed terminal or a dropped SSH session sends (there is none on Windows).
    # A signal the caller ignores stays ignored, so `nohup python scripts/lab_tests.py &` survives a hangup.
    for name in ("SIGTERM", "SIGHUP"):
        number = getattr(signal, name, None)
        if number is not None and signal.getsignal(number) != signal.SIG_IGN:
            signal.signal(number, lambda *_, code=128 + number: sys.exit(code))
    return main(times_out=args.times_out, folder_timeout=args.folder_timeout)


if __name__ == "__main__":
    sys.exit(cli())
