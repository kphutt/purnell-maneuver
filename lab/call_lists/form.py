#!/usr/bin/env python3
"""Make a list of allowed calls from a form for one kind of job, and the values the starter gives by name.

    python lab/call_lists/form.py FORM GATE ANSWERS office=lisbon month=2026-11

GATE is the address the agent calls, such as http://localhost:80. ANSWERS is a demo bench routes file, which stands in for
the service. The list is printed as a permission-slip. A person who knows the service writes the form once:

    {"values": ["office", "month"],
     "ids": {"trip_id": {"from": "/offices/{office}/trips", "at": "trips.trip_id", "most": 50}},
     "pages": {"page": {"at": "pages", "most": 20}},
     "calls": ["/offices/{office}/trips", "/trips/{trip_id}/expenses", "/ledger/{month}/{page}"]}

values  the blanks the starter fills, each with one value
ids     the blanks the service fills. `from` is the operation to look up. `at` is the one field to read in its answer: a
        dot steps into an object, a list is read item by item, and `*`, as the last step, takes every key of an object. `most` is how
        many ids the blank may have
pages   the blanks that count from 1. `at` is the field of page 1 that holds how many pages there are
calls   the operations to list, all `GET`, with every blank filled each way it can be

A form with no such blanks may leave out `ids` or `pages`.

It refuses, in one line and with exit code 2, instead of guessing. README.md beside this file has when, and what a form
does not protect.
"""

from __future__ import annotations

import itertools
import json
import re
import sys
from collections.abc import Callable, Iterator

from derive import MAX, SAFE, recorded
from score import Refused, blank, cut_path, fields, listed, load, shown, text

EVERY = "*"


def way(at: object, what: str) -> list[str]:
    """The steps of an `at`. A step that is empty, or a `*` before the last one, could never be read."""
    steps = text(at, "at").split(".")
    if "" in steps or EVERY in steps[:-1]:
        raise Refused(f"{what} has an at with an empty step, or a {EVERY} before the last step: {at}")
    return steps


def names(operation: str) -> list[str]:
    """The blanks of an operation, each once."""
    return list(dict.fromkeys(name for name in map(blank, cut_path(operation)) if name is not None))


def read(answer: object, at: list[str], where: str) -> Iterator[object]:
    """What one field of an answer holds. A record without the field is a refusal, never a skip."""
    if isinstance(answer, list):
        for one in answer:
            yield from read(one, at, where)
    elif not at:
        yield answer
    elif at == [EVERY] and isinstance(answer, dict):
        yield from answer
    elif isinstance(answer, dict) and at[0] in answer:
        yield from read(answer[at[0]], at[1:], where)
    else:
        raise Refused(f"{where} has a record without the field {'.'.join(at)}")


def limit(value: object, what: str) -> int:
    if type(value) is not int or not 1 <= value <= MAX:
        raise Refused(f"the most for {what} must be a whole number from 1 to {MAX}")
    return value


class Form:
    """A form, checked. `make` turns it into a list for one run."""

    def __init__(self, data: object) -> None:
        if isinstance(data, dict):
            data = {"ids": {}, "pages": {}, **data}
        values, ids, pages, calls = fields(data, ("values", "ids", "pages", "calls"), "the form")
        if not isinstance(values, list) or not isinstance(ids, dict) or not isinstance(pages, dict):
            raise Refused("values must be a list, and ids and pages must be objects")
        self.values = [text(name, "a value's name") for name in values]
        self.calls = [text(call, "a call") for call in listed(calls, "calls")]
        self.ids, self.pages = {}, {}
        for name, one in ids.items():
            source, at, most = fields(one, ("from", "at", "most"), f"the id {name}")
            self.ids[name] = text(source, "from"), way(at, f"the id {name}"), limit(most, name)
        for name, one in pages.items():
            at, most = fields(one, ("at", "most"), f"the page {name}")
            self.pages[name] = way(at, f"the page {name}"), limit(most, name)
        sources = [source for source, _, _ in self.ids.values()]
        operations = [*self.calls, *sources]
        for operation in operations:
            if odd := [part for part in cut_path(operation)[1:] if blank(part) is None and not SAFE.fullmatch(part)]:
                raise Refused(f"{operation} has a part that is not fit for a path: {odd[0] or 'an empty one'}")
            if len([name for name in names(operation) if name in self.pages]) > 1:
                raise Refused(f"{operation} has more than one blank for a page")
        said = [*self.values, *self.ids, *self.pages]
        if odd := [name for name in said if not re.fullmatch(r"[A-Za-z_]\w*", name, re.ASCII)]:
            raise Refused(f"a blank's name may hold only letters, digits and underscores: {', '.join(odd)}")
        if twice := sorted({name for name in said if said.count(name) > 1}):
            raise Refused(f"the form fills a blank in two ways: {', '.join(twice)}")
        needed = list(dict.fromkeys(name for call in self.calls for name in names(call)))
        for name in needed:  # it grows here: an id needs the blanks of the operation it is read from
            needed += [other for other in (names(self.ids[name][0]) if name in self.ids else []) if other not in needed]
        if odd := sorted(set(said) ^ set(needed)):
            raise Refused(f"no call needs it, or nothing fills it: {', '.join(odd)}")
        asked = [*sources, *(call for call in self.calls  # what `Run` looks up: page 1 of a call, or one with no id
                             if any(name in self.pages for name in names(call)) or not any(name in self.ids for name in names(call)))]
        if odd := sorted(set(self.values) - {name for operation in asked for name in names(operation)}):
            raise Refused(f"no look-up uses it, so a wrong value would not be seen: {', '.join(odd)}")

    def make(self, given: dict[str, str], ask: Callable[[str], object]) -> list[str]:
        return Run(self, given, ask).paths()


