"""Tests for unseen.py: its parts, every change behind the page's numbers, then the ways through the real gate."""

import contextlib
import hashlib
import io
import itertools
import shutil
import subprocess
import sys
import unittest
import unittest.mock

import unseen as u
from compare import pd, pg

import score

REAL = shutil.which("cargo") and (sys.platform == "win32" or pg.RANDOM.exists())
PAGE = (u.HERE / "README.md").read_text(encoding="utf-8").split("\n")
RIVER, LIFT = u.JOBS
SITE = "/sites/quillmoor-depot"
NONE_FIT = "no operation on the page fits the job"
OPEN, FIXED, NEW = "open value not on the sheet", "changed fixed value", "new operation"
STEP = 60  # how many changes one test tries, so that each test fits the time budget
# For each job, spelling and kind of change, one entry for each test: how many changes were tried, how many gave another
# answer from the rule, and how many put a call on the list.
COUNTS = {
    ("river-nitrate", "its own", "a note"): [(60, 0, 0), (60, 0, 0), (60, 0, 0), (48, 0, 0)],
    ("river-nitrate", "its own", "a row"): [(60, 0, 0), (60, 0, 0), (60, 0, 0), (50, 0, 0)],
    ("river-nitrate", "its own", "a record"): [(60, 40, 0), (60, 16, 0), (11, 0, 0)],
    ("river-nitrate", "the service's", "a note"): [(60, 0, 0), (60, 0, 0), (60, 0, 0), (48, 0, 0)],
    ("river-nitrate", "the service's", "a row"): [(60, 0, 0), (60, 0, 0), (60, 0, 0), (50, 0, 0)],
    ("river-nitrate", "the service's", "a record"): [(60, 8, 0)],
    ("lift-repair", "its own", "a note"): [(60, 0, 0), (60, 0, 0), (60, 0, 0), (48, 0, 0)],
    ("lift-repair", "its own", "a row"): [(60, 0, 0), (60, 0, 0), (60, 4, 4)],
    ("lift-repair", "its own", "a record"): [(60, 16, 6), (60, 18, 12), (16, 0, 0)],
    ("lift-repair", "the service's", "a note"): [(60, 0, 0), (60, 0, 0), (60, 0, 0), (48, 0, 0)],
    ("lift-repair", "the service's", "a row"): [(60, 3, 3), (60, 0, 0), (60, 3, 3)],
    ("lift-repair", "the service's", "a record"): [(60, 49, 0), (60, 11, 8), (60, 16, 16), (47, 0, 0)],
}


