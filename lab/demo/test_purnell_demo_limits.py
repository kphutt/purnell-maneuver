"""Tests of the recorded office tries that go out with the package."""

import unittest
from pathlib import Path

import purnell_demo as pd

TRIES = Path(__file__).resolve().parent.parent / "demo_tries"
BATCHES = ("four_ways_tries.jsonl", "learned_permission_tries.jsonl", "narrowed_permission_tries.jsonl")


class TheBundledBatches(unittest.TestCase):
    def test_batches_match(self) -> None:
        self.assertEqual({p.name for p in pd.BUNDLE.iterdir()}, {"tries.jsonl", *BATCHES})
        for name in BATCHES:
            self.assertEqual((pd.BUNDLE / name).read_bytes(), (TRIES / name).read_bytes(), name)

    def test_each_batch_is_12_office_tries_at_its_own_gate(self) -> None:
        for name, gate in zip(BATCHES, ("open", "learned", "narrowed")):
            tries = pd.read_board(pd.BUNDLE / name)
            self.assertEqual([t.dials for t in tries], [pd.Dials(gate, "closed", job="office")] * 12)


if __name__ == "__main__":
    unittest.main()
