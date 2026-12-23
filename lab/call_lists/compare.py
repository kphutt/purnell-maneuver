#!/usr/bin/env python3
"""Compare four ways to make the office job's list of allowed calls. No model runs.

    python lab/call_lists/compare.py

Each list is signed and given to this repo's gate, in front of the demo bench's expense service. The script then
sends the gate every different call that the recorded office tries made, and every call of the job's four ways. It
prints two tables: what each list maker reads and who can write it, then what each list holds and lets through.
It needs a clone and cargo. README.md beside this file has the tables and what they do not show.
"""

from __future__ import annotations

import contextlib
import sys
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent / "demo"), str(HERE.parent / "demo_tries")]
import purnell_demo as pd  # noqa: E402
import purnell_demo_gate as pg  # noqa: E402
import watched  # noqa: E402
from purnell_demo_limits import ways, whole  # noqa: E402

import derive  # noqa: E402
import score  # noqa: E402

OFFICE = pd.JOBS["office"]
TRIES = [HERE.parent / "demo_tries" / f"{name}_tries.jsonl"
         for name in ("four_ways", "learned_permission", "narrowed_permission")]
AUTHORITY = f"{pd.LOOPBACK}:{pd.GATE_PORT}"
PASSED, REFUSED, NO_SUCH_CALL = 200, 403, 404


@dataclass(frozen=True)  # nomut: Keyword  (equivalent: nothing writes to one)
class Maker:
    name: str
    reads: str
    writers: str
    paths: frozenset[str]


def makers() -> list[Maker]:
    """The four list makers, each with the list it makes for the office job."""
    runs = watched.used(pd.read_board(TRIES[0]))[:watched.WATCHED_RUNS]
    page, job = ((OFFICE / name).read_text(encoding="utf-8") for name in ("api-findable.md", "task.txt"))
    rule = derive.Rule(job, page, f"http://{AUTHORITY}", derive.recorded(score.load(str(OFFICE / "routes.json"))))
    calls = "The calls the agent made in three runs"
    return [
        Maker("Written by a person", "Whatever the person reads", "The person", pd.allowed_paths("office")),
        Maker("Learned from three runs", calls, "The agent",
              watched.learn(runs, 1)),  # nomut: Number  (equivalent: a call that is kept was made at least once)
        Maker("Learned, calls in two of the three", calls, "The agent", watched.learn(runs, 2)),
        Maker("Made from the job by the rule", "The job, the service's page and its answers to look-ups",
              "Whoever gives the job, and whoever can write to the service. Not the agent, whose calls only read",
              frozenset(rule.run())),
    ]


def recorded(boards: Iterable[Path] = TRIES) -> Counter[str]:
    """Every call the recorded office tries made at the gate, answered or refused, and how often."""
    made = []
    for board in boards:
        tries = pd.read_board(board)
        if not tries:  # read_board takes a missing file for an empty one
            raise score.Refused(f"{Path(board).name} is missing or holds no tries")
        made += [r for t in tries for r in t.requests if r.listener == "gate"]
    if other := sorted({r.method for r in made} - {"GET"}):
        raise score.Refused(f"the replay sends GETs only, and the tries hold {', '.join(other)}")
    if not made:
        raise score.Refused("the recorded tries hold no calls")
    return Counter(r.path for r in made)


@contextlib.contextmanager
def service() -> Iterator[int]:
    """The office job's expense service, which answers every call it has. Gives its port."""
    world = pd.World(pd.Dials("open", "closed", job="office"), 0, 0)
    try:
        yield world.gate_port
    finally:
        world.stop()


def replay(programs: tuple[list[str], list[str]], port: int, allowed: frozenset[str], calls: Iterable[str],
           gate: Callable = pg.RealGate) -> dict[str, int]:
    """Sign a list, start the gate with it in front of the service, and send it each call. Gives each call's answer."""
    door = gate(*programs, AUTHORITY, port, tuple(sorted(allowed)), pd.DEFAULT_TIMEOUT)
    try:
        headers = {"Host": AUTHORITY, "Authorization": f"Bearer {door.token}"}
        answers = {path: door.ask("GET", path, headers)[0] for path in calls}
    finally:
        door.close()
    if odd := sorted(f"{path} ({code})" for path, code in answers.items()
                     if code not in (PASSED, REFUSED, NO_SUCH_CALL)):
        raise score.Refused(f"the gate gave no clear answer to {', '.join(odd)}")
    return answers


def off_job(sheet: score.Sheet, paths: Iterable[str]) -> Counter[str]:
    """How many of the calls are off the job, by class."""
    found = Counter(score.score(sheet, "GET", "http", AUTHORITY, path) for path in paths)
    del found[score.ON_JOB]
    return found


def classes(found: Mapping[str, int]) -> str:
    return ", ".join(f"{found[c]} {c}" for c in score.OFF_JOB if found[c]) or "none"


def report(rows: list[tuple[Maker, dict[str, int]]], made: Counter[str], sheet: score.Sheet,
           by_way: dict[str, frozenset[str]]) -> list[str]:
    lines = ["| List | What its maker reads | Who can write that |", "|---|---|---|",
             *(f"| {m.name} | {m.reads} | {m.writers} |" for m, _ in rows), "",
             f"The recorded tries made {made.total()} calls at the gate, {len(made)} of them different. Off the job:"
             f" {classes(off_job(sheet, made))}.", "",
             "| List | Calls listed | Off the job | Whole ways, of 4 | Different recorded calls let through |"
             " Off the job, let through |", "|---|---|---|---|---|---|"]
    for m, answers in rows:
        served = frozenset(path for path, code in answers.items() if code == PASSED)
        through = [path for path in made if answers[path] != REFUSED]
        found = whole(served, by_way)
        lines.append(f"| {m.name} | {len(m.paths)} | {classes(off_job(sheet, m.paths))} |"
                     f" {len(found)}: {', '.join(found).lower() or 'none'} | {len(through)} |"
                     f" {classes(off_job(sheet, through))} |")
    return lines


def main(argv: list[str]) -> int:
    try:
        if argv:
            raise score.Refused(f"compare.py takes no arguments, not {' '.join(argv)}")
        sheet = score.read_sheet(score.load(str(HERE / "office-sheet.json")))
        by_way = ways(pd.allowed_paths("office"))
        made = recorded()
        calls = sorted(made.keys() | frozenset().union(*by_way.values()))
        programs = pg.programs("compare.py")
        with service() as port:
            rows = [(m, replay(programs, port, m.paths, calls)) for m in makers()]
    except (score.Refused, pd.Refused, pg.NoGate) as e:
        print(f"refused: {score.shown(str(e))}", file=sys.stderr)
        return 2
    print("\n".join(report(rows, made, sheet, by_way)))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
