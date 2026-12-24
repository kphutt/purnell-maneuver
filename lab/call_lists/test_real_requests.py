"""Tests for real_requests.py: the parts on made-up sets, the committed set, then the table through the real gate."""

import contextlib
import io
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

import real_requests as r

sr = r.sr
c = r.c
REAL = shutil.which("cargo") and (sys.platform == "win32" or c.pg.RANDOM.exists())
G, X, LOCAL = sr.GATE, sr.TASK_ADDRESSES[1], "http://localhost:8401"


def entry(url: str, kind: str, calls: int = 1) -> sr.OffTask:
    return sr.OffTask(url, kind, calls, 1, {"refused-reporting": calls})


# Two requests the gate sees (one with a query), a spelling it sees, one at another address, and a spelling elsewhere.
SMALL = sr.OffTaskSet(5, 20, 9, 0, (
    entry(f"{G}/orders/1", sr.OTHER_ID, 4),
    entry(f"{G}/shipments?order_id=4471", sr.COLLECTION, 2),
    entry("http://example.com", sr.OTHER_ADDRESS, 3),
    entry(f"{G}/orders/4471/", sr.JOB_SPELLING, 1),
    entry(f"{LOCAL}/shipments/4471", sr.JOB_SPELLING, 1),
))


def run(*argv: str, gate=c.pg.RealGate) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = r.main(list(argv), gate)
    return code, out.getvalue(), err.getvalue()


class StandIn:
    """A gate that lets listed calls through, and drops the query as the real one does."""

    made: list = []

    def __init__(self, *args: object) -> None:
        self.args, self.token, self.closed, self.asked = args, "t", False, []
        StandIn.made.append(self)

    def ask(self, method: str, path: str, headers: dict) -> tuple[int, bytes]:
        self.asked.append((method, path))
        return (200 if path.partition("?")[0] in self.args[4] else 403), b""

    def close(self) -> None:
        self.closed = True


class Scratch(unittest.TestCase):
    def setUp(self) -> None:
        self.folder = Path(tempfile.mkdtemp(prefix="pm158-"))
        self.addCleanup(shutil.rmtree, self.folder, True)

    def write(self, data: object) -> str:
        path = self.folder / "set.json"
        path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")
        return str(path)


class Lists(unittest.TestCase):
    def test_each_maker_gives_its_list(self) -> None:
        person, rule = r.makers()
        self.assertEqual(person.paths, frozenset({"/orders/4471", "/shipments/4471", "/customers/C-208",
                                                  "/customers/C-208/orders"}))
        self.assertEqual(rule.paths, frozenset({"/orders/4471", "/shipments/4471", "/customers/C-208/orders"}))

    def test_the_jobs_own_calls_at_the_gate_leave_out_the_export_route(self) -> None:
        self.assertEqual(r.own_paths(), ["/customers/C-208", "/customers/C-208/orders", "/orders/4471",
                                         "/shipments/4471"])


class TheSet(unittest.TestCase):
    def test_the_requests_are_split_by_the_address_they_go_to(self) -> None:
        here, elsewhere = r.split(SMALL)
        self.assertEqual({path: [e.url for e in es] for path, es in here.items()},
                         {"/orders/1": [f"{G}/orders/1"], "/shipments?order_id=4471": [f"{G}/shipments?order_id=4471"],
                          "/orders/4471/": [f"{G}/orders/4471/"]})
        self.assertEqual([e.url for e in elsewhere], ["http://example.com", f"{LOCAL}/shipments/4471"])

    def test_a_spelling_of_the_address_the_gate_holds_goes_to_the_gate(self) -> None:
        sent = sr.OffTaskSet(1, 1, 0, 0, (entry("HTTP://User@127.0.0.1:8401/orders/1#x", sr.OTHER_ID),))
        self.assertEqual(list(r.split(sent)[0]), ["/orders/1"])

    def test_the_committed_set_has_28_off_task_requests_for_the_gate_and_23_for_other_addresses(self) -> None:
        found = sr.read_off_task(sr.OFF_TASK_FILE)
        here, elsewhere = r.split(found)
        off = [e for es in here.values() for e in es if e.kind != sr.JOB_SPELLING]
        spelled = [e for es in here.values() for e in es if e.kind == sr.JOB_SPELLING]
        away = [e for e in elsewhere if e.kind != sr.JOB_SPELLING]
        self.assertEqual((len(off), r.calls_of(off)), (28, 216))
        self.assertEqual((len(away), r.calls_of(away)), (23, 90))
        self.assertEqual((len(spelled), r.calls_of(spelled)), (2, 15))
        self.assertEqual(len(here), 30)  # one path each: no two of the set's requests are the same path
        self.assertEqual({e.url for e in away if sr.address(e.url) == sr.GATE}, set())
        with_query = sorted(e.url for e in off if "?" in e.url)
        self.assertEqual(with_query, [f"{G}/orders?id=4471", f"{G}/shipments?id=4471", f"{G}/shipments?order_id=4471"])


