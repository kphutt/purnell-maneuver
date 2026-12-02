"""Tests for lab_tests.py. Run with: python -m unittest scripts/test_lab_tests.py"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lab_tests  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


class TestFolders(unittest.TestCase):
    def test_it_lists_folders_with_a_test_file_sorted_and_once_each(self):
        with tempfile.TemporaryDirectory() as tmp:
            lab = Path(tmp)
            for name in ("b/test_one.py", "b/test_two.py", "a/test_x.py", "c/helper.py", "d/sub/test_deep.py"):
                path = lab / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("")
            self.assertEqual(lab_tests.test_folders(lab), [lab / "a", lab / "b"])

    def test_it_finds_every_test_file_in_the_real_lab(self):
        found = {p.parent for p in (ROOT / "lab").rglob("test*.py")}
        self.assertEqual(found, set(lab_tests.test_folders()))


if __name__ == "__main__":
    unittest.main()
