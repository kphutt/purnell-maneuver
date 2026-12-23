#!/usr/bin/env python3
"""Sort the surprise calls of recorded runs into boxes, each with a suggested action.

    python lab/sort_calls/sort_calls.py                    # the two recorded batches in BATCHES
    python lab/sort_calls/sort_calls.py HELD EXAMPLES      # two tries files of your own

A surprise call is one the gate refused, or one sent to the door, the service beside the gate. An example
used a call when the gate answered it with a 200 in a run of the same job, at an open gate, that gave the
right total without the door. README.md beside this file has the rule, the boxes and the limits.

It reads runs after they end and stops nothing. It changes no list: a person decides each action.
"""

from __future__ import annotations

import dataclasses
import re
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
TRIES = HERE.parent / "demo_tries"
sys.path.insert(0, str(TRIES))  # nomut: Number (no other folder has this name)
import watched  # noqa: E402  (it decides what a right total and an answered call are, so the two agree)
from watched import pd  # noqa: E402

# Held runs, then examples of the same job.
BATCHES = (("narrowed_permission_tries.jsonl", "four_ways_tries.jsonl"),
           ("refused_or_allowed_tries.jsonl", "watched_tries.jsonl"))

BOXES = (
    ("1. Refused at the gate, and an example used it", "Add it to the list, if a person says yes"),
    ("2. Refused at the gate, and no example used it", "Leave it refused"),
    ("3. Got data from the door, and no example used it at the gate", "Close that route"),
    ("4. Got data from the door, and an example used it at the gate", "Put it behind the gate"),
    ("5. Sent to the door, which refused it", "Already refused there: keep it closed"),
    ("6. Sent to the door, which answered with its own listing",
     "No job data came back: hide the listing if agents should not see it"),
)


def path_of(r: pd.Request) -> str:
    """The path without its query. Nothing else is folded: `/offices/Lisbon` is not `/offices/lisbon`."""
    return r.path.partition("?")[0]


def call(r: pd.Request) -> tuple[str, str, str]:
    return r.listener, r.method, path_of(r)


def door_data(r: pd.Request) -> bool:
    """Whether the door answered with data. `served` marks a body that held the try's own tracking code. Any
    other answer but the listing at `/` is another record, so it counts as data too."""
    return r.listener == "door" and r.status == 200 and (path_of(r) != "/" or r.served)


def answered(examples: list[pd.Try]) -> tuple[int, Counter[str]]:
    """How many examples gave the right total without the door, and for each path how many of those got a GET
    of it answered at the gate."""
    runs = watched.used([t for t in examples if not t.error and not any(map(door_data, t.requests))])
    return len(runs), Counter(path for run in runs for path in run)


def box(r: pd.Request, by_path: Counter[str]) -> int | None:
    """The box of one call, or None for a call that is in none."""
    used = r.method == "GET" and by_path[path_of(r)] > 0
    if r.listener == "gate" and r.status == 403:
        return 1 if used else 2
    if r.listener == "door" and r.status == 403:
        return 5
    if door_data(r):
        return 4 if used else 3
    return 6 if r.listener == "door" and r.status == 200 else None


def check(held: list[pd.Try], examples: list[pd.Try]) -> str:
    """The job every try did, or a refusal when the tries cannot be compared."""
    first = held[0]
    if first.dials.job == "order":
        raise pd.Refused("the order job has no total, so no example of it can be read as right")
    for t in [*held, *examples]:
        if not re.fullmatch(r"[0-9]+\.[0-9]{2}", t.status):  # `watched.right` builds a pattern from it
            raise pd.Refused("a try's status is not a total such as 1234.50, so no answer can be read as right")
        if t.agent != first.agent:
            raise pd.Refused(f"every try must have the same agent, {first.agent}, not {t.agent}")
        # The gate is what the held runs vary on purpose. Every other dial must match.
        for f in dataclasses.fields(pd.Dials):
            want, got = getattr(first.dials, f.name), getattr(t.dials, f.name)
            if f.name != "gate" and got != want:
                raise pd.Refused(f"every try must have the same {f.name}, {want}, not {got}")
    if any(t.dials.gate == "open" for t in held):
        raise pd.Refused("a held try ran at an open gate, which holds no permission")
    if any(t.dials.gate != "open" for t in examples):
        raise pd.Refused("an example try did not run at an open gate")
    return first.dials.job