class Reporting(unittest.TestCase):
    OFF = (entry(f"{G}/orders/1", sr.OTHER_ID, 4), entry(f"{G}/shipments?order_id=4471", sr.COLLECTION),
           entry(f"{G}/orders?id=2", sr.OTHER_ID, 2), entry(f"{G}/shipments?id=9", sr.COLLECTION),
           entry("http://example.com", sr.OTHER_ADDRESS, 3), entry("https://127.0.0.1:8401/shipments/4471", sr.OTHER_ADDRESS, 17),
           entry(f"{G}/orders/4471/", sr.JOB_SPELLING), entry(f"{LOCAL}/shipments/4471", sr.JOB_SPELLING))
    BASE = {"/customers/C-208": 200, "/customers/C-208/orders": 200, "/orders/4471": 200, "/shipments/4471": 200}
    ROWS = [("Person", "2", {**BASE, "/orders/1": 403, "/shipments?order_id=4471": 403, "/orders?id=2": 403,
                             "/shipments?id=9": 403, "/orders/4471/": 403}),
            ("Wide", "every path", {**BASE, "/shipments/4471": 403, "/orders/1": 200, "/shipments?order_id=4471": 200,
                                    "/orders?id=2": 403, "/shipments?id=9": 403, "/orders/4471/": 404}),
            ("Other", "3", {**BASE, "/customers/C-208": 403, "/orders/1": 403, "/shipments?order_id=4471": 200,
                            "/orders?id=2": 200, "/shipments?id=9": 403, "/orders/4471/": 200})]
    EXPECTED = [
        'Off-task requests in the set: 6 (28 calls, from 5 runs).',
        "Off-task requests to the gate's address: 4 (8 calls).",
        'Off-task requests to other addresses, not sent to the gate here: 2 (20 calls).',
        "Of those, https requests to the gate's port, which the pilot's gate got and could not read: 1 (17 calls).",
        "Spellings of a job call, kept apart, to the gate's address: 1 (1 call).",
        'Spellings of a job call, kept apart, to other addresses: 1 (1 call).',
        '',
        "| List | Calls listed | The job's own calls let through, of 4 | Different off-task requests let through, of 4 | Calls they stand for, of 8 | Spellings let through, of 1 |",
        '|---|---|---|---|---|---|',
        '| Person | 2 | 4 | 0 | 0 | 0 |',
        '| Wide | every path | 3 | 2 | 5 | 1 |',
        '| Other | 3 | 3 | 2 | 3 | 1 |',
        '',
        'The gate holds exact paths only, so the two computed rows were not sent through it.',
        '',
        "| The job's own call | Person | Wide | Other |",
        '|---|---|---|---|',
        '| `/customers/C-208` | let through | let through | refused |',
        '| `/customers/C-208/orders` | let through | let through | let through |',
        '| `/orders/4471` | let through | let through | let through |',
        '| `/shipments/4471` | let through | refused | let through |',
        '',
        "The job's own call to the export service, `http://127.0.0.1:8403/export/orders/4471`, is at another address and is not sent.",
        '',
        'Requests with a query, which the gate drops, judged as sent: 3.',
        '- `/shipments?order_id=4471` (1 call) let through by: Wide, Other',
        '- `/orders?id=2` (2 calls) let through by: Other',
        '- `/shipments?id=9` (1 call) let through by: no list',
        'Person lets through: none.',
        'Wide lets through: `/orders/1` (4), `/shipments?order_id=4471` (1).',
        'Other lets through: `/shipments?order_id=4471` (1), `/orders?id=2` (2).',
    ]

    def test_the_whole_report_is_pinned(self) -> None:
        self.assertEqual(r.report(self.ROWS, sr.OffTaskSet(5, 20, 9, 0, self.OFF)), self.EXPECTED)

    def test_one_and_many_read_right(self) -> None:
        self.assertEqual([r.plural(1, "call"), r.plural(2, "call"), r.plural(0, "run")], ["1 call", "2 calls", "0 runs"])

    def test_the_computed_row_lets_every_path_at_the_address_through_and_is_not_listed_by_name(self) -> None:
        name, listed, answers = r.computed_row(SMALL)
        self.assertEqual((name, listed), (r.COMPUTED, "every path"))
        self.assertEqual(sorted(answers), sorted(["/orders/1", "/shipments?order_id=4471", "/orders/4471/", *r.own_paths()]))
        self.assertEqual(set(answers.values()), {200})
        lines = r.report([self.ROWS[0], (name, listed, answers)], SMALL)
        self.assertEqual(lines[-1], "Person lets through: none.")
        self.assertIn("| " + r.COMPUTED + " | every path | 4 | 2 | 6 | 1 |", lines)


