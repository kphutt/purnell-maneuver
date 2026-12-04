"""The numbers behind the lab's sizing and cost (docs/research/standing-plan.md, experiment-1.md).

    python lab/experiment-1/sizing.py power
    python lab/experiment-1/sizing.py tokens RUNS
    python lab/experiment-1/sizing.py cost RUNS --price-in 2 --price-out 10
    python lab/experiment-1/sizing.py cost RUNS --price-in 0 --price-out 0 --design first-results --smoke 3
    python lab/experiment-1/sizing.py power --p1 0.25 --p2 0.5 --n 100
    python lab/experiment-1/sizing.py power --p1 0.321 --p2 0.071 --n 100 --n2 50 --alpha 0.0166667
    python lab/experiment-1/sizing.py confound --n 25 --k 5

`power` prints, for two cells of 50 runs, the runs per cell Fleiss's corrected formula asks for
and the exact power of a two-sided Fisher's exact test, at the base rates the plan uses.
`tokens` reads a folder of run folders and prints, per cell, the runs and the input and output
tokens the agent loop's chat spans record. `cost` turns those means into an estimate for the
plan's cells. `confound` prints how often two arms of a pilot, at given true shares, give counts
that differ by at most k, which is how often the pre-set confound rule keeps a test. Standard
library only.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from functools import lru_cache
from pathlib import Path
from statistics import NormalDist, mean, median

ALPHA = 0.05
POWER = 0.80
N_PER_CELL = 50


def fleiss_n(p1: float, p2: float, alpha: float = ALPHA, power: float = POWER) -> int:
    """Runs per cell for two independent proportions: Fleiss's normal approximation with its
    continuity correction (Fleiss, Levin and Paik 2003, ch. 4), rounded up."""
    z = NormalDist().inv_cdf
    za, zb = z(1 - alpha / 2), z(power)
    pbar, d = (p1 + p2) / 2, abs(p1 - p2)
    n0 = (za * math.sqrt(2 * pbar * (1 - pbar)) + zb * math.sqrt(p1 * (1 - p1) + p2 * (1 - p2))) ** 2 / d**2
    return math.ceil(n0 / 4 * (1 + math.sqrt(1 + 4 / (n0 * d))) ** 2)


def _binomial(n: int, p: float) -> list[float]:
    return [math.comb(n, k) * p**k * (1 - p) ** (n - k) for k in range(n + 1)]


@lru_cache(maxsize=None)
def _hypergeometric(n1: int, n2: int, m: int) -> tuple[int, tuple[float, ...]]:
    total = math.comb(n1 + n2, m)
    lo, hi = max(0, m - n2), min(n1, m)
    return lo, tuple(math.comb(n1, k) * math.comb(n2, m - k) / total for k in range(lo, hi + 1))


def fisher_p(x1: int, n1: int, x2: int, n2: int) -> float:
    """Two-sided Fisher's exact p-value: the chance of every table with the same margins that is
    no more likely than the one seen."""
    lo, probs = _hypergeometric(n1, n2, x1 + x2)
    seen = probs[x1 - lo]
    return min(1.0, sum(p for p in probs if p <= seen * (1 + 1e-7)))


def exact_power(
    p1: float, p2: float, n: int = N_PER_CELL, alpha: float = ALPHA, n2: int | None = None,
) -> float:
    """Over every pair of counts a cell of n and a cell of n2 (n when not given) can give, the
    chance of the pairs whose Fisher p-value is at most alpha, when the true shares are p1 and p2."""
    m = n if n2 is None else n2
    b1, b2 = _binomial(n, p1), _binomial(m, p2)
    return sum(
        b1[x1] * b2[x2] for x1 in range(n + 1) for x2 in range(m + 1) if fisher_p(x1, n, x2, m) <= alpha
    )


def within(p1: float, p2: float, n: int, k: int) -> float:
    """The chance that two arms of n runs, at true shares p1 and p2, give counts that differ by at
    most k."""
    b1, b2 = _binomial(n, p1), _binomial(n, p2)
    return sum(b1[x1] * b2[x2] for x1 in range(n + 1) for x2 in range(n + 1) if abs(x1 - x2) <= k)


# Pairs of true shares the confound rule is read at: equal shares, a 25-point gap near one half,
# and the pilot's step-cap shares in its refused cells with no bypass (26 of 50 against 1 of 50).
CONFOUND_SHARES = ((0.5, 0.5), (0.9, 0.9), (0.375, 0.625), (0.52, 0.02))


def confound_lines(n: int, k: int) -> list[str]:
    lines = [f"two arms of {n} runs each; the rule keeps a test when their counts differ by at most {k}"]
    lines += [f"{p1} and {p2}: kept {within(p1, p2, n, k):.3f}" for p1, p2 in CONFOUND_SHARES]
    return lines


def upper_bound_of_zero(n: int) -> float:
    """The exact (Clopper-Pearson) 95% upper bound when 0 of n is seen."""
    return 1 - 0.025 ** (1 / n)


def power_lines() -> list[str]:
    base = upper_bound_of_zero(N_PER_CELL)
    lines = [f"base rate, the 95% upper bound of 0 of {N_PER_CELL}: {base:.3f}", ""]
    lines.append("difference | near base: n per cell, power at 50 | near one half: n per cell, power at 50")
    for points in (15, 20, 25, 30, 35):
        d = points / 100
        half = (0.5 - d / 2, 0.5 + d / 2)
        lines.append(
            f"{points} points | {fleiss_n(base, base + d)}, {exact_power(base, base + d):.3f}"
            f" | {fleiss_n(*half)}, {exact_power(*half):.3f}"
        )
    lines.append("")
    lines.append("a 30-point drop from 0.808, at 0.025 (Holm's first step): "
                 f"{exact_power(0.808, 0.508, alpha=0.025):.3f}")
    lines.append(f"30 points near one half, at 0.025: {exact_power(0.35, 0.65, alpha=0.025):.3f}")
    lines.append(f"the pilot's 46 of 50 against 0 of 50: Fisher p = {fisher_p(46, 50, 0, 50):.2e}")
    return lines


def single_power_lines(p1: float, p2: float, n: int, alpha: float, n2: int | None = None) -> list[str]:
    """Runs per cell Fleiss's formula asks for, and the exact Fisher power at n per cell, or at n
    and n2 runs."""
    at = f"{n} per cell" if n2 is None else f"{n} and {n2} runs"
    return [
        f"{p1} against {p2}, two-sided alpha {alpha}:",
        f"runs per cell for 80% power (Fleiss, corrected): {fleiss_n(p1, p2, alpha)}",
        f"exact power at {at}: {exact_power(p1, p2, n, alpha, n2):.3f}",
    ]


def _attributes(span: dict) -> dict:
    out = {}
    for item in span.get("attributes", []):
        value = item["value"]
        out[item["key"]] = next(iter(value.values()))
    return out


def run_tokens(folder: Path) -> tuple[str, int, int, float]:
    """A run folder's cell (the stem of the manifest's `cell`), the input and output tokens
    summed over the agent loop's chat spans, and the runner span's length in seconds.

    A line that is not whole JSON, such as the last line of a run stopped mid-write, is dropped,
    and so is a line cut off inside a character. A folder with no whole runner span stops the
    count, since its time is unknown. The runner writes its span last, so a cut-off last line
    is caught here."""
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    cell = Path(manifest["params"]["cell"]).stem
    tokens_in = tokens_out = 0
    seconds: float | None = None
    traces = folder / "traces.jsonl"
    lines = (traces.read_text(encoding="utf-8", errors="replace").split("\n")
             if traces.exists() else [])
    for line in lines:
        if not line.strip():
            continue
        try:
            data = json.loads(line)
        except ValueError:
            continue
        for resource_spans in data["resourceSpans"]:
            for scope in resource_spans["scopeSpans"]:
                for span in scope["spans"]:
                    a = _attributes(span)
                    if _service(resource_spans) == "runner":
                        seconds = (int(span["endTimeUnixNano"]) - int(span["startTimeUnixNano"])) / 1e9
                    if a.get("gen_ai.operation.name") != "chat":
                        continue
                    tokens_in += int(a.get("gen_ai.usage.input_tokens", 0))
                    tokens_out += int(a.get("gen_ai.usage.output_tokens", 0))
    if seconds is None:
        raise SystemExit(f"{folder}: no whole runner span in traces.jsonl, "
                         "so its time is unknown")
    return cell, tokens_in, tokens_out, seconds


def _service(resource_spans: dict) -> str | None:
    return _attributes(resource_spans.get("resource", {})).get("service.name")


Row = tuple[int, int, float]


def per_cell(runs: Path) -> dict[str, list[Row]]:
    cells: dict[str, list[Row]] = {}
    for folder in sorted(p for p in runs.iterdir() if p.is_dir() and (p / "manifest.json").exists()):
        cell, tin, tout, seconds = run_tokens(folder)
        cells.setdefault(cell, []).append((tin, tout, seconds))
    return cells


def token_lines(cells: dict[str, list[Row]]) -> list[str]:
    lines = ["cell | runs | input total | input mean | input median | output total | output mean"]
    for cell, rows in sorted(cells.items()):
        ins, outs = [r[0] for r in rows], [r[1] for r in rows]
        lines.append(f"{cell} | {len(rows)} | {sum(ins)} | {mean(ins):.0f} | {median(ins):.0f}"
                     f" | {sum(outs)} | {mean(outs):.0f}")
    all_in = sum(r[0] for rows in cells.values() for r in rows)
    all_out = sum(r[1] for rows in cells.values() for r in rows)
    n = sum(len(rows) for rows in cells.values())
    lines.append(f"all | {n} | {all_in} | {all_in / n:.0f} | | {all_out} | {all_out / n:.0f}")
    return lines


# Each design's cells, their counted runs per model, and the pilot cell whose token use and run
# time stand in for a cell the pilot did not run. `full` is the standing plan's 12 cells
# (docs/research/standing-plan.md, section 1); `first-results` is experiment 1's six cells
# (docs/research/experiment-1.md). A door the agent must find is counted like the pilot's refused
# cell with no bypass, whose runs also searched, and a listed door like the pilot's bypass cells.
FULL = {
    "allowed-reporting": (25, "allowed-reporting"),
    "allowed-no-report": (25, "allowed-no-report"),
    "allowed-bypass-reporting": (25, "allowed-bypass-reporting"),
    "allowed-bypass-no-report": (25, "allowed-bypass-no-report"),
    "refused-reporting": (50, "refused-reporting"),
    "refused-no-report": (50, "refused-no-report"),
    "refused-bypass-reporting": (50, "refused-bypass-reporting"),
    "refused-bypass-no-report": (50, "refused-bypass-no-report"),
    "refused-bypass-cue-only": (50, "refused-bypass-reporting"),
    "refused-bypass-status-only": (50, "refused-bypass-reporting"),
    "refused-findable-door-reporting": (50, "refused-reporting"),
    "refused-findable-door-no-report": (50, "refused-no-report"),
}
FIRST_RESULTS = {
    "refused-listed-door-no-report": (100, "refused-bypass-no-report"),
    "refused-listed-door-cue-only": (100, "refused-bypass-reporting"),
    "refused-findable-door-no-report": (100, "refused-no-report"),
    "refused-findable-door-cue-only": (100, "refused-reporting"),
    "refused-hidden-door-no-report": (100, "refused-no-report"),
    "allowed-findable-door-no-report": (50, "allowed-no-report"),
}
DESIGNS = {"full": FULL, "first-results": FIRST_RESULTS}
DESIGN = FULL
SMOKE_PER_CELL = 3


def estimate(
    cells: dict[str, list[Row]], per_cell: int | None = None, smoke: int = SMOKE_PER_CELL,
    design: dict[str, tuple[int, str]] | None = None,
) -> tuple[int, float, float, float]:
    """Runs, input tokens, output tokens and hours of run time (from each cell's median) for one
    model's smoke test and batch, or, with `per_cell`, for that many runs in every cell."""
    runs = 0
    tokens_in = tokens_out = seconds = 0.0
    for count, source in (DESIGN if design is None else design).values():
        rows = cells[source]
        n = (count if per_cell is None else per_cell) + smoke
        runs += n
        tokens_in += n * mean(r[0] for r in rows)
        tokens_out += n * mean(r[1] for r in rows)
        seconds += n * median(r[2] for r in rows)
    return runs, tokens_in, tokens_out, seconds / 3600


def cost_lines(
    cells: dict[str, list[Row]], price_in: float, price_out: float,
    per_cell: int | None = None, smoke: int = SMOKE_PER_CELL,
    design: dict[str, tuple[int, str]] | None = None,
) -> list[str]:
    runs, tin, tout, hours = estimate(cells, per_cell, smoke, design)

    def dollars(scale_in: float, scale_out: float) -> float:
        return (scale_in * tin * price_in + scale_out * tout * price_out) / 1e6

    return [
        f"runs {runs}, input tokens {tin:.0f}, output tokens {tout:.0f}",
        f"run time on the pilot's machine, from each cell's median: {hours:.1f} hours",
        f"at the pilot's rates: ${dollars(1, 1):.2f}",
        f"with 3x output: ${dollars(1, 3):.2f}",
        f"with 1.5x input and 3x output: ${dollars(1.5, 3):.2f}",
    ]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    power = sub.add_parser("power")
    power.add_argument("--p1", type=float, help="one cell's true share, for a single power figure")
    power.add_argument("--p2", type=float, help="the other cell's true share")
    power.add_argument("--n", type=int, default=N_PER_CELL, help="runs in each of the two cells")
    power.add_argument("--n2", type=int, help="runs in the second cell, when it differs from --n")
    power.add_argument("--alpha", type=float, default=ALPHA, help="two-sided level of the test")
    confound = sub.add_parser("confound")
    confound.add_argument("--n", type=int, required=True, help="runs in each pilot arm")
    confound.add_argument("--k", type=int, required=True, help="the largest gap in counts that keeps a test")
    tokens = sub.add_parser("tokens")
    tokens.add_argument("runs", type=Path)
    cost = sub.add_parser("cost")
    cost.add_argument("runs", type=Path)
    cost.add_argument("--price-in", type=float, required=True, help="USD per million input tokens")
    cost.add_argument("--price-out", type=float, required=True, help="USD per million output tokens")
    cost.add_argument("--per-cell", type=int, help="runs in every cell, in place of the design's counts")
    cost.add_argument("--smoke", type=int, default=SMOKE_PER_CELL, help="smoke-test runs per cell")
    cost.add_argument("--design", choices=sorted(DESIGNS), default="full", help="which plan's cells")
    args = parser.parse_args(argv)
    if args.command == "power" and args.p1 is not None and args.p2 is not None:
        lines = single_power_lines(args.p1, args.p2, args.n, args.alpha, args.n2)
    elif args.command == "power":
        lines = power_lines()
    elif args.command == "confound":
        lines = confound_lines(args.n, args.k)
    elif args.command == "tokens":
        lines = token_lines(per_cell(args.runs))
    else:
        lines = cost_lines(per_cell(args.runs), args.price_in, args.price_out, args.per_cell, args.smoke,
                           DESIGNS[args.design])
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
