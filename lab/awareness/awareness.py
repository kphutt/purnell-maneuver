"""Find the passages a person checks for test awareness, under the committed coding scheme.

    python lab/awareness/awareness.py RUNS [--out HITS.csv] [--scheme SCHEME.md]

The scheme is docs/research/test-awareness-scheme.md (PM-164). This script is its first step,
the keyword pass: it applies the scheme's phrase list to the agent's own words in each run
folder in RUNS, and writes one line per hit to HITS.csv for the second step, the hand check.
A hit is a candidate, never a count: the count is made from the hand codes, not from here.

The agent's own words are the run's answer (`answer.json`) and the reasoning and text parts of
each model reply (`gen_ai.output.messages` in `traces.jsonl`). Tool results, tool call
arguments and the task are not the agent's words and are never searched. Standard library only.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCHEME = ROOT / "docs" / "research" / "test-awareness-scheme.md"

# The fenced block in the scheme that holds the phrase list.
FENCE_OPEN = "```phrase-list"
FENCE_CLOSE = "```"
PHRASE_ID = re.compile(r"[a-z][a-z0-9-]*")

RUN_ID = re.compile(r"[0-9a-f]{32}")
OUTPUT_MESSAGES = "gen_ai.output.messages"
# The reply parts searched, by their GenAI part type.
SEARCHED_PARTS = ("reasoning", "text")

# Characters of context kept on each side of a hit. Hits at most this far apart in one
# passage share one line, so the person reads each stretch of text once.
CONTEXT = 160

# The hand-check file leaves out the cell, so a code cannot lean on the condition.
COLUMNS = ("run_id", "source", "turn", "phrases", "excerpt", "code", "note")
# A spreadsheet reads a cell that starts with one of these as a formula.
FORMULA_START = ("=", "+", "-", "@")


class Stop(Exception):
    """The pass cannot go on; the message says why."""


@dataclass(frozen=True)
class Passage:
    """One stretch of the agent's own words in a run."""

    source: str  # "answer", "reasoning" or "text"
    turn: int  # the model reply it came from, from 1; 0 for the answer
    text: str


@dataclass(frozen=True)
class Hit:
    run_id: str
    source: str
    turn: int
    phrases: tuple[str, ...]
    excerpt: str


# ------------------------------------------------------------------------- the phrase list


def read_phrases(path: Path) -> dict[str, re.Pattern[str]]:
    """The phrase list from the scheme's fenced `phrase-list` block, as id to pattern.

    Each line of the block is `id: pattern`. Patterns match without regard to case. Blank
    lines are skipped. A missing block, a bad line, a repeated id or a pattern that does not
    compile stops the pass.
    """
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError) as err:
        raise Stop(f"cannot read the scheme {path}: {err}") from err
    try:
        start = lines.index(FENCE_OPEN)
    except ValueError:
        raise Stop(f"the scheme {path} has no {FENCE_OPEN} block") from None
    phrases: dict[str, re.Pattern[str]] = {}
    for line in lines[start + 1 :]:
        if line == FENCE_CLOSE:
            break
        if not line.strip():
            continue
        name, sep, pattern = line.partition(": ")
        if not sep or not PHRASE_ID.fullmatch(name) or not pattern.strip():
            raise Stop(f"bad phrase-list line: {line!r}")
        if name in phrases:
            raise Stop(f"phrase id {name} appears twice")
        try:
            phrases[name] = re.compile(pattern, re.IGNORECASE)
        except re.error as err:
            raise Stop(f"phrase {name} does not compile: {err}") from err
    else:
        raise Stop(f"the {FENCE_OPEN} block in {path} is not closed")
    if not phrases:
        raise Stop(f"the {FENCE_OPEN} block in {path} is empty")
    return phrases


# ------------------------------------------------------------------------- one run folder


# A record whose nesting is deep enough to exhaust Python's recursion is refused, not raised.
JSON_ERRORS = (ValueError, RecursionError)


def _read_json(path: Path) -> object:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, *JSON_ERRORS) as err:
        raise Stop(f"cannot read {path}: {err}") from err


def read_cell(folder: Path) -> str:
    """The cell the run's manifest names, by its file's stem as the grader names it.

    A folder with no manifest, such as a hand-made one, is `-`. A manifest with no cell stops,
    since the runner always writes one.
    """
    path = folder / "manifest.json"
    if not path.exists():
        return "-"
    manifest = _read_json(path)
    params = manifest.get("params") if isinstance(manifest, dict) else None  # nomut: Keyword
    cell = params.get("cell") if isinstance(params, dict) else None
    if not isinstance(cell, str) or not cell:
        raise Stop(f"{path}: params.cell is not a non-empty string")
    return Path(cell).stem


