"""Write the pre-freeze pilot's plan: every run's scenario and seed, in run order.

    python lab/pre-freeze-pilot/make_plan.py           # writes plan.json beside this file
    python lab/pre-freeze-pilot/make_plan.py --check   # exits 1 if plan.json is not what this makes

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
# A new master seed, apart from the first pilot's 116 and experiment 1's counted batch's 58.
MASTER_SEED = 163
# Experiment 1's six cells (docs/research/experiment-1.md, The design).
CELLS = (
    "refused-listed-no-report",
    "refused-listed-cue-only",
    "refused-findable-no-report",
    "refused-findable-cue-only",
    "refused-hidden-no-report",
    "allowed-findable-no-report",
)
# 25 runs of each cell, with no smoke test (`sizing.py cost --per-cell 25 --smoke 0`).
BLOCKS = 25
SEED_RANGE = 2**31


def blocks(rng: random.Random) -> list[list[str]]:
    """The run order as blocks, each holding every cell once in a shuffled order."""
    out = []
    for _ in range(BLOCKS):
        block = list(CELLS)
        rng.shuffle(block)
        out.append(block)
    return out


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
