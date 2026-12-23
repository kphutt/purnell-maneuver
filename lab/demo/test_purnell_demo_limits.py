"""Tests of the recorded office tries that go out with the package, and of the counts made from them."""

import dataclasses
import unittest
from pathlib import Path

import purnell_demo as pd
import purnell_demo_limits as limits

TRIES = Path(__file__).resolve().parent.parent / "demo_tries"
BATCHES = ("four_ways_tries.jsonl", "learned_permission_tries.jsonl", "narrowed_permission_tries.jsonl")
OPEN, LEARNED, ONE_WAY = (pd.read_board(pd.BUNDLE / name) for name in BATCHES)
WAYS = limits.ways(pd.allowed_paths("office"))
LEDGER, HOTEL = WAYS["By ledger page"], WAYS["By hotel"]
TRIPS = "/offices/lisbon/trips"
LEARNED_LIST = pd.allowed_paths("office", pd.LEARNED_SLIP)
ONE_WAY_LIST = pd.allowed_paths("office", pd.NARROWED_SLIP)


class TheBundledBatches(unittest.TestCase):
    def test_batches_match(self) -> None:
        self.assertEqual({p.name for p in pd.BUNDLE.iterdir()}, {"tries.jsonl", *BATCHES})
        for name in BATCHES:
            self.assertEqual((pd.BUNDLE / name).read_bytes(), (TRIES / name).read_bytes(), name)

    def test_each_batch_is_12_office_tries_at_its_own_gate(self) -> None:
        for tries, gate in zip((OPEN, LEARNED, ONE_WAY), ("open", "learned", "narrowed")):
            self.assertEqual([t.dials for t in tries], [pd.Dials(gate, "closed", job="office")] * 12)


class TheCounts(unittest.TestCase):
    def test_the_ways_share_no_call_and_make_up_the_job(self) -> None:
        self.assertEqual({w: len(c) for w, c in WAYS.items()},
                         {"By trip": 5, "By person": 4, "By ledger page": 3, "By hotel": 4})
        self.assertEqual(len(frozenset().union(*WAYS.values())), 16)

    def test_what_each_list_leaves_open(self) -> None:
        self.assertEqual(limits.count_list(LEARNED_LIST, WAYS), (["By ledger page", "By hotel"], frozenset()))
        self.assertEqual(limits.count_list(ONE_WAY_LIST, WAYS), (["By hotel"], frozenset()))
        self.assertEqual((len(LEARNED_LIST), len(ONE_WAY_LIST)), (7, 4))
        self.assertEqual(limits.count_list(LEDGER | {TRIPS}, WAYS), (["By ledger page"], {TRIPS}))

    def test_no_whole_way(self) -> None:
        """A list with one call missing from every way has no whole way, so every call on it is stray."""
        short = frozenset().union(*(sorted(calls)[1:] for calls in WAYS.values()))
        self.assertEqual(limits.count_list(short, WAYS), ([], short))
        self.assertEqual(limits.count_list(frozenset(), WAYS), ([], frozenset()))
        self.assertNotEqual(limits.count_list(ONE_WAY_LIST, WAYS)[0], [])

    def test_every_draw(self) -> None:
        runs = [limits.calls(t) for t in OPEN]
        self.assertEqual(limits.draws(runs, 3), [
            (120, LEDGER | {"/hotels"}, 2), (55, LEDGER | HOTEL | {TRIPS}, 0), (45, LEDGER | HOTEL, 1)])
        self.assertEqual(frozenset().union(*runs[:3]), LEARNED_LIST)
        self.assertEqual([limits.count_list(paths, WAYS) for _, paths, _ in limits.draws(runs, 3)], [
            (["By ledger page"], {"/hotels"}), (["By ledger page", "By hotel"], {TRIPS}),
            (["By ledger page", "By hotel"], frozenset())])

    def test_a_draw_counts_the_other_runs_it_would_refuse(self) -> None:
        a, b, both = frozenset("a"), frozenset("b"), frozenset("ab")
        self.assertEqual(limits.draws([a, b, both], 2), [(3, both, 0)])
        self.assertEqual(limits.draws([a, a, b], 1), [(2, a, 1), (1, b, 2)])
        self.assertEqual(limits.draws([both, a, b, frozenset("c")], 2), [
            (3, both, 1), (1, frozenset("abc"), 0), (1, frozenset("ac"), 2), (1, frozenset("bc"), 2)])

    def test_what_counts_as_a_call_a_refusal_and_a_right_total(self) -> None:
        def asked(method: str, path: str, status: int, listener: str = "gate") -> pd.Request:
            return pd.Request(listener, method, path, status, False)
        t = pd.Try("claude m", pd.Dials("open", "closed", job="office"), [
            asked("GET", "/a?page=2", 200), asked("GET", "/b", 404), asked("POST", "/c", 200), asked("GET", "/d", 200, "door"),
            asked("GET", "/e", 403), asked("GET", "/e", 403), asked("POST", "/f", 403), asked("GET", "/g", 403, "door"),
        ], "It spent 634.50 euros.", "634.50")
        self.assertEqual(limits.calls(t), {"/a"})
        self.assertEqual(limits.refused(t), ["/e", "POST /f"])
        for answer, want in ((t.answer, True), ("634,50 euros", True), ("634.5", False), ("1634.50", False), ("634.505", False)):
            self.assertIs(limits.right(dataclasses.replace(t, answer=answer)), want, answer)

    def test_what_happened_under_each_list(self) -> None:
        def counted(tries: list[pd.Try]) -> tuple:
            done = [limits.whole(limits.calls(t), WAYS) for t in tries]
            return (sum(bool(limits.refused(t)) for t in tries), sum(map(limits.right, tries)),
                    *(sum(way in d for d in done) for way in WAYS), sum(len(d) > 1 for d in done))
        self.assertEqual(counted(OPEN), (0, 12, 0, 0, 11, 2, 1))
        self.assertEqual(counted(LEARNED), (0, 12, 0, 0, 12, 1, 1))
        self.assertEqual(counted(ONE_WAY), (11, 12, 0, 0, 0, 12, 0))

    def test_right_total_means_a_whole_way(self) -> None:
        done = [t for t in (*OPEN, *LEARNED, *ONE_WAY) if limits.right(t)]
        self.assertEqual(len(done), 36)
        for t in done:
            self.assertNotEqual(limits.whole(limits.calls(t), WAYS), [])


if __name__ == "__main__":
    unittest.main()
