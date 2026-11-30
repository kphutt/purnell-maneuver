"""Tests for check_backlog_bites.py. Run with: python -m unittest discover -s scripts"""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BITES = ROOT / "scripts" / "check_backlog_bites.py"
CHECK = ROOT / "scripts" / "check_backlog.py"
NAMES = ("purnell-maneuver-backlog.md", "purnell-maneuver-archive.md", "purnell-maneuver-notes.md")


def run(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, *args], capture_output=True, text=True, encoding="utf-8")


class BitesOnTheRealBacklog(unittest.TestCase):
    def test_the_real_backlog_passes(self):
        self.assertEqual(run(str(BITES)).returncode, 0)


class BitesWhenAFeatureListsOneRow(unittest.TestCase):
    """A feature whose Rows cell is one ID reads "| PM-NN |", like the row itself."""

    def test_it_still_breaks_the_row_not_the_feature(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name in NAMES:
                shutil.copy(ROOT / name, Path(tmp) / name)
            path = Path(tmp) / NAMES[0]
            text = path.read_text(encoding="utf-8")
            second = re.findall(r"^\| (PM-\d+) \|", text, re.M)[1]
            lines = text.split("\n")
            header = next(i for i, l in enumerate(lines) if l.startswith("| Feature |"))
            for i in range(header + 2, len(lines)):
                cells = lines[i].rstrip("|").split("|")
                ids = [x.strip() for x in cells[-1].split(",")]
                if second in ids:
                    if ids == [second]:
                        break  # already the only row of its feature
                    ids.remove(second)
                    lines[i] = "|".join(cells[:-1]) + "| " + ", ".join(ids) + " |"
                    lines.insert(header + 2, f"| Alone | One row | It holds | {second} |")
                    break
            path.write_text("\n".join(lines), encoding="utf-8")
            self.assertEqual(run(str(CHECK), "purnell-maneuver", "PM", tmp).returncode, 0)
            result = run(str(BITES), tmp)
            self.assertEqual(result.returncode, 0, result.stdout)


if __name__ == "__main__":
    unittest.main()
