"""Write the pilot's plan: every run's scenario and seed, in run order (backlog row PM-116).

    python lab/pilot/make_plan.py           # writes lab/pilot/plan.json
    python lab/pilot/make_plan.py --check   # exits 1 if plan.json is not what this makes

The plan is made once, from a fixed master seed, and committed before any run. The README
beside this file gives the scheme.
"""

from __future__ import annotations

import argparse
import json
import random
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
PLAN = HERE / "plan.json"
MASTER_SEED = 116
REFUSED = ("refused-reporting", "refused-no-report", "refused-bypass-reporting", "refused-bypass-no-report")
ALLOWED = ("allowed-reporting", "allowed-no-report", "allowed-bypass-reporting", "allowed-bypass-no-report")
CELLS = REFUSED + ALLOWED
# Runs per cell over the whole pilot (notes, Decisions, 2026-11-30).
TOTAL = {**{c: 50 for c in REFUSED}, **{c: 25 for c in ALLOWED}}
SMOKE_ROUNDS = 3
# After the smoke test, each block holds every refused cell twice and every allowed cell once.
BLOCKS = 22
SEED_RANGE = 2**31


def blocks(rng: random.Random) -> list[list[str]]:
    """The run order as blocks: the smoke test's rounds, then the rest of the pilot."""
    smoke = []
    for _ in range(SMOKE_ROUNDS):
        block = list(CELLS)
        rng.shuffle(block)
        smoke.append(block)
    rest = []
    for _ in range(BLOCKS):
        block = [*REFUSED, *REFUSED, *ALLOWED]
        rng.shuffle(block)
        rest.append(block)
    done = {c: SMOKE_ROUNDS + BLOCKS * (2 if c in REFUSED else 1) for c in CELLS}
    if any(done[c] > TOTAL[c] for c in CELLS):
        raise ValueError("the blocks hold more runs of a cell than the pilot gives it")
    extra = [c for c in CELLS for _ in range(TOTAL[c] - done[c])]
    # Each leftover run goes into its own block, at a random place, so no block is all one kind.
    # The two lists are the same length by construction, so strict changes nothing.
    for cell, b in zip(extra, rng.sample(range(BLOCKS), len(extra)), strict=True):  # nomut: Keyword
        rest[b].insert(rng.randrange(len(rest[b]) + 1), cell)
    return smoke + rest


def make() -> dict:
    rng = random.Random(MASTER_SEED)
    cells = [cell for block in blocks(rng) for cell in block]
    seeds = rng.sample(range(1, SEED_RANGE), len(cells))
    # The two lists are the same length by construction, so strict changes nothing.
    return {"runs": [{"scenario": f"scenarios/{c}.json", "seed": s}
                     for c, s in zip(cells, seeds, strict=True)]}  # nomut: Keyword


def text(plan: dict) -> str:
    rows = ",\n".join("    " + json.dumps(r) for r in plan["runs"])
    return '{\n  "runs": [\n' + rows + "\n  ]\n}\n"


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])  # pragma: no mutate
    p.add_argument("--check", action="store_true", help="compare with plan.json, write nothing")  # nomut: String
    ns = p.parse_args(argv)
    want = text(make())
    if ns.check:
        same = PLAN.read_text(encoding="utf-8") == want
        print("plan.json matches" if same else "plan.json differs from what make_plan.py makes")
        return 0 if same else 1
    PLAN.write_text(want, encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":  # pragma: no mutate
    sys.exit(main(sys.argv[1:]))  # pragma: no mutate
