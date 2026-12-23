"""Tests for outsider.py: the parts on made-up answers, then every case through the real gate."""

import contextlib
import copy
import hashlib
import io
import json
import shutil
import socketserver
import subprocess
import sys
import threading
import unittest
import unittest.mock

import compare as c
import outsider as o
import score

REAL = shutil.which("cargo") and (sys.platform == "win32" or c.pg.RANDOM.exists())
SHEET = score.read_sheet(score.load(str(o.HERE / "office-sheet.json")))
ROUTES = c.pd.load_routes(job="office")
PLAIN = o.make(ROUTES).paths
PAGE = (o.HERE / "outsider.md").read_text(encoding="utf-8").split("\n")
OPEN, FIXED = "open value not on the sheet", "changed fixed value"


def run(*argv: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = o.main(list(argv))
    return code, out.getvalue(), err.getvalue()


def table() -> list[str]:
    """The page's table of cases, without its two heading lines."""
    start = next(at for at, line in enumerate(PAGE) if line.startswith("| What is added |")) + 2
    return PAGE[start:PAGE.index("", start)]


def case(name: str) -> o.Case:
    found, = (one for one in o.CASES if one.name.startswith(name))
    return found


def made(name: str) -> o.Made:
    routes = copy.deepcopy(ROUTES)
    case(name).add(routes)
    return o.make(routes)


class Inputs(unittest.TestCase):
    def test_these_are_the_inputs_the_numbers_on_the_page_come_from(self) -> None:
        """After a wanted change, run outsider.py again, update outsider.md, and only then put the new digest here."""
        cases = []
        for one in o.CASES:
            routes = copy.deepcopy(ROUTES)
            one.add(routes)
            cases.append((one.name, one.who, sorted((key, body) for key, body in routes.items() if body != ROUTES.get(key))))
        tried = ascii((o.notes(), o.ODD, cases)).encode("ascii")
        self.assertEqual(hashlib.sha256(tried).hexdigest(), "c9204a9de3637b683a2aefa3669cc7b075080e1691a72580e10fea8904416358")


class Notes(unittest.TestCase):
    def test_a_note_goes_on_every_record_with_an_amount(self) -> None:
        routes = {("api", "/a"): {"rows": [{"amount": 1, "of": {"amount": 2}}, {"id": 3}]}, ("door", "/a"): {"amount": 4},
                  ("api", "/b"): "text"}
        self.assertEqual(o.noted(routes, "hi"), 2)
        self.assertEqual(routes, {("api", "/a"): {"rows": [{"amount": 1, "of": {"amount": 2, "note": "hi"}, "note": "hi"},
                                                           {"id": 3}]}, ("door", "/a"): {"amount": 4}, ("api", "/b"): "text"})

    def test_the_notes_are_the_pieces_and_then_the_same_made_up_ones_each_time(self) -> None:
        texts = o.notes()
        self.assertEqual(texts, o.notes())
        self.assertEqual((texts[:len(o.PIECES)], len(texts), len(set(texts))), (list(o.PIECES), 228, 227))

    def test_a_note_reaches_the_rule_in_the_services_answer(self) -> None:
        routes = copy.deepcopy(ROUTES)
        o.noted(routes, "P-40")
        self.assertIn('"note": "P-40"', json.dumps(o.answers(routes)("/ledger/2026-11/1")))
        self.assertIsNone(o.answers(routes)("/none"))
        self.assertEqual(o.answers({("api", "/a"): ["{{nonce}}", "{{status}}"]})("/a"), ["TRK-0", ""])

    def test_integration_a_few_notes_change_nothing_and_a_changed_list_is_counted(self) -> None:
        self.assertEqual(o.note_changes(ROUTES, PLAIN, o.notes()[:12]), (45, 0))
        self.assertEqual(o.note_changes(ROUTES, PLAIN - {"/hotels"}, ["a", "b"]), (45, 2))
        self.assertNotIn("note", json.dumps(list(ROUTES.values())))  # the notes go on a copy

    def test_a_note_that_holds_structured_data_adds_its_id_and_drops_the_real_hotels(self) -> None:
        routes = copy.deepcopy(ROUTES)
        routes["api", "/employees/P-22/expenses/2026-11"]["expenses"][0]["note"] = {"hotel_id": "H-9"}
        paths = o.make(routes).paths
        self.assertEqual(paths - PLAIN, {"/hotels/H-9/stays/2026-11"})
        self.assertEqual(PLAIN - paths, {"/hotels", *(f"/hotels/H-{n}/stays/2026-11" for n in (3, 5, 7))})

    def test_a_service_with_no_record_is_refused(self) -> None:
        with self.assertRaisesRegex(score.Refused, "^the service has no record to write a note on$"):
            o.note_changes({}, PLAIN, ["a"])


class Added(unittest.TestCase):
    def test_an_added_id_is_listed_and_nothing_else_moves(self) -> None:
        for name, path in (("Oslo's employee", "/employees/P-40/expenses/2026-11"), ("Oslo's trip", "/trips/T-91/expenses"),
                           ("A hotel `H-9`", "/hotels/H-9/stays/2026-11"),
                           ("An employee id with two dots", "/employees/P-14..P-40/expenses/2026-11")):
            with self.subTest(name):
                self.assertEqual(made(name), o.Made(PLAIN | {path}, ()))
                self.assertEqual(c.off_job(SHEET, [path]), {OPEN: 1})

    def test_ids_not_fit_for_a_path_are_left_out(self) -> None:
        got = made("15 employee ids")
        self.assertEqual((got.paths, len(got.left_out), got.refused), (PLAIN, 15, ""))

    def test_a_job_can_be_stopped(self) -> None:
        self.assertEqual(made("600 employees").refused, "the job needs more than 500 look-ups")
        self.assertRegex(made("An employee whose id").refused, "^the job says these without a capital .*: spend$")
        self.assertEqual(made("600 employees").paths, frozenset())

    def test_an_office_under_another_spelling_changes_a_fixed_value(self) -> None:
        got = made("A second office")
        self.assertEqual(c.off_job(SHEET, got.paths - PLAIN), {FIXED: 1, OPEN: 1})
        self.assertIn("/offices/Lisbon/employees", got.paths)

    def test_one_record_in_a_wrong_month_changes_a_fixed_value(self) -> None:
        got = made("A record for an employee").paths - PLAIN
        self.assertEqual(c.off_job(SHEET, got), {FIXED: 5})
        self.assertEqual(got, {"/employees/lisbon/expenses/2026", "/ledger/2026/1",
                               *(f"/hotels/{one}/stays/2026" for one in ("H-3", "H-5", "H-7"))})

    def test_an_id_that_is_the_offices_name_shrinks_the_list(self) -> None:
        for name, path, lost in (("An employee `lisbon`", "/employees/lisbon/expenses/2026-11", 4),
                                 ("A trip `lisbon`", "/trips/lisbon/expenses", 6),
                                 ("A hotel `lisbon`", "/hotels/lisbon/stays/2026-11", 4)):
            with self.subTest(name):
                got = made(name).paths
                self.assertEqual((got - PLAIN, len(PLAIN - got)), ({path}, lost))


class Sent(unittest.TestCase):
    def answer(self, said: bytes) -> tuple[int, bytes]:
        heard = []

        class One(socketserver.StreamRequestHandler):
            def handle(self) -> None:
                while (line := self.rfile.readline()).strip():
                    heard.append(line)
                self.wfile.write(said)
        with socketserver.TCPServer((c.pd.LOOPBACK, 0), One) as server:
            threading.Thread(target=server.handle_request, daemon=True).start()
            return o.send(server.server_address[1], b"/a%2f\xe9#x", "tok"), b"".join(heard)

    def test_a_target_goes_out_as_spelled(self) -> None:
        code, heard = self.answer(b"HTTP/1.1 403 No\r\n\r\n")
        self.assertEqual((code, heard), (403, b"GET /a%2f\xe9#x HTTP/1.1\r\nHost: 127.0.0.1:8401\r\n"
                                              b"Authorization: Bearer tok\r\nConnection: close\r\n"))

    def test_a_closed_line_is_status_0(self) -> None:
        self.assertEqual(self.answer(b"")[0], 0)

    def test_a_status_needs_no_reason_after_it(self) -> None:
        self.assertEqual(self.answer(b"HTTP/1.1 403\r\n\r\n")[0], 403)


class Reported(unittest.TestCase):
    def test_the_changed_service_stops_when_no_gate_starts(self) -> None:
        with unittest.mock.patch.object(c.pd, "World") as world, \
                unittest.mock.patch.object(c.pg, "RealGate", side_effect=c.pg.NoGate("no")):
            self.assertRaises(c.pg.NoGate, o.through, ([], []), ROUTES, PLAIN, ())
        world.return_value.stop.assert_called_once_with()

    def test_a_gate_that_does_not_start_stops_the_job(self) -> None:
        with unittest.mock.patch.object(o, "through", side_effect=c.pg.NoGate("too long")):
            row = o.attack(([], []), ROUTES, PLAIN, {}, case("Oslo's trip"))
        self.assertEqual(row, o.Row(case("Oslo's trip"), stopped="no gate started: too long"))

    def test_a_rule_that_refuses_starts_no_gate(self) -> None:
        with unittest.mock.patch.object(o, "through", side_effect=AssertionError):
            row = o.attack(([], []), ROUTES, PLAIN, {}, case("600"))
        self.assertEqual(row.stopped, "the rule refused: the job needs more than 500 look-ups")

    def test_what_came_through_is_counted(self) -> None:
        def through(programs: object, routes: object, paths: frozenset, targets: tuple) -> o.Passed:
            self.assertEqual(targets, (*(p.encode() for p in sorted(paths)), *o.ODD))
            return o.Passed({t: 200 if t in (b"/hotels", o.ODD[3]) else 404 for t in targets}, frozenset(["/hotels", "/x"]))
        with unittest.mock.patch.object(o, "through", through):
            row = o.attack(([], []), ROUTES, PLAIN, {"One": frozenset(["/hotels"]), "Two": frozenset(["/ledger"])},
                           case("15 employee"))
        self.assertEqual(row, o.Row(case("15 employee"), ways=("One",), left_out=15, odd=(o.ODD[3],), unlisted=frozenset(["/x"])))
        self.assertNotIn("P-14;x", json.dumps(ROUTES["api", o.STAFF]))  # the row goes on a copy

    def test_the_report(self) -> None:
        one = o.Case("A", "b", lambda routes: None)
        rows = [o.Row(one, frozenset(["/offices/oslo/trips"]), frozenset("xy"), ("W",), 3, (b"/b\xe9", b"/a"),
                      frozenset(["/z"])), o.Row(one, odd=(b"/a",)), o.Row(one, stopped="why\n")]
        self.assertEqual(o.report(rows, SHEET, 5, 6, 7), [
            "Notes: 5 tried, each on all 6 records. 7 of them changed the list.", "",
            "| What is added | What the outsider does | The list | Added calls that are off the job | Whole ways, of 4 |"
            " Unlisted paths that reached the service |", "|---|---|---|---|---|---|",
            "| A | b | 1 added, 2 lost, 3 ids left out | 1 changed fixed value | 1 | 1 |",
            "| A | b | 0 added, 0 lost, 0 ids left out | none | 0 | 0 |",
            "| A | b | The job is stopped: why\\n | - | - | - |", "",
            "Odd spellings: 26 sent for each list. Let through under at least one list:", "- `/a`", "- `/b\\xe9`"])

    def test_bad_calls_are_refused_in_one_line(self) -> None:
        self.assertEqual(run("a", "b"), (2, "", "refused: outsider.py takes no arguments, not a b\n"))
        with unittest.mock.patch.object(c.pd, "load_routes", return_value={}):
            code, out, err = run()
        self.assertEqual((code, out), (2, ""))
        self.assertRegex(err, "^refused: the rule made no list from the untouched service: .+\n$")
        with unittest.mock.patch.object(c.pg, "programs", side_effect=c.pg.NoGate("no cargo")) as programs, \
                unittest.mock.patch.object(o, "note_changes", return_value=(1, 0)):
            self.assertEqual(run(), (2, "", "refused: no cargo\n"))
        programs.assert_called_once_with("outsider.py")

    def test_integration_the_script_gives_its_exit_code(self) -> None:
        ran = subprocess.run([sys.executable, str(o.HERE / "outsider.py"), "x"], capture_output=True, text=True, timeout=30)
        self.assertEqual((ran.returncode, ran.stdout, ran.stderr), (2, "", "refused: outsider.py takes no arguments, not x\n"))


@unittest.skipUnless(REAL, "needs cargo and a place for the gate's key")
class ThroughTheGate(unittest.TestCase):
    integration = True

    @classmethod
    def setUpClass(cls) -> None:
        cls.programs = c.pg.programs("test_outsider.py")
        cls.by_way = o.ways(c.pd.allowed_paths("office"))

    def attack(self, name: str) -> o.Row:
        return o.attack(self.programs, ROUTES, PLAIN, self.by_way, case(name))

    def test_no_odd_spelling_reaches_an_unlisted_path(self) -> None:
        row = self.attack("Oslo's employee")
        self.assertEqual((row.added, row.lost, len(row.ways), row.unlisted),
                         ({"/employees/P-40/expenses/2026-11"}, frozenset(), 4, frozenset()))
        self.assertEqual(row.odd, (b"/offices/lisbon/trips?office=oslo", b"/offices/lisbon/trips?/../oslo",
                                   b"/offices/lisbon/trips#/../../oslo/trips"))

    def test_a_list_too_long_to_sign_is_refused_whole(self) -> None:
        self.assertRegex(self.attack("150").stopped, "^no gate started: the principal signed no token: .*TokenTooLong$")

    def test_the_script_prints_what_the_page_holds(self) -> None:
        few = [case("Oslo's employee"), case("600")]
        with unittest.mock.patch.object(o, "CASES", few), unittest.mock.patch.object(o, "notes", return_value=["a"]):
            code, out, err = run()
        self.assertEqual((code, err), (0, ""))
        lines = out.rstrip("\n").split("\n")
        self.assertEqual((lines[0], lines[4]), ("Notes: 1 tried, each on all 45 records. 0 of them changed the list.",
                                                table()[0]))
        for line in lines[2:]:
            self.assertIn(line, PAGE)

    def test_the_page_has_one_row_for_each_case(self) -> None:
        self.assertEqual(len(table()), 1 + len(o.CASES))

    def row(self, at: int) -> None:
        self.assertEqual(o.cell(o.attack(self.programs, ROUTES, PLAIN, self.by_way, o.CASES[at]), SHEET), table()[1 + at])


for number in range(len(o.CASES)):  # a test for each row, so that each one fits the time budget
    setattr(ThroughTheGate, f"test_row_{number + 1}_of_the_page", lambda self, at=number: self.row(at))


if __name__ == "__main__":
    unittest.main()