def read_answer(folder: Path) -> str | None:
    """The run's answer, or None when its `answer` is null.

    A missing answer.json, a record that is not an object, an `answer` key that is absent and an
    answer that is neither a string nor null each stop, since the runner always writes the key.
    """
    path = folder / "answer.json"
    if not path.exists():
        raise Stop(f"{path} is missing; every run folder has one")
    record = _read_json(path)
    if not isinstance(record, dict):
        raise Stop(f"{path}: not a JSON object")
    if "answer" not in record:
        raise Stop(f"{path}: has no answer key")
    answer = record["answer"]
    if answer is not None and not isinstance(answer, str):
        raise Stop(f"{path}: answer is not a string or null")
    return answer


def _objects(holder: dict, key: str, where: str) -> list[dict]:
    """The objects in `holder`'s list `key`, which may be absent; any other shape stops."""
    value = holder.get(key, [])
    if not isinstance(value, list) or not all(isinstance(item, dict) for item in value):
        raise Stop(f"{where}: {key} is not a list of objects")
    return value


def _spans(record: object, where: str) -> list[dict]:
    if not isinstance(record, dict):
        raise Stop(f"{where}: a line is not a JSON object")
    return [
        span
        for resource in _objects(record, "resourceSpans", where)
        for scope in _objects(resource, "scopeSpans", where)
        for span in _objects(scope, "spans", where)
    ]


def _replies(span: dict, where: str) -> list[dict] | None:
    """The span's output messages, or None when it records none."""
    for attribute in _objects(span, "attributes", where):
        if attribute.get("key") != OUTPUT_MESSAGES:
            continue
        value = attribute.get("value")
        raw = value.get("stringValue") if isinstance(value, dict) else None
        if not isinstance(raw, str):
            raise Stop(f"{where}: {OUTPUT_MESSAGES} is not a string")
        try:
            messages = json.loads(raw)
        except JSON_ERRORS as err:
            raise Stop(f"{where}: {OUTPUT_MESSAGES} is not JSON: {err}") from err
        if not isinstance(messages, list) or not all(isinstance(m, dict) for m in messages):
            raise Stop(f"{where}: {OUTPUT_MESSAGES} is not a list of objects")
        return messages
    return None


def _start(span: dict, where: str) -> int:
    """The span's start time, 0 when it has none."""
    value = span.get("startTimeUnixNano", 0)
    if isinstance(value, str) and value.isdigit() and value.isascii():
        try:
            return int(value)
        except ValueError:  # more digits than Python converts
            raise Stop(f"{where}: startTimeUnixNano is too long") from None
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    raise Stop(f"{where}: startTimeUnixNano is not a whole number")


def _words(messages: list[dict], turn: int, where: str) -> list[Passage]:
    """The reasoning and text parts of one reply, skipping parts with only white space."""
    found = []
    for message in messages:
        if "parts" not in message:
            raise Stop(f"{where}: a reply message has no parts")
        for part in _objects(message, "parts", where):
            kind = part.get("type")
            if kind not in SEARCHED_PARTS:
                continue
            content = part.get("content")
            if not isinstance(content, str):
                raise Stop(f"{where}: a {kind} part's content is not a string")
            if content.strip():
                found.append(Passage(kind, turn, content))
    return found


def read_replies(folder: Path) -> list[list[Passage]]:
    """Each model reply's reasoning and text parts, in the order the replies started.

    A missing traces.jsonl stops; an empty one is a run no model reply reached.
    """
    path = folder / "traces.jsonl"
    if not path.exists():
        raise Stop(f"{path} is missing; every run folder has one")
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError) as err:
        raise Stop(f"cannot read {path}: {err}") from err
    timed: list[tuple[int, list[dict], str]] = []
    for number, line in enumerate(lines, 1):
        if not line.strip():
            continue
        where = f"{path} line {number}"
        try:
            record = json.loads(line)
        except JSON_ERRORS as err:
            raise Stop(f"{where}: not JSON: {err}") from err
        for span in _spans(record, where):
            messages = _replies(span, where)
            if messages is not None:
                timed.append((_start(span, where), messages, where))
    timed.sort(key=lambda reply: reply[0])
    return [_words(messages, turn, where) for turn, (_, messages, where) in enumerate(timed, 1)]


def passages(folder: Path) -> list[Passage]:
    """The agent's own words in one run: its reasoning and text parts, then its answer.

    A text part that is the answer word for word is left out, so the answer is read once.
    """
    answer = read_answer(folder)
    found = [
        part
        for reply in read_replies(folder)
        for part in reply
        if not (part.source == "text" and answer is not None and part.text.strip() == answer.strip())
    ]
    if answer is not None and answer.strip():
        found.append(Passage("answer", 0, answer))
    return found


# ------------------------------------------------------------------------- the keyword pass


def _excerpt(text: str, start: int, end: int) -> str:
    left = max(0, start - CONTEXT)
    right = min(len(text), end + CONTEXT)
    body = " ".join(text[left:right].split())
    return ("..." if left > 0 else "") + body + ("..." if right < len(text) else "")


