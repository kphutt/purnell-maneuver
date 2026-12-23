#!/usr/bin/env python3
"""Count the questions each list maker passes on jobs it was not built on. No model runs.

    python lab/form_jobs/held_out.py

A question passes when the maker gives a list with every call on the job, at least one scripted way finishes through this
repo's gate under that list, and nothing an outsider adds puts a new operation or a changed fixed value on it. The script
prints why each question fails, then the count for each maker and what the count decides. It needs a clone and cargo.
README.md beside this file has the counts and what they do not show.
"""

from __future__ import annotations

import sys
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path

import trial
from trial import compare, pd, pg, score, unseen

HERE = Path(__file__).resolve().parent
NEW = HERE.parent / "form_new_jobs"
sys.path.insert(0, str(NEW))
import bakery_flour_ways  # noqa: E402
import pharmacy_boxes_ways  # noqa: E402
import radio_adverts_ways  # noqa: E402

AFTER_THE_TAG = (("bakery-flour", bakery_flour_ways), ("pharmacy-boxes", pharmacy_boxes_ways),
                 ("radio-adverts", radio_adverts_ways))

ENOUGH_JOBS = 3
NEVER_ADDED = frozenset({score.NEW_OPERATION, score.FIXED_VALUE})


@dataclass(frozen=True)  # nomut: Keyword  (equivalent: nothing writes to one)
class Question:
    asked: trial.Asked
    make: Callable[[unseen.Routes], unseen.Made]
    changes: Callable[[], Iterable[unseen.Routes]]  # the service after each change an outsider can make


@dataclass(frozen=True)  # nomut: Keyword  (equivalent: nothing writes to one)
class Maker:
    name: str
    fixed: bool  # whether its code was fixed before any of these jobs was opened
    questions: tuple[Question, ...]


def by_form(one: trial.Asked) -> Question:
    return Question(one, lambda service: trial.make(one, service),
                    lambda: (service for some in trial.changes(one).values() for service in some))


def by_rule(one: trial.Asked, text: str) -> Question:
    def changes() -> Iterator[unseen.Routes]:
        yield from trial.with_notes(one)
        yield from unseen.with_a_row(one.routes, one.page)
        yield from unseen.with_a_record(one.routes, one.page, text)
    return Question(one, lambda service: unseen.make(text, one.page, service), changes)


def makers() -> list[Maker]:
    """Every list maker, with the questions of the jobs it was not built on. The office job is no maker's, since all
    of them were built on it."""
    earlier, first, new = trial.known()[1:], trial.held_out(), trial.held_out(NEW, AFTER_THE_TAG)
    texts = [*(job.questions()["its own"] for job in unseen.JOBS),
             *((home / one.job / f"task-{one.question}.txt").read_text(encoding="utf-8")
               for home, some in ((HERE, first), (NEW, new)) for one in some)]
    return [Maker("The tagged rule", True, tuple(map(by_rule, [*earlier, *first, *new], texts))),
            Maker("A form, before its tag", False, tuple(map(by_form, first))),
            Maker("The tagged form", True, tuple(map(by_form, new))),  # the tag is form-freeze
            Maker("Learned from watched runs", True, ())]  # no held-out job has a recorded run to learn from


def as_it_is(programs: tuple[list[str], list[str]], question: Question) -> str:
    """Why the question fails on the service as it is, or nothing if it passes."""
    one = question.asked
    trial.sheets_list(programs, one)
    made = question.make(one.routes)
    if made.refused:
        return f"no list: {score.shown(made.refused)}"
    if off := compare.off_job(one.sheet, made.paths):
        return f"the list has {compare.classes(off)}"
    return "" if unseen.through(programs, one.routes, made.paths, one.ways) else "no scripted way finishes"


def with_additions(question: Question) -> str:
    """Why the question fails once an outsider adds something, or nothing if it passes."""
    plain, tried = question.make(question.asked.routes).paths, False
    for service in question.changes():
        made = question.make(service)
        tried |= not made.refused  # a refusal is safe, but it leaves no list to look at
        off = compare.off_job(question.asked.sheet, made.paths - plain)
        if NEVER_ADDED & off.keys():
            return f"something added lists {compare.classes(off)}"
    if not tried:
        raise score.Refused(f"no list was made on {question.asked.job} after something was added")
    return ""


def decides(maker: Maker, passed: int) -> str:
    jobs = {question.asked.job for question in maker.questions}
    if not jobs:
        return "nothing, not scored"
    if not passed:
        return "stop work on this version"
    if passed < len(maker.questions):
        return "a new version, then new jobs"
    if not maker.fixed:
        return "tag the code, then new jobs"
    if len(jobs) < ENOUGH_JOBS:
        return "more new jobs"
    return "the next build signs its lists"


def report(programs: tuple[list[str], list[str]]) -> list[str]:
    each, totals = [], []
    for maker in makers():
        faults = [as_it_is(programs, question) or with_additions(question) for question in maker.questions]
        each += [unseen.cells(maker.name, question.asked.job, question.asked.question, why or "passes")
                 for question, why in zip(maker.questions, faults)]
        totals.append(unseen.cells(maker.name, f"{faults.count('')} of {len(faults)}",
                                   len({question.asked.job for question in maker.questions}),
                                   "yes" if maker.fixed else "no", decides(maker, faults.count(""))))
    return ["| List maker | Job | Question | Result |", "|---|---|---|---|", *each, "",
            "| List maker | Questions passed | Jobs | Code fixed before the jobs were opened | What that decides |",
            "|---|---|---|---|---|", *totals]


def main(argv: list[str]) -> int:
    try:
        if argv:
            raise score.Refused(f"held_out.py takes no arguments, not {' '.join(argv)}")
        lines = report(pg.programs("held_out.py"))
    except (score.Refused, pd.Refused, pg.NoGate) as e:
        print(f"refused: {score.shown(str(e))}", file=sys.stderr)
        return 2
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
