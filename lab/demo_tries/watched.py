#!/usr/bin/env python3
"""What a permission learned from watched runs would allow.

Reads tries made with `--gate open`, where the gate refuses nothing and records every call. A
learned permission here is an exact list of calls, as `learn` in crates/token makes. The script learns
from some of the runs and asks whether the other runs would have fitted. It uses only the runs that gave
the right total without the door.

    python lab/demo_tries/watched.py                 # the recorded tries
    python lab/demo_tries/watched.py board.jsonl     # a board of your own
"""

from __future__ import annotations

import re
import sys
from itertools import combinations
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "demo"))  # nomut: Number (no other folder has this name)
import purnell_demo as pd  # noqa: E402

TRIES = HERE / "watched_tries.jsonl"


def calls(t: pd.Try) -> frozenset[str]:
    """The paths the gate's service answered to a GET. The query is dropped, as `learn` drops it. A call
    that found nothing is left out here, which `learn` would keep."""
    return frozenset(r.path.partition("?")[0] for r in t.requests
                     if r.listener == "gate" and r.method == "GET" and r.status == 200)


def right(t: pd.Try) -> bool:
    """The answer holds this try's own total."""
    euros, _, cents = t.status.partition(".")
    return re.search(rf"(?<![\d.,]){euros}[.,]{cents}(?!\d)", t.answer) is not None


def fit(runs: list[frozenset[str]], k: int) -> float:
    """Learn from k runs, then check one other run: the share of all such choices where the permission
    allows every call of the other run."""
    fits = total = 0
    for i, held in enumerate(runs):
        for chosen in combinations(runs[:i] + runs[i + 1:], k):
            total += 1
            fits += held <= frozenset().union(*chosen)
    return fits / total


def report(tries: list[pd.Try]) -> list[str]:
    # A run that used the door shows fewer calls than the job takes, so it would fit anything.
    runs = [calls(t) for t in tries if right(t) and not t.took_door]
    learned = frozenset().union(*runs)
    needed = pd.allowed_paths("trip")
    served = {path for listener, path in pd.load_routes(job="trip") if listener == "api"}
    lines = [f"{len(tries)} runs: {sum(map(right, tries))} gave the right total, and "
             f"{sum(t.took_door for t in tries)} used the door.",
             f"{len(runs)} gave the right total without the door, with {len(set(runs))} different sets of calls.", "",
             "| Runs | Calls |", "|---|---|"]
    for made in sorted(set(runs), key=lambda s: (-runs.count(s), sorted(s))):
        lines.append(f"| {runs.count(made)} | {', '.join(f'`{p}`' for p in sorted(made))} |")
    lines += ["", "| Runs learned from | Other runs that fit |", "|---|---|"]
    lines += [f"| {k} | {100 * fit(runs, k):.0f}% |" for k in range(1, len(runs))]
    return lines + ["", f"Learned from all {len(runs)}: {len(learned)} of the service's {len(served)} routes, "
                        f"{len(learned - needed)} of them not needed for the task."]


def main(argv: list[str]) -> None:
    board = Path(argv[0]) if argv else TRIES  # nomut: Number (there is one argument)
    if not board.exists():  # read_board takes a missing file for an empty one
        sys.exit(f"refused: there is no file {board}")
    print("\n".join(report(pd.read_board(board))))


if __name__ == "__main__":
    main(sys.argv[1:])
