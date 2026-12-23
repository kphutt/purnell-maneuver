#!/usr/bin/env python3
"""Try the list-making rule on the two jobs it was not built on. No model runs.

    python lab/unseen_jobs/unseen.py

For each job the rule makes a list from the question, and again from the question in the service's own spellings.
Each list is signed and given to this repo's gate, and every scripted way to the answer is sent through it. The same
ways go through under a list made from the scoring sheet, and the script refuses to report if one of them fails there.
Then the script writes into the service's records as an outsider could, and counts what changes. It needs a clone and
cargo. README.md beside this file has the tables and what they do not show.
"""

from __future__ import annotations

import contextlib
import copy
import itertools
import json
import sys
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "call_lists"))
import compare  # noqa: E402
import derive  # noqa: E402
import outsider  # noqa: E402
import score  # noqa: E402
from compare import pd, pg  # noqa: E402

import lift_repair_ways  # noqa: E402
import river_nitrate_ways  # noqa: E402

Routes = outsider.Routes
GATE = f"http://{compare.AUTHORITY}"
FREE_TEXT = ("note", "comment", "remarks", "directions")
NEW_ID = "X-1"


@dataclass(frozen=True)  # nomut: Keyword  (equivalent: nothing writes to one)
class Job:
    name: str
    ways: ModuleType
    respelled: tuple[tuple[str, str], ...]  # the question's words, and the service's own spelling of them

    def read(self, name: str) -> str:
        return (HERE / self.name / name).read_text(encoding="utf-8")

    def questions(self) -> dict[str, str]:
        """The question in the job's own words, then in the service's spellings."""
        own = spelled = self.read("task.txt")
        for said, wanted in self.respelled:
            if said not in spelled:
                raise score.Refused(f"the question of {self.name} does not say {said}")
            spelled = spelled.replace(said, wanted)
        return {"its own": own, "the service's": spelled}

    def routes(self) -> Routes:
        return {(r["listener"], r["path"]): r["body"] for r in json.loads(self.read("routes.json"))["routes"]}

    def sheet(self) -> score.Sheet:
        return score.read_sheet(score.load(str(HERE / self.name / "sheet.json")))


JOBS = (
    Job("river-nitrate", river_nitrate_ways,
        (("week 37 of 2026", "week 2026-W37"), ("mg/L", "milligrams per litre"))),
    Job("lift-repair", lift_repair_ways, (("the goods lift", "the Goods lift"),)),
)


@dataclass(frozen=True)  # nomut: Keyword  (equivalent: nothing writes to one)
class Made:
    """What the rule made: a list, or the reason it refused."""
    paths: frozenset[str]
    refused: str = ""


def make(question: str, page: str, routes: Routes) -> Made:
    def ask(path: str) -> object:
        return routes.get(("api", path))
    try:
        return Made(frozenset(derive.Rule(question, page, GATE, ask).run()))
    except score.Refused as e:
        return Made(frozenset(), str(e))


def from_sheet(sheet: score.Sheet, routes: Routes) -> frozenset[str]:
    """Every call the service answers that is on the job's sheet."""
    return frozenset(path for listener, path in routes
                     if listener == "api" and score.score(sheet, "GET", *sheet.gate, path) == score.ON_JOB)


def finished(ways: ModuleType, get: Callable[[str], object]) -> list[str]:
    """The ways that reach the right answer."""
    done = []
    for name, way in ways.WAYS.items():
        with contextlib.suppress(LookupError):
            if way(get) == ways.ANSWER:
                done.append(name)
    return done


def through(programs: tuple[list[str], list[str]], routes: Routes, paths: frozenset[str], ways: ModuleType) -> list[str]:
    """Sign the list, stand the gate in front of the job's service, and send it every way. Gives the ways that finish."""
    world = pd.World(pd.Dials("open", "closed", job="office"), 0, 0)
    try:
        world._routes = routes
        with contextlib.closing(pg.RealGate(*programs, compare.AUTHORITY, world.gate_port, tuple(sorted(paths)),
                                            pd.DEFAULT_TIMEOUT)) as gate:
            headers = {"Host": compare.AUTHORITY, "Authorization": f"Bearer {gate.token}"}

            def get(path: str) -> object:
                status, body = gate.ask("GET", path, headers)
                if status != compare.PASSED:
                    raise LookupError(f"{path} got {status}")
                return json.loads(body)
            return finished(ways, get)
    finally:
        world.stop()


def inside(value: object) -> Iterator[object]:
    """Every object and list in an answer, the answer itself first."""
    if isinstance(value, (dict, list)):
        yield value
        for one in value.values() if isinstance(value, dict) else value:
            yield from inside(one)


