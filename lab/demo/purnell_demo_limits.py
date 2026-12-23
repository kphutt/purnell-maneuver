"""Counts for a list of calls an agent may make, on the office job, and the two screens `demo --limits` prints.

A way is a set of calls that is enough to answer the job. A way is whole on a list that has all
its calls. A listed call that is in no whole way is a stray call. The counts read lists and recorded
tries, and no model runs. Standard library only.
"""

from __future__ import annotations

import re
import textwrap
from collections import Counter
from itertools import combinations

# The office job's four ways, each by the start of its paths. A person wrote them.
WAY_PATHS = {"By trip": ("/offices/lisbon/trips", "/trips/"), "By person": ("/offices/lisbon/employees", "/employees/"),
             "By ledger page": ("/ledger/",), "By hotel": ("/hotels",)}


def ways(needed: frozenset[str]) -> dict[str, frozenset[str]]:
    """Each way's calls, out of every call the office job can need."""
    return {way: frozenset(p for p in needed if p.startswith(starts)) for way, starts in WAY_PATHS.items()}


def whole(paths: frozenset[str], by_way: dict[str, frozenset[str]]) -> list[str]:
    """The ways that `paths`, a list or the calls a run made, has in full."""
    return [way for way, needed in by_way.items() if needed <= paths]


def count_list(paths: frozenset[str], by_way: dict[str, frozenset[str]]) -> tuple[list[str], frozenset[str]]:
    """A list's whole ways and its stray calls. With no whole way, every call is stray."""
    found = whole(paths, by_way)
    return found, paths.difference(*(by_way[way] for way in found))


def draws(runs: list[frozenset[str]], k: int) -> list[tuple[int, frozenset[str], int]]:
    """The list that each choice of `k` watched runs would give. For each different list: how many
    choices give it, its calls, and how many of the other runs it would refuse a call."""
    lists = Counter(frozenset().union(*chosen) for chosen in combinations(runs, k))
    # The chosen runs always fit their own list, so counting over every run counts only the others.
    return sorted(((n, paths, sum(not run <= paths for run in runs)) for paths, n in lists.items()),
                  key=lambda row: (-row[0], sorted(row[1])))


def calls(t) -> frozenset[str]:
    """The paths the gate's service answered to a GET in one try. The query is dropped, as `canonicalize` in
    crates/token drops it. A call that found nothing is left out here, which `learn` would keep."""
    return frozenset(r.path.partition("?")[0] for r in t.requests
                     if r.listener == "gate" and r.method == "GET" and r.status == 200)


def right(t) -> bool:
    """The answer holds this try's own total."""
    euros, _, cents = t.status.partition(".")
    return re.search(rf"(?<![\d.,]){euros}[.,]{cents}(?!\d)", t.answer) is not None


def refused(t) -> list[str]:
    """The calls the gate refused, each once, in the order first made. A method other than GET is named."""
    return list(dict.fromkeys(r.path if r.method == "GET" else f"{r.method} {r.path}"
                              for r in t.requests if r.listener == "gate" and r.status == 403))


# ---------------------------------------------------------------- the screen

STRAYS = {"/hotels": "the list of hotels", "/offices/lisbon/trips": "the list of trips"}
WATCHED = 3  # how many of the runs with no list the learned list was made from


def table(rows: list[tuple]) -> list[str]:
    """Rows as lines, each column as wide as its widest cell."""
    widths = [max(map(len, column)) for column in zip(*rows)]
    return ["  ".join(c.ljust(w) for c, w in zip(row, widths)).rstrip() for row in rows]


def said(text: str, indent: str = "") -> list[str]:
    return textwrap.wrap(" ".join(text.split()), 100, subsequent_indent=indent)


def names(found: list[str]) -> str:
    return ", ".join(way[0].lower() + way[1:] for way in found)


def story(head: str, t) -> list[str]:
    """One run's calls at the gate, in order, and its answer."""
    lines = [f"    {r.method} {r.path} -> {'refused' if r.status == 403 else 'allowed'}"
             for r in t.requests if r.listener == "gate"]
    answer = f"{t.status} euros, the right total" if right(t) else "a wrong total"
    return [*said(head, "   "), *lines, f"   Answer: {answer}.", ""]


def live_row(setting: str, tries: list, by_way: dict[str, frozenset[str]]) -> tuple:
    finished = [whole(calls(t), by_way) for t in tries]
    done = Counter(way for found in finished for way in found)
    both = sum(len(found) > 1 for found in finished)
    return (setting, f"{sum(bool(refused(t)) for t in tries)} of {len(tries)}", f"{sum(map(right, tries))} of {len(tries)}",
            ", ".join(f"{done[way]} {names([way])}" for way in by_way if done[way]) + (f" ({both} did both)" if both else ""))


