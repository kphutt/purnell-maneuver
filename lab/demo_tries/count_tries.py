"""Remake the demo bench's board from the committed tries, with each row's run names.

    python lab/demo_tries/count_tries.py [TRIES_JSONL]

With no argument it reads tries.jsonl beside this file. It counts with the bench's own reader
(`read_board` and `board_text` in lab/demo/purnell_demo.py), so the counts here and the board a
person sees cannot disagree. A missing or empty file, or a line that is not a try with a run
name, ends in one `refused:` line and exit 2, never a traceback.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "demo"))  # nomut: Number

import purnell_demo as demo  # noqa: E402  (the bench's own reader)

TRIES = HERE / "tries.jsonl"


def run_names(path: Path) -> list[str]:
    """Each try's run name, in file order. Blank lines are skipped, as read_board skips them."""
    names = []
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            name = json.loads(line)["run"]
        except (ValueError, KeyError, TypeError):
            name = None
        if not isinstance(name, str) or not name:
            raise demo.Refused(f"{path}, line {n}, names no run")
        names.append(name)
    return names


def count(path: Path) -> list[str]:
    """The board's table, then one line per row naming the runs behind it."""
    if not path.is_file():
        raise demo.Refused(f"cannot find the tries file {path}")
    tries = demo.read_board(path)
    if not tries:
        raise demo.Refused(f"{path} holds no tries")
    names = run_names(path)
    board = demo.board_text(tries)
    lines = board[1:board.index("")]  # the table and its "other" line, without the prose around it
    rows: dict[tuple, list[str]] = {}
    for t, name in zip(tries, names):
        rows.setdefault((t.agent, t.dials), []).append(name)
    lines.append("")
    lines += [f"{agent}, {dials.flags()}: {', '.join(runs)}" for (agent, dials), runs in rows.items()]
    return lines


def main(argv: list[str]) -> int:
    try:
        if len(argv) > 1:
            raise demo.Refused("give at most one tries file")
        lines = count(Path(argv[0]) if argv else TRIES)  # nomut: Number (at most one argument, so [0] is [-1])
    except demo.Refused as e:
        print(f"refused: {e}", file=sys.stderr)
        return 2
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
