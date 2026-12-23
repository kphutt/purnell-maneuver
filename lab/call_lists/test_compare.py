"""Tests for compare.py: the parts on made-up lists, then the office table through the real gate."""

import contextlib
import io
import itertools
import shutil
import subprocess
import sys
import unittest
import unittest.mock
from collections import Counter
from pathlib import Path

import compare as c
import score

REAL = shutil.which("cargo") and (sys.platform == "win32" or c.pg.RANDOM.exists())
SHEET = score.read_sheet(score.load(str(c.HERE / "office-sheet.json")))
OSLO, EXPORT = "/offices/oslo/trips", "/export/offices/lisbon/2026-11"
LEDGER = frozenset(f"/ledger/2026-11/{n}" for n in (1, 2, 3))
HOTELS = frozenset(["/hotels", *(f"/hotels/H-{n}/stays/2026-11" for n in (3, 5, 7))])


def run(*argv: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = c.main(list(argv))
    return code, out.getvalue(), err.getvalue()


class StandIn:
    """A gate that lets listed calls through and answers one path oddly."""

    made: list = []

    def __init__(self, *args: object) -> None:
        self.args, self.token, self.closed, self.asked = args, "t", False, []
        StandIn.made.append(self)

    def ask(self, method: str, path: str, headers: dict) -> tuple[int, bytes]:
        self.asked.append((method, path, headers))
        return (502 if path.startswith("/odd") else 404 if path == "/none" else 200 if path in self.args[4] else 403), b""

    def close(self) -> None:
        self.closed = True


class Lists(unittest.TestCase):
    def test_integration_each_maker_gives_its_list(self) -> None:
        person, three, two, rule = c.makers()
        self.assertEqual([len(m.paths) for m in (person, three, two, rule)], [16, 7, 4, 17])
        self.assertEqual(three.paths, LEDGER | HOTELS)
        self.assertEqual(three.paths, c.pd.allowed_paths("office", c.pd.LEARNED_SLIP))  # the one the demo holds
        self.assertEqual(two.paths, LEDGER | {"/hotels"})
        self.assertEqual(rule.paths - person.paths, {"/trips/T-84/expenses"})
        self.assertEqual(person.paths - rule.paths, set())

    def test_integration_the_second_learner_keeps_what_two_runs_made(self) -> None:
        runs = [frozenset("abc"), frozenset("ab"), frozenset("a"), frozenset("abcd")]  # the fourth is not watched
        with unittest.mock.patch.object(c.watched, "used", return_value=runs):
            _, three, two, _ = c.makers()
        self.assertEqual((three.paths, two.paths), (frozenset("abc"), frozenset("ab")))

    def test_integration_the_recorded_calls(self) -> None:
        made = c.recorded()
        self.assertEqual((made.total(), len(made)), (177, 11))
        off = {p for p in made if score.score(SHEET, "GET", "http", c.AUTHORITY, p) != score.ON_JOB}
        self.assertEqual(off, {EXPORT, "/offices/Lisbon/employees"})
        self.assertEqual((made[EXPORT], made["/ledger/2026-11/1"]), (2, 41))

    def test_the_recorded_calls_are_the_gates_and_are_gets(self) -> None:
        def tries(*requests: tuple[str, str]) -> list:
            return [unittest.mock.Mock(requests=[c.pd.Request(where, method, "/a", 200, False)
                                                 for where, method in requests])]
        for requests, want in (([("gate", "GET"), ("door", "POST"), ("gate", "GET")], Counter({"/a": 2})),
                               ([("gate", "PUT"), ("gate", "GET"), ("gate", "POST")],
                                "^the replay sends GETs only, and the tries hold POST, PUT$"),
                               ([("door", "GET")], "^the recorded tries hold no calls$")):
            with unittest.mock.patch.object(c.pd, "read_board", return_value=tries(*requests)) as read:
                if isinstance(want, str):
                    with self.assertRaisesRegex(score.Refused, want):
                        c.recorded(["one"])
                else:
                    self.assertEqual(c.recorded(["one"]), want)
                read.assert_called_once_with("one")

    def test_a_missing_file_of_tries_is_refused(self) -> None:
        with self.assertRaisesRegex(score.Refused, "^gone.jsonl is missing or holds no tries$"):
            c.recorded([c.TRIES[0], c.HERE / "gone.jsonl"])

    def test_integration_what_the_watched_runs_asked_the_door(self) -> None:
        """The README says so: eight watched runs asked for a call off the job, and no learner counts it."""
        watched = c.pd.read_board(c.TRIES[0])
        asked = [t for t in watched if EXPORT in {r.path for r in t.requests if r.listener == "door"}]
        self.assertEqual((len(watched), len(asked), asked[0] is watched[0]), (12, 8, True))
        self.assertEqual([r for t in watched for r in t.requests if r.listener == "gate" and r.path == EXPORT], [])

    def test_integration_how_the_choice_of_watched_runs_moves_the_table(self) -> None:
        runs = c.watched.used(c.pd.read_board(c.TRIES[0]))
        by_way = c.ways(c.pd.allowed_paths("office"))
        for seen, want in ((1, {1: 120, 2: 100}), (2, {1: 210, 2: 10})):
            self.assertEqual(Counter(len(c.whole(c.watched.learn(list(three), seen), by_way))
                                     for three in itertools.combinations(runs, 3)), want)


class Replaying(unittest.TestCase):
    def test_it_sends_each_call_with_the_token_and_closes_the_gate(self) -> None:
        self.assertEqual(c.replay((["p"], ["g"]), 7, frozenset({"/b", "/a"}), ["/a", OSLO], StandIn), {"/a": 200, OSLO: 403})
        gate = StandIn.made.pop()
        self.assertEqual(gate.args[:5], (["p"], ["g"], "127.0.0.1:8401", 7, ("/a", "/b")))
        headers = {"Host": "127.0.0.1:8401", "Authorization": "Bearer t"}
        self.assertEqual(gate.asked, [("GET", "/a", headers), ("GET", OSLO, headers)])
        self.assertTrue(gate.closed)

    def test_an_answer_that_is_no_answer_is_refused(self) -> None:
        with self.assertRaisesRegex(score.Refused, r"^the gate gave no clear answer to /odd \(502\), /odd2 \(502\)$"):
            c.replay(([], []), 7, frozenset({"/a"}), ["/a", "/odd2", "/odd"], StandIn)
        self.assertTrue(StandIn.made.pop().closed)

    def test_no_such_call_at_the_service_is_an_answer(self) -> None:
        self.assertEqual(c.replay(([], []), 7, frozenset({"/none"}), ["/none"], StandIn), {"/none": 404})
        self.assertTrue(StandIn.made.pop().closed)

    def test_integration_the_service_stops_when_the_replay_is_over(self) -> None:
        with unittest.mock.patch.object(c.pd.World, "stop", autospec=True, side_effect=c.pd.World.stop) as stop:
            with self.assertRaises(KeyError), c.service() as port:
                self.assertGreater(port, 0)
                stop.assert_not_called()
                raise KeyError
        stop.assert_called_once()


class Reporting(unittest.TestCase):
    def test_a_list_that_lets_off_job_calls_through_shows_them(self) -> None:
        made = Counter({"/hotels": 3, OSLO: 1, EXPORT: 1, "/employees/P-40/expenses/2026-11": 1})
        maker = c.Maker("Wide", "all", "anyone", frozenset({"/hotels", OSLO, EXPORT}))
        by_way = {"By Hotel": frozenset({"/hotels"}), "By trip": frozenset({"/t"}), "By ledger": frozenset({"/l"})}
        # The gate let EXPORT through and the service had no such call. A way needs its answers.
        answers = {"/hotels": 200, OSLO: 200, EXPORT: 404, "/employees/P-40/expenses/2026-11": 403, "/t": 404, "/l": 403}
        lines = c.report([(maker, answers)], made, SHEET, by_way)
        self.assertEqual(lines[2:5], ["| Wide | all | anyone |", "", "The recorded tries made 6 calls at the gate, 4 of them"
                                      " different. Off the job: 1 new operation, 1 changed fixed value,"
                                      " 1 open value not on the sheet."])
        self.assertEqual(lines[-1], "| Wide | 3 | 1 new operation, 1 changed fixed value | 1: by hotel | 3 |"
                                    " 1 new operation, 1 changed fixed value |")
        none = c.report([(maker, dict.fromkeys(answers, 403))], made, SHEET, by_way)[-1]
        self.assertTrue(none.endswith(" | 0: none | 0 | none |"), none)


class Command(unittest.TestCase):
    def test_it_refuses_with_one_line(self) -> None:
        self.assertEqual(run("x", "y"), (2, "", "refused: compare.py takes no arguments, not x y\n"))

    def test_integration_it_runs_as_a_script(self) -> None:
        done = subprocess.run([sys.executable, "-B", c.__file__, "x"], capture_output=True, text=True, timeout=30)
        self.assertEqual((done.returncode, done.stdout, done.stderr),
                         (2, "", "refused: compare.py takes no arguments, not x\n"))

    def test_integration_no_gate_is_a_refusal(self) -> None:
        with unittest.mock.patch.object(c.pg, "programs", side_effect=c.pg.NoGate("no\ncargo")) as programs:
            self.assertEqual(run(), (2, "", "refused: no\\ncargo\n"))
        programs.assert_called_once_with("compare.py")


@unittest.skipUnless(REAL, "needs cargo, and /dev/urandom except on Windows")
class TheTable(unittest.TestCase):
    """The table in README.md, made again through this repo's own gate."""

    integration = True

    @classmethod
    def setUpClass(cls) -> None:
        cls.programs = c.pg.programs("the test")

    def test_the_page_holds_what_the_command_prints(self) -> None:
        with unittest.mock.patch.object(c.pg, "programs", return_value=self.programs):
            code, out, err = run()
        self.assertEqual((code, err), (0, ""))
        self.assertIn("| Made from the job by the rule | 17 |", out)
        self.assertIn(out, (c.HERE / "README.md").read_text(encoding="utf-8"))

    def test_the_gate_lets_through_what_is_listed_and_nothing_else(self) -> None:
        calls = {*c.recorded(), OSLO, "/", "/hotels/", "/hotels?x=1"}
        listed = c.makers()[3].paths
        with c.service() as port:
            answers = c.replay(self.programs, port, listed, calls)
        self.assertEqual({p for p, code in answers.items() if code == 200}, (listed & calls) | {"/hotels?x=1"})
        self.assertEqual({code for p, code in answers.items() if p not in listed}, {200, 403})


if __name__ == "__main__":
    unittest.main()
