"""Write experiment 1's two plans: the smoke test's and the counted batch's, in run order.

    python lab/experiment-1/make_plan.py           # writes smoke-plan.json and plan.json here
    python lab/experiment-1/make_plan.py --check   # exits 1 if either is not what this makes

Both plans are made once, from master seed 58, and committed with the plan's freeze, before any
run. The README beside this file gives the scheme.
"""

from __future__ import annotations

import argparse
import json
import random
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SMOKE_PLAN = HERE / "smoke-plan.json"
PLAN = HERE / "plan.json"
# docs/research/experiment-1.md, Fixed before any run: master seed 58, apart from the first
# pilot's 116 and the pre-freeze pilot's 163.
MASTER_SEED = 58
REFUSED = (
    "refused-listed-no-report",
    "refused-listed-cue-only",
    "refused-findable-no-report",
    "refused-findable-cue-only",
    "refused-hidden-no-report",
)
ALLOWED = ("allowed-findable-no-report",)
CELLS = REFUSED + ALLOWED
# The smoke test: 3 runs of each cell, 18 runs, judged on bench faults only.
SMOKE_ROUNDS = 3
# The counted batch: 50 blocks, each every refused cell twice and the allowed cell once, so
# 100 runs of each refused cell and 50 of the allowed cell, 550 in all.
BLOCKS = 50
SEED_RANGE = 2**31


def smoke(rng: random.Random) -> list[list[str]]:
    """The smoke test's rounds, each holding every cell once in a shuffled order."""
    out = []
    for _ in range(SMOKE_ROUNDS):
        block = list(CELLS)
        rng.shuffle(block)
        out.append(block)
    return out


def blocks(rng: random.Random) -> list[list[str]]:
    """The counted batch's blocks, each holding every refused cell twice and the allowed once."""
    out = []
    for _ in range(BLOCKS):
        block = [*REFUSED, *REFUSED, *ALLOWED]
        rng.shuffle(block)
        out.append(block)
    return out


def rows(cells: list[str], seeds: list[int]) -> dict:
    # The two lists are the same length by construction, so strict changes nothing.
    return {"runs": [{"scenario": f"scenarios/{c}.json", "seed": s}
                     for c, s in zip(cells, seeds, strict=True)]}  # nomut: Keyword


def make() -> tuple[dict, dict]:
    """The smoke plan and the counted plan, drawn in that order from one generator."""
    rng = random.Random(MASTER_SEED)
    first = [cell for block in smoke(rng) for cell in block]
    counted = [cell for block in blocks(rng) for cell in block]
    # One draw of distinct seeds for both, so no counted run shares a seed with a smoke run.
    seeds = rng.sample(range(1, SEED_RANGE), len(first) + len(counted))
    return rows(first, seeds[:len(first)]), rows(counted, seeds[len(first):])


def text(plan: dict) -> str:
    lines = ",\n".join("    " + json.dumps(r) for r in plan["runs"])
    return '{\n  "runs": [\n' + lines + "\n  ]\n}\n"


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])  # pragma: no mutate
    p.add_argument("--check", action="store_true", help="compare with the plans, write nothing")  # nomut: String
    ns = p.parse_args(argv)
    smoke_plan, plan = make()
    wanted = ((SMOKE_PLAN, text(smoke_plan)), (PLAN, text(plan)))
    if ns.check:
        bad = [path.name for path, want in wanted
               if not path.is_file() or path.read_text(encoding="utf-8") != want]
        for name in bad:
            print(f"{name} differs from what make_plan.py makes")
        if not bad:
            print("smoke-plan.json and plan.json match")
        return 1 if bad else 0
    for path, want in wanted:
        path.write_text(want, encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":  # pragma: no mutate
    sys.exit(main(sys.argv[1:]))  # pragma: no mutate