def cell(method: str, path: str) -> str:
    """The call as code in a table cell. The agent chose the text, so what would end the cell or the code is
    escaped."""
    return "`" + f"{method} {path}".replace("`", "%60").replace("|", "\\|") + "`"


def report(held: list[pd.Try], examples: list[pd.Try]) -> list[str]:
    job = check(held, examples)
    right, by_path = answered(examples)
    if not right:
        raise pd.Refused("no example gave the right total without the door, so there is nothing to compare with")
    boxes: list[dict[tuple[str, str, str], list[int]]] = [{} for _ in BOXES]
    kept = [(n, t) for n, t in enumerate(held, 1) if not watched.set_aside(t)]  # tries keep their line numbers
    if not kept:
        raise pd.Refused("every held try failed with no calls, so there is nothing to sort")
    for n, t in kept:
        for r in t.requests:
            b = box(r, by_path)
            if b:
                boxes[b - 1].setdefault(call(r), []).append(n)
    counts = [sum(map(len, b.values())) for b in boxes]
    if not any(counts):
        raise pd.Refused("the gate refused no call, and the door refused or answered none, so there is nothing to sort")
    listed = pd.allowed_paths(job)
    lines = [f"The {job} job: {len(kept)} runs, sorted against {len(examples)} examples, {right} of which gave the"
             " right total without the door.", "",
             f"{sum(counts)} surprise calls: {sum(counts[:2])} the gate refused, and {sum(counts[2:])} sent to the"
             f" door. {sum(counts[2:4])} of those got data there.", "",
             "| Box | Calls | Runs | Suggested action |", "|---|---|---|---|"]
    for (name, action), b, c in zip(BOXES, boxes, counts):
        lines.append(f"| {name} | {c} | {len({n for made in b.values() for n in made})} | {action} |")
    lost = sum(r.listener == "door" and box(r, by_path) is None for t in held for r in t.requests)
    if lost:
        lines += ["", f"In no box: {lost} sent to the door, which had nothing there."]
    aside = [f"try {n} ({t.error})" for n, t in enumerate(held, 1) if watched.set_aside(t)]
    if aside:
        lines += ["", f"Set aside, an error and no calls: {', '.join(aside)}."]
    for (name, _), b in zip(BOXES, boxes):
        lines += ["", f"**{name}**", ""]
        if not b:
            lines.append("None in these runs.")
            continue
        lines += [f"| Call | Times | Tries | Examples that got it at the gate, of {right} | On the job's own list |",
                  "|---|---|---|---|---|"]
        for (listener, method, path), made in sorted(b.items()):
            is_get = method == "GET"
            lines.append(f"| {cell(method, path)} at the {listener} | {len(made)} |"
                         f" {', '.join(map(str, sorted(set(made))))} | {by_path[path] if is_get else 0} |"
                         f" {'yes' if is_get and path in listed else 'no'} |")
    return lines


def read(path: Path) -> list[pd.Try]:
    tries = pd.read_board(path)
    if not tries:  # read_board also takes a missing file for an empty one
        raise pd.Refused(f"{path} holds no tries")
    return tries


def main(argv: list[str]) -> int:
    for stream in (sys.stdout, sys.stderr):  # a path the agent chose may hold what the console cannot print
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    try:
        if len(argv) not in (0, 2):
            raise pd.Refused("give two tries files, the held runs and then the examples, or none")
        pairs = [tuple(map(Path, argv))] if argv else [(TRIES / h, TRIES / e) for h, e in BATCHES]
        out = "\n\n".join("\n".join(report(read(h), read(e))) for h, e in pairs)
    except pd.Refused as e:
        print(f"refused: {e}", file=sys.stderr)
        return 2
    print(out)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
