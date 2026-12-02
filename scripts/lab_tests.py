"""Run every Python test under lab/, one folder at a time.

Usage: python scripts/lab_tests.py

The lab's folders are not packages, so one `unittest discover` run cannot reach them all.
This runs `python -m unittest discover -s lab/<folder>` for each folder that holds a
`test*.py` file, and keeps going after a failure so one run lists every broken folder. It
exits 1 if any folder failed. The pre-push hook and the CI step both run this one script, so
they cannot drift apart, and a new test folder needs no edit here.

A test that needs WSL, Linux or srt skips itself where they are missing; nothing is excluded
here.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LAB = ROOT / "lab"


def test_folders(lab: Path = LAB) -> list[Path]:
    """The folders directly under `lab` that hold a test*.py file, sorted by name."""
    return sorted({p.parent for p in lab.glob("*/test*.py")})


def main(root: Path = ROOT) -> int:
    lab = root / "lab"
    folders = test_folders(lab)
    if not folders:
        print(f"no test folders found under {lab}", file=sys.stderr)
        return 1
    failed = []
    for folder in folders:
        rel = folder.relative_to(root).as_posix()
        print(f"== python -m unittest discover -s {rel}", flush=True)
        done = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", rel], cwd=root)
        if done.returncode != 0:
            failed.append(rel)
    if failed:
        print("FAILED: " + ", ".join(failed), file=sys.stderr)
        return 1
    print(f"all {len(folders)} lab test folders passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
