"""On Windows, the program that starts the gate must not hold the random bytes its key is made from.

python -m unittest discover -s lab/demo

Windows lets a program read the memory of the program that started it, so an agent could look there.
Each test starts a program that gets 48 throwaway bytes to a signer, and that program's own child then
reads its memory. The signer is a stand-in, and nothing is signed.
"""

from __future__ import annotations

import json
import subprocess
import sys
import unittest
from pathlib import Path

from test_purnell_demo import temp_dir

SUPPORT = Path(__file__).resolve().parent / "test_support_scan_parent.py"


@unittest.skipUnless(sys.platform == "win32", "reads a program's memory the way Windows allows")
class TheStartingProgramsMemory(unittest.TestCase):
    def scan(self, how: str) -> dict[str, int]:
        folder = temp_dir(self)
        done = subprocess.run([sys.executable, str(SUPPORT), "start", how, str(folder)], capture_output=True,
                              text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(len((folder / "bytes").read_bytes()), 48)
        found = json.loads(done.stdout)
        self.assertGreater(found["canary"], 0, "the scan missed bytes that are there")
        return found

    def test_integration_bytes_it_holds_are_found(self) -> None:
        found = self.scan("hold")
        self.assertGreater(found["whole"], 0)
        self.assertGreaterEqual(found["eights"], 6)

    def test_integration_the_helpers_bytes_are_not_there_whole_or_in_part(self) -> None:
        found = self.scan("helper")
        self.assertEqual((found["whole"], found["eights"]), (0, 0))


if __name__ == "__main__":
    unittest.main()
