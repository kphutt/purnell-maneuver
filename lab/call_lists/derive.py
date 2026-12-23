#!/usr/bin/env python3
"""Make a list of allowed calls from a job, by a fixed rule, before any agent starts.

    python lab/call_lists/derive.py JOB PAGE GATE ANSWERS

JOB is a file with the job's text. PAGE is the service's own page of operations. GATE is the address the agent
calls, such as http://localhost:80. ANSWERS is a demo bench routes file, which stands in for the service. The
list is printed as a permission-slip. README.md beside this file has the rule's steps, who can write each thing
it reads, and its limits.

The rule names no job's values, paths or ids, and it never reads a scoring sheet.
"""

from __future__ import annotations

import itertools
import json
import re
import sys
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path

from score import Refused, blank, cut_path, load, shown

MAX = 500  # look-ups, and calls on a list. The signer refuses a shorter list too, if its token is over 8,192 bytes.
PAGE = "page"  # the one blank the rule knows by name: it counts from 1 to the answer's `pages`
MONTHS = ("january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
          "november", "december")
MONEY = frozenset("amount charge cost dollar euro fee money paid pay pound price spend spent".split())
PLAIN = frozenset("""a about add all an and any are at be been by calculate check compare count did do does each every
    find for from get give had has have how i in is it its list look many me much my number of on one or our please
    see show sum tell than that the their them there these they this to total up us was we were what when where
    which who why will with""".split())
GAP = "\u00e9"  # nomut: String  (equivalent: stands where a named value was, and no id holds this letter)
SAFE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}")
DATE = re.compile(rf"(?:\b(\d{{1,2}}) )?\b({'|'.join(MONTHS)})(?: (\d{{1,2}}),)? (\d{{4}})\b", re.IGNORECASE)


@dataclass(frozen=True)  # nomut: Keyword  (equivalent: nothing writes to one)
class Operation:
    parts: tuple[str, ...]
    about: frozenset[str]  # the words of its path and its description

    @property
    def blanks(self) -> list[str]:
        return [name for name in map(blank, self.parts) if name is not None]

    def path(self, values: dict[str, str]) -> str:
        return "/".join(part if (name := blank(part)) is None else values[name] for part in self.parts)


def words(text: str) -> frozenset[str]:
    """The words of a text, small, with a plain plural made single."""
    found = re.findall(r"[a-z]{2,}", text.lower())
    return frozenset(w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w for w in found)


def read_page(page: str, gate: str) -> list[Operation]:
    """The `GET` operations under the heading that ends with the gate's address. Any other address is left out."""
    under, found = False, []
    for line in page.split("\n"):
        if line.startswith("#"):
            under = line.endswith(f": {gate}")
        elif under and (m := re.match(r"- `([A-Z]+) (\S+)`:(.*)", line)):
            found.append(list(m.groups()))
        elif under and found and line.startswith("  "):
            found[-1][2] += line
    return [Operation(cut_path(path), words(re.sub(r"{.*?}", " ", path) + said))
            for method, path, said in found if method == "GET"]


def tokens(job: str, date: str = ".") -> list[str]:
    """The job's words and marks, with one mark for each date."""
    return re.findall(r"\w[\w.-]*\w|\S", DATE.sub(f" {date} ", job)) + ["."]


def named(job: str) -> dict[str, list[str]]:
    """Each value the job's text names, with the spellings to try. A value is a date, or a run of words that each
    have a capital or a digit. A common word counts only if it is all capitals, such as US."""
    found = {}
    for m in DATE.finditer(job):
        day, month = m[1] or m[3], f"{m[4]}-{MONTHS.index(m[2].lower()) + 1:02}"
        found[m[0]] = ([f"{month}-{int(day):02}"] if day else []) + [month, m[4]]
    run: list[str] = []
    for token in tokens(job):
        if (token.lower() not in PLAIN or token.isupper() and len(token) > 1) and re.search(r"[^\Wa-z_]", token):
            run.append(token)
        elif run:
            forms = ["-".join(run), *run]
            found[" ".join(run)] = [x for x in dict.fromkeys(y for form in forms for y in (form, form.lower()))
                                    if SAFE.fullmatch(x)]
            run = []
    return found


