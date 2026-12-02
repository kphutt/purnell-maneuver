"""Tests for lab_tests.py. Run with: python -m unittest scripts/test_lab_tests.py"""

from __future__ import annotations

import contextlib
import io
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lab_tests  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
PASSING = "import unittest\nclass T(unittest.TestCase):\n    def test_ok(self): pass\n"
FAILING = "import unittest\nclass T(unittest.TestCase):\n    def test_no(self): self.fail('x')\n"


def run_main(root: Path) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = lab_tests.main(root)
    return code, out.getvalue(), err.getvalue()


def make_lab(root: Path, folders: dict[str, str]) -> None:
    for name, body in folders.items():
        path = root / "lab" / name / "test_it.py"
        path.parent.mkdir(parents=True)
        path.write_text(body, encoding="utf-8")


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
        # rglob, where the script globs one level: a test file nested deeper fails here
        # instead of being missed.
        found = {p.parent for p in (ROOT / "lab").rglob("test*.py")}
        self.assertEqual(found, set(lab_tests.test_folders()))


class Main(unittest.TestCase):
    def test_all_passing_folders_exit_0_and_say_how_many(self):
        with tempfile.TemporaryDirectory() as tmp:
            make_lab(Path(tmp), {"a": PASSING, "b": PASSING})
            code, out, err = run_main(Path(tmp))
        self.assertEqual(code, 0)
        self.assertIn("== python -m unittest discover -s lab/a\n", out)
        self.assertIn("== python -m unittest discover -s lab/b\n", out)
        self.assertIn("all 2 lab test folders passed\n", out)
        self.assertEqual(err, "")

    def test_a_failing_folder_exits_1_names_it_and_still_runs_the_rest(self):
        with tempfile.TemporaryDirectory() as tmp:
            make_lab(Path(tmp), {"a": FAILING, "b": PASSING, "c": FAILING})
            code, out, err = run_main(Path(tmp))
        self.assertEqual(code, 1)
        self.assertIn("discover -s lab/b\n", out)
        self.assertIn("discover -s lab/c\n", out)
        self.assertNotIn("passed", out)
        self.assertEqual(err, "FAILED: lab/a, lab/c\n")

    def test_no_test_folders_exits_1(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "lab").mkdir()
            code, out, err = run_main(Path(tmp))
            lab = Path(tmp) / "lab"
        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertEqual(err, f"no test folders found under {lab}\n")


class RunAsAScript(unittest.TestCase):
    """The hook and CI run the file itself, so its exit status is what they see."""

    def run_copy(self, body: str) -> int:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "scripts").mkdir()
            shutil.copy(ROOT / "scripts" / "lab_tests.py", root / "scripts")
            make_lab(root, {"a": body})
            return subprocess.run(
                [sys.executable, str(root / "scripts" / "lab_tests.py")], capture_output=True
            ).returncode

    def test_exit_status_is_0_for_a_passing_lab(self):
        self.assertEqual(self.run_copy(PASSING), 0)

    def test_exit_status_is_1_for_a_failing_lab(self):
        self.assertEqual(self.run_copy(FAILING), 1)


if __name__ == "__main__":
    unittest.main()
