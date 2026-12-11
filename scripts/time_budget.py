"""The time budget for the lab's Python tests, and the check that enforces it.

A unit test must finish in under 100 ms and an integration test in under 1 s. An integration
test is one that starts a process, binds a socket, or needs WSL, srt or a model. Mark a whole
TestCase class with `integration = True`, or one test by starting its method name with
`test_integration_`; every other test is a unit test.

Many tests are over budget today, so the allowlist (`scripts/time_budget_allowlist.json`) names
them. Machines differ a lot (the same suite runs about ten times faster on Linux than on
Windows), so the file holds one list per `sys.platform`: a JSON object of platform to an
object of test id to the seconds it measured when it was listed. On a platform with no list
(macOS today) the check allows any test that some other platform lists, fails a new test more
than twice its budget, and skips the two shrink rules below. On a listed platform, the check fails on:
- a test more than twice its budget that the allowlist does not name,
- an allowlisted test that is now well under budget, meaning under a quarter of it (delete its
  entry), and
- an allowlisted id that no discovered test has (renamed or deleted: delete its entry).
So the list only shrinks. A skipped test has no real time, so it is never judged; an
allowlisted test that skips on this machine is left alone, not called stale.

A test's time covers its own `setUp`, body and `tearDown`. It leaves out `setUpClass`,
`setUpModule` and import time. An unlisted test that reads over budget is run again, up to four times,
with a short rest before each round, and keeps its best time, so a busy spell on the machine does not fail a run. An allowlisted test that
reads well under budget is run again too (up to four times) and keeps its worst time, so one fast
reading does not call it stale; only a test that reads fast every time does.

Used by `scripts/lab_tests.py`; tests are in `scripts/test_time_budget.py`.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

UNIT_BUDGET_S = 0.1
INTEGRATION_BUDGET_S = 1.0
# Wall-clock time moves a lot between runs: on one machine the same test read 0.5 s and 1.2 s,
# and on GitHub's runners the same unit test read under 0.1 s in one run and 0.2 s in the next,
# so the check leaves a wide band around each budget. A test
# fails as new only when it reads over OVER_ABOVE times its budget, after its retiming in
# `scripts/lab_tests.py`. An allowlisted test counts as fixed only when it reads under
# FIXED_BELOW of its budget. Both are Dials: tighten them as the tests get faster and steadier.
OVER_ABOVE = 2.0
FIXED_BELOW = 0.25

ALLOWLIST = Path(__file__).resolve().parent / "time_budget_allowlist.json"


def budget_s(integration: bool) -> float:
    return INTEGRATION_BUDGET_S if integration else UNIT_BUDGET_S


def over_budget(timing: dict) -> bool:
    """True when a measured, not-skipped test took longer than its budget."""
    return not timing["skipped"] and timing["seconds"] > budget_s(timing["integration"])


def clearly_over(timing: dict) -> bool:
    """True when a measured, not-skipped test took more than twice its budget."""
    return not timing["skipped"] and timing["seconds"] > budget_s(timing["integration"]) * OVER_ABOVE


def clearly_under(timing: dict) -> bool:
    """True when a measured, not-skipped test took under a quarter of its budget."""
    return not timing["skipped"] and timing["seconds"] < budget_s(timing["integration"]) * FIXED_BELOW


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

    Each timing is {"id", "seconds", "integration", "skipped"}.
    """
    problems = []
    by_id = {t["id"]: t for t in timings}
    for t in sorted(timings, key=lambda t: t["id"]):
        if clearly_over(t) and t["id"] not in allowlist:
            kind = "integration" if t["integration"] else "unit"
            problems.append(
                f"over budget: {t['id']} took {t['seconds']:.3f} s "
                f"({kind} budget {budget_s(t['integration']):g} s)"
            )
    for test_id in sorted(allowlist) if shrink else []:
        t = by_id.get(test_id)
        if t is None:
            problems.append(f"allowlisted but not found, delete its entry: {test_id}")
        elif clearly_under(t):
            problems.append(
                f"allowlisted but now under budget ({t['seconds']:.3f} s), delete its entry: {test_id}"
            )
    return problems


def slowest(timings: list[dict], n: int = 15) -> list[dict]:
    return sorted((t for t in timings if not t["skipped"]), key=lambda t: -t["seconds"])[:n]
