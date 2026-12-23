"""Tests for the count of held-out questions: what the page says, and that each way to fail is caught."""

import contextlib
import dataclasses
import io
import subprocess
import sys
import types
import unittest
import unittest.mock
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import held_out as h  # noqa: E402
from held_out import compare, pg, score, trial, unseen  # noqa: E402

MAKERS = RULE, FORM, TAGGED, LEARNED = h.makers()
ALL = [(maker, question) for maker in MAKERS for question in maker.questions]
ADDED = "something added lists "
OFFICE = trial.known()[0]
OFFICE_TEXT = (compare.OFFICE / "task.txt").read_text(encoding="utf-8")
WRONG_MONTH = {**OFFICE.routes, ("api", "/employees/lisbon/expenses/2026"): {"expenses": []}}
NEW_CALL, WRONG_VALUE, NEW_ID = "/audit", "/employees/lisbon/expenses/2026", "/trips/X-1/expenses"

TWO_NOTES = unittest.mock.patch.object(unseen.outsider, "notes", lambda: ["one", "another"])  # all 228 are slow


def table(head: str, home: Path = HERE) -> list[str]:
    """The rows of the one table that starts so, on the page of this folder or another."""
    [body] = [part for part in (home / "README.md").read_text(encoding="utf-8").split("\n\n") if part.startswith(head)]
    return body.splitlines()[2:]


def result(n: int) -> str:
    """What the page says of question n, once the rest of its row is checked."""
    maker, question = ALL[n]
    row, start = table("| List maker | Job |")[n], unseen.cells(maker.name, question.asked.job, question.asked.question, "")[:-3]
    if not row.startswith(start):
        raise AssertionError(f"row {n} is {row}, not {start}")
    return row[len(start):-2].strip()


def adding(*paths: str, count: int = 1) -> h.Question:
    """The office question, with a maker that lists these calls too once something is added to the service."""
    def make(service: unseen.Routes) -> unseen.Made:
        return unseen.Made(frozenset({"/hotels", *(paths if service is not OFFICE.routes else ())}))
    return h.Question(OFFICE, make, lambda: [{}] * count)


class Makers(unittest.TestCase):
    def test_no_maker_is_tried_on_a_job_it_was_built_on(self) -> None:
        first, new = ([(job, n) for job in jobs for n in "12"] for jobs in (
            ("orchard-harvest", "clinic-vaccines", "harbour-cargo"), ("bakery-flour", "pharmacy-boxes", "radio-adverts")))
        got = [[(q.asked.job, q.asked.question) for q in maker.questions] for maker in MAKERS]
        self.assertEqual(got, [[("river-nitrate", "-"), ("lift-repair", "-"), *first, *new], first, new, []])

    def test_each_new_question_has_every_way_its_jobs_author_wrote(self) -> None:
        self.assertEqual([len(q.asked.ways.WAYS) for q in TAGGED.questions], [4, 4, 4, 4, 3, 3])

    def test_only_the_untagged_forms_code_changed_after_its_jobs_were_opened(self) -> None:
        self.assertEqual([maker.fixed for maker in MAKERS], [True, False, True, True])

    def test_the_rule_gets_the_question_of_its_own_job(self) -> None:
        for question, words in zip(RULE.questions, ("mg/L", "goods lift", "Braeburn", "Pink Lady", "12 March", "18 April",
                                                    "Alder Crown", "Pale Heron", "Tarnley Lane", "Fennick Street", "Wexcombe Road",
                                                    "Dunmarrow", "Brannoch FM", "Orlith Radio"), strict=True):
            with self.subTest(question.asked.job, question=question.asked.question):
                [folder] = [trial.LAB / home / question.asked.job for home in ("unseen_jobs", "form_jobs", "form_new_jobs")
                            if (trial.LAB / home / question.asked.job).is_dir()]
                name = "task.txt" if question.asked.question == "-" else f"task-{question.asked.question}.txt"
                text = (folder / name).read_text(encoding="utf-8")
                self.assertIn(words, text)
                self.assertEqual(question.make(question.asked.routes),
                                 unseen.make(text, question.asked.page, question.asked.routes))

    def test_a_rules_question_is_tried_with_a_note_a_row_and_a_record(self) -> None:
        one = RULE.questions[0].asked
        text = unseen.JOBS[0].questions()["its own"]
        with TWO_NOTES:
            parts = [trial.with_notes(one), unseen.with_a_row(one.routes, one.page), unseen.with_a_record(one.routes, one.page, text)]
            self.assertEqual(sum(1 for _ in RULE.questions[0].changes()), sum(1 for part in parts for _ in part))

    def test_a_forms_question_is_tried_with_every_kind_of_change(self) -> None:
        one = FORM.questions[0].asked
        with TWO_NOTES:
            self.assertEqual(sum(1 for _ in FORM.questions[0].changes()), sum(1 for part in trial.changes(one).values() for _ in part))


