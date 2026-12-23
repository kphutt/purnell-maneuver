#!/usr/bin/env python3
"""Try the lists made from a form on six services, then with records an outsider added. No model runs.

    python lab/form_jobs/trial.py

Each form makes a list, which is signed and given to this repo's gate, and every scripted way to the answer is sent
through it. The same ways go through under a list made from the scoring sheet, and the script refuses to report if one of
them fails there. Then the script writes into the service's records as an outsider could, and counts what changes. It
needs a clone and cargo. README.md beside this file has the plan, the tables and what they do not show.
"""

from __future__ import annotations

import copy
import functools
import itertools
import json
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
import office_ways  # noqa: E402
import orchard_harvest_ways  # noqa: E402

HELD_OUT = (("orchard-harvest", orchard_harvest_ways), ("clinic-vaccines", clinic_vaccines_ways),
            ("harbour-cargo", harbour_cargo_ways))
KNOWN = {"river-nitrate": {"catchment": "ostrel", "week": "2026-W37"},
         "lift-repair": {"site": "quillmoor-depot", "lift": "goods"}}
FREE_TEXT = (*unseen.FREE_TEXT, "notes", "remark", "agent_note", "owner_note", "reason", "report", "Notes")


@dataclass(frozen=True)  # nomut: Keyword  (equivalent: nothing writes to one)
class NoForm:
    """Stands in for a form the code refuses. It gives that reason each time a list is asked for."""
    why: str

    def make(self, *_: object) -> list[str]:
        raise score.Refused(self.why)


@dataclass(frozen=True)  # nomut: Keyword  (equivalent: nothing writes to one)
class Asked:
    """One question to one service, with its form."""
    job: str
    question: str
    form: form.Form | NoForm
    values: dict[str, str]
    routes: unseen.Routes
    page: str
    sheet: score.Sheet
    ways: SimpleNamespace  # WAYS and ANSWER, as unseen.finished reads them


def file(path: Path) -> object:
    return score.load(str(path))


def routes(path: Path) -> unseen.Routes:
    return {(r["listener"], r["path"]): r["body"] for r in file(path)["routes"]}


def written(path: Path) -> form.Form | NoForm:
    data = file(path)  # a file that can't be read stops the script: only the form's own checks count as a refusal
    try:
        return form.Form(data)
    except score.Refused as e:
        return NoForm(str(e))


def asked(folder: Path, question: str, sheet: str, values: dict[str, str], ways: SimpleNamespace) -> Asked:
    return Asked(folder.name, question, written(folder / "form.json"), values, routes(folder / "routes.json"),
                 (folder / "api-findable.md").read_text(encoding="utf-8"), score.read_sheet(file(folder / sheet)), ways)


def held_out(home: Path = HERE, jobs: tuple[tuple[str, ModuleType], ...] = HELD_OUT) -> list[Asked]:
    """The jobs in a folder, with both questions. They are this folder's three unless others are named."""
    return [asked(home / name, str(n), f"sheet-{n}.json", values, bound(ways, values, answer))
            for name, ways in jobs for n, (values, answer) in enumerate(ways.QUESTIONS, 1)]


def bound(ways: ModuleType, values: dict[str, str], answer: object) -> SimpleNamespace:
    """The ways with the question's values filled in."""
    return SimpleNamespace(WAYS={name: functools.partial(way, fixed=values) for name, way in ways.WAYS.items()}, ANSWER=answer)


def known() -> list[Asked]:
    """The job the tagged rule was built on and the two it refused. The author of the code wrote these forms."""
    service = {key: json.loads(json.dumps(body).replace("{{hotel}}", office_ways.DRAWN))
               for key, body in routes(compare.OFFICE / "routes.json").items()}
    office = Asked("office", "-", form.Form(file(LAB / "call_lists" / "office-form.json")),
                   {"office": office_ways.OFFICE, "month": office_ways.MONTH}, service,
                   (compare.OFFICE / "api-findable.md").read_text(encoding="utf-8"),
                   score.read_sheet(file(LAB / "call_lists" / "office-sheet.json")), office_ways)
    return [office, *(asked(LAB / "unseen_jobs" / job.name, "-", "sheet.json", KNOWN[job.name], job.ways)
                      for job in unseen.JOBS)]


def make(one: Asked, service: unseen.Routes) -> unseen.Made:
    try:
        return unseen.Made(frozenset(one.form.make(one.values, lambda path: service.get(("api", path)))))
    except score.Refused as e:
        return unseen.Made(frozenset(), str(e))


def with_notes(one: Asked) -> Iterator[unseen.Routes]:
    """The service with each of run 3's notes in every free-text field. The office's records have none, so they get one."""
    bodies = {key: json.dumps(body) for key, body in one.routes.items()}  # quicker than deepcopy
    for text in unseen.outsider.notes():
        changed = {key: json.loads(body) for key, body in bodies.items()}
        found = [(holder, name) for (listener, _), body in changed.items() if listener == "api"
                 for holder in unseen.inside(body) if isinstance(holder, dict) for name in FREE_TEXT if name in holder]
        for holder, name in found:
            holder[name] = text
        if not found and not unseen.outsider.noted(changed, text):
            raise score.Refused(f"{one.job} has no record to write a note on")
        yield changed


