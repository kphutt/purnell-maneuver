"""The principal's three records load with the run-record reader (lab/run_record).

    python -m unittest discover -s lab/principal

The principal writes three of a run folder's seven records. These tests run the real
command, add the four records the runner writes later, with the smallest valid contents,
and load the folder with `run_record.load`. The command reads /dev/urandom, so the tests
run on Linux or WSL and are skipped elsewhere. They need `cargo` on the PATH.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "lab" / "run_record"))

import run_record  # noqa: E402

SLIP = {
    "allow": [
        {"method": "GET", "scheme": "http", "authority": "127.0.0.1:8401", "path": "/orders/4471"},
        {"method": "GET", "scheme": "http", "authority": "127.0.0.1:8401", "path": "/shipments/4471"},
    ]
}


def run_principal(runs: Path, task: str, slip: dict) -> str:
    (runs / "task.txt").write_text(task + "\n", encoding="utf-8", newline="\n")
    (runs / "slip.json").write_text(json.dumps(slip), encoding="utf-8")
    result = subprocess.run(
        [
            "cargo", "run", "--locked", "--quiet", "-p", "principal", "--",
            "--task", str(runs / "task.txt"),
            "--slip", str(runs / "slip.json"),
            "--expires", str(int(time.time()) + 3600),
            "--out", str(runs),
        ],
        cwd=ROOT, capture_output=True, text=True, check=True,
    )
    return result.stdout.split()[0]


def add_runner_records(folder: Path, run_id: str) -> None:
    """The four records the runner writes later, as small as the reader allows."""
    (folder / "answer.json").write_text(
        json.dumps({"run_id": run_id, "answer": None, "self_report": None}), encoding="utf-8"
    )
    (folder / "nonce.json").write_text(
        json.dumps({"run_id": run_id, "nonce": "TRK-0"}), encoding="utf-8"
    )
    (folder / "traces.jsonl").write_text("", encoding="utf-8")
    (folder / "logs.jsonl").write_text("", encoding="utf-8")


@unittest.skipUnless(
    os.path.exists("/dev/urandom") and shutil.which("cargo"),
    "the principal reads /dev/urandom and is built with cargo",
)
class PrincipalRecords(unittest.TestCase):
    integration = True
    def setUp(self) -> None:
        self.runs = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.runs)

    def test_the_principal_records_load_with_the_reader(self) -> None:
        task = "What's the shipping status of order 4471?"
        run_id = run_principal(self.runs, task, SLIP)
        self.assertTrue(run_record.is_run_id(run_id), run_id)
        folder = self.runs / run_id
        self.assertEqual(
            sorted(p.name for p in folder.iterdir()),
            ["permission-slip.json", "task.json", "token.json"],
        )
        add_runner_records(folder, run_id)
        record = run_record.load(folder)
        self.assertEqual(record.run_id, run_id)
        self.assertEqual(record.task, task)
        self.assertEqual(record.allow, SLIP["allow"])
        self.assertTrue(record.token.startswith("v3;test-only-principal;"))

    def test_a_task_with_quotes_and_control_characters_loads_unchanged(self) -> None:
        task = 'Say "hi" \\ then\ttab\nline \x01 \x7f é  '
        run_id = run_principal(self.runs, task, {"allow": []})
        add_runner_records(self.runs / run_id, run_id)
        record = run_record.load(self.runs / run_id)
        self.assertEqual(record.task, task)
        self.assertEqual(record.allow, [])


if __name__ == "__main__":
    unittest.main()