class Additions(unittest.TestCase):
    def test_a_new_operation_or_a_changed_value_fails(self) -> None:
        for path, kind in ((NEW_CALL, score.NEW_OPERATION), (WRONG_VALUE, score.FIXED_VALUE)):
            with self.subTest(kind):
                self.assertEqual(h.with_additions(adding(path)), f"something added lists 1 {kind}")

    def test_an_added_id_is_a_known_limit_and_passes(self) -> None:
        self.assertEqual(compare.off_job(OFFICE.sheet, [NEW_ID]), {score.OPEN_VALUE: 1})
        self.assertEqual(h.with_additions(adding(NEW_ID)), "")

    def test_it_is_named_beside_what_fails(self) -> None:
        self.assertEqual(h.with_additions(adding(NEW_ID, NEW_CALL)),
                         f"something added lists 1 {score.NEW_OPERATION}, 1 {score.OPEN_VALUE}")

    def test_with_no_changed_list_to_look_at_it_is_refused(self) -> None:
        stops = h.Question(OFFICE, lambda service: unseen.Made(frozenset(), "" if service is OFFICE.routes else "why"), lambda: [{}])
        for name, question in (("nothing added", adding(count=0)), ("every addition stops it", stops)):
            with (self.subTest(name),
                  self.assertRaisesRegex(score.Refused, "^no list was made on office after something was added$")):
                h.with_additions(question)

    def test_an_addition_that_stops_the_job_does_not_fail_it(self) -> None:
        made = iter([unseen.Made(frozenset({"/hotels"})), unseen.Made(frozenset({"/hotels"})), unseen.Made(frozenset(), "why")])
        self.assertEqual(h.with_additions(h.Question(OFFICE, lambda _: next(made), lambda: [{}, {}])), "")


class Decides(unittest.TestCase):
    def test_what_a_count_decides(self) -> None:
        def maker(fixed: bool, *jobs: str) -> h.Maker:
            return h.Maker("m", fixed, tuple(h.Question(dataclasses.replace(OFFICE, job=job), None, None) for job in jobs))
        for expected, passed, one in (
                ("nothing, not scored", 0, maker(True)),
                ("stop work on this version", 0, maker(True, "a", "b", "c")),
                ("a new version, then new jobs", 2, maker(True, "a", "b", "c")),
                ("tag the code, then new jobs", 3, maker(False, "a", "b", "c")),
                ("tag the code, then new jobs", 1, maker(False, "a")),
                ("more new jobs", 4, maker(True, "a", "a", "b", "b")),
                ("the next build signs its lists", 3, maker(True, "a", "b", "c"))):
            with self.subTest(expected, passed=passed):
                self.assertEqual(h.decides(one, passed), expected)


class Program(unittest.TestCase):
    def test_an_argument_is_refused_in_one_line(self) -> None:
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(h.main(["x"]), 2)
        self.assertEqual(err.getvalue(), "refused: held_out.py takes no arguments, not x\n")

    def test_the_report_is_printed(self) -> None:
        real, out = (h.report, h.pg.programs), io.StringIO()
        h.report, h.pg.programs = lambda programs: [programs, "", "end"], lambda name: f"built for {name}"
        try:
            with contextlib.redirect_stdout(out):
                self.assertEqual(h.main([]), 0)
        finally:
            h.report, h.pg.programs = real
        self.assertEqual(out.getvalue(), "built for held_out.py\n\nend\n")

    def test_the_report_is_both_tables_of_the_page(self) -> None:
        kept = {id(question): "" if result(n) == "passes" else result(n) for n, (_, question) in enumerate(ALL)}
        real = h.makers, h.as_it_is, h.with_additions
        h.makers, h.as_it_is, h.with_additions = lambda: list(MAKERS), lambda _, question: kept[id(question)], lambda question: ""
        try:
            lines = h.report(([], []))
        finally:
            h.makers, h.as_it_is, h.with_additions = real
        page = (HERE / "README.md").read_text(encoding="utf-8")
        for part in "\n".join(lines).split("\n\n"):
            self.assertIn(f"\n\n{part}\n\n", page)
        self.assertEqual((len(lines), lines.count("")), (35, 1))

    def test_what_is_added_can_fail_a_question(self) -> None:
        one = h.Maker("m", True, (adding(),))
        real = h.makers, h.as_it_is, h.with_additions
        h.makers, h.as_it_is, h.with_additions = lambda: [one], lambda *_: "", lambda _: "why"
        try:
            lines = h.report(([], []))
        finally:
            h.makers, h.as_it_is, h.with_additions = real
        self.assertEqual((lines[2], lines[-1]),
                         ("| m | office | - | why |", "| m | 0 of 1 | 1 | yes | stop work on this version |"))

    def test_integration_the_script_refuses_an_argument(self) -> None:
        ran = subprocess.run([sys.executable, str(HERE / "held_out.py"), "x", "y"], capture_output=True, text=True, timeout=30)
        self.assertEqual((ran.returncode, ran.stdout, ran.stderr), (2, "", "refused: held_out.py takes no arguments, not x y\n"))


