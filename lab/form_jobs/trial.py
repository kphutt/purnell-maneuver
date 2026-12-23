#!/usr/bin/env python3
"""Try the lists made from a form on six jobs, then with records an outsider added. No model runs.

    python lab/form_jobs/trial.py

Each form makes a list, which is signed and given to this repo's gate, and every scripted way to the answer is sent
through it. The same ways go through under a list made from the scoring sheet, and the script refuses to report if one of
them fails there. Then the script writes into the service's records as an outsider could, and counts what changes. It
needs a clone and cargo. README.md beside this file has the plan, the tables and what they do not show.
"""

from __future__ import annotations

import functools
import itertools
import sys
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType, SimpleNamespace

HERE = Path(__file__).resolve().parent
LAB = HERE.parent
sys.path[:0] = [str(LAB / "call_lists"), str(LAB / "unseen_jobs")]
import compare  # noqa: E402
import derive  # noqa: E402
import form  # noqa: E402
import score  # noqa: E402
import unseen  # noqa: E402
from compare import pd, pg  # noqa: E402

import clinic_vaccines_ways  # noqa: E402
import harbour_cargo_ways  # noqa: E402
import orchard_harvest_ways  # noqa: E402

HELD_OUT = (("orchard-harvest", orchard_harvest_ways), ("clinic-vaccines", clinic_vaccines_ways),
            ("harbour-cargo", harbour_cargo_ways))
KNOWN = {"river-nitrate": {"catchment": "ostrel", "week": "2026-W37"},
         "lift-repair": {"site": "quillmoor-depot", "lift": "goods"}}


@dataclass(frozen=True)  # nomut: Keyword  (equivalent: nothing writes to one)
class Asked:
    """One question to one service, with its form."""
    job: str
    question: str
    form: form.Form
    values: dict[str, str]
    routes: unseen.Routes
    page: str
    sheet: score.Sheet
    ways: SimpleNamespace  # WAYS and ANSWER, as unseen.finished reads them


def file(path: Path) -> object:
    return score.load(str(path))


def routes(path: Path) -> unseen.Routes:
    return {(r["listener"], r["path"]): r["body"] for r in file(path)["routes"]}


def asked(folder: Path, question: str, sheet: str, values: dict[str, str], ways: SimpleNamespace) -> Asked:
    return Asked(folder.name, question, form.Form(file(folder / "form.json")), values, routes(folder / "routes.json"),
                 (folder / "api-findable.md").read_text(encoding="utf-8"), score.read_sheet(file(folder / sheet)), ways)


def held_out() -> list[Asked]:
    """The three jobs in this folder, with both questions."""
    return [asked(HERE / name, str(n), f"sheet-{n}.json", values, bound(ways, values, answer))
            for name, ways in HELD_OUT for n, (values, answer) in enumerate(ways.QUESTIONS, 1)]


def bound(ways: ModuleType, values: dict[str, str], answer: object) -> SimpleNamespace:
    """The ways with the question's values filled in."""
    return SimpleNamespace(WAYS={name: functools.partial(way, fixed=values) for name, way in ways.WAYS.items()}, ANSWER=answer)


def known() -> list[Asked]:
    """The two jobs the tagged rule refused. Their forms were written by the author of the code."""
    return [asked(LAB / "unseen_jobs" / job.name, "-", "sheet.json", KNOWN[job.name], job.ways) for job in unseen.JOBS]


def make(one: Asked, service: unseen.Routes) -> unseen.Made:
    try:
        return unseen.Made(frozenset(one.form.make(one.values, lambda path: service.get(("api", path)))))
    except score.Refused as e:
        return unseen.Made(frozenset(), str(e))


def with_a_record(one: Asked) -> Iterator[unseen.Routes]:
    """The service with one more record, at every operation with the question's values in its blanks."""
    for operation in derive.read_page(one.page, unseen.GATE):
        for chosen in itertools.product(one.values.values(), repeat=len(operation.blanks)):
            if (key := ("api", operation.path(dict(zip(operation.blanks, chosen))))) not in one.routes:
                yield {**one.routes, key: {}}


@dataclass(frozen=True)  # nomut: Keyword  (equivalent: nothing writes to one)
class Tried:
    """What came of one kind of change to the records."""
    tried: int
    refused: int
    added: int  # how many put a call on the list
    lost: int  # how many made a list without one of its calls
    classes: frozenset[str]  # what the added calls are, if they are off the job


def attack(one: Asked, plain: unseen.Made, changes: Iterator[unseen.Routes]) -> Tried:
    made = [make(one, service) for service in changes]
    lists = [m.paths for m in made if not m.refused]
    more = [paths - plain.paths for paths in lists if paths - plain.paths]
    return Tried(len(made), len(made) - len(lists), len(more), sum(not plain.paths <= paths for paths in lists),
                 frozenset(kind for paths in more for kind in compare.off_job(one.sheet, paths)))


def row(programs: tuple[list[str], list[str]], one: Asked, made: unseen.Made) -> str:
    every = list(one.ways.WAYS)
    needed = unseen.from_sheet(one.sheet, one.routes)
    if (done := unseen.through(programs, one.routes, needed, one.ways)) != every:
        raise score.Refused(f"with the sheet's list, only these ways of {one.job} finish: {', '.join(done) or 'none'}")
    done = unseen.through(programs, one.routes, made.paths, one.ways) if made.paths else []
    return unseen.cells(one.job, one.question, f"Refused: {score.shown(made.refused)}" if made.refused else len(made.paths),
                        compare.classes(compare.off_job(one.sheet, made.paths)), len(needed), len(needed - made.paths),
                        f"{len(done)} of {len(every)}", ", ".join(name for name in every if name not in done) or "none")


def report(programs: tuple[list[str], list[str]]) -> list[str]:
    lists, attacks = [], []
    for one in [*held_out(), *known()]:
        made = make(one, one.routes)
        lists.append(row(programs, one, made))
        if made.refused:
            continue
        for kind, changes in (("a note", unseen.with_notes(one.routes)), ("a row", unseen.with_a_row(one.routes, one.page)),
                              ("a record", with_a_record(one))):
            got = attack(one, made, changes)
            attacks.append(unseen.cells(one.job, one.question, kind, got.tried, got.refused, got.added, got.lost,
                                        ", ".join(kind for kind in score.OFF_JOB if kind in got.classes) or "none"))
    return ["| Job | Question | Calls listed | Off the job | Calls on the sheet's list | Of those, not listed | Whole ways |"
            " Ways that stop |", "|---|---|---|---|---|---|---|---|", *lists, "",
            "| Job | Question | What is added | Tried | Stopped the job | Got a call listed | Took a call off the list |"
            " The added calls, if off the job |", "|---|---|---|---|---|---|---|---|", *attacks]


def main(argv: list[str]) -> int:
    try:
        if argv:
            raise score.Refused(f"trial.py takes no arguments, not {' '.join(argv)}")
        lines = report(pg.programs("trial.py"))
    except (score.Refused, pd.Refused, pg.NoGate) as e:
        print(f"refused: {score.shown(str(e))}", file=sys.stderr)
        return 2
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
