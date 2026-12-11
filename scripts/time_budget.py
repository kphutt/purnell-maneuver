"""The time budget for the lab's Python tests, and the check that enforces it.

A unit test must finish in under 100 ms and an integration test in under 1 s. An integration
test is one that starts a process, binds a socket, or needs WSL, srt or a model. Mark a whole
TestCase class with `integration = True`, or one test by starting its method name with
`test_integration_`; every other test is a unit test.

A unit test is judged on CPU time: the time its own process spent running it
(`time.process_time()`). Wall-clock time is the wrong measure for it, because on a busy machine
most of a short test's wall time is spent waiting for a CPU. Under 93 to 99% host load, with four
folders run at once, a unit test's wall time was 2.4 times its CPU time at the median, and the
worst reading was 0.588 s of wall time for 0.047 s of CPU. The CPU reading counts every thread
in the process while the test runs, a background thread another test left running included, and
no child process. So a unit test that waits (on a sleep, the disk, a lock or a child process)
spends little CPU, and is caught only by a second line: an unlisted unit test also fails above
WALL_LIMIT_S of wall-clock time. A unit test that waits 0.9 s passes. A test that never finishes
is not judged here: `lab_tests.py` kills its folder at the folder time limit. An integration
test is judged on wall-clock time: it waits on processes and sockets by design, and CPU time
would miss its child processes.

Many tests are over budget today, so the allowlist (`scripts/time_budget_allowlist.json`) names
them. Machines differ a lot (the same suite runs about ten times faster on Linux than on
Windows), so the file holds one list per `sys.platform`: a JSON object of platform to an
object of test id to the seconds it measured when it was listed (CPU seconds for a unit test,
wall seconds for an integration test). On a platform with no list
(macOS today) the check allows any test that some other platform lists, fails a new test more
than twice its budget, and skips the two shrink rules below. On a listed platform, the check fails on:
- a test more than twice its budget, or a unit test over its wall limit, that the allowlist
  does not name,
- an allowlisted test that is now well under budget, meaning under a quarter of it and, for a
  unit test, within its wall limit (delete its entry), and
- an allowlisted id that no discovered test has (renamed or deleted: delete its entry).
So the list only shrinks. A skipped test has no real time, so it is never judged; an
allowlisted test that skips on this machine is left alone, not called stale.

A test's time covers its own `setUp`, body and `tearDown`. It leaves out `setUpClass`,
`setUpModule` and import time. An unlisted test that reads over budget is run again, up to twice,
and keeps its best times, so one busy moment on the machine does not fail a run. An allowlisted
test that reads well under budget is run again too (up to twice) and keeps its worst times, so
one fast reading does not call it stale; only a test that reads fast every time does.

Used by `scripts/lab_tests.py`; tests are in `scripts/test_time_budget.py`.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

UNIT_BUDGET_S = 0.1
INTEGRATION_BUDGET_S = 1.0
# A unit test is judged on CPU time, and also fails over this much wall-clock time. The worst unit
# wall reading under 93 to 99% host load was 0.588 s, so load alone stays under it. A Dial.
WALL_LIMIT_S = 1.0
# Wall-clock time moves a lot between runs: on one machine the same test read 0.5 s and 1.2 s,
# and on GitHub's runners the same unit test read under 0.1 s in one run and 0.2 s in the next,
# so the check leaves a wide band around each budget. A test
# fails as new only when it reads over OVER_ABOVE times its budget, after its best-of-three
# retiming. An allowlisted test counts as fixed only when it reads under FIXED_BELOW of its
# budget. Both are Dials: tighten them as the tests get faster and steadier.
# On Windows the CPU clock moves in steps of about 15.6 ms, so a unit test's CPU reading is a
# whole number of steps. The stale line (0.025 s) sits between one step and two, so a test doing
# no work, which reads 0 or one step, is stale on every run. A listed test whose real CPU time is
# one to two steps may read either side of the line; it is far under its 0.1 s budget, so its
# entry should go either way. The fail line (0.2 s) sits between 12 steps and 13.
OVER_ABOVE = 2.0
FIXED_BELOW = 0.25

ALLOWLIST = Path(__file__).resolve().parent / "time_budget_allowlist.json"


def budget_s(integration: bool) -> float:
    return INTEGRATION_BUDGET_S if integration else UNIT_BUDGET_S


def judged_s(timing: dict) -> float:
    """The reading a test's budget is judged on: CPU time for a unit test, wall time for an integration test."""
    return timing["seconds"] if timing["integration"] else timing["cpu"]


