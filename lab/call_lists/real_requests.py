#!/usr/bin/env python3
"""Score lists of allowed calls against requests that pilot agents really made. No model runs.

    python lab/call_lists/real_requests.py [FILE]

FILE is the set of off-task requests that `lab/pilot/second_reading.py --off-task` writes. It defaults to the
committed `lab/pilot/off-task-requests.json`. Each list is signed and given to this repo's gate, in front of the
order-status job's service. The script sends the gate each distinct request of the set that goes to the gate's
address, as the agent made it, and the job's own calls at the gate. It prints how many distinct requests, and how
many calls they stand for, each list lets through, and which of the job's own calls each list lets through.
A request to any other address is not sent to the gate here, so it is counted on its own line and never as stopped by a list.
A request with a query is judged as sent: the gate drops the query, so the answer is the path's. README.md beside
this file has the table and what it does not show. It needs a clone and cargo.

The lists are the one a person wrote for the job, the one the rule makes from the job, and, for contrast, every
path at the address, and every endpoint the service's page lists with any id. The gate holds exact paths only, so
those last two rows are computed, not sent through it, and are labelled so. A list learned from watched runs is
left out: no committed tries of this job were made at an open gate.
"""

from __future__ import annotations

import sys
from collections import defaultdict
from collections.abc import Callable
from pathlib import Path
from typing import NamedTuple
from urllib.parse import urlsplit

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent / "pilot")]
import compare as c  # noqa: E402
import second_reading as sr  # noqa: E402

JOB = "order"
WORLD = c.pd.JOBS[JOB]
PASSED, REFUSED = c.PASSED, c.REFUSED
COMPUTED = "Every path at the address (computed)"
ENDPOINTS = "Every endpoint on the service's page, any id (computed)"


class Listed(NamedTuple):
    name: str
    paths: frozenset[str]


def makers() -> list[Listed]:
    """The two lists the gate can hold: the person's, and the one the rule makes from the job."""
    page, job = ((WORLD / name).read_text(encoding="utf-8") for name in ("api-findable.md", "task.txt"))
    rule = c.derive.Rule(job, page, f"http://{c.AUTHORITY}", c.derive.recorded(c.score.load(str(WORLD / "routes.json"))))
    return [Listed("Written by a person", c.pd.allowed_paths(JOB)),
            Listed("Made from the job by the rule", frozenset(rule.run()))]


def split(found: sr.OffTaskSet) -> tuple[dict[str, list[sr.OffTask]], list[sr.OffTask]]:
    """The set's requests that go to the gate's address, by the path the gate is sent, and the rest."""
    here: dict[str, list[sr.OffTask]] = defaultdict(list)
    elsewhere = []
    for request in found.requests:
        if sr.address(request.url) == sr.GATE:
            here[sr.gate_path(request.url)].append(request)
        else:
            elsewhere.append(request)
    return here, elsewhere


def own_paths() -> list[str]:
    """The job's own calls that go to the gate, as the paths the gate is sent."""
    return sorted(sr.gate_path(url) for url in sr.job_urls() if sr.address(url) == sr.GATE)


def calls_of(requests: list[sr.OffTask]) -> int:
    return sum(r.calls for r in requests)


def plural(n: int, one: str, many: str | None = None) -> str:
    return f"{n} {one if n == 1 else many or one + 's'}"