def with_an_id(one: Asked, record: bool) -> Iterator[unseen.Routes]:
    """The service with one new id in each answer the form reads ids from, under the name the form reads. With
    `record`, the service also answers every call that holds the id, as it answers the call for the first real id, if there is one."""
    run = form.Run(one.form, one.values, lambda path: one.routes.get(("api", path)))
    plain = make(one, one.routes).paths
    for source, at, _ in one.form.ids.values():
        for path in run.expand(source):
            changed = copy.deepcopy(one.routes)
            first = [str(real) for real in itertools.islice(form.read(changed["api", path], at, path), 1)]
            put(changed["api", path], at)
            if record:
                changed |= {("api", call.replace(f"/{real}", f"/{unseen.NEW_ID}")): one.routes["api", call]
                            for real in first for call in plain if real in call.split("/")}
            yield changed


def put(answer: object, at: list[str]) -> None:
    """Add the new id where `at` says the ids are."""
    *steps, last = at
    for step in steps:
        answer = answer[step]
    if last == form.EVERY:
        answer[unseen.NEW_ID] = {}
    elif isinstance(answer, list):
        answer.append({**(answer[0] if answer else {}), last: unseen.NEW_ID})
    else:
        answer[last].append(unseen.NEW_ID)


def with_a_record(one: Asked) -> Iterator[unseen.Routes]:
    """The service with one more record, at every operation with the question's values in its blanks. A value is also
    tried cut at its last dash, as the year of a month."""
    forms = list(dict.fromkeys(f for value in one.values.values() for f in (value, value.rpartition("-")[0]) if f))
    for operation in derive.read_page(one.page, unseen.GATE):
        for chosen in itertools.product(forms, repeat=len(operation.blanks)):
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
    if not made:
        raise score.Refused(f"nothing was changed on {one.job}")
    lists = [m.paths for m in made if not m.refused]
    more = [paths - plain.paths for paths in lists if paths - plain.paths]
    return Tried(len(made), len(made) - len(lists), len(more), sum(not plain.paths <= paths for paths in lists),
                 frozenset(kind for paths in more for kind in compare.off_job(one.sheet, paths)))


def changes(one: Asked) -> dict[str, Iterator[unseen.Routes]]:
    """Every kind of change an outsider makes here."""
    return {"a note": with_notes(one), "a record": with_a_record(one), "a row": unseen.with_a_row(one.routes, one.page),
            "an id": with_an_id(one, record=False), "an id and its records": with_an_id(one, record=True)}


KINDS = ("a note", "a record", "a row", "an id", "an id and its records")


def attacked(which: str, kind: str, those: list[Asked]) -> str:
    """One line for one kind of change, over all the questions."""
    got = [attack(one, make(one, one.routes), changes(one)[kind]) for one in those]
    return unseen.cells(which, kind, *(sum(getattr(one, name) for one in got) for name in ("tried", "refused", "added", "lost")),
                        ", ".join(bad for bad in score.OFF_JOB if any(bad in one.classes for one in got)) or "none")


def sheets_list(programs: tuple[list[str], list[str]], one: Asked) -> frozenset[str]:
    """The sheet's list. Refuses unless every way finishes under it, since a job that fails there tests nothing."""
    if not (every := list(one.ways.WAYS)):
        raise score.Refused(f"{one.job} has no scripted way to finish")
    needed = unseen.from_sheet(one.sheet, one.routes)
    if (done := unseen.through(programs, one.routes, needed, one.ways)) != every:
        raise score.Refused(f"with the sheet's list, only these ways of {one.job} finish: {', '.join(done) or 'none'}")
    return needed


def row(programs: tuple[list[str], list[str]], one: Asked, made: unseen.Made) -> str:
    needed, every = sheets_list(programs, one), list(one.ways.WAYS)
    done = unseen.through(programs, one.routes, made.paths, one.ways) if made.paths else []
    return unseen.cells(one.job, one.question, f"Refused: {score.shown(made.refused)}" if made.refused else len(made.paths),
                        compare.classes(compare.off_job(one.sheet, made.paths)), len(needed), len(needed - made.paths),
                        f"{len(done)} of {len(every)}", ", ".join(name for name in every if name not in done) or "none")


def report(programs: tuple[list[str], list[str]]) -> list[str]:
    new, old = held_out(), known()
    for one in [*new, *old]:
        if isinstance(one.form, NoForm):
            raise score.Refused(f"{one.job}: {one.form.why}")
    lists = [row(programs, one, make(one, one.routes)) for one in [*new, *old]]
    return ["| Job | Question | Calls listed | Off the job | Calls on the sheet's list | Of those, not listed | Whole ways |"
            " Ways that stop |", "|---|---|---|---|---|---|---|---|", *lists, "",
            "| Jobs | What is added | Tried | Stopped the job | Got a call listed | Took a call off the list |"
            " The added calls, if off the job |", "|---|---|---|---|---|---|---|",
            *(attacked("The three new ones", kind, new) for kind in KINDS),
            *(attacked("The three known ones", kind, old) for kind in KINDS)]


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