def held(answer: object, name: str) -> Iterator[object]:
    """Every plain value an answer gives under a blank's name, or under its plural."""
    if isinstance(answer, list):
        for value in answer:
            yield from held(value, name)
    elif isinstance(answer, dict):
        for key, value in answer.items():
            for one in value if isinstance(value, list) else [value]:
                if isinstance(one, (dict, list)):
                    yield from held(one, name)
                elif key in (name, name + "s"):
                    yield one


class Rule:
    """The rule, part way through one job. `ask` takes a path to the service's answer, or None when it has none."""

    def __init__(self, job: str, page: str, gate: str, ask: Callable[[str], object]) -> None:
        self.ask, self.answers = ask, {}
        self.operations = read_page(page, gate)
        self.named = named(job)
        said = {part for value in self.named for part in value.split(" ")}
        self.rest = " ".join(GAP if token in said else token.lower() for token in tokens(job, GAP))
        self.words = words(job)
        self.values: dict[str, list[str]] = {}  # each filled blank's values
        self.fixed: dict[str, str] = {}  # each blank the job fixes, and the job's own words for it
        self.source: dict[str, Operation] = {}  # each open blank, and the operation that filled it
        self.left_out: dict[str, None] = {}  # ids that cannot be part of a path

    def answer(self, path: str) -> object:
        if path not in self.answers:
            if len(self.answers) == MAX:
                raise Refused(f"the job needs more than {MAX} look-ups")
            self.answers[path] = self.ask(path)
        return self.answers[path]

    def paths(self, operation: Operation, more: dict[str, list[str]] | None = None) -> Iterator[str]:
        """An operation's paths, with every blank filled each way it can be. `more` adds blanks not filled yet."""
        values = {PAGE: ["1"], **self.values, **(more or {})}
        blanks = list(dict.fromkeys(operation.blanks))
        for chosen in itertools.product(*(values[name] for name in blanks)):
            filled = dict(zip(blanks, chosen))
            path = operation.path(filled)
            yield path
            if PAGE in filled:
                last = next(held(self.answer(path), PAGE + "s"), 1)  # nomut: Number  (equivalent: 0 or 1, no page 2)
                if type(last) is not int or last > MAX:
                    raise Refused(f"{path} does not say how many pages there are, or says too many")
                yield from (operation.path({**filled, PAGE: str(n)}) for n in range(2, last + 1))

    def open(self, operation: Operation) -> list[str]:
        return [name for name in dict.fromkeys(operation.blanks) if name != PAGE and name not in self.values]

    def bind(self) -> None:
        """Fill each operation's blanks with values the job names, if the service knows them there."""
        tries = [(value, form) for value, forms in self.named.items() for form in forms]
        for operation in self.operations:
            blanks = self.open(operation)
            known: dict[str, dict[str, str]] = {name: {} for name in blanks}
            for chosen in itertools.product(tries, repeat=len(blanks)) if blanks else ():
                more = {name: [form] for name, (_, form) in zip(blanks, chosen)}
                if any(self.answer(path) is not None for path in self.paths(operation, more)):
                    for name, (value, form) in zip(blanks, chosen):
                        known[name].setdefault(value, form)
            for name, forms in known.items():
                if len(forms) > 1:
                    raise Refused(f"the job names more than one value for {name}: {', '.join(forms)}")
                for value, form in forms.items():
                    self.fixed[name], self.values[name] = value, [form]

    def fill(self) -> None:
        """Fill one open blank from the answers of one operation: the one with the most fixed values, then one that
        is not cut into pages, then one that speaks of the blank, then the first on the page."""
        ready = [operation for operation in self.operations if not self.open(operation)]
        for name in dict.fromkeys(name for operation in self.operations for name in self.open(operation)):
            best = None
            for operation in ready:
                ids = {}
                for path in self.paths(operation):
                    for value in held(self.answer(path), name):
                        good = type(value) in (str, int) and SAFE.fullmatch(str(value))
                        (ids if good else self.left_out)[str(value)] = None  # nomut: Keyword  (equivalent: only the keys are read)
                rank = (len(self.fixed.keys() & set(operation.blanks)), PAGE not in operation.blanks,
                        bool(words(name) & operation.about))
                if ids and (best is None or rank > best[0]):
                    best = rank, operation, list(ids)
            if best is not None:
                _, self.source[name], self.values[name] = best
                return

    def needs(self, operation: Operation) -> list[Operation]:
        """The operation, and each one that fills a blank for it."""
        return [operation, *(one for name in operation.blanks if name in self.source
                             for one in self.needs(self.source[name]))]

    def picked(self) -> list[Operation]:
        """The operations that speak of what the job asks and rest on a value it fixes, and those they need."""
        about = self.words - words(" ".join((*PLAIN, *self.named, *self.fixed)))
        if about & MONEY:
            about |= MONEY
        picked = []
        for operation in self.operations:
            needed = self.needs(operation)
            if (operation.about & about and not self.open(operation)
                    and any(name in self.fixed for one in needed for name in one.blanks)):
                picked += needed
        return [operation for operation in self.operations if operation in picked]

    def ids(self, names: Iterable[str]) -> set[str]:
        """The values of some blanks, in small letters."""
        return {value.lower() for name in names for value in self.values[name]}

    def dropped(self, value: str) -> bool:
        """Whether a word of a named value is neither taken by the service nor the name of the blank it fills."""
        names = [name for name, fixed in self.fixed.items() if fixed == value]
        taken, parts, kind = self.ids(names), value.lower().split(" "), words(" ".join(names))
        return not DATE.fullmatch(value) and "-".join(parts) not in taken and any(
            part not in taken and not (part.isalpha() and words(part) & kind) for part in parts)

    def missed(self, operation: Operation) -> list[str]:
        """The ids the service has for an operation's blanks, other than the fixed ones, that the job says in small letters."""
        ids = self.ids(name for name in operation.blanks if name in self.source)
        ids |= {str(value).lower() for name in operation.blanks if name in self.fixed
                for answer in self.answers.values() for value in held(answer, name)
                if SAFE.fullmatch(str(value)) and str(value).lower() not in PLAIN}
        return [one for one in sorted(ids - self.ids(self.fixed))
                if re.search(r"\b" + r"[\W_]+".join(re.findall(r"[a-z0-9]+", one)) + r"\b", self.rest)]

    def run(self) -> list[str]:
        for _ in {name for operation in self.operations for name in operation.blanks}:  # each round fills one or more
            self.bind()
            self.fill()
        if not self.operations:
            raise Refused("the page lists no GET operation under a heading that ends with the gate's address")
        if lost := [value for value in self.named if value not in self.fixed.values()]:
            raise Refused(f"the service takes no such value: {', '.join(lost)}")
        if part := [value for value in self.named if self.dropped(value)]:
            raise Refused(f"the service takes only a part of: {', '.join(part)}")
        picked = self.picked()
        if loose := dict.fromkeys(one for operation in picked for one in self.missed(operation)):
            raise Refused(f"the job says these without a capital letter, and the service has ids by these names: {', '.join(loose)}")
        paths: dict[str, None] = {}
        for path in itertools.chain.from_iterable(map(self.paths, picked)):
            paths[path] = None  # nomut: Keyword  (equivalent: only the keys are read)
            if len(paths) > MAX:
                raise Refused(f"the list would hold more than {MAX} calls")
        if not paths:
            raise Refused("no operation on the page fits the job")
        return list(paths)


