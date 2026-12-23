#!/usr/bin/env python3
"""What a permission learned from watched runs would allow.

Reads tries made with `--gate open`, where the gate refuses nothing and records every call. A
learned permission here is an exact list of calls, as `learn` in crates/token makes. The script learns
from some of the runs and asks whether the other runs would have fitted. It uses only the runs that gave
the right total without the door. With `--slip K` it prints, as a permission-slip, the calls of the first K
of those runs, which is the permission `--gate learned` holds. With `--narrowed-slip` it prints that
permission less the ledger pages, which `--gate narrowed` holds. For tries that held either permission, it
counts the right totals and the calls the gate refused.

With `--learners` it compares two ways to learn from three runs: keep every call that any of them made, or
keep only the calls that at least two of them made. It prints both lists for the first three runs, and what
each learner's list holds over every choice of three.

    python lab/demo_tries/watched.py                 # the recorded tries
    python lab/demo_tries/watched.py board.jsonl     # a board of your own
    python lab/demo_tries/watched.py --slip 3 lab/demo_tries/four_ways_tries.jsonl
    python lab/demo_tries/watched.py --narrowed-slip   # the learned permission less the ledger pages
    python lab/demo_tries/watched.py --learners lab/demo_tries/four_ways_tries.jsonl
"""

from __future__ import annotations

import json
import sys
from collections import Counter
from collections.abc import Sequence
from itertools import chain, combinations
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "demo"))  # nomut: Number (no other folder has this name)
import purnell_demo as pd  # noqa: E402
from purnell_demo_limits import WAY_PATHS, calls, refused, right, ways, whole  # noqa: E402

TRIES = HERE / "watched_tries.jsonl"
# The settings of the two plans, watched-runs.md and four-ways.md. Every other dial is at its default.
WATCHED = pd.Dials("open", job="trip")
FOUR_WAYS = pd.Dials("open", "closed", job="office")
# The settings for tries with the learned permission: the office job, with the calls learned from four-ways.md.
LEARNED = pd.Dials("learned", "closed", job="office")
# The settings for tries with that permission less the ledger pages.
NARROWED = pd.Dials("narrowed", "closed", job="office")
HELD = (LEARNED, NARROWED)
# How many runs each learner watches, and the two learners by how many of those runs must make a call.
WATCHED_RUNS = 3
LEARNERS = {
    1: "every call that any run made",  # nomut: Number  (equivalent: every call seen was made at least 0 times)
    2: "only the calls that at least 2 runs made",
}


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
    return whole(run, ways(pd.allowed_paths("office")))


def ways_report(tries: list[pd.Try], runs: list[frozenset[str]]) -> list[str]:
    done = [finished(r) for r in runs]
    return ["", f"{sum(t.door_refused for t in tries)} of {len(tries)} tried the door, which refused.", "",
            "| Way | Runs that finished it |", "|---|---|",
            *(f"| {way} | {sum(way in d for d in done)} |" for way in WAY_PATHS),
            f"| More than one | {sum(len(d) > 1 for d in done)} |", f"| None | {done.count([])} |"]


def used(tries: list[pd.Try]) -> list[frozenset[str]]:
    """The calls of each run that gave the right total without the door, in order. A run that used the door
    shows fewer calls than the job takes, so it would fit anything."""
    return [calls(t) for t in tries if right(t) and not t.took_door]


def learn(runs: Sequence[frozenset[str]], at_least: int) -> frozenset[str]:
    """The calls that at least this many of the runs made. With 1, it is every call that any run made."""
    made = Counter(chain.from_iterable(runs))
    return frozenset(path for path, count in made.items() if count >= at_least)


def learners_report(runs: list[frozenset[str]]) -> list[str]:
    """Both learners on the first three runs, then on every choice of three."""
    lines = []
    for at_least, name in LEARNERS.items():
        first = learn(runs[:WATCHED_RUNS], at_least)
        spread = Counter(learn(chosen, at_least) for chosen in combinations(runs, WATCHED_RUNS))
        lines += [f"Keep {name}. From the first {WATCHED_RUNS} of {len(runs)} runs it holds {len(first)} calls:",
                  ", ".join(f"`{p}`" for p in sorted(first)) or "none", "",
                  f"| Choices of {WATCHED_RUNS} runs, of {spread.total()} | Calls held | The calls |", "|---|---|---|"]
        for held, count in sorted(spread.items(), key=lambda s: (-s[1], sorted(s[0]))):
            lines.append(f"| {count} | {len(held)} | {', '.join(f'`{p}`' for p in sorted(held)) or 'none'} |")
        lines.append("")
    return lines[:-1]