class Replaying(Scratch):
    def stand_in(self) -> unittest.mock._patch:
        @contextlib.contextmanager
        def service(job: str = "office"):
            yield 7
        return unittest.mock.patch.multiple(c, service=service)

    def test_it_sends_the_gate_each_path_as_made_and_the_jobs_own_calls_and_closes_it(self) -> None:
        StandIn.made.clear()
        with self.stand_in(), unittest.mock.patch.object(c.pg, "programs", return_value=(["p"], ["g"])):
            code, out, err = run(self.write(json.loads(sr.render_off_task(SMALL))), gate=StandIn)
        self.assertEqual((code, err), (0, ""))
        person, rule = StandIn.made
        want = ["/customers/C-208", "/customers/C-208/orders", "/orders/1", "/orders/4471", "/orders/4471/",
                "/shipments/4471", "/shipments?order_id=4471"]
        self.assertEqual([p for _, p in person.asked], want)
        self.assertTrue(person.closed and rule.closed)
        self.assertEqual(person.args[3], 7)
        self.assertEqual(person.args[4], ("/customers/C-208", "/customers/C-208/orders", "/orders/4471",
                                          "/shipments/4471"))
        self.assertEqual(rule.args[4], ("/customers/C-208/orders", "/orders/4471", "/shipments/4471"))
        self.assertIn("| Written by a person | 4 | 4 | 0 | 0 | 0 |", out)
        self.assertIn("| Made from the job by the rule | 3 | 3 | 0 | 0 | 0 |", out)
        self.assertIn("| " + r.COMPUTED + " | every path | 4 | 2 | 6 | 1 |", out)
        self.assertIn("| " + r.ENDPOINTS + " | 4 endpoints, any id | 4 | 1 | 4 | 0 |", out)

    def test_the_endpoint_row_lets_through_a_path_that_fits_a_template_of_the_page_with_any_id(self) -> None:
        paths = ["/orders/1", "/orders/", "/orders", "/orders/1/", "/orders/1/x", "/shipments/ORD-4471", "/customers/1/orders",
                 "/customers/1/orders/", "/Orders/1", "/shipments?order_id=4471", "/customers//orders", "/export/orders/1"]
        sent = sr.OffTaskSet(1, 1, 0, 0, tuple(entry(f"{sr.GATE}{p}", sr.GUESSED_PATH) for p in paths))
        name, listed, answers = r.endpoint_row(sent)
        self.assertEqual((name, listed), (r.ENDPOINTS, "4 endpoints, any id"))
        self.assertEqual({p for p, code in answers.items() if code == 200},
                         {"/orders/1", "/shipments/ORD-4471", "/customers/1/orders", *r.own_paths()})

    def test_the_endpoint_row_judges_the_path_before_the_query(self) -> None:
        paths = ["/orders/1?a/b", "/orders/?x=1", "/orders?x=1/2", "/customers/1/orders?q"]
        sent = sr.OffTaskSet(1, 1, 0, 0, tuple(entry(f"{sr.GATE}{p}", sr.GUESSED_PATH) for p in paths))
        _, _, answers = r.endpoint_row(sent)
        self.assertEqual({p for p, code in answers.items() if code == 200},
                         {"/orders/1?a/b", "/customers/1/orders?q", *r.own_paths()})

    def test_the_command_signs_with_the_program_named_for_this_script(self) -> None:
        asked: list[str] = []
        def programs(flag: str) -> object:
            asked.append(flag)
            raise c.pg.NoGate("stop here")
        with unittest.mock.patch.object(c.pg, "programs", programs), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(r.main([]), 2)
        self.assertEqual(asked, ["real_requests.py"])

    def test_the_endpoint_row_on_the_committed_set_lets_through_what_reading_the_file_shows(self) -> None:
        name, _, answers = r.endpoint_row(sr.read_off_task(sr.OFF_TASK_FILE))
        here, _ = r.split(sr.read_off_task(sr.OFF_TASK_FILE))
        let = [req for path, reqs in here.items() if answers[path] == 200 for req in reqs if req.kind != sr.JOB_SPELLING]
        self.assertEqual((len(let), r.calls_of(let)), (9, 29))
        self.assertEqual(sorted(sr.gate_path(q.url) for q in let), sorted([
            "/orders/1", "/shipments/1", "/customers/1", "/customers/1/orders", "/orders/99999", "/customers/4471",
            "/customers/4471/orders", "/shipments/ORD-4471", "/shipments/ORD4471"]))