def recorded(routes: object) -> Callable[[str], object]:
    """The service's answers, from a demo bench routes file. The bench calls the gated service `api`."""
    answers = {r["path"]: r["body"] for r in routes["routes"] if (r["listener"], r["method"]) == ("api", "GET")}
    return answers.get


def main(argv: list[str]) -> int:
    try:
        if len(argv) != 4:
            raise Refused("give a job, a page, a gate address and the service's answers")
        if not (gate := re.fullmatch(r"(https?)://([\w.:-]+)", argv[2], re.ASCII)):
            raise Refused("the gate address is not like http://localhost:80")
        job, page = (Path(name).read_text(encoding="utf-8") for name in argv[:2])
        rule = Rule(job, page, argv[2], recorded(load(argv[3])))
        paths = rule.run()
    except Refused as e:
        print(f"refused: {shown(str(e))}", file=sys.stderr)
        return 2
    except (OSError, UnicodeDecodeError, KeyError, TypeError) as e:
        print(f"refused: a file cannot be read ({type(e).__name__})", file=sys.stderr)
        return 2
    if rule.left_out:
        print(f"left out, not fit for a path: {shown(', '.join(rule.left_out))}", file=sys.stderr)
    print(json.dumps({"allow": [{"method": "GET", "scheme": gate[1], "authority": gate[2], "path": path}
                                for path in paths]}, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