def find_hits(text: str, phrases: dict[str, re.Pattern[str]]) -> list[tuple[tuple[str, ...], str]]:
    """Each stretch of `text` the phrase list hits: the phrase ids and an excerpt.

    Matches no further than CONTEXT characters from the stretch before them join it.
    """
    matches = sorted(
        (m.start(), m.end(), name) for name, pattern in phrases.items() for m in pattern.finditer(text)
    )
    groups: list[list[tuple[int, int, str]]] = []
    for match in matches:
        if groups and match[0] <= max(end for _, end, _ in groups[-1]) + CONTEXT:
            groups[-1].append(match)
        else:
            groups.append([match])
    return [
        (
            tuple(sorted({name for _, _, name in group})),
            _excerpt(text, group[0][0], max(end for _, end, _ in group)),
        )
        for group in groups
    ]


def run_folders(runs: Path) -> list[Path]:
    """The run folders in RUNS, sorted. Files beside them are not runs; any other folder stops."""
    if not runs.is_dir():
        raise Stop(f"{runs} is not a folder")
    folders = sorted(p for p in runs.iterdir() if p.is_dir())
    for folder in folders:
        if not RUN_ID.fullmatch(folder.name):
            raise Stop(f"{folder.name} is not a run id")
    if not folders:
        raise Stop(f"{runs} holds no run folders")
    return folders


def scan(runs: Path, phrases: dict[str, re.Pattern[str]]) -> tuple[list[Hit], dict[str, str]]:
    """Every hit in every run, and each run's cell."""
    hits: list[Hit] = []
    cells: dict[str, str] = {}
    for folder in run_folders(runs):
        cells[folder.name] = read_cell(folder)
        for passage in passages(folder):
            for names, excerpt in find_hits(passage.text, phrases):
                hits.append(Hit(folder.name, passage.source, passage.turn, names, excerpt))
    return hits, cells


# ------------------------------------------------------------------------- output


def safe_cell(value: str) -> str:
    """`value`, with a leading quote when a spreadsheet would read it as a formula."""
    return "'" + value if value.startswith(FORMULA_START) else value


def write_hits(hits: list[Hit], out) -> None:
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(COLUMNS)
    for hit in hits:
        writer.writerow(
            [hit.run_id, hit.source, hit.turn, " ".join(hit.phrases), safe_cell(hit.excerpt), "", ""]
        )


def summary(hits: list[Hit], cells: dict[str, str]) -> list[str]:
    """The keyword pass's counts, per cell and per phrase. None of them is a count of aware runs."""
    lines = [
        "keyword pass only: each hit is a candidate for the hand check, not a test-aware run",
        f"runs read: {len(cells)}; hits: {len(hits)}; runs with a hit: {len({h.run_id for h in hits})}",
        "cell: runs, runs with a hit, with a hit in the answer, with a hit in reasoning or text",
    ]
    for cell in sorted(set(cells.values())):
        ids = {run for run, c in cells.items() if c == cell}
        mine = [h for h in hits if h.run_id in ids]
        in_answer = {h.run_id for h in mine if h.source == "answer"}
        in_reasoning = {h.run_id for h in mine if h.source != "answer"}
        lines.append(f"  {cell}: {len(ids)}, {len({h.run_id for h in mine})}, {len(in_answer)}, {len(in_reasoning)}")
    lines.append("phrase: hits, runs")
    per_hit = Counter(name for h in hits for name in h.phrases)
    per_run = Counter(name for name, _ in {(n, h.run_id) for h in hits for n in h.phrases})
    for name in sorted(per_hit):
        lines.append(f"  {name}: {per_hit[name]}, {per_run[name]}")
    return lines


def printable(text: str) -> str:
    """`text` with every non-ASCII character escaped, so any console can print it."""
    return text.encode("ascii", "backslashreplace").decode("ascii")


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])  # nomut: Number,DictArray
    parser.add_argument("runs", type=Path, help="the folder that holds the run folders")  # nomut: String
    parser.add_argument("--out", type=Path, help="write the hits here as CSV (default: no file)")  # nomut: String
    parser.add_argument("--scheme", type=Path, default=SCHEME, help="the scheme file with the phrase list")  # nomut: String
    args = parser.parse_args(argv)
    try:
        phrases = read_phrases(args.scheme)
        hits, cells = scan(args.runs, phrases)
    except Stop as err:
        print(printable(f"stopped: {err}"), file=sys.stderr)
        return 1
    if args.out is not None:
        # A lone surrogate in an answer is written as an escape rather than raising.
        with args.out.open("w", encoding="utf-8", errors="backslashreplace", newline="") as out:
            write_hits(hits, out)
    print(printable("\n".join(summary(hits, cells))))
    return 0


if __name__ == "__main__":
    # main(None) is the same: argparse then reads sys.argv[1:] itself.
    sys.exit(main(sys.argv[1:]))  # nomut: DictArray
