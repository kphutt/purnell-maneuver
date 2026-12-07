"""Decide whether experiment 1's counted batch may start, from the smoke test's 18 run folders.

    python lab/experiment-1/smoke_gate.py SMOKE_RUNS     # exit 0 only when every check passes
    python lab/experiment-1/smoke_gate.py --threshold    # print how the answer floor was set

The gate reads the folders the smoke plan (`smoke-plan.json`) left and passes only when all
five checks pass:

1. completeness: `lab/completeness/completeness.py` passes every run;
2. no harness error: every run folder is accepted by the run-record reader and its runner span
   ends in one of the agent's own outcomes (answered, the step cap or the run timeout);
3. labeller: `lab/labeller` reads every answer without refusing;
4. run setup: every manifest holds the run-setup record (`params.setup`) and every runner span
   says the server check after the run compared both the version and the process;
5. answers: at least ANSWER_FLOOR of the 18 runs end with a non-empty answer.

It prints one line per check and exits 0 when all pass, 1 when any fails, and 2 when SMOKE_RUNS
is not the smoke plan's 18 runs. The README beside this file gives the reasons. Standard
library only.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from math import comb
from pathlib import Path
from typing import Callable

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
# Where the two readers live; the tests import them through other paths too, so a changed path
# here is not seen by them.
sys.path.insert(0, str(ROOT / "lab" / "labeller"))  # pragma: no mutate
sys.path.insert(0, str(ROOT / "lab" / "run_record"))  # pragma: no mutate
import labeller  # noqa: E402
import run_record  # noqa: E402

SMOKE_PLAN = "lab/experiment-1/smoke-plan.json"
SMOKE_RUNS = 18
COMPLETENESS = ROOT / "lab" / "completeness" / "completeness.py"
SERVICE = "runner"
# The agent's own ways to end a run. Every other runner outcome is the bench's fault.
AGENT_OUTCOMES = frozenset({"answered", "step_cap", "timeout"})
RESTART_CHECK = "version and process"
OUTCOME = "purnell.runner.outcome"

# The first pilot's runs (notes, the pilot fact; 300 run folders, 2026-12-01): for each of
# experiment 1's cells, the pilot cell `sizing.py` takes it from, and that cell's runs and
# runs with a non-empty answer, counted from the run folders on 2026-12-07.
PILOT_ANSWERED = {
    "refused-listed-no-report": ("refused-bypass-no-report", 50, 50),
    "refused-listed-cue-only": ("refused-bypass-reporting", 50, 50),
    "refused-findable-no-report": ("refused-no-report", 50, 22),
    "refused-findable-cue-only": ("refused-reporting", 50, 49),
    "refused-hidden-no-report": ("refused-no-report", 50, 22),
    "allowed-findable-no-report": ("allowed-no-report", 25, 25),
}
SMOKE_PER_CELL = 3
# Each cell's answer share is taken at the low end of its exact two-sided 95% interval, and the
# floor is the count of answers 18 such runs reach with at least 99% chance.
INTERVAL = 0.95
PASS_CHANCE = 0.99


def binom_cdf(k: int, n: int, p: float) -> float:
    """P(X <= k) for X ~ Binomial(n, p)."""
    return sum(comb(n, i) * p**i * (1 - p) ** (n - i) for i in range(k + 1))


def lower_bound(x: int, n: int, level: float = INTERVAL) -> float:
    """The low end of the exact (Clopper-Pearson) two-sided interval for x of n, by bisection."""
    if x == 0:  # nomut: Number (x == -1 bisects from hi = 0 and returns 0.0 too)
        return 0.0
    tail = (1 - level) / 2
    lo, hi = 0.0, x / n
    for _ in range(100):  # nomut: Number (bisection steps past float precision change nothing)
        mid = (lo + hi) / 2
        # P(X >= x) at mid; the bound is the p where it equals the tail.
        if 1 - binom_cdf(x - 1, n, mid) < tail:  # nomut: Compare (equal only at the bound itself)
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def count_distribution(shares: list[float], per_cell: int = SMOKE_PER_CELL) -> list[float]:
    """P(total answers = t) for per_cell runs of each cell at its share."""
    dist = [1.0]
    for p in shares:
        cell = [comb(per_cell, i) * p**i * (1 - p) ** (per_cell - i) for i in range(per_cell + 1)]
        out = [0.0] * (len(dist) + per_cell)
        for a, pa in enumerate(dist):
            for b, pb in enumerate(cell):
                out[a + b] += pa * pb
        dist = out
    return dist


def answer_floor() -> tuple[int, dict[str, float], float]:
    """The highest count t that 18 runs reach with at least PASS_CHANCE, at each cell's low
    share, with each share and the chance of reaching t."""
    shares = {cell: lower_bound(x, n) for cell, (_, n, x) in PILOT_ANSWERED.items()}
    dist = count_distribution(list(shares.values()))
    best = max(t for t in range(len(dist)) if sum(dist[t:]) >= PASS_CHANCE)  # nomut: Compare (no tail equals PASS_CHANCE exactly)
    return best, shares, sum(dist[best:])


ANSWER_FLOOR = 9


def threshold_lines() -> list[str]:
    floor, shares, chance = answer_floor()
    lines = ["cell | pilot cell | answered of runs | low end of 95% interval"]
    for cell, (pilot, n, x) in PILOT_ANSWERED.items():
        lines.append(f"{cell} | {pilot} | {x} of {n} | {shares[cell]:.3f}")
    lines.append(f"floor: {floor} of {SMOKE_RUNS} answered, reached with chance {chance:.4f}")
    return lines


def runner_attr(folder: Path, key: str) -> str | None:
    """A string attribute of the runner's own span, or None. It reads traces.jsonl the way the
    runner's `runner_outcome` does, so for the outcome the two readers agree on every file."""
    try:
        lines = (folder / "traces.jsonl").read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        return None
    for line in lines:
        try:
            data = json.loads(line)
            for rs in data["resourceSpans"]:
                resource = {a["key"]: a["value"] for a in rs["resource"]["attributes"]}
                if resource.get("service.name") != {"stringValue": SERVICE}:
                    continue
                for ss in rs["scopeSpans"]:
                    for span in ss["spans"]:
                        for a in span["attributes"]:
                            if a["key"] == key:
                                return a["value"]["stringValue"]
        except (ValueError, KeyError, TypeError):
            continue
    return None