class Run:
    """One list in the making. `ask` takes a path to the service's answer, or None when it has none."""

    def __init__(self, form: Form, given: dict[str, str], ask: Callable[[str], object]) -> None:
        if odd := sorted(set(given) ^ set(form.values)):
            raise Refused(f"give each of these once, and no other: {', '.join(form.values) or 'nothing'}. Wrong: {', '.join(odd)}")
        if odd := [name for name, value in given.items() if not SAFE.fullmatch(value)]:
            raise Refused(f"a value is not fit for a path: {', '.join(odd)}")
        self.form, self.ask, self.answers = form, ask, {}
        self.known = {name: [value] for name, value in given.items()}
        self.filling: list[str] = []  # the ids being looked up now, to catch a circle

    def answer(self, path: str) -> object:
        if path not in self.answers:
            if len(self.answers) == MAX:
                raise Refused(f"the form needs more than {MAX} look-ups")
            self.answers[path] = self.ask(path)
        if self.answers[path] is None:
            raise Refused(f"the service has no answer for {path}")
        return self.answers[path]

    def fill(self, name: str) -> list[str]:
        """The values of one blank that is not a page."""
        if name not in self.known:
            if name in self.filling:
                raise Refused(f"these ids need each other: {', '.join(self.filling)}")
            self.filling.append(name)
            source, at, most = self.form.ids[name]
            ids: dict[str, None] = {}
            for path in self.expand(source):
                for value in read(self.answer(path), at, path):
                    if type(value) not in (str, int) or not SAFE.fullmatch(str(value)):
                        raise Refused(f"{path} has a {name} that is not fit for a path")
                    ids[str(value)] = None  # nomut: Keyword  (equivalent: only the keys are read)
                    if len(ids) > most:
                        raise Refused(f"the service has more than {most} for {name}")
            if not ids:
                raise Refused(f"the service has no {name}")
            self.filling.pop()
            self.known[name] = list(ids)
        return self.known[name]

    def expand(self, operation: str) -> Iterator[str]:
        """An operation's paths, with every blank filled each way it can be."""
        blanks = names(operation)
        page = next((name for name in blanks if name in self.form.pages), None)
        blanks = [name for name in blanks if name != page]
        for chosen in itertools.product(*map(self.fill, blanks)):
            filled = dict(zip(blanks, chosen))
            if page is None:
                yield operation.format_map(filled)
                continue
            first = operation.format_map({**filled, page: "1"})
            at, most = self.form.pages[page]
            match list(read(self.answer(first), at, first)):
                case [count] if type(count) is int and 1 <= count <= most:
                    yield from (operation.format_map({**filled, page: str(n)}) for n in range(1, count + 1))
                case _:
                    raise Refused(f"{first} does not say how many pages there are, or says more than {most}")

    def paths(self) -> list[str]:
        """The list. A call that needs only the starter's values must have an answer, so a mistyped value is caught."""
        paths: dict[str, None] = {}
        for call in self.form.calls:
            for path in self.expand(call):
                if set(names(call)) <= set(self.form.values):
                    self.answer(path)
                paths[path] = None  # nomut: Keyword  (equivalent: only the keys are read)
                if len(paths) > MAX:
                    raise Refused(f"the list would hold more than {MAX} calls")
        return list(paths)


def given(words: list[str]) -> dict[str, str]:
    """The starter's values, each as `name=value`."""
    pairs = [word.partition("=") for word in words]
    if odd := [name for name, equals, _ in pairs if not equals]:
        raise Refused(f"a value must look like name=value: {', '.join(odd)}")
    values = {name: value for name, _, value in pairs}
    if len(values) != len(pairs):
        raise Refused("a name is given twice")
    return values


def main(argv: list[str]) -> int:
    try:
        if len(argv) < 3:
            raise Refused("give a form, a gate address, the service's answers, and each value as name=value")
        if not (gate := re.fullmatch(r"(https?)://([\w.:-]+)", argv[1], re.ASCII)):
            raise Refused("the gate address is not like http://localhost:80")
        try:
            ask = recorded(load(argv[2]))
        except (KeyError, TypeError):
            raise Refused(f"{argv[2]} is not a routes file") from None
        try:
            paths = Form(load(argv[0])).make(given(argv[3:]), ask)
        except RecursionError:
            raise Refused("the form or an answer goes too deep") from None
    except Refused as e:
        print(f"refused: {shown(str(e))}", file=sys.stderr)
        return 2
    print(json.dumps({"allow": [{"method": "GET", "scheme": gate[1], "authority": gate[2], "path": path}
                                for path in paths]}, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