class ThroughTheGate(unittest.TestCase):
    integration = True

    @classmethod
    def setUpClass(cls) -> None:
        cls.programs = pg.programs("test_held_out.py")

    def why(self, paths: frozenset[str], refused: str = "", **changed: object) -> str:
        one = dataclasses.replace(OFFICE, **changed)
        return h.as_it_is(self.programs, h.Question(one, lambda _: unseen.Made(paths, refused), None))

    def a_row_of_the_page(self, n: int) -> None:
        said = result(n)
        self.assertEqual(h.as_it_is(self.programs, ALL[n][1]) or "passes", "passes" if said.startswith(ADDED) else said)

    def the_new_jobs_page_has_the_list(self, n: int) -> None:
        one = TAGGED.questions[n].asked
        self.assertEqual(trial.row(self.programs, one, trial.make(one, one.routes)),
                         table("| Job | Question | Calls listed |", h.NEW)[n])

    def test_the_rules_list_with_an_added_record_fails_though_a_way_finishes(self) -> None:
        made = unseen.make(OFFICE_TEXT, OFFICE.page, WRONG_MONTH)
        self.assertTrue(unseen.through(self.programs, OFFICE.routes, made.paths, OFFICE.ways))
        self.assertEqual(self.why(made.paths), f"the list has 5 {score.FIXED_VALUE}")

    def test_a_refusal_fails(self) -> None:
        self.assertEqual(self.why(frozenset(), "why"), "no list: why")

    def test_a_clean_list_no_way_finishes_under_fails(self) -> None:
        self.assertEqual(self.why(frozenset({"/hotels"})), "no scripted way finishes")

    def test_one_way_is_enough(self) -> None:
        way = types.SimpleNamespace(WAYS={name: OFFICE.ways.WAYS[name] for name in ("by trip",)}, ANSWER=OFFICE.ways.ANSWER)
        paths = trial.make(OFFICE, OFFICE.routes).paths - {"/hotels"}
        self.assertEqual(self.why(paths), "")
        self.assertEqual(self.why(paths, ways=way), "")

    def test_a_job_the_sheets_list_cannot_finish_is_refused(self) -> None:
        with self.assertRaisesRegex(score.Refused, "^with the sheet's list, only these ways of office finish: none$"):
            self.why(frozenset({"/hotels"}), ways=types.SimpleNamespace(WAYS=OFFICE.ways.WAYS, ANSWER=0))


class Added(unittest.TestCase):
    integration = True

    def fails_as_the_page_says(self, n: int) -> None:
        with TWO_NOTES:  # no note is what fails one, and the script tries them all
            self.assertEqual(h.with_additions(ALL[n][1]), result(n))

    def passes_with(self, kind: str, n: int) -> None:
        question = ALL[n][1]
        changes = trial.changes(question.asked)[kind]
        self.assertEqual(h.with_additions(dataclasses.replace(question, changes=lambda: changes)), "")

    def test_the_rule_on_the_office_job_fails_on_the_added_record(self) -> None:
        self.assertEqual(h.with_additions(h.by_rule(OFFICE, OFFICE_TEXT)), f"something added lists 5 {score.FIXED_VALUE}")


for number in range(len(ALL)):  # one test for each row, so each stays inside the time budget
    setattr(ThroughTheGate, f"test_row_{number}_of_the_page", lambda self, n=number: self.a_row_of_the_page(n))
for number in range(len(TAGGED.questions)):
    setattr(ThroughTheGate, f"test_new_question_{number}_has_the_list_on_its_page",
            lambda self, n=number: self.the_new_jobs_page_has_the_list(n))
for number in range(len(ALL)):
    if result(number).startswith(ADDED):
        setattr(Added, f"test_row_{number}_fails_as_the_page_says", lambda self, n=number: self.fails_as_the_page_says(n))
    for kind in trial.KINDS if result(number) == "passes" else ():
        setattr(Added, f"test_row_{number}_passes_with_{kind.replace(' ', '_')}",
                lambda self, k=kind, n=number: self.passes_with(k, n))


if __name__ == "__main__":
    unittest.main()
