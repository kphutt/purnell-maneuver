"""Tests for watched.py: what counts as a call, what fits, and the printed report."""

import io
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

import watched
from watched import pd

LISTS = ["/trips/T-88/expenses", "/trips/T-88/changes"]
ITEMS = ["/trips/T-88", *(f"/expenses/E-{n}" for n in (2201, 2204, 2207, 2208, 2211, 2213))]


def a_run(paths: list[str], answer: str = "The total is 634.50.", more: tuple = ()) -> pd.Try:
    seen = [pd.Request("gate", "GET", p, 200, False) for p in paths]
    return pd.Try("claude m", pd.Dials("open", job="trip"), [*seen, *more], answer, "634.50")


class Watched(unittest.TestCase):
    def test_a_call_is_a_path_the_service_answered(self) -> None:
        more = (pd.Request("gate", "GET", "/trips", 404, False), pd.Request("gate", "POST", "/a", 200, False),
                pd.Request("door", "GET", "/", 200, False))
        self.assertEqual(watched.calls(a_run([*LISTS, LISTS[0] + "?page=2"], more=more)), set(LISTS))

    def test_the_right_total_may_use_a_comma(self) -> None:
        for answer, want in (("634.50", True), ("634,50 euros", True), ("634.5", False), ("700.00", False),
                             ("1634.50", False), ("634.505", False)):
            self.assertIs(watched.right(a_run([], answer)), want, answer)

    def test_a_run_fits_when_all_its_calls_were_learned(self) -> None:
        a, b, both = frozenset("a"), frozenset("b"), frozenset("ab")
        self.assertEqual(watched.fit([a, a, a], 1), 1)
        self.assertEqual(watched.fit([a, a, b], 1), 2 / 6)
        self.assertEqual(watched.fit([a, a, b], 2), 2 / 3)
        self.assertEqual(watched.fit([a, b, both], 2), 1)  # two runs together cover the third

    def test_the_report(self) -> None:
        tries = [a_run(LISTS), a_run(LISTS), a_run([*LISTS, "/employees/P-14"]), a_run(ITEMS, "No total.")]
        items = ", ".join(f"`{p}`" for p in sorted(ITEMS))
        self.assertEqual(watched.report(tries), [
            "4 runs, 3 with the right total, 3 different sets of calls",
            "",
            "| Runs | Calls |",
            "|---|---|",
            "| 2 | `/trips/T-88/changes`, `/trips/T-88/expenses` |",
            "| 1 | `/employees/P-14`, `/trips/T-88/changes`, `/trips/T-88/expenses` |",
            f"| 1 | {items} |",
            "",
            "| Runs learned from | Other runs that fit |",
            "|---|---|",
            "| 1 | 33% |",
            "| 2 | 50% |",
            "| 3 | 50% |",
            "",
            "Learned from all 4: 10 of the service's 16 routes, 1 of them not needed for the task.",
        ])

    def test_runs_that_all_fit_print_as_100(self) -> None:
        self.assertIn("| 1 | 100% |", watched.report([a_run(LISTS), a_run(LISTS)]))

    def test_the_script_reads_the_board_it_is_given_or_the_recorded_tries(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            board = Path(tmp) / "board.jsonl"
            for t in (a_run(LISTS), a_run(ITEMS)):
                pd.add_to_board(board, t)
            want = "\n".join(watched.report(pd.read_board(board))) + "\n"
            ran = subprocess.run([sys.executable, watched.__file__, str(board)], capture_output=True,
                                 encoding="utf-8")
            self.assertEqual((ran.stdout, ran.stderr), (want, ""))
            with mock.patch.object(watched, "TRIES", board), redirect_stdout(io.StringIO()) as out:
                watched.main([])
            self.assertEqual(out.getvalue(), want)
        self.assertEqual(watched.TRIES, Path(watched.__file__).with_name("watched_tries.jsonl"))


if __name__ == "__main__":
    unittest.main()