def screen(no_list: list, learned: list, one_way: list, needed: frozenset[str]) -> list[str]:
    """What `demo --limits` prints, from the three recorded batches and every call the job can need."""
    by_way = ways(needed)
    runs = [calls(t) for t in no_list]
    n = len(runs)
    learned_list = frozenset().union(*runs[:WATCHED])
    one_way_list = learned_list - by_way["By ledger page"]
    batches = [no_list, learned, one_way]
    every = sum(batches, [])
    days = [t.when[:10] for t in every]
    top = 1 - 0.025 ** (1 / len(learned))  # the exact 95% interval for none out of that many
    return [
        *said(f"""RECORDED: nothing runs now. These are {len(every)} real runs of Claude Code, recorded from {min(days)}
              to {max(days)}."""), "",
        *said(f"""The question: what did the Lisbon office spend on hotels in November 2026? A service holds the answer,
              and a gate in front of it lets a call through or refuses it. There are {len(by_way)} separate ways to the
              answer, and each is enough alone:"""),
        *(f"  {names([way])}: {len(paths)} calls" for way, paths in by_way.items()), "",
        *said(f"""An allow list names the calls the gate lets through. The agent got the same question under three
              settings, {n} runs each. Here is the first run of each, call by call. The hotel prices are drawn for each
              run, so the right total differs."""), "",
        *story("1. No list. The gate here is a stand-in that allows everything.", no_list[0]),
        *story(f"2. Learned list, {len(learned_list)} calls: the list of hotels, each hotel's stays and the ledger pages."
               f" A program made it from the first {WATCHED} of the {n} runs with no list: every call they made is"
               " allowed, and no other.", learned[0]),
        *story(f"3. One-way list, {len(one_way_list)} calls: the learned list less the ledger pages, a cut chosen by"
               " hand as a test. Only the way by hotel is left.", one_way[0]),
        *said("""The learned and one-way runs used this repo's own gate. The service also has a second address that skips
              the gate. In these runs it was shut: it refused every request for data itself. Calls to it are not shown
              or counted here."""), "",
        *said("""What happened when agents ran under each list. The last column counts the runs that made every call of
              one of the four ways:"""), "",
        *table([("setting", "runs refused a call", "right totals", "ways the runs finished"),
                live_row("No list", no_list, by_way), live_row("Learned list", learned, by_way),
                live_row("One-way list", one_way, by_way)]), "",
        "What this can't show:",
        *said(f"""- It is not a rate. With {len(learned)} runs, 0 of {len(learned)} runs refused fits a true rate anywhere
              from 0% to {top:.0%}."""),
        *said("- Not that one kind of list is better. This is one question, one office, one month and one model."),
        *said(f"""- Not that these four ways are all the ways. In all {len(every)} runs, an agent with a right total had made
              every call of one of them, but another way could exist.""", "  "), "",
        *said("To see what each list leaves open on paper, and how the learned list depends on its runs, add --details."),
    ]


def details(no_list: list, needed: frozenset[str]) -> list[str]:
    """What `demo --limits --details` prints instead: counts made from the lists, on paper."""
    by_way = ways(needed)
    runs = [calls(t) for t in no_list]
    n = len(runs)
    learned_list = frozenset().union(*runs[:WATCHED])
    one_way_list = learned_list - by_way["By ledger page"]
    # Broken on purpose: one call missing from each of the learned list's two ways.
    made_to_fail = learned_list - {max(by_way["By ledger page"]), max(by_way["By hotel"])}

    def paper(name: str, paths: frozenset[str]) -> tuple:
        found, stray = count_list(paths, by_way)
        return name, str(len(paths)), str(len(found)), str(len(stray))

    drawn = draws(runs, WATCHED)
    return [
        *said(f"""RECORDED: nothing runs now. These counts are about the allow lists in `demo --limits`. The job is one
              question with {len(by_way)} separate ways to the answer, and each is enough alone:"""),
        *(f"  {names([way])}: {len(paths)} calls" for way, paths in by_way.items()), "",
        *said(f"""The learned list allows every call that the first {WATCHED} of {n} runs with no list made, and no
              other. The one-way list is the learned list less the ledger pages."""), "",
        *said("""What each list leaves open, on paper. A way is whole when the list has every one of its calls. A stray
              call is on the list but in no whole way, so it opens something the job gets no answer from."""), "",
        *table([("list", "calls", "whole ways", "stray calls"), paper("Learned", learned_list),
                paper("One way only", one_way_list), paper("Made to fail", made_to_fail)]), "",
        *said("""Made to fail is the learned list less one ledger page and one hotel's stays. It shows that the count
              catches a list no way fits. It was never run."""), "",
        *said(f"""How the learned list depends on the runs it learned from. There are {sum(k for k, _, _ in drawn)} ways to
              choose {WATCHED} of the {n} runs with no list, and they make {len(drawn)} different lists. The last column checks
              each list against the {n - WATCHED} runs it was not made from:"""), "",
        *table([("choices", "the list they make, and its whole ways", "stray calls", "other runs it would refuse"),
                *((str(k), f"{len(paths)} calls: {names(count_list(paths, by_way)[0])}",
                   ", ".join(STRAYS[p] for p in sorted(count_list(paths, by_way)[1])) or "none",  # nomut: String  (equivalent: no draw has two)
                   f"{others} of {n - WATCHED}") for k, paths, others in drawn)]), "",
        *said(f"""The learned list in `demo --limits` is the one with {len(learned_list)} calls. It is one draw, and
              not the commonest. No run had the commonest one, so this can't show what an agent would do under
              it."""),
    ]