def over_wall_limit(timing: dict) -> bool:
    """True when a unit test took more than WALL_LIMIT_S of wall-clock time."""
    return not timing["integration"] and timing["seconds"] > WALL_LIMIT_S


def over_budget(timing: dict) -> bool:
    """True when a measured, not-skipped test took longer than its budget, or its wall limit."""
    return not timing["skipped"] and (judged_s(timing) > budget_s(timing["integration"]) or over_wall_limit(timing))


def clearly_over(timing: dict) -> bool:
    """True when a measured, not-skipped test took more than twice its budget, or over its wall limit."""
    return not timing["skipped"] and (
        judged_s(timing) > budget_s(timing["integration"]) * OVER_ABOVE or over_wall_limit(timing)
    )


def clearly_under(timing: dict) -> bool:
    """True when a measured, not-skipped test took under a quarter of its budget, within its wall limit."""
    return (
        not timing["skipped"]
        and judged_s(timing) < budget_s(timing["integration"]) * FIXED_BELOW
        and not over_wall_limit(timing)
    )


def described(timing: dict) -> str:
    """The judged reading in words: `0.250 s of CPU` for a unit test, `2.500 s` for an integration test."""
    return f"{judged_s(timing):.3f} s" + ("" if timing["integration"] else " of CPU")


def load_allowlist(path: Path = ALLOWLIST, platform: str = sys.platform) -> tuple[dict[str, float], bool]:
    """The allowlist for this platform, and whether the shrink rules apply to it."""
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not all(
        isinstance(one, dict) and all(isinstance(v, (int, float)) for v in one.values())
        for one in data.values()
    ):
        raise ValueError(f"{path} must be a JSON object of platform to an object of test id to seconds")
    if platform in data:
        return data[platform], True
    return {test_id: s for one in data.values() for test_id, s in one.items()}, False


def check(timings: list[dict], allowlist: dict[str, float], shrink: bool = True) -> list[str]:
    """The problems found, one line each; an empty list means the budget holds.

    Each timing is {"id", "seconds", "cpu", "integration", "skipped"}, where `seconds` is
    wall-clock time and `cpu` is the CPU time of the test's own process.
    """
    problems = []
    by_id = {t["id"]: t for t in timings}
    for t in sorted(timings, key=lambda t: t["id"]):
        if t["id"] in allowlist or not clearly_over(t):
            continue
        if over_wall_limit(t) and t["cpu"] <= budget_s(False) * OVER_ABOVE:
            problems.append(f"over budget: {t['id']} took {t['seconds']:.3f} s (unit wall limit {WALL_LIMIT_S:g} s)")
        else:
            kind = "integration" if t["integration"] else "unit"
            problems.append(
                f"over budget: {t['id']} took {described(t)} ({kind} budget {budget_s(t['integration']):g} s)"
            )
    for test_id in sorted(allowlist) if shrink else []:
        t = by_id.get(test_id)
        if t is None:
            problems.append(f"allowlisted but not found, delete its entry: {test_id}")
        elif clearly_under(t):
            problems.append(f"allowlisted but now under budget ({described(t)}), delete its entry: {test_id}")
    return problems


def slowest(timings: list[dict], n: int = 15) -> list[dict]:
    return sorted((t for t in timings if not t["skipped"]), key=lambda t: -t["seconds"])[:n]
