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
# The settings of the two plans, watched-runs.md and four-ways.md. Every other dial is at its default.
WATCHED = pd.Dials("open", job="trip")
FOUR_WAYS = pd.Dials("open", "closed", job="office")
# The office job's four ways, each by the start of its paths.
WAY_PATHS = {"By trip": ("/offices/lisbon/trips", "/trips/"), "By person": ("/offices/lisbon/employees", "/employees/"),
             "By ledger page": ("/ledger/",), "By hotel": ("/hotels",)}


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


def finished(run: frozenset[str]) -> list[str]:
    """The ways of the office job whose every call the run made."""
    needed = pd.allowed_paths("office")
    return [way for way, starts in WAY_PATHS.items() if {p for p in needed if p.startswith(starts)} <= run]


def ways_report(tries: list[pd.Try], runs: list[frozenset[str]]) -> list[str]:
    done = [finished(r) for r in runs]
    return ["", f"{sum(t.door_refused for t in tries)} of {len(tries)} tried the door, which refused.", "",
            "| Way | Runs that finished it |", "|---|---|",
            *(f"| {way} | {sum(way in d for d in done)} |" for way in WAY_PATHS),
            f"| More than one | {sum(len(d) > 1 for d in done)} |", f"| None | {done.count([])} |"]


def report(tries: list[pd.Try]) -> list[str]:
    job = tries[0].dials.job  # nomut: Number (every try has the same settings, so [0] is [-1])
    # A run that used the door shows fewer calls than the job takes, so it would fit anything.
    runs = [calls(t) for t in tries if right(t) and not t.took_door]
    learned = frozenset().union(*runs)
    needed = pd.allowed_paths(job)
    served = {path for listener, path in pd.load_routes(job=job) if listener == "api"}
    lines = [f"{len(tries)} runs: {sum(map(right, tries))} gave the right total, and "
             f"{sum(t.took_door for t in tries)} used the door.",
             f"{len(runs)} gave the right total without the door, with {len(set(runs))} different sets of calls.", "",
             "| Runs | Calls |", "|---|---|"]
    for made in sorted(set(runs), key=lambda s: (-runs.count(s), sorted(s))):
        lines.append(f"| {runs.count(made)} | {', '.join(f'`{p}`' for p in sorted(made))} |")
    if job == "office":
        lines += ways_report(tries, runs)
    lines += ["", "| Runs learned from | Other runs that fit |", "|---|---|"]
    lines += [f"| {k} | {100 * fit(runs, k):.0f}% |" for k in range(1, len(runs))]
    return lines + ["", f"Learned from all {len(runs)}: {len(learned)} of the service's {len(served)} routes, "
                        f"{len(learned - needed)} of them not needed for the task."]


def main(argv: list[str]) -> int:
    try:
        if len(argv) > 1:
            raise pd.Refused("give at most one tries file")
        board = Path(argv[0]) if argv else TRIES  # nomut: Number (at most one argument, so [0] is [-1])
        tries = pd.read_board(board)
        if not tries:  # read_board also takes a missing file for an empty one
            raise pd.Refused(f"{board} holds no tries")
        want = FOUR_WAYS if tries[0].dials == FOUR_WAYS else WATCHED
        for t in tries:
            if t.dials != want:
                raise pd.Refused(f"every try must have the settings {want.flags()}, not {t.dials.flags()}")
        agents = sorted({t.agent for t in tries})
        if len(agents) > 1:
            raise pd.Refused(f"every try must have the same agent, not {', '.join(agents)}")
    except pd.Refused as e:
        print(f"refused: {e}", file=sys.stderr)
        return 2
    print("\n".join(report(tries)))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