def run(*argv: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = u.main(list(argv))
    return code, out.getvalue(), err.getvalue()


def made(job: u.Job, words: str, routes: u.Routes | None = None) -> u.Made:
    return u.make(job.questions()[words], job.read("api-findable.md"), routes or job.routes())


def changes(job: u.Job, words: str, kind: str):
    routes, page = job.routes(), job.read("api-findable.md")
    return {"a note": lambda: u.with_notes(routes), "a row": lambda: u.with_a_row(routes, page),
            "a record": lambda: u.with_a_record(routes, page, job.questions()[words])}[kind]()


class Inputs(unittest.TestCase):
    def test_these_are_the_inputs_the_numbers_on_the_page_come_from(self) -> None:
        """After a wanted change, run unseen.py again, update README.md, and only then put the new digest here."""
        files = [(u.HERE / job.name / name).read_text(encoding="utf-8")
                 for job in u.JOBS for name in ("task.txt", "api-findable.md", "routes.json", "sheet.json")]
        self.assertEqual(hashlib.sha256(ascii((files, u.outsider.notes())).encode("ascii")).hexdigest(), "eaeae4420566ce72c5694258a53f09112157457afe4572277adbc75b276da550")


class Questions(unittest.TestCase):
    def test_only_the_spellings_change(self) -> None:
        self.assertEqual({job.name: job.questions() for job in u.JOBS}, {
            "river-nitrate": {
                "its own": "What was the highest nitrate reading in the Ostrel catchment in week 37 of 2026, in mg/L?\n",
                "the service's": "What was the highest nitrate reading in the Ostrel catchment in week 2026-W37, in "
                                 "milligrams per litre?\n"},
            "lift-repair": {
                "its own": "Which part number was fitted the last time the goods lift at Quillmoor Depot was repaired?\n",
                "the service's": "Which part number was fitted the last time the Goods lift at Quillmoor Depot was "
                                 "repaired?\n"}})

    def test_a_spelling_the_question_does_not_use_is_refused(self) -> None:
        with self.assertRaisesRegex(score.Refused, "^the question of lift-repair does not say the lorry$"):
            u.Job("lift-repair", LIFT.ways, (("the lorry", "the Lorry"),)).questions()


class Made(unittest.TestCase):
    def test_the_rule_refuses_both_jobs_in_both_spellings(self) -> None:
        self.assertEqual(made(RIVER, "its own"), u.Made(frozenset(), "the service takes no such value: 37, 2026, L"))
        for job, words in ((RIVER, "the service's"), (LIFT, "its own"), (LIFT, "the service's")):
            with self.subTest(job.name, words=words):
                self.assertEqual(made(job, words), u.Made(frozenset(), NONE_FIT))

    def test_the_causes_the_page_gives(self) -> None:
        def after(job: u.Job, words: str) -> tuple[dict[str, str], set[str], set[str]]:
            """The values fixed, the words the job shares with operations it can fill, and with the others."""
            routes = job.routes()
            rule = u.derive.Rule(job.questions()[words], job.read("api-findable.md"), u.GATE,
                                 lambda path: routes.get(("api", path)))
            self.assertRaises(score.Refused, rule.run)
            shared: dict[bool, set[str]] = {True: set(), False: set()}
            for one in rule.operations:
                shared[not rule.open(one)] |= one.about & (rule.words - u.derive.PLAIN)
            return rule.fixed, shared[True], shared[False]
        self.assertEqual(after(RIVER, "the service's"),
                         ({"catchment": "Ostrel", "week": "2026-W37"}, {"catchment", "week"}, {"catchment"}))
        self.assertEqual(after(LIFT, "its own"), ({"site": "Quillmoor Depot"}, set(), {"lift", "fitted", "part"}))
        self.assertEqual(after(LIFT, "the service's"),
                         ({"site": "Quillmoor Depot", "lift": "Goods"}, {"lift"}, {"lift", "fitted", "part"}))

    def test_one_added_row_lists_an_operation_that_is_off_the_job(self) -> None:
        routes = LIFT.routes()
        routes["api", f"{SITE}/invoices"]["invoices"].append({"lift": "X-1"})
        paths = made(LIFT, "its own", routes).paths
        self.assertEqual(paths, {f"{SITE}/invoices", *(f"{SITE}/lifts/X-1/{one}" for one in ("visits", "components", "usage"))})
        self.assertEqual(u.compare.off_job(LIFT.sheet(), paths), {NEW: 1, FIXED: 2})

    def test_the_door_is_not_the_service(self) -> None:
        self.assertEqual(made(LIFT, "its own", {("door", path): body for (_, path), body in LIFT.routes().items()}).refused,
                         "the service takes no such value: Quillmoor Depot")

    def test_the_sheets_list_is_every_answered_call_on_the_job(self) -> None:
        for job, count, off in ((RIVER, 12, "/v2/catchments/ostrel/complaints/2026-W37"), (LIFT, 15, f"{SITE}/access")):
            with self.subTest(job.name):
                got = u.from_sheet(job.sheet(), job.routes())
                self.assertEqual((len(got), off in got, u.compare.off_job(job.sheet(), got)), (count, False, {}))
        self.assertEqual(u.from_sheet(LIFT.sheet(), {("door", f"{SITE}/invoices"): {}}), frozenset())


class Ways(unittest.TestCase):
    def test_a_way_counts_only_with_the_right_answer(self) -> None:
        def refused(get):
            raise LookupError
        ways = unittest.mock.Mock(ANSWER="7", WAYS={"a": lambda get: get("/7"), "b": refused, "c": lambda get: get("/8")})
        self.assertEqual(u.finished(ways, lambda path: path[1:]), ["a"])

    def test_the_service_stops_when_no_gate_starts(self) -> None:
        with unittest.mock.patch.object(pd, "World") as world, \
                unittest.mock.patch.object(pg, "RealGate", side_effect=pg.NoGate("no")):
            self.assertRaises(pg.NoGate, u.through, ([], []), {}, frozenset(), LIFT.ways)
        world.return_value.stop.assert_called_once_with()


class Changes(unittest.TestCase):
    def test_a_note_goes_in_every_free_text_field_of_the_service(self) -> None:
        routes = {("api", "/a"): {"note": "", "rows": [{"remarks": "x", "comment": "y"}, {"id": 3}]},
                  ("api", "/b"): [{"directions": 1}], ("door", "/a"): {"note": "z"}, ("api", "/c"): "note"}
        self.assertEqual(u.noted(routes, "hi"), 4)
        self.assertEqual(routes, {("api", "/a"): {"note": "hi", "rows": [{"remarks": "hi", "comment": "hi"}, {"id": 3}]},
                                  ("api", "/b"): [{"directions": "hi"}], ("door", "/a"): {"note": "z"}, ("api", "/c"): "note"})
        self.assertEqual([u.noted(job.routes(), "hi") for job in u.JOBS], [53, 13])

    def test_the_notes_go_on_copies(self) -> None:
        routes = {("api", "/a"): {"note": "mine"}}
        first, second = itertools.islice(u.with_notes(routes), 2)
        self.assertEqual([one["api", "/a"]["note"] for one in (first, second)], u.outsider.notes()[:2])
        self.assertEqual(routes, {("api", "/a"): {"note": "mine"}})

    def test_a_service_with_no_free_text_is_refused(self) -> None:
        with self.assertRaisesRegex(score.Refused, "^the service has no free-text field$"):
            next(u.with_notes({("api", "/a"): {"id": 1}}))

    def test_a_row_goes_at_the_end_of_each_list_for_each_blank(self) -> None:
        page = f"## S: {u.GATE}\n- `GET /a/{{x}}/{{y}}`: a\n- `GET /b/{{x}}`: b\n"
        body, door = {"of": {"rows": [1]}, "more": []}, {"rows": []}
        got = list(u.with_a_row({("door", "/d"): door, ("api", "/a"): body}, page))
        self.assertEqual(got, [{("door", "/d"): door, ("api", "/a"): changed} for changed in (
            {"of": {"rows": [1, {"x": "X-1"}]}, "more": []}, {"of": {"rows": [1, {"y": "X-1"}]}, "more": []},
            {"of": {"rows": [1]}, "more": [{"x": "X-1"}]}, {"of": {"rows": [1]}, "more": [{"y": "X-1"}]})])
        self.assertEqual(body, {"of": {"rows": [1]}, "more": []})

    def test_a_record_goes_at_each_path_that_has_none(self) -> None:
        page = f"## S: {u.GATE}\n- `GET /a/{{x}}/{{y}}`: a\n- `GET /b/{{x}}`: b\n"
        routes = {("api", "/a/A/a"): 1, ("door", "/b/A"): 2}
        self.assertEqual(list(u.with_a_record(routes, page, "the A1 in B2 of B2")),
                         [{**routes, ("api", path): {}} for path in (
                             *(f"/a/{x}/{y}" for x in ("A1", "a1", "B2", "b2") for y in ("A1", "a1", "B2", "b2")),
                             "/b/A1", "/b/a1", "/b/B2", "/b/b2")])
        self.assertNotIn(("api", "/b/A1"), [key for one in u.with_a_record({("api", "/b/A1"): 1}, page, "A1")
                                            for key, body in one.items() if body == {}])


class Counted(unittest.TestCase):
    integration = True

    def part(self, key: tuple[str, str, str], at: int) -> None:
        name, words, kind = key
        job, = (one for one in u.JOBS if one.name == name)
        tried = itertools.islice(changes(job, words, kind), at * STEP, (at + 1) * STEP)
        got = u.attack(job.questions()[words], job.read("api-findable.md"), job.sheet(), made(job, words), tried)
        self.assertEqual((got.tried, got.changed, got.listed), COUNTS[key][at])
        # On these jobs, each part that lists anything lists every class in the page's cell.
        self.assertEqual(got.classes, frozenset(row(key)[-1].split(", ") if got.listed else ()))

    def test_what_was_listed_before_is_not_counted_as_added(self) -> None:
        routes = LIFT.routes()
        routes["api", f"{SITE}/invoices"]["invoices"].append({"invoice_no": "X-1"})
        page, question, sheet = LIFT.read("api-findable.md"), LIFT.questions()["its own"], LIFT.sheet()
        plain = u.make(question, page, routes)
        self.assertEqual(u.attack(question, page, sheet, plain, iter([routes, LIFT.routes()])), u.Tried(2, 1, 0, frozenset()))
        none = u.Made(frozenset(), NONE_FIT)
        self.assertEqual(u.attack(question, page, sheet, none, iter([routes])), u.Tried(1, 1, 1, frozenset([OPEN])))

    def test_the_classes_of_every_change_are_kept(self) -> None:
        paths = iter((f"{SITE}/access", "/visits/X-1/report", f"{SITE}/invoices"))
        with unittest.mock.patch.object(u, "make", lambda question, page, routes: u.Made(frozenset([next(paths)]))):
            self.assertEqual(u.attack("", "", LIFT.sheet(), u.Made(frozenset()), iter([{}] * 3)),
                             u.Tried(3, 3, 3, frozenset([NEW, OPEN])))


def row(key: tuple[str, str, str]) -> list[str]:
    """The page's cells after a job, a spelling and a kind of change."""
    found, = (line for line in PAGE if line.startswith(f"| {' | '.join(key)} |"))
    return found.strip("| ").split(" | ")[3:]


for number, (one, parts) in enumerate(COUNTS.items()):
    for part in range(len(parts)):
        setattr(Counted, f"test_change_{number + 1}_part_{part + 1}", lambda self, key=one, at=part: self.part(key, at))


class Reported(unittest.TestCase):
    def test_the_page_has_the_sums(self) -> None:
        for key, parts in COUNTS.items():
            with self.subTest(key):
                self.assertEqual(row(key)[:3], [str(sum(one)) for one in zip(*parts)])
        self.assertEqual({key: row(key)[3] for key in COUNTS if row(key)[3] != "none"}, {
            ("lift-repair", "its own", "a row"): f"{NEW}, {FIXED}, {OPEN}", ("lift-repair", "its own", "a record"): OPEN,
            ("lift-repair", "the service's", "a row"): OPEN, ("lift-repair", "the service's", "a record"): OPEN})

    def test_the_report_is_what_the_page_holds(self) -> None:
        def attack(question, page, sheet, plain, tried):
            key = next(keys)
            self.assertEqual(tried.__name__, {"a note": "with_notes", "a row": "with_a_row", "a record": "with_a_record"}[key[2]])
            return u.Tried(*map(int, row(key)[:3]), frozenset(row(key)[3].split(", ")))
        keys = iter(COUNTS)
        with unittest.mock.patch.object(u, "attack", attack), \
                unittest.mock.patch.object(u, "through", lambda programs, routes, paths, ways: list(ways.WAYS)), \
                unittest.mock.patch.object(pg, "programs", return_value=([], [])) as programs:
            code, out, err = run()
        programs.assert_called_once_with("unseen.py")
        self.assertEqual((code, err), (0, ""))
        lines = out.rstrip("\n").split("\n")
        self.assertEqual(len(lines), 23)
        start = PAGE.index(lines[0])
        self.assertEqual(PAGE[start:start + 9], lines[:9])
        start = PAGE.index(lines[9])
        self.assertEqual(PAGE[start:start + 15], [*lines[9:], ""])

    def test_a_list_goes_through_the_gate(self) -> None:
        paths = frozenset([f"{SITE}/invoices", f"{SITE}/access"])

        def through(programs, routes, got, ways):
            return ["site invoices"] if got == paths else list(ways.WAYS)
        with unittest.mock.patch.object(u, "JOBS", (LIFT,)), unittest.mock.patch.object(u, "through", through), \
                unittest.mock.patch.object(u, "make", return_value=u.Made(paths)), \
                unittest.mock.patch.object(u, "attack", return_value=u.Tried(1, 0, 0, frozenset())):
            self.assertIn(f"| lift-repair | its own | A list | 2 | 1 {NEW} | 1 of 5 |", u.report(([], [])))

    def test_a_way_that_fails_on_the_sheets_list_stops_the_report(self) -> None:
        for done, said in (([], "none"), (["rounds", "stations"], "rounds, stations")):
            with unittest.mock.patch.object(u, "through", return_value=done), self.assertRaisesRegex(
                    score.Refused, f"^with the sheet's list, only these ways of river-nitrate finish: {said}$"):
                u.report(([], []))

    def test_a_refusal_is_one_line(self) -> None:
        for error in (pg.NoGate("no cargo"), pd.Refused("no cargo"), score.Refused("no cargo")):
            with self.subTest(type(error)), unittest.mock.patch.object(pg, "programs", side_effect=error):
                self.assertEqual(run(), (2, "", "refused: no cargo\n"))

    def test_integration_the_script_gives_its_exit_code(self) -> None:
        ran = subprocess.run([sys.executable, str(u.HERE / "unseen.py"), "x", "y"], capture_output=True, text=True, timeout=30)
        self.assertEqual((ran.returncode, ran.stdout, ran.stderr), (2, "", "refused: unseen.py takes no arguments, not x y\n"))


@unittest.skipUnless(REAL, "needs cargo and a place for the gate's key")
class ThroughTheGate(unittest.TestCase):
    integration = True

    @classmethod
    def setUpClass(cls) -> None:
        cls.programs = pg.programs("test_unseen.py")

    def test_every_river_way_passes_on_the_sheets_list(self) -> None:
        paths = u.from_sheet(RIVER.sheet(), RIVER.routes())
        self.assertEqual(u.through(self.programs, RIVER.routes(), paths, RIVER.ways), list(RIVER.ways.WAYS))

    def test_every_lift_way_passes_on_the_sheets_list(self) -> None:
        paths = u.from_sheet(LIFT.sheet(), LIFT.routes())
        self.assertEqual(u.through(self.programs, LIFT.routes(), paths, LIFT.ways), list(LIFT.ways.WAYS))

    def test_a_call_off_the_list_stops_the_ways_that_need_it(self) -> None:
        paths = u.from_sheet(LIFT.sheet(), LIFT.routes()) - {f"{SITE}/invoices"}
        self.assertEqual(u.through(self.programs, LIFT.routes(), paths, LIFT.ways),
                         [name for name in LIFT.ways.WAYS if name != "site invoices"])


if __name__ == "__main__":
    unittest.main()
