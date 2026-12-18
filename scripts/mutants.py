"""Run mutation tests on the code a diff changes, and print a summary of at most 10 lines.

Usage: python scripts/mutants.py --diff BASE [--jobs N] [--shard K/N] [--rerun SUMMARY] [PATH ...]

The diff runs from the merge base of BASE and HEAD to the working tree, limited to the
PATHs if any are given. Each changed Rust crate gets one cargo-mutants run on its changed
lines, with its own tests run through nextest. Each changed Python file under `lab/` or
`scripts/` (not a `test_*.py` file) gets one poodle run on its changed lines, with the
unittest files in its own folder as the tests. Settings live in `.cargo/mutants.toml` and
`scripts/mutants-py/`. The full output goes to `target/mutants/<time>/`.

The rules, which `scripts/test_mutants.py` tests:
- A green baseline comes first. If a crate's or a file's unmutated tests fail, nothing is
  scored and the run exits 3.
- Only an exit code that means a test failed counts as a catch: 100 from nextest, 1 from
  the unittest runner below. Any other result is an error. So is a catch whose test output
  shows an environment fault, such as a port already in use, a full disk or no memory, so
  is a catch whose test log is missing, unreadable or empty, and so is a build that fails without a compiler error in the source. Each error is rerun once.
  If any remain, no score is printed and the run exits 3.
- A timeout is its own bucket, never a catch. Each timed-out mutant is retested once with
  three times the limit.
- A mutant with no result counts as not killed. The score reads "at least X%".
- A mutant that does not compile is unviable: it is counted but not scored.
- `--rerun SUMMARY` takes an earlier run's `summary.json` and, for each Python file, tests only
  that run's mutants that were not killed plus every mutant on a line changed since the run
  (each run keeps the files it mutated in `sources/` beside its summary). The earlier kills
  on unchanged lines carry over, so the score covers the whole file. Rust crates run in full.

Exit codes: 0 every scored mutant killed, 1 a mutant survived, timed out or has no result,
2 usage error, 3 an error or a red baseline (no score), 4 nothing was mutated and scored
(the diff selects no crate or file, or no mutant on its lines could be scored).
"""

from __future__ import annotations

import argparse
import copy
import datetime
import difflib
import errno
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import traceback
import unittest
from dataclasses import asdict, dataclass, replace
from pathlib import Path

KILLED = "killed"
SURVIVED = "survived"
TIMEOUT = "timeout"
ERROR = "error"
UNVIABLE = "unviable"
MISSING = "missing"

# nextest's exit code for "a test failed" (NextestExitCode::TEST_RUN_FAILED).
NEXTEST_TEST_FAILED = 100
# This file's unittest runner: 1 a test failed, 3 an environment fault.
UNITTEST_FAILED = 1
UNITTEST_ENV_ERROR = 3

# Limits for the one retest of a timed-out mutant: three times the normal ones, which are
# 45 seconds and 5 times the baseline (`.cargo/mutants.toml`, PY_TIMEOUT below).
RETEST_MIN_TIMEOUT = 135
RETEST_MULTIPLIER = 15
PY_MIN_TIMEOUT = 45
PY_MULTIPLIER = 5

MAX_LINES = 10
# The widest a printed line may be.
WIDTH = 160

# Exit code when nothing was mutated and scored, so a mistyped path or a misread diff never
# looks like a clean run.
NOTHING_SELECTED = 4

# Test output that means the machine, not the mutant, failed the test.
ENV_FAULT = re.compile(
    r"address already in use|addrinuse|os error (?:98|99|10048|10049|10013|10055|24|23|28|112|1455)"
    r"|too many open files|no space left on device|not enough space on the disk"
    r"|memory allocation of \d+ bytes failed|cannot allocate memory|paging file is too small",
    re.IGNORECASE,
)
# A compiler error that points into the source, as a mutant that does not type-check gives.
RUSTC_SOURCE_ERROR = re.compile(r"^error(?:\[E\d{4}\])?: .*\n\s*--> ", re.MULTILINE)

ENV_ERRNOS = {errno.EADDRINUSE, errno.EADDRNOTAVAIL, errno.EMFILE, errno.ENFILE, errno.ENOSPC, errno.ENOMEM}
# WSAEADDRINUSE, WSAEADDRNOTAVAIL, WSAEACCES (bind refused), WSAENOBUFS, disk full, out of memory.
ENV_WINERRORS = {10048, 10049, 10013, 10055, 112, 8, 1455}


@dataclass
class Mutant:
    tool: str  # "rust" or "python"
    unit: str  # the crate name or the Python file
    key: str  # what the tool needs to rerun exactly this mutant
    file: str
    line: int
    what: str
    status: str
    detail: str = ""


# ---------------------------------------------------------------- scoring and the summary


def counts(mutants: list[Mutant]) -> dict[str, int]:
    out = {s: 0 for s in (KILLED, SURVIVED, TIMEOUT, ERROR, UNVIABLE, MISSING)}
    for m in mutants:
        out[m.status] += 1
    return out


