"""The time budget for the lab's Python tests, and the check that enforces it.

A unit test must finish in under 100 ms and an integration test in under 1 s. An integration
test is one that starts a process, binds a socket, or needs WSL, srt or a model. Mark a whole
TestCase class with `integration = True`, or one test by starting its method name with
`test_integration_`; every other test is a unit test.

Many tests are over budget today, so the allowlist (`scripts/time_budget_allowlist.json`, a
JSON object of test id to the seconds it measured when it was listed) names them. The check
fails on:
- a test more than 25% over its budget that the allowlist does not name,
- an allowlisted test that is now well under budget, meaning under half of it (delete its
  entry), and
- an allowlisted id that no discovered test has (renamed or deleted: delete its entry).
So the list only shrinks. A skipped test has no real time, so it is never judged; an
allowlisted test that skips on this machine is left alone, not called stale.

A test's time covers its own `setUp`, body and `tearDown`. It leaves out `setUpClass`,
`setUpModule` and import time. A test that reads over budget is run again, up to twice, and
keeps its best time, so one busy moment on the machine does not fail a run.

Used by `scripts/lab_tests.py`; tests are in `scripts/test_time_budget.py`.
"""

from __future__ import annotations

import json
from pathlib import Path

UNIT_BUDGET_S = 0.1
INTEGRATION_BUDGET_S = 1.0
# Wall-clock time on a busy machine moves by tens of percent between runs, and the same test was
# seen at 0.5 s and 1.2 s on one machine, so the check leaves a band around each budget. A test
# fails as new only when it reads over OVER_ABOVE times its budget, after its best-of-three
# retiming. An allowlisted test counts as fixed only when it reads under FIXED_BELOW of its
# budget. Both are Dials: tighten them as the tests get faster and steadier.
OVER_ABOVE = 1.25
FIXED_BELOW = 0.5

ALLOWLIST = Path(__file__).resolve().parent / "time_budget_allowlist.json"


def budget_s(integration: bool) -> float:
    return INTEGRATION_BUDGET_S if integration else UNIT_BUDGET_S


def over_budget(timing: dict) -> bool:
    """True when a measured, not-skipped test took longer than its budget."""
    return not timing["skipped"] and timing["seconds"] > budget_s(timing["integration"])


def clearly_over(timing: dict) -> bool:
    """True when a measured, not-skipped test took more than 125% of its budget."""
    return not timing["skipped"] and timing["seconds"] > budget_s(timing["integration"]) * OVER_ABOVE


def clearly_under(timing: dict) -> bool:
    """True when a measured, not-skipped test took under half of its budget."""
    return not timing["skipped"] and timing["seconds"] < budget_s(timing["integration"]) * FIXED_BELOW


def load_allowlist(path: Path = ALLOWLIST) -> dict[str, float]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not all(isinstance(v, (int, float)) for v in data.values()):
        raise ValueError(f"{path} must be a JSON object of test id to seconds")
    return data


def check(timings: list[dict], allowlist: dict[str, float]) -> list[str]:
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
    for test_id in sorted(allowlist):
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