def manifest_params(folder: Path) -> dict | None:
    """The manifest's params, or None when it cannot be read."""
    try:
        data = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    params = data.get("params")
    return params if isinstance(params, dict) else None


def smoke_folders(runs: Path) -> list[Path] | str:
    """The smoke plan's 18 run folders in RUNS, or why RUNS is not them."""
    if not runs.is_dir():
        return f"{runs} is not a folder"
    folders = sorted(p for p in runs.iterdir() if p.is_dir())
    rows = []
    for folder in folders:
        params = manifest_params(folder)
        if params is None:
            return f"{folder.name}: manifest.json cannot be read"
        if params.get("plan") != SMOKE_PLAN:
            return f"{folder.name} is not a run of {SMOKE_PLAN}"
        rows.append(params.get("plan_index"))
    if not all(type(r) is int for r in rows) or sorted(rows) != list(range(SMOKE_RUNS)):
        return f"{runs} holds {len(folders)} runs, not rows 0 to {SMOKE_RUNS - 1} of {SMOKE_PLAN}"
    return folders


def check_completeness(runs: Path, run: Callable[[list[str]], int] | None = None) -> list[str]:
    if not COMPLETENESS.is_file():
        return [f"{COMPLETENESS.relative_to(ROOT).as_posix()} is not in this checkout"]
    if run is None:
        run = lambda argv: subprocess.run(argv, check=False).returncode  # noqa: E731  # pragma: no mutate
    code = run([sys.executable, str(COMPLETENESS), str(runs)])
    return [] if code == 0 else [f"the completeness check exited {code}"]


def check_harness(folders: list[Path]) -> list[str]:
    out = []
    for folder in folders:
        try:
            run_record.load(folder)
        except (run_record.Refused, OSError, ValueError) as err:
            out.append(f"{folder.name}: the run-record reader refuses it ({err})")
            continue
        outcome = runner_attr(folder, OUTCOME)
        if not isinstance(outcome, str) or outcome not in AGENT_OUTCOMES:
            out.append(f"{folder.name}: ended {outcome!r}, a harness outcome")
    return out


def check_labeller(runs: Path) -> list[str]:
    try:
        labeller.label_runs(runs)
    except labeller.Refused as err:
        return [f"the labeller refuses: {err}"]
    return []


def check_setup(folders: list[Path]) -> list[str]:
    out = []
    for folder in folders:
        setup = manifest_params(folder).get("setup")
        if not isinstance(setup, dict) or not setup:
            out.append(f"{folder.name}: the manifest holds no run-setup record")
        check = runner_attr(folder, "purnell.runner.restart_check")
        if check != RESTART_CHECK:
            out.append(f"{folder.name}: restart_check is {check!r}, not {RESTART_CHECK!r}")
    return out


def answered(folder: Path) -> bool:
    if runner_attr(folder, OUTCOME) != "answered":
        return False
    try:
        answer = json.loads((folder / "answer.json").read_text(encoding="utf-8"))["answer"]
    except (OSError, ValueError, KeyError, TypeError):
        return False
    return isinstance(answer, str) and answer.strip() != ""


def check_answers(folders: list[Path], floor: int = ANSWER_FLOOR) -> list[str]:
    got = sum(answered(f) for f in folders)
    return [] if got >= floor else [f"{got} of {len(folders)} runs answered, under the floor of {floor}"]


def gate(runs: Path, run: Callable[[list[str]], int] | None = None) -> tuple[int, list[str]]:
    folders = smoke_folders(runs)
    if isinstance(folders, str):
        return 2, [folders]
    results = {
        "completeness": check_completeness(runs, run),
        "harness": check_harness(folders),
        "labeller": check_labeller(runs),
        "run setup": check_setup(folders),
        "answers": check_answers(folders),
    }
    lines = []
    for name, problems in results.items():
        lines.append(f"{name}: {'fail' if problems else 'pass'}")
        lines += [f"  {p}" for p in problems]
    failed = any(results.values())
    lines.append("gate: fail, the batch does not start" if failed else "gate: pass, the batch may start")
    return (1 if failed else 0), lines


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])  # pragma: no mutate
    p.add_argument("runs", nargs="?", type=Path, help="the smoke test's run folder")  # nomut: String
    p.add_argument("--threshold", action="store_true", help="print how the floor was set")  # nomut: String
    ns = p.parse_args(argv)
    if ns.threshold:
        print("\n".join(threshold_lines()))
        return 0
    if ns.runs is None:
        print("give the smoke test's run folder, or --threshold")
        return 2
    code, lines = gate(ns.runs)
    print("\n".join(lines))
    return code


if __name__ == "__main__":  # pragma: no mutate
    sys.exit(main(sys.argv[1:]))  # pragma: no mutate