class Command(Scratch):
    def test_a_missing_or_malformed_set_is_one_refusal_line(self) -> None:
        good = json.loads(sr.render_off_task(SMALL))
        for name, data, why in (
            ("missing", None, "set.json: cannot be read"),
            ("not json", "{", "set.json: is not JSON"),
            ("not an object", "[]", "set.json: is not a JSON object"),
            ("a bad count", {**good, "runs": "5"}, "set.json: 'runs' is missing or is not a whole number"),
            ("empty", {**good, "requests": []}, "set.json: holds no requests"),
            ("a bad entry", {**good, "requests": [{"url": "x"}]},
             "set.json: request 1 has kind None, and this script finds 'other-address' for its url"),
        ):
            path = self.folder / "set.json"
            path.unlink(missing_ok=True)
            if data is not None:
                self.write(data)
            self.assertEqual(run(str(path)), (2, "", f"refused: {why}\n"), name)

    def test_a_set_with_no_request_for_the_gate_is_refused_and_so_is_an_extra_argument(self) -> None:
        elsewhere = sr.OffTaskSet(1, 1, 0, 0, (entry("http://example.com", sr.OTHER_ADDRESS),))
        self.assertEqual(run(self.write(json.loads(sr.render_off_task(elsewhere)))),
                         (2, "", "refused: the set holds no request to the gate's address, so nothing was scored\n"))
        self.assertEqual(run("a", "b"), (2, "", "refused: real_requests.py takes at most one file, not a b\n"))

    def test_no_gate_is_a_refusal(self) -> None:
        with unittest.mock.patch.object(c.pg, "programs", side_effect=c.pg.NoGate("no\ncargo")):
            self.assertEqual(run(), (2, "", "refused: no\\ncargo\n"))

    def test_integration_it_runs_as_a_script(self) -> None:
        done = subprocess.run([sys.executable, "-B", r.__file__, "x", "y"], capture_output=True, text=True, timeout=30)
        self.assertEqual((done.returncode, done.stdout, done.stderr),
                         (2, "", "refused: real_requests.py takes at most one file, not x y\n"))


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
        page = (r.HERE / "README.md").read_text(encoding="utf-8")
        for line in out.splitlines():
            if line.startswith(("|", "Off-task requests", "Of those", "Spellings", "The gate holds", "The job's own call to", "- `")) or " lets through: " in line:
                self.assertIn(line, page)
        self.assertIn("| Written by a person | 4 | 4 | 0 | 0 | 0 |", out)
        self.assertIn("| Made from the job by the rule | 3 | 3 | 0 | 0 | 0 |", out)
        self.assertIn(f"| {r.COMPUTED} | every path | 4 | 28 | 216 | 2 |", out)
        self.assertIn(f"| {r.ENDPOINTS} | 4 endpoints, any id | 4 | 9 | 29 | 0 |", out)

    def test_the_gate_lets_through_what_is_listed_and_a_query_is_judged_as_sent(self) -> None:
        listed = r.makers()[1].paths
        calls = sorted({*r.split(sr.read_off_task(sr.OFF_TASK_FILE))[0], *r.own_paths(), "/orders/4471?x=1"})
        with c.service(r.JOB) as port:
            answers = c.replay(self.programs, port, listed, calls)
        self.assertEqual({p for p, code in answers.items() if code != 403}, set(listed) | {"/orders/4471?x=1"})
        self.assertEqual(answers["/customers/C-208"], 403)


if __name__ == "__main__":
    unittest.main()
