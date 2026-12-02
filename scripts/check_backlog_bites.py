"""Show that the backlog check fails on a broken row.

Copies the three backlog files into a temporary folder, gives the second row the first
row's ID, and runs scripts/check_backlog.py on the copy. Passes only if the check exits 1
and names the reused ID. The real files are never changed.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

NAMES = ("purnell-maneuver-backlog.md", "purnell-maneuver-archive.md", "purnell-maneuver-notes.md")


def main(argv: list[str]) -> int:
    """Break a copy of the backlog in argv[1], or in the repo root if none is given."""
    root = Path(__file__).resolve().parent.parent
    source = Path(argv[1]) if len(argv) > 1 else root
    with tempfile.TemporaryDirectory() as tmp:
        for name in NAMES:
            shutil.copy(source / name, Path(tmp) / name)
        backlog = Path(tmp) / NAMES[0]
        text = backlog.read_text(encoding="utf-8")
        ids = re.findall(r"^\| (PM-\d+) \|", text, re.M)
        if len(ids) < 2:
            print("the backlog has fewer than two rows to break")
            return 1
        # Only the row itself: a feature cell listing one ID can read "| PM-NN |" too.
        broken = re.sub(rf"^\| {ids[1]} \|", f"| {ids[0]} |", text, count=1, flags=re.M)
        backlog.write_text(broken, encoding="utf-8")
        run = subprocess.run(
            [sys.executable, str(root / "scripts" / "check_backlog.py"), "purnell-maneuver", "PM", tmp],
            capture_output=True, text=True, encoding="utf-8",
        )
    if run.returncode == 1 and f"'{ids[0]}'" in run.stdout and "used twice" in run.stdout:
        print(f"a broken row is refused: {ids[0]} used twice, exit 1")
        return 0
    print(f"expected exit 1 naming {ids[0]} as used twice, got exit {run.returncode}:")
    print(run.stdout + run.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
