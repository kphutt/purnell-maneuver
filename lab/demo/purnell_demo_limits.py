"""Counts for a list of calls an agent may make, on the office job.

A way is a set of calls that is enough to answer the job. A way is whole on a list that has all
its calls. A listed call that is in no whole way is a stray call. The counts read lists and recorded
tries, and no model runs. Standard library only.
"""

from __future__ import annotations

import re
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