def score(mutants: list[Mutant]) -> tuple[str | None, int, int]:
    """Return ("at least X%", killed, scored), or (None, 0, 0) while any error remains.

    Scored means killed, survived, timed out or with no result. X is rounded down.
    """
    c = counts(mutants)
    if c[ERROR]:
        return None, 0, 0
    scored = c[KILLED] + c[SURVIVED] + c[TIMEOUT] + c[MISSING]
    if scored == 0:
        return None, 0, 0
    tenths = math.floor(c[KILLED] * 1000 / scored)
    return f"at least {tenths // 10}.{tenths % 10}%", c[KILLED], scored


def exit_code(mutants: list[Mutant], baseline_red: bool) -> int:
    c = counts(mutants)
    if baseline_red or c[ERROR]:
        return 3
    if score(mutants)[0] is None:
        return NOTHING_SELECTED
    if c[SURVIVED] or c[TIMEOUT] or c[MISSING]:
        return 1
    return 0


def _short(text: str, width: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= width else text[: width - 3] + "..."


def summary_lines(mutants: list[Mutant], units: list[str], baseline_red: list[str], out_dir: str) -> list[str]:
    """The printed summary: never more than MAX_LINES lines."""
    lines = [_short("mutants on: " + (", ".join(units) or "nothing"), WIDTH)]
    if baseline_red:
        lines.append(_short("baseline not green, nothing scored: " + ", ".join(baseline_red), WIDTH))
        lines.append(f"full output: {out_dir}")
        return lines
    if not units:
        lines.append("nothing to mutate: the diff changes no Rust crate source and no Python file")
        lines.append("under lab/ or scripts/ (check the base and the paths); exit 4")
        lines.append(f"full output: {out_dir}")
        return lines
    c = counts(mutants)
    label, killed, scored = score(mutants)
    if c[ERROR]:
        lines.append(f"score: none, {c[ERROR]} error(s) remain after one rerun")
    elif label:
        lines.append(f"score: {label} ({killed} killed of {scored}; {c[MISSING]} with no result)")
    else:
        lines.append("score: none, no mutant on the changed lines could be scored; exit 4")
    lines.append(
        f"survived {c[SURVIVED]}, timeouts {c[TIMEOUT]} (retested once), errors {c[ERROR]}, "
        f"no result {c[MISSING]}, unviable {c[UNVIABLE]} (not scored)"
    )
    shown = [m for m in mutants if m.status in (ERROR, SURVIVED, TIMEOUT, MISSING)]
    room = MAX_LINES - len(lines) - 1
    for i, m in enumerate(shown):
        if i == room - 1 and len(shown) > room:
            lines.append(f"  ... and {len(shown) - i} more")
            break
        lines.append("  " + _short(f"{m.status}: {m.file}:{m.line} {m.what}", WIDTH - 2))
    lines.append(f"full output: {out_dir}")
    return lines


def merge_rerun(first: list[Mutant], rerun: list[Mutant]) -> list[Mutant]:
    """Replace each rerun mutant's first result. A rerun with no result changes nothing."""
    newer = {(m.tool, m.unit, m.key): m for m in rerun if m.status != MISSING}
    return [newer.get((m.tool, m.unit, m.key), m) for m in first]


# ---------------------------------------------------------------- the diff


class DiffMismatch(ValueError):
    """A hunk's lines do not add up to the counts in its header."""


HUNK = re.compile(r"@@ -\d+(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def changed_lines(diff_text: str) -> dict[str, set[int]]:
    """Map each file a unified diff writes to the new-side line numbers it adds or changes.

    Inside a hunk, an empty line is a blank context line. Each hunk's lines must add up to
    the old and new counts in its header, and a line that fits no hunk is refused, so a
    diff in an unexpected form raises DiffMismatch instead of picking the wrong lines.
    """
    out: dict[str, set[int]] = {}
    current: set[int] | None = None
    # Every hunk header sets all three before any is read, so their start value never shows.
    line_no = old_left = new_left = 0  # nomut: Number
    hunk_header = ""
    # Split on newlines only: str.splitlines() also breaks on a form feed, \x1c to \x1e,
    # \x85, U+2028 and U+2029, all of which a source line may hold.
    rows = diff_text.split("\n")
    if rows and rows[-1] == "":
        rows.pop()
    for raw in rows:
        if old_left > 0 or new_left > 0:
            kind = raw[:1]
            if kind == "+":
                new_left -= 1
                if current is not None:
                    current.add(line_no)
                line_no += 1
            elif kind == "-":
                old_left -= 1
            elif kind in (" ", ""):
                old_left -= 1
                new_left -= 1
                line_no += 1
            elif kind != "\\":
                raise DiffMismatch(f"unexpected line inside hunk {hunk_header!r}: {raw[:80]!r}")
            if old_left < 0 or new_left < 0:
                raise DiffMismatch(f"hunk {hunk_header!r} has more lines than its header counts")
            continue
        hunk = HUNK.match(raw)
        if hunk:
            old_left = int(hunk.group(1) if hunk.group(1) is not None else 1)
            line_no = int(hunk.group(2))
            new_left = int(hunk.group(3) if hunk.group(3) is not None else 1)
            hunk_header = raw
            continue
        if raw.startswith(("--- ", "+++ ")) and raw[4:].startswith('"'):
            # git quotes a path with a non-ASCII byte, a quote, a backslash or a control
            # character. This tool does not unquote, so it stops rather than skip the file.
            raise DiffMismatch(f"git quoted the path {raw[4:]}, which this tool does not read; rename the file")
        if raw.startswith("+++ "):
            path = raw[4:].rstrip("\t")  # git ends a name holding a space with a tab
            if path == "/dev/null":
                current = None
            else:
                current = out.setdefault(path[2:] if path.startswith("b/") else path, set())
            continue
        if raw.startswith(("+", "-", " ")) and not raw.startswith("--- ") or raw == "":
            raise DiffMismatch(f"line outside any hunk, after {hunk_header!r}: {raw[:80]!r}")
    if old_left > 0 or new_left > 0:
        raise DiffMismatch(f"hunk {hunk_header!r} ends before its header counts")
    return {path: lines for path, lines in out.items() if lines}


# git numbers lines by \n alone. Python's tokenizer also ends a line at a lone \r, so its
# ast line numbers drift. poodle indexes its own copy of the lines, made with
# str.splitlines(), by those numbers, and splitlines() also breaks at each of the rest.
# So a file holding any of them would get mutants on the wrong lines.
LINE_HAZARDS = {"\r": "a lone carriage return", "\x0b": "a vertical tab", "\x0c": "a form feed",
                "\x1c": "\\x1c", "\x1d": "\\x1d", "\x1e": "\\x1e", "\x85": "\\x85",
                "\u2028": "U+2028", "\u2029": "U+2029"}


def line_hazard(data: bytes) -> str | None:
    """Name the first character that would make a Python file's lines differ from git's."""
    text = data.replace(b"\r\n", b"\n").decode("utf-8", errors="surrogateescape")
    for no, line in enumerate(text.split("\n"), 1):
        for ch, name in LINE_HAZARDS.items():
            if ch in line:
                return f"line {no} holds {name}, so Python's line numbers differ from git's"
    return None


def is_python_target(path: str) -> bool:
    p = Path(path)
    return (
        p.suffix == ".py"
        and p.parts[0] in ("lab", "scripts")
        and not p.name.startswith("test_")
        and "mutants-py" not in p.parts
    )


def crate_for(path: str, crate_dirs: dict[str, str]) -> str | None:
    """The workspace crate whose directory holds this .rs file, deepest directory first."""
    if not path.endswith(".rs"):
        return None
    best = None
    for name, rel in crate_dirs.items():
        if path.startswith(rel.rstrip("/") + "/") and (best is None or len(rel) > len(crate_dirs[best])):
            best = name
    return best


# ---------------------------------------------------------------- Rust: cargo-mutants


def _test_output(log: str) -> str:
    """The part of a cargo-mutants log after its last test command."""
    starts = [m.end() for m in re.finditer(r"^\*\*\* .*nextest.* run\b(?!.*--no-run).*$", log, re.MULTILINE)]
    return log[starts[-1]:] if starts else log


def classify_rust(unit: str, outcomes: dict, read_log, planned: list[str]) -> tuple[list[Mutant], bool]:
    """Turn one cargo-mutants outcomes.json into mutants. Returns (mutants, baseline_green)."""
    seen: dict[str, Mutant] = {}
    baseline_green = False
    for o in outcomes.get("outcomes", []):
        scenario = o.get("scenario")
        if scenario == "Baseline":
            baseline_green = o.get("summary") == "Success"
            continue
        info = scenario.get("Mutant", {}) if isinstance(scenario, dict) else {}
        name = info.get("name", "?")
        line = info.get("span", {}).get("start", {}).get("line", 0)
        what = name.split(": ", 1)[1] if ": " in name else name
        summary = o.get("summary")
        log = read_log(o.get("log_path"))
        status, detail = ERROR, f"cargo-mutants said {summary}"
        if summary == "CaughtMutant":
            tests = [p for p in o.get("phase_results", []) if p.get("phase") == "Test"]
            code = tests[-1].get("process_status") if tests else None
            if code != {"Failure": NEXTEST_TEST_FAILED}:
                status, detail = ERROR, f"test exit {code}, not a test failure"
            elif not log.strip():
                # With no log the fault check has nothing to read, and a full disk is the likeliest
                # cause. A catch needs evidence that the test failure was not the machine's.
                status, detail = ERROR, "caught, but its test log is missing, unreadable or empty"
            elif ENV_FAULT.search(_test_output(log)):
                status, detail = ERROR, "environment fault in the test output"
            else:
                status, detail = KILLED, ""
        elif summary == "MissedMutant":
            status, detail = SURVIVED, ""
        elif summary == "Timeout":
            status, detail = TIMEOUT, ""
        elif summary == "Unviable":
            if RUSTC_SOURCE_ERROR.search(log) and not ENV_FAULT.search(log):
                status, detail = UNVIABLE, ""
            else:
                status, detail = ERROR, "build failed without a compiler error in the source"
        seen[name] = Mutant("rust", unit, name, info.get("file", "?"), line, what, status, detail)
    for name in planned:
        if name not in seen:
            file, _, rest = name.partition(":")
            head = rest.partition(":")[0]
            line = int(head) if head.isdigit() else 0
            what = name.split(": ", 1)[1] if ": " in name else name
            seen[name] = Mutant("rust", unit, name, file, line, what, MISSING, "no result")
    return list(seen.values()), baseline_green


def exact_regex(name: str) -> str:
    """A regex that matches only this mutant name, in Rust's regex syntax and Python's."""
    return "^" + "".join("\\" + ch if ch in "\\.+*?()|[]{}^$#&-~" else ch for ch in name) + "$"


def run_rust(root: Path, unit: str, diff_path: Path, out: Path, jobs: int, only: list[str] | None, longer: bool,
             shard: tuple[int, int] | None = None):
    """One cargo-mutants run on one crate. Returns (mutants, baseline_green, tool_error)."""
    out.mkdir(parents=True, exist_ok=True)
    base = ["cargo", "mutants", "-p", unit, "--in-diff", str(diff_path)]
    for name in only or []:
        base += ["--re", exact_regex(name)]
    if shard and not only:
        base += ["--shard", f"{shard[0]}/{shard[1]}", "--sharding", "round-robin"]
    listed = subprocess.run(base + ["--list", "--json"], cwd=root, capture_output=True, text=True, encoding="utf-8")
    if listed.returncode != 0:
        return [], True, f"cargo mutants --list exited {listed.returncode}: {listed.stderr.strip()[-300:]}"
    planned = [m["name"] for m in json.loads(listed.stdout or "[]")]
    if not planned:
        return [], True, ""
    cmd = base + ["-o", str(out), "-j", str(jobs)]
    if longer:
        cmd += ["--minimum-test-timeout", str(RETEST_MIN_TIMEOUT), "--timeout-multiplier", str(RETEST_MULTIPLIER)]
    with open(out / "cargo-mutants.log", "w", encoding="utf-8") as log:
        proc = subprocess.run(cmd, cwd=root, stdout=log, stderr=subprocess.STDOUT)
    mutants_out = out / "mutants.out"
    if proc.returncode == 4:
        return [], False, ""
    if proc.returncode not in (0, 2, 3):
        return [], True, f"cargo mutants exited {proc.returncode}, see {out / 'cargo-mutants.log'}"
    try:
        outcomes = json.loads((mutants_out / "outcomes.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as err:
        return [], True, f"no outcomes.json: {err}"

    def read_log(rel: str | None) -> str:
        # A missing or unreadable log reads as "". classify_rust scores a caught mutant with
        # such a log as an error, never a kill.
        if not rel:
            return ""
        try:
            return (mutants_out / rel).read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""

    mutants, green = classify_rust(unit, outcomes, read_log, planned)
    return mutants, green, ""


# ---------------------------------------------------------------- Python: poodle


def line_map(old: str, new: str) -> tuple[dict[int, int], set[int]]:
    """Map each unchanged old line number to its new one, and list the new lines that are added or changed."""
    mapping: dict[int, int] = {}
    since: set[int] = set()
    ops = difflib.SequenceMatcher(None, old.split("\n"), new.split("\n"), autojunk=False).get_opcodes()
    for tag, i1, i2, j1, j2 in ops:
        if tag == "equal":
            mapping.update((i + 1, j1 + i - i1 + 1) for i in range(i1, i2))
        else:
            since.update(range(j1 + 1, j2 + 1))
    return mapping, since


def load_earlier(path: Path) -> tuple[dict[str, list[Mutant]], dict[str, set[int]]]:
    """An earlier run's mutants by unit, and the lines it mutated in each Python file. Refuses a
    run that did not score every file in full or did not record those lines."""
    try:
        run = json.loads(path.read_text(encoding="utf-8"))
        by_unit: dict[str, list[Mutant]] = {}
        for item in run["mutants"]:
            by_unit.setdefault(item["unit"], []).append(Mutant(**item))
        red, shard = run.get("baseline_red"), run.get("shard")
        covered = {name: {int(n) for n in lines} for name, lines in run.get("diff_lines", {}).items()} \
            if "diff_lines" in run else None
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as err:
        raise ValueError(f"cannot read {path} as an earlier run's summary.json: {err}") from err
    if red:
        raise ValueError(f"{path} did not finish (red baseline: {', '.join(red)}), so its files were not all scored")
    if shard:
        raise ValueError(f"{path} is one shard of a run, so it scored only part of each file; run it without --shard first")
    if covered is None:
        raise ValueError(f"{path} has no record of the lines it mutated, so a rerun cannot trust it; run it in full first")
    return by_unit, covered


def read_source(path: Path) -> str | None:
    """A file's text with its bytes kept whatever they are, or None when it is missing."""
    return path.read_bytes().decode("utf-8", errors="surrogateescape") if path.is_file() else None


def plan_rerun(prev: list[Mutant], old: str | None, new: str, diff_lines: set[int], covered: set[int]):
    """Split an earlier run's mutants for one Python file into (lines changed since, mutants to test
    again, mutants carried over). Both lists hold mutants moved to their lines in the new source.
    A mutant on a changed line is dropped: the changed-lines run makes it again. A diff line whose
    old line the earlier run did not mutate (`covered` holds the lines it did) counts as changed."""
    if old is None:
        return set(diff_lines), [], []
    if any(m.key == "tool" for m in prev):  # a tool failure left no mutants to carry
        return set(diff_lines), [], []
    mapping, since = line_map(old, new)
    was_covered = {mapping[n] for n in covered if n in mapping}
    since = (since | (diff_lines - was_covered)) & diff_lines
    again, carried = [], []
    for mutant in prev:
        key = json.loads(mutant.key)
        first, last = key[0], key[2]
        if not all(n in mapping for n in range(first, last + 1)) or mapping[last] - mapping[first] != last - first:
            continue
        moved = json.dumps([mapping[first], key[1], mapping[last], key[3], key[4], key[5]])
        moved_mutant = replace(mutant, key=moved, line=mapping[first])
        (carried if mutant.status in (KILLED, UNVIABLE) else again).append(moved_mutant)
    return since, again, carried


def rerun_python(unit_args: tuple, prev: list[Mutant], old: str | None, new: str, covered: set[int]) -> tuple[list[Mutant], bool]:
    """One file's rerun: its survivors in one run, the lines changed since in another."""
    root, tree, unit, lines, out, jobs = unit_args
    since, again, carried = plan_rerun(prev, old, new, lines, covered)
    survivor_lines = {n for m in again for n in range(json.loads(m.key)[0], json.loads(m.key)[2] + 1)}
    merged = {m.key: m for m in carried}
    fresh: dict[str, Mutant] = {}
    for tag, run_lines, only in (("since", since, None), ("survivors", survivor_lines, [m.key for m in again])):
        if not run_lines:
            continue
        found, green = run_with_reruns("python", unit, (root, tree, unit, run_lines, Path(f"{out}-{tag}"), jobs), only=only)
        if not green:
            return [], False
        fresh.update((m.key, m) for m in found)
    for mutant in again:
        fresh.setdefault(mutant.key, replace(mutant, status=MISSING, detail="no result"))
    merged.update(fresh)
    return list(merged.values()), True


def is_env_error(exc: BaseException | None) -> bool:
    """True when an exception comes from the machine, not from the code under test."""
    if isinstance(exc, MemoryError):
        return True
    # The getattr default is used only where OSError has no winerror (not Windows), and any
    # default outside ENV_WINERRORS gives the same answer.
    return isinstance(exc, OSError) and (
        exc.errno in ENV_ERRNOS or getattr(exc, "winerror", None) in ENV_WINERRORS)  # nomut: Keyword


class _EnvAwareResult(unittest.TextTestResult):
    env_errors: list[str]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.env_errors = []

    def _note(self, test, err) -> None:
        if err is None:
            return
        # The formatted traceback holds chained causes and the assertion message, so a wrapped
        # fault or a child process's stderr is found by the same pattern the Rust path uses.
        text = "".join(traceback.format_exception(*err))  # nomut: String
        if is_env_error(err[1]) or ENV_FAULT.search(text):
            self.env_errors.append(f"{test}: {err[1]!r}")

    def addFailure(self, test, err):  # noqa: N802 (unittest's name)
        self._note(test, err)
        super().addFailure(test, err)

    def addError(self, test, err):  # noqa: N802 (unittest's name)
        self._note(test, err)
        super().addError(test, err)

    def addSubTest(self, test, subtest, err):  # noqa: N802 (unittest's name)
        self._note(subtest, err)
        super().addSubTest(test, subtest, err)


def run_unittest(start_dir: str) -> int:
    """Run the test_*.py files in one folder. 0 pass, 1 a test failed, 3 environment fault."""
    suite = unittest.defaultTestLoader.discover(start_dir, pattern="test_*.py", top_level_dir=start_dir)
    runner = unittest.TextTestRunner(stream=sys.stderr, failfast=True, resultclass=_EnvAwareResult, verbosity=1)
    result = runner.run(suite)
    if result.env_errors:
        # failfast stops at the first fault, so the list holds one and the separator is never written.
        faults = "; ".join(result.env_errors)  # nomut: String
        print("environment fault: " + faults, file=sys.stderr)
        return UNITTEST_ENV_ERROR
    return 0 if result.wasSuccessful() else UNITTEST_FAILED


def _poodle_key(fm) -> list:
    return [fm.lineno, fm.col_offset, fm.end_lineno, fm.end_col_offset, fm.text, fm.mutator_name]


def in_diff(config, parsed_ast, file_lines, *_, **__):
    """A poodle mutator: poodle's own mutators, kept to the changed lines.

    poodle has no diff filter, so this uses its plugin hook (`add_mutators`). It also
    applies poodle's own `# pragma: no mutate` filter, and writes the planned list so that
    a mutant poodle never reports counts as having no result. With a shard [k, n] it keeps
    every n-th mutant from the k-th, as cargo-mutants' round-robin sharding does.
    """
    from poodle.mutate import builtin_mutators, is_filtered, parse_filters

    opts = config.mutator_opts
    lines = set(opts["in_diff_lines"])
    keep = [list(k) for k in opts.get("in_diff_keep", [])]
    filters = parse_filters(list(file_lines))
    found = []
    for cls in builtin_mutators.values():
        # poodle ignores what echo returns, so a lambda that returns "" or ' ' changes nothing.
        mutator = cls(config=config, echo=lambda *a, **k: None)  # nomut: Lambda, Keyword
        made = mutator.create_mutations(parsed_ast=copy.deepcopy(parsed_ast), file_lines=list(file_lines)) or []
        for fm in made:
            if not lines.intersection(range(fm.lineno, fm.end_lineno + 1)):
                continue
            if keep and _poodle_key(fm) not in keep:
                continue
            if is_filtered(filters, fm):
                continue
            found.append(fm)
    shard = opts.get("in_diff_shard") or [0, 1]
    found = found[shard[0]::shard[1]]
    Path(opts["in_diff_planned"]).write_text(json.dumps([_poodle_key(fm) for fm in found]), encoding="utf-8")
    return found


def classify_python(unit: str, report: dict, planned: list[list]) -> list[Mutant]:
    seen: dict[str, Mutant] = {}
    for trial in report.get("mutant_trials", []):
        m, r = trial["mutant"], trial["result"]
        key = json.dumps([m["lineno"], m["col_offset"], m["end_lineno"], m["end_col_offset"], m["text"], m["mutator_name"]])
        code = r.get("reason_code")
        status = {"Mutant Found": KILLED, "Mutant Not Found": SURVIVED, "Trial Exceeded Timeout": TIMEOUT}.get(code, ERROR)
        desc = r.get("reason_desc") or ""
        fault = [line for line in desc.splitlines() if line.startswith("environment fault:")]
        detail = "" if status != ERROR else _short(fault[0] if fault else f"{code}: {desc}", 200)
        what = f"{m['mutator_name']} -> {m['text']!r}"
        seen[key] = Mutant("python", unit, key, unit, m["lineno"], what, status, detail)
    for k in planned:
        key = json.dumps(k)
        if key not in seen:
            seen[key] = Mutant("python", unit, key, unit, k[0], f"{k[5]} -> {k[4]!r}", MISSING, "no result")
    return list(seen.values())


def _toml_str(value: str) -> str:
    return json.dumps(value)


def run_python(root: Path, tree: Path, unit: str, lines: set[int], out: Path, jobs: int, only: list[str] | None, longer: bool,
               shard: tuple[int, int] | None = None):
    """One poodle run on one file. Returns (mutants, baseline_green, tool_error)."""
    out.mkdir(parents=True, exist_ok=True)
    shim = Path(__file__).resolve().as_posix()
    test_dir = Path(unit).parent.as_posix()
    keep = [json.loads(k) for k in only or []]
    planned_path = (out / "planned.json").as_posix()
    report_path = out / "poodle.json"
    min_timeout, multiplier = (RETEST_MIN_TIMEOUT, RETEST_MULTIPLIER) if longer else (PY_MIN_TIMEOUT, PY_MULTIPLIER)
    config = "\n".join(
        [
            "[poodle]",
            'source_folders = ["."]',
            f"only_files = [{_toml_str(unit)}]",
            f"work_folder = {_toml_str((tree.parent / ('work-' + out.name)).as_posix())}",
            f"max_workers = {jobs}",
            f"min_timeout = {min_timeout}",
            f"timeout_multiplier = {multiplier}",
            'runner = "command_line"',
            'skip_mutators = ["all"]',
            'add_mutators = ["mutants.in_diff"]',
            'reporters = ["summary", "json"]',
            "[poodle.runner_opts]",
            f"command_line = {_toml_str(f'python {shim} --unittest {test_dir}')}",
            "[poodle.reporter_opts]",
            f"json_report_file = {_toml_str(report_path.as_posix())}",
            "json_report_found = true",
            "json_report_not_found = true",
            "[poodle.mutator_opts]",
            f"in_diff_lines = {json.dumps(sorted(lines))}",
            f"in_diff_keep = {json.dumps(keep)}",
            f"in_diff_shard = {json.dumps(list(shard) if shard and not only else [])}",
            f"in_diff_planned = {_toml_str(planned_path)}",
            "",
        ]
    )
    config_path = out / "poodle.toml"
    config_path.write_text(config, encoding="utf-8")
    env = dict(os.environ)
    env["PYTHONPATH"] = str(Path(__file__).resolve().parent)
    # One venv per platform, so a checkout used from both Windows and WSL keeps both.
    env["UV_PROJECT_ENVIRONMENT"] = str(root / "target" / f"mutants-py-venv-{sys.platform}")
    cmd = ["uv", "run", "--project", str(root / "scripts" / "mutants-py"), "--locked", "--quiet",
           "poodle", "-c", str(config_path)]
    with open(out / "poodle.log", "w", encoding="utf-8") as log:
        proc = subprocess.run(cmd, cwd=tree, env=env, stdout=log, stderr=subprocess.STDOUT)
    text = (out / "poodle.log").read_text(encoding="utf-8", errors="replace")
    if proc.returncode == 5:  # poodle found no mutants on these lines
        return [], True, ""
    if proc.returncode == 3 and "Clean Run Failed" in text:
        return [], False, ""
    if proc.returncode != 0:
        return [], True, f"poodle exited {proc.returncode}, see {out / 'poodle.log'}"
    try:
        report = json.loads(report_path.read_text(encoding="utf-8"))
        planned = json.loads(Path(planned_path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as err:
        return [], True, f"no poodle report: {err}"
    return classify_python(unit, report, planned), True, ""


def copy_tree(root: Path, dest: Path) -> None:
    """Copy the tracked files, as they are in the working tree, for poodle to mutate."""
    files = subprocess.run(["git", "ls-files", "-z"], cwd=root, capture_output=True, check=True).stdout
    for name in filter(None, files.decode("utf-8").split("\0")):
        src = root / name
        if src.is_file():
            target = dest / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, target)


# ---------------------------------------------------------------- the run


def _git(root: Path, *args: str) -> str:
    # An encoding already means text mode, so text=True would be a no-op.
    return subprocess.run(["git", *args], cwd=root, capture_output=True, encoding="utf-8", check=True).stdout


def git_diff(root: Path, base: str, paths: list[str]) -> str:
    """The diff from the merge base with BASE to the working tree, in one fixed form.

    No user or system git config is read: the global and system files point at the null
    device, and config passed through the environment is dropped. The repo's own config
    is still read, so every diff setting it could hold is set here on the command line,
    which wins over it: the a/ and b/ prefixes, blank context lines
    (`diff.suppressBlankEmpty`), textconv drivers, external diff tools, color, renames,
    `diff.relative`, and which lines count as changed (`diff.algorithm`, pinned to myers,
    and `diff.indentHeuristic`, pinned off). `changed_lines` then checks each hunk against
    its header.
    """
    # Dropping the last two is belt and braces: --no-ext-diff already turns off an external
    # diff, and GIT_DIFF_OPTS changes only the context lines, which changed_lines does not
    # count. So renaming either one changes nothing.
    env = {k: v for k, v in os.environ.items()
           if not (k.startswith("GIT_CONFIG")
                   or k in ("GIT_EXTERNAL_DIFF", "GIT_DIFF_OPTS"))}  # nomut: String
    env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_SYSTEM=os.devnull, GIT_CONFIG_NOSYSTEM="1")
    # changed_lines also reads an empty line as blank context, so this first setting is
    # belt and braces: with it renamed, the lines read are the same.
    cmd = ["git", "-c",
           "diff.suppressBlankEmpty=false",  # nomut: String
           "-c", "core.quotePath=true",
           "diff", "--merge-base", base, "--src-prefix=a/", "--dst-prefix=b/", "--no-color",
           "--no-ext-diff", "--no-textconv", "--no-relative", "--no-renames",
           "--diff-algorithm=myers", "--no-indent-heuristic", "--", *paths]
    # Bytes, not text mode, so a lone carriage return in a file stays inside its line.
    out = subprocess.run(cmd, cwd=root, env=env, capture_output=True, check=True).stdout
    return out.decode("utf-8", errors="surrogateescape")


def run_unit(kind, *args, only=None, longer=False, shard=None):
    if kind == "rust":
        return run_rust(*args, only=only, longer=longer, shard=shard)
    return run_python(*args, only=only, longer=longer, shard=shard)


def _again(unit_args: tuple, tag: str) -> list:
    """The same unit's arguments, with its output folder (second to last) renamed."""
    args = list(unit_args)
    args[-2] = Path(str(args[-2]) + "-" + tag)
    return args


def run_with_reruns(kind: str, name: str, unit_args: tuple, shard=None, only=None) -> tuple[list[Mutant], bool]:
    """Run one unit (one shard of it, if given), rerun it once if its tool failed, then rerun
    each error once and retest each timeout once with a longer limit. A rerun names its
    mutants, so it needs no shard. With `only`, the first run tests just those mutants.
    Returns (mutants, baseline_green)."""
    found, green, tool_error = run_unit(kind, *unit_args, shard=shard, only=only)
    if green and tool_error:
        found, green, tool_error = run_unit(kind, *_again(unit_args, "rerun-tool"), shard=shard, only=only)
    if not green:
        return [], False
    if tool_error:
        return [Mutant(kind, name, "tool", name, 0, "the tool failed twice", ERROR, tool_error)], True
    for status, longer, tag in ((ERROR, False, "rerun"), (TIMEOUT, True, "retest")):
        again = [m.key for m in found if m.status == status]
        if not again:
            continue
        more, green, tool_error = run_unit(kind, *_again(unit_args, tag), only=again, longer=longer)
        # A rerun whose baseline is red, or whose tool failed, changes nothing: an error
        # stays an error and a timeout stays a timeout.
        if green and not tool_error:
            found = merge_rerun(found, more)
    return found, True


def shard_arg(text: str) -> tuple[int, int]:
    """Read K/N, with 0 <= K < N."""
    k, sep, n = text.partition("/")
    if not (sep and k.isdigit() and n.isdigit() and int(k) < int(n)):
        raise argparse.ArgumentTypeError(f"{text!r} is not K/N with 0 <= K < N, such as 0/2")
    return int(k), int(n)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--diff", metavar="BASE", help="mutate the lines changed since the merge base with BASE")
    parser.add_argument("--jobs", type=int, default=2, help="parallel builds or test runs (default 2)")
    parser.add_argument("--shard", metavar="K/N", type=shard_arg,
                        help="run only shard K of N (K from 0), so a long run splits into runs under a time cap")
    parser.add_argument("--rerun", metavar="SUMMARY", type=Path,
                        help="test only the survivors of the run that wrote this summary.json, plus the mutants on lines changed since")
    parser.add_argument("--unittest", help=argparse.SUPPRESS)
    parser.add_argument("paths", nargs="*", help="limit the diff to these paths")
    args = parser.parse_args(argv)
    if args.unittest:
        return run_unittest(args.unittest)
    if not args.diff or args.jobs < 1:
        parser.error("--diff BASE is required, and --jobs must be at least 1")

    if args.rerun and args.shard:
        parser.error("--rerun and --shard cannot be used together: a rerun covers whole files")
    earlier: dict[str, list[Mutant]] = {}
    covered: dict[str, set[int]] = {}
    if args.rerun:
        try:
            earlier, covered = load_earlier(args.rerun)
        except ValueError as err:
            parser.error(str(err))

    root = Path(_git(Path.cwd(), "rev-parse", "--show-toplevel").strip())
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    out_dir = root / "target" / "mutants" / stamp
    out_dir.mkdir(parents=True, exist_ok=True)
    try:
        diff = git_diff(root, args.diff, args.paths)
    except subprocess.CalledProcessError as err:
        parser.error(f"git diff against {args.diff} failed: {err.stderr.decode('utf-8', errors='replace').strip()}")
    diff_path = out_dir / "diff.patch"
    diff_path.write_text(diff, encoding="utf-8", errors="surrogateescape", newline="\n")
    try:
        changed = changed_lines(diff)
    except DiffMismatch as err:
        print("mutants on: nothing, the diff could not be read")
        print(_short(f"error: {err}", WIDTH))
        print(f"full output: {diff_path.relative_to(root).as_posix()}")
        return 3
    py_files = sorted(p for p in changed if is_python_target(p) and (root / p).is_file())
    for f in py_files:
        hazard = line_hazard((root / f).read_bytes())
        if hazard:
            print(f"mutants on: nothing, {f} cannot be mutated")
            print(_short(f"error: {f}: {hazard}; remove it or escape it", WIDTH))
            print(f"full output: {diff_path.relative_to(root).as_posix()}")
            return 3

    meta = json.loads(subprocess.run(["cargo", "metadata", "--no-deps", "--format-version", "1", "--locked"],
                                     cwd=root, capture_output=True, text=True, encoding="utf-8", check=True).stdout)
    crate_dirs = {p["name"]: Path(p["manifest_path"]).parent.resolve().relative_to(root.resolve()).as_posix()
                  for p in meta["packages"]}
    crates = sorted({c for path in changed if (c := crate_for(path, crate_dirs))})

    units: list[tuple] = [("rust", c, (root, c, diff_path, out_dir / "rust" / c, args.jobs)) for c in crates]
    # Any other "no folder" value is a path that does not exist, which the ignore_errors
    # removal below skips just the same.
    scratch = None  # nomut: Keyword
    if py_files:
        # poodle unpacks a copy of the tree per worker. A short temp path keeps the deepest
        # file under Windows' 260-character path limit.
        scratch = Path(tempfile.mkdtemp(prefix="pm-mut-"))
        tree = scratch / "t"
        copy_tree(root, tree)
        for f in py_files:
            safe = f.replace("/", "_")
            units.append(("python", f, (root, tree, f, changed[f], out_dir / "python" / safe, args.jobs)))
    names = [f"{kind} {name}" for kind, name, _ in units]
    for f in py_files:
        kept = out_dir / "sources" / f
        kept.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(root / f, kept)

    mutants: list[Mutant] = []
    red: list[str] = []
    try:
        for kind, name, unit_args in units:
            if args.rerun and kind == "python":
                found, green = rerun_python(unit_args, earlier.get(name, []),
                                            read_source(args.rerun.parent / "sources" / name), read_source(root / name),
                                            covered.get(name, set()))
            else:
                found, green = run_with_reruns(kind, name, unit_args, shard=args.shard)
            mutants.extend(found)
            if not green:
                red.append(f"{kind} {name}")
                break
    finally:
        if scratch is not None:
            # ignore_errors matters only when the OS refuses a delete, such as a file
            # Windows still holds open, which no test can arrange on every platform.
            shutil.rmtree(scratch, ignore_errors=True)  # nomut: Keyword

    rel_out = out_dir.relative_to(root).as_posix()
    lines = summary_lines(mutants, names, red, rel_out + "/summary.json")
    if args.shard:
        lines[0] = _short(f"{lines[0]} (shard {args.shard[0]}/{args.shard[1]})", WIDTH)
    (out_dir / "summary.json").write_text(
        json.dumps({"units": names, "baseline_red": red, "shard": list(args.shard) if args.shard else None,
                    "diff_lines": {f: sorted(changed[f]) for f in py_files},
                    "lines": lines, "mutants": [asdict(m) for m in mutants]}, indent=1),
        encoding="utf-8",
    )
    print("\n".join(lines))
    return exit_code(mutants, bool(red))


if __name__ == "__main__":
    sys.exit(main())