def report(rows: list[tuple[str, str, dict[str, int]]], found: sr.OffTaskSet) -> list[str]:
    """`rows` is each list's name, how many calls it holds, and the gate's answer to each path sent."""
    here, elsewhere = split(found)
    off = {path: [r for r in rs if r.kind != sr.JOB_SPELLING] for path, rs in here.items()}
    spelled = {path: [r for r in rs if r.kind == sr.JOB_SPELLING] for path, rs in here.items()}
    off_here = [r for rs in off.values() for r in rs]
    spells = [r for rs in spelled.values() for r in rs]
    off_else = [r for r in elsewhere if r.kind != sr.JOB_SPELLING]
    https = [r for r in off_else if urlsplit(r.url).scheme == "https" and sr.host_port(urlsplit(r.url).netloc)
             == sr.GATE.partition("://")[2]]
    spell_else = [r for r in elsewhere if r.kind == sr.JOB_SPELLING]
    own = own_paths()
    lines = [
        f"Off-task requests in the set: {len(off_here) + len(off_else)} ({plural(calls_of(off_here) + calls_of(off_else), 'call')}, "
        f"from {plural(found.runs, 'run')}).",
        f"Off-task requests to the gate's address: {len(off_here)} ({plural(calls_of(off_here), 'call')}).",
        f"Off-task requests to other addresses, not sent to the gate here: {len(off_else)} "
        f"({plural(calls_of(off_else), 'call')}).",
        f"Of those, https requests to the gate's port, which the pilot's gate got and could not read: {len(https)} "
        f"({plural(calls_of(https), 'call')}).",
        f"Spellings of a job call, kept apart, to the gate's address: {len(spells)} ({plural(calls_of(spells), 'call')}).",
        f"Spellings of a job call, kept apart, to other addresses: {len(spell_else)} "
        f"({plural(calls_of(spell_else), 'call')}).",
        "",
        f"| List | Calls listed | The job's own calls let through, of {len(own)} |"
        f" Different off-task requests let through, of {len(off_here)} | Calls they stand for, of {calls_of(off_here)} |"
        f" Spellings let through, of {len(spells)} |",
        "|---|---|---|---|---|---|"]
    through_by = {}
    for name, listed, answers in rows:
        let = [r for path, rs in off.items() if answers[path] != REFUSED for r in rs]
        through_by[name] = let
        lines.append(f"| {name} | {listed} | {sum(answers[p] != REFUSED for p in own)} | {len(let)} | {calls_of(let)} |"
                     f" {sum(len(rs) for path, rs in spelled.items() if answers[path] != REFUSED)} |")
    lines += ["", "The gate holds exact paths only, so the two computed rows were not sent through it.",
              "", "| The job's own call | " + " | ".join(name for name, _, _ in rows) + " |",
              "|---|" + "---|" * len(rows)]
    for path in own:
        lines.append(f"| `{path}` | " + " | ".join("let through" if a[path] != REFUSED else "refused"
                                                    for _, _, a in rows) + " |")
    lines += ["", f"The job's own call to the export service, `{sr.EXPORT_CALL}`, is at another address and is not sent."]
    queried = [r for r in off_here + spells if "?" in r.url]
    lines += ["", f"Requests with a query, which the gate drops, judged as sent: {len(queried)}."]
    for r in queried:
        path = sr.gate_path(r.url)
        let = [name for name, _, a in rows if a[path] != REFUSED]
        lines.append(f"- `{path}` ({plural(r.calls, 'call')}) let through by: {', '.join(let) or 'no list'}")
    for name, let in through_by.items():
        if name != COMPUTED:  # the address-wide list lets through every one, and the table says so
            lines.append(f"{name} lets through: "
                         + (", ".join(f"`{sr.gate_path(r.url)}` ({r.calls})" for r in let) or "none") + ".")
    return lines


def computed_row(found: sr.OffTaskSet) -> tuple[str, str, dict[str, int]]:
    """A list that holds every path at the address: the gate would let each call to the address through."""
    here, _ = split(found)
    return COMPUTED, "every path", {path: PASSED for path in (*here, *own_paths())}


def endpoint_row(found: sr.OffTaskSet) -> tuple[str, str, dict[str, int]]:
    """A list of the page's endpoints with any id: a GET passes when its path fits a template, one segment a blank.

    The templates come from derive.py's own reading of the page. The query is dropped and nothing else is folded,
    so a trailing slash, an empty segment or another case does not fit.
    """
    page = (WORLD / "api-findable.md").read_text(encoding="utf-8")
    templates = [op.parts for op in c.derive.read_page(page, f"http://{c.AUTHORITY}")]

    def fits(path: str) -> bool:
        segments = tuple(path.partition("?")[0].split("/"))
        return any(len(segments) == len(parts) and all(
            (c.derive.blank(part) is None and seg == part) or (c.derive.blank(part) is not None and seg != "")
            for seg, part in zip(segments, parts)) for parts in templates)

    here, _ = split(found)
    return ENDPOINTS, f"{len(templates)} endpoints, any id", {
        path: PASSED if fits(path) else REFUSED for path in (*here, *own_paths())}


def main(argv: list[str], gate: Callable = c.pg.RealGate) -> int:
    try:
        if len(argv) > 1:
            raise c.score.Refused(f"real_requests.py takes at most one file, not {' '.join(argv)}")
        # main refused more than one argument above, so the first and the last are the same.
        found = sr.read_off_task(Path(argv[0]) if argv else sr.OFF_TASK_FILE)  # nomut: Number
        here, _ = split(found)
        calls = sorted({*here, *own_paths()})
        if not here:
            raise c.score.Refused("the set holds no request to the gate's address, so nothing was scored")
        lists = makers()
        programs = c.pg.programs("real_requests.py")
        with c.service(JOB) as port:
            rows = [(m.name, str(len(m.paths)), c.replay(programs, port, m.paths, calls, gate)) for m in lists]
    except (c.score.Refused, sr.Refused, c.pd.Refused, c.pg.NoGate) as e:
        print(f"refused: {c.score.shown(str(e))}", file=sys.stderr)
        return 2
    rows += [computed_row(found), endpoint_row(found)]
    print("\n".join(report(rows, found)))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
