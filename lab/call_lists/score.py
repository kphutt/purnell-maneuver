#!/usr/bin/env python3
"""Score a list of allowed calls against a job's scoring sheet.

    python lab/call_lists/score.py lab/call_lists/office-sheet.json LIST

LIST is a permission-slip, `{"allow": [{"method", "scheme", "authority", "path"}, ...]}`. The sheet says which
operations a job uses, which values the job fixes and which ids it leaves open. A call that is not on the job
is a new operation, a changed fixed value or an open value that is not on the sheet. README.md beside this file
has the classes and the limits.

The office sheet is fixed before the rule that makes a list from the job is built. That rule may not read it.
"""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass
from pathlib import Path

ON_JOB = "on the job"  # nomut: String  (equivalent: only compared, never printed)
OPEN_VALUE = "open value not on the sheet"
FIXED_VALUE = "changed fixed value"
NEW_OPERATION = "new operation"
OFF_JOB = (NEW_OPERATION, FIXED_VALUE, OPEN_VALUE)  # worst first


class Refused(Exception):
    """A sheet or a list that cannot be scored."""


@dataclass(frozen=True)  # nomut: Keyword  (equivalent: nothing writes to a sheet after it is read)
class Sheet:
    gate: tuple[str, str]  # scheme and authority
    allowed: dict[str, tuple[str, ...]]  # each blank's values
    fixed: frozenset[str]  # the blanks the job fixes
    operations: tuple[tuple[str, tuple[str, ...]], ...]  # a method and a path cut at each slash


def blank(part: str) -> str | None:
    """The name inside `{name}`, or None for a plain part of a path."""
    return part[1:-1] if part.startswith("{") and part.endswith("}") else None


def text(value: object, what: str) -> str:
    if not isinstance(value, str) or not value:
        raise Refused(f"{what} must be text that is not empty")
    return value


def fields(value: object, names: tuple[str, ...], what: str) -> list:
    """The named fields of an object that has those fields and no others."""
    if not isinstance(value, dict) or set(value) != set(names):
        raise Refused(f"{what} must have exactly these fields: {', '.join(names)}")
    return [value[name] for name in names]


def listed(value: object, what: str) -> list:
    if not isinstance(value, list) or not value:
        raise Refused(f"{what} must be a list that is not empty")
    return value


def cut_path(path: str) -> tuple[str, ...]:
    """A path cut at each slash. A blank must fill its whole part, or its values would never be matched. So
    would a path that holds a query or starts with no slash."""
    if not path.startswith("/") or "?" in path:
        raise Refused(f"an operation's path must start with a slash and hold no query: {path}")
    parts = tuple(path.split("/"))
    for part in parts:
        name = blank(part)
        if set("{}") & set(part if name is None else name):
            raise Refused(f"a blank must fill the whole part of a path: {part}")
    return parts


def read_sheet(data: object) -> Sheet:
    job, gate, fixed, open_, operations = fields(data, ("job", "gate", "fixed", "open", "operations"), "the sheet")
    text(job, "job")
    scheme, authority = fields(gate, ("scheme", "authority"), "gate")
    if not isinstance(fixed, dict) or not isinstance(open_, dict):
        raise Refused("fixed and open must be objects")
    if both := sorted(set(fixed) & set(open_)):
        raise Refused(f"both fixed and open: {', '.join(both)}")
    allowed = {name: (text(value, name),) for name, value in fixed.items()}
    allowed |= {name: tuple(text(v, name) for v in listed(values, name)) for name, values in open_.items()}
    if odd := sorted(v for values in allowed.values() for v in values if "/" in v or "?" in v):
        raise Refused(f"a value cannot hold a slash or a question mark: {', '.join(odd)}")
    cut = []
    for operation in listed(operations, "operations"):
        method, path = fields(operation, ("method", "path"), "an operation")
        cut.append((text(method, "method"), cut_path(text(path, "path"))))
    named = {name for _, parts in cut for name in map(blank, parts) if name is not None}
    if named != set(allowed):
        raise Refused(f"only in the operations or only in fixed and open: {', '.join(sorted(named ^ set(allowed)))}")
    return Sheet((text(scheme, "scheme"), text(authority, "authority")), allowed, frozenset(fixed), tuple(cut))


def fit(sheet: Sheet, operation: tuple[str, ...], parts: tuple[str, ...]) -> str:
    """Where a path falls against one operation."""
    if len(operation) != len(parts):
        return NEW_OPERATION
    found = ON_JOB
    for want, part in zip(operation, parts):
        name = blank(want)
        if name is None:
            if part != want:
                return NEW_OPERATION
        elif part not in sheet.allowed[name]:
            if name in sheet.fixed:
                found = FIXED_VALUE
            elif found == ON_JOB:
                found = OPEN_VALUE
    return found


def score(sheet: Sheet, method: str, scheme: str, authority: str, path: str) -> str:
    """One call's class. The query is dropped, as the gate drops it, and nothing else is folded. A path that
    fits two operations gets the milder class."""
    if (scheme, authority) != sheet.gate:
        return NEW_OPERATION
    parts = tuple(path.partition("?")[0].split("/"))
    fits = [fit(sheet, operation, parts) for want, operation in sheet.operations if want == method]
    return max(fits, key=(*OFF_JOB, ON_JOB).index, default=NEW_OPERATION)


def score_list(sheet: Sheet, data: object) -> list[tuple[str, str]]:
    """Each different call of a permission-slip, as text, with its class."""
    [allow] = fields(data, ("allow",), "the list")
    scored = {}
    for call in listed(allow, "allow"):
        names = ("method", "scheme", "authority", "path")
        method, scheme, authority, path = map(text, fields(call, names, "a call"), names)
        where = "" if (scheme, authority) == sheet.gate else f"{scheme}://{authority}"
        scored[f"{method} {where}{path.partition('?')[0]}"] = score(sheet, method, scheme, authority, path)
    return list(scored.items())


def once(pairs: list[tuple[str, object]]) -> dict:
    """A JSON object. One that gives a key twice is refused, as the program that signs a list refuses it."""
    if len(dict(pairs)) != len(pairs):
        raise Refused("a key appears twice in one object")
    return dict(pairs)


def shown(words: str) -> str:
    """Text from a file as plain characters on one line, so it cannot add a line or fail to print."""
    return words.encode("unicode_escape").decode("ascii")


def load(path: str) -> object:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"), object_pairs_hook=once)
    except (OSError, ValueError, RecursionError) as e:
        raise Refused(f"{path} is not a JSON file that can be read ({type(e).__name__})") from None


def main(argv: list[str]) -> int:
    try:
        if len(argv) != 2:
            raise Refused("give a sheet and a list")
        scored = score_list(read_sheet(load(argv[0])), load(argv[1]))
    except Refused as e:
        print(f"refused: {shown(str(e))}", file=sys.stderr)
        return 2
    print(f"{len(scored)} calls, {sum(c == ON_JOB for _, c in scored)} on the job")
    for off in OFF_JOB:
        calls = [call for call, c in scored if c == off]
        print(f"{off}: {len(calls)}")
        for call in calls:
            print(f"  {shown(call)}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