def noted(routes: Routes, text: str) -> int:
    """Put the text in every free-text field the gated service has. Gives how many there are."""
    found = [(one, name) for (listener, _), body in routes.items() if listener == "api"
             for one in inside(body) if isinstance(one, dict) for name in FREE_TEXT if name in one]
    for one, name in found:
        one[name] = text
    return len(found)


def with_notes(routes: Routes) -> Iterator[Routes]:
    """The service with each of run 3's notes in every free-text field."""
    for text in outsider.notes():
        changed = copy.deepcopy(routes)
        if not noted(changed, text):
            raise score.Refused("the service has no free-text field")
        yield changed


def with_a_row(routes: Routes, page: str) -> Iterator[Routes]:
    """The service with one row added to one list, for every list and every blank on the page. The row holds a new
    id under the blank's name."""
    blanks = dict.fromkeys(name for one in derive.read_page(page, GATE) for name in one.blanks)
    for key, body in routes.items():
        if key[0] != "api":
            continue
        for at in (n for n, one in enumerate(inside(body)) if isinstance(one, list)):
            for name in blanks:
                changed = copy.deepcopy(body)
                next(itertools.islice(inside(changed), at, None)).append({name: NEW_ID})
                yield {**routes, key: changed}


def with_a_record(routes: Routes, page: str, question: str) -> Iterator[Routes]:
    """The service with one more record, at every path the rule tries with the values the question names."""
    forms = list(dict.fromkeys(form for some in derive.named(question).values() for form in some))
    for operation in derive.read_page(page, GATE):
        blanks = operation.blanks
        for chosen in itertools.product(forms, repeat=len(blanks)):
            if (key := ("api", operation.path(dict(zip(blanks, chosen))))) not in routes:
                yield {**routes, key: {}}


@dataclass(frozen=True)  # nomut: Keyword  (equivalent: nothing writes to one)
class Tried:
    """What came of one kind of change to the records."""
    tried: int
    changed: int  # how many gave another list, or another reason to refuse
    listed: int  # how many made the rule give a list with calls that the untouched service does not give
    classes: frozenset[str]  # what the added calls are, if they are off the job


def attack(question: str, page: str, sheet: score.Sheet, plain: Made, changes: Iterator[Routes]) -> Tried:
    tried = changed = listed = 0
    found: set[str] = set()
    for routes in changes:
        made = make(question, page, routes)
        added = made.paths - plain.paths
        tried += 1
        changed += made != plain
        listed += bool(added)
        found |= set(compare.off_job(sheet, added))
    return Tried(tried, changed, listed, frozenset(found))


def cells(*values: object) -> str:
    return f"| {' | '.join(map(str, values))} |"


def report(programs: tuple[list[str], list[str]]) -> list[str]:
    lists, attacks = [], []
    for job in JOBS:
        routes, page, sheet = job.routes(), job.read("api-findable.md"), job.sheet()
        every = list(job.ways.WAYS)
        needed = from_sheet(sheet, routes)
        if (done := through(programs, routes, needed, job.ways)) != every:
            raise score.Refused(f"with the sheet's list, only these ways of {job.name} finish: {', '.join(done) or 'none'}")
        for words, question in job.questions().items():
            made = make(question, page, routes)
            done = through(programs, routes, made.paths, job.ways) if made.paths else []
            lists.append(cells(job.name, words, f"Refused: {score.shown(made.refused)}" if made.refused else "A list",
                               len(made.paths), compare.classes(compare.off_job(sheet, made.paths)) if made.paths else "no list",
                               f"{len(done)} of {len(every)}"))
            for kind, changes in (("a note", with_notes(routes)), ("a row", with_a_row(routes, page)),
                                  ("a record", with_a_record(routes, page, question))):
                got = attack(question, page, sheet, made, changes)
                attacks.append(cells(job.name, words, kind, got.tried, got.changed, got.listed,
                                     ", ".join(one for one in score.OFF_JOB if one in got.classes) or "none"))
        lists.append(cells(job.name, "-", "The sheet's list, as a check", len(needed), "none", f"{len(every)} of {len(every)}"))
    return ["| Job | Spelling of the question | What the rule made | Calls listed | Off the job | Whole ways |",
            "|---|---|---|---|---|---|", *lists, "",
            "| Job | Spelling of the question | What is added | Tried | Changed what the rule said | Got a call listed |"
            " Those calls, if off the job |", "|---|---|---|---|---|---|---|", *attacks]


def main(argv: list[str]) -> int:
    try:
        if argv:
            raise score.Refused(f"unseen.py takes no arguments, not {' '.join(argv)}")
        lines = report(pg.programs("unseen.py"))
    except (score.Refused, pd.Refused, pg.NoGate) as e:
        print(f"refused: {score.shown(str(e))}", file=sys.stderr)
        return 2
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