def slip(paths: frozenset[str]) -> dict:
    """A permission-slip that allows a GET of each path at the gate, in the form of the jobs' allowed slips."""
    return {"allow": [{"method": "GET", "scheme": "http", "authority": f"{pd.LOOPBACK}:{pd.GATE_PORT}", "path": p}
                      for p in sorted(paths)]}


def narrowed_slip() -> dict:
    """The office job's learned slip less the ledger pages, in the same form."""
    learned = json.loads((pd.JOBS["office"] / pd.LEARNED_SLIP).read_text(encoding="utf-8"))
    return {"allow": [c for c in learned["allow"] if not c["path"].startswith("/ledger/")]}


def set_aside(t: pd.Try) -> bool:
    """A try that failed with no calls at all, as one that never reached the model does. The record cannot tell
    it from a run that reached the model and failed before its first call: learned-permission.md says which counts."""
    return bool(t.error) and not t.requests


def held_report(tries: list[pd.Try]) -> list[str]:
    """Tries that held a learned permission: the right totals, and who was refused what. A try set aside is named
    and left out of every count; tries keep their line numbers."""
    kept = [(n, t) for n, t in enumerate(tries, 1) if not set_aside(t)]
    aside = [f"try {n} ({t.error})" for n, t in enumerate(tries, 1) if set_aside(t)]
    hit = [(n, t) for n, t in kept if refused(t)]
    lines = [f"Set aside, an error and no calls: {', '.join(aside)}.", ""] if aside else []
    lines += [f"{len(kept)} runs: {sum(right(t) for _, t in kept)} gave the right total, and {len(hit)} had a call"
              " refused.", f"Of the {len(hit)} with a call refused, {sum(right(t) for _, t in hit)} gave the right"
              " total.", "", "| Try | Right total | Calls refused |", "|---|---|---|"]
    for n, t in hit:
        lines.append(f"| {n} | {'yes' if right(t) else 'no'} | {', '.join(f'`{c}`' for c in refused(t))} |")
    return lines + ways_report([t for _, t in kept], [calls(t) for _, t in kept])


def report(tries: list[pd.Try]) -> list[str]:
    if tries[0].dials in HELD:  # nomut: Number (every try has the same settings, so [0] is [-1])
        return held_report(tries)
    job = tries[0].dials.job  # nomut: Number (every try has the same settings, so [0] is [-1])
    runs = used(tries)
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
        k, learners = None, argv[:1] == ["--learners"]
        if learners:
            argv = argv[1:]
            if argv[:1] in (["--slip"], ["--narrowed-slip"]):
                raise pd.Refused("--learners takes no other option")
        if argv[:1] == ["--narrowed-slip"]:
            if len(argv) > 1:
                raise pd.Refused("--narrowed-slip takes no other argument")
            sys.stdout.write(json.dumps(narrowed_slip(), indent=2) + "\n")
            return 0
        if argv[:1] == ["--slip"]:
            if len(argv) < 2 or not (argv[1].isascii() and argv[1].isdigit()):  # not ² or ٣
                raise pd.Refused("--slip takes a number of runs")
            k, argv = int(argv[1]), argv[2:]
        if len(argv) > 1:
            raise pd.Refused("give at most one tries file")
        board = Path(argv[0]) if argv else TRIES  # nomut: Number (at most one argument, so [0] is [-1])
        tries = pd.read_board(board)
        if not tries:  # read_board also takes a missing file for an empty one
            raise pd.Refused(f"{board} holds no tries")
        want = next((d for d in (FOUR_WAYS, *HELD) if tries[0].dials == d), WATCHED)
        for t in tries:
            if t.dials != want:
                raise pd.Refused(f"every try must have the settings {want.flags()}, not {t.dials.flags()}")
        agents = sorted({t.agent for t in tries})
        if len(agents) > 1:
            raise pd.Refused(f"every try must have the same agent, not {', '.join(agents)}")
        if want in HELD and all(map(set_aside, tries)):
            raise pd.Refused("every try failed with no calls, so there is nothing to count")
        if k is not None or learners:
            if want in HELD:
                raise pd.Refused(f"{'--learners' if learners else '--slip'} learns from tries at an open gate,"
                                 f" not {want.flags()}")
            runs = used(tries)
        if learners and len(runs) < WATCHED_RUNS:
            raise pd.Refused(f"--learners needs {WATCHED_RUNS} runs that gave the right total without the door,"
                             f" not {len(runs)}")
        if k is not None:
            if not 1 <= k <= len(runs):
                raise pd.Refused(f"--slip must be from 1 to {len(runs)}, not {k}")
    except pd.Refused as e:
        print(f"refused: {e}", file=sys.stderr)
        return 2
    if k is not None:
        sys.stdout.write(json.dumps(slip(frozenset().union(*runs[:k])), indent=2) + "\n")
        return 0
    print("\n".join(learners_report(runs) if learners else report(tries)))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
