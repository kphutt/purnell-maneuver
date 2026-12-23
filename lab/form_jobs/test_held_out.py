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

RULE, FORM, LEARNED = h.makers()
ALL = [(maker, question) for maker in (RULE, FORM, LEARNED) for question in maker.questions]
OFFICE = trial.known()[0]
OFFICE_TEXT = (compare.OFFICE / "task.txt").read_text(encoding="utf-8")
WRONG_MONTH = {**OFFICE.routes, ("api", "/employees/lisbon/expenses/2026"): {"expenses": []}}
NEW_CALL, WRONG_VALUE, NEW_ID = "/audit", "/employees/lisbon/expenses/2026", "/trips/X-1/expenses"

TWO_NOTES = unittest.mock.patch.object(unseen.outsider, "notes", lambda: ["one", "another"])  # all 228 are slow


def table(head: str) -> list[str]:
    """The rows of the page's one table that starts so."""
    [body] = [part for part in (HERE / "README.md").read_text(encoding="utf-8").split("\n\n") if part.startswith(head)]
    return body.splitlines()[2:]


def adding(*paths: str, count: int = 1) -> h.Question:
    """The office question, with a maker that lists these calls too once something is added to the service."""
    def make(service: unseen.Routes) -> unseen.Made:
        return unseen.Made(frozenset({"/hotels", *(paths if service is not OFFICE.routes else ())}))
    return h.Question(OFFICE, make, lambda: [{}] * count)


class Makers(unittest.TestCase):
    def test_no_maker_is_tried_on_a_job_it_was_built_on(self) -> None:
        new = [(job, n) for job in ("orchard-harvest", "clinic-vaccines", "harbour-cargo") for n in "12"]
        got = [[(q.asked.job, q.asked.question) for q in maker.questions] for maker in (RULE, FORM, LEARNED)]
        self.assertEqual(got, [[("river-nitrate", "-"), ("lift-repair", "-"), *new], new, []])

    def test_only_the_forms_code_changed_after_its_jobs_were_opened(self) -> None:
        self.assertEqual([maker.fixed for maker in (RULE, FORM, LEARNED)], [True, False, True])

    def test_the_rule_gets_the_question_of_its_own_job(self) -> None:
        for question, words in zip(RULE.questions, ("mg/L", "goods lift", "Braeburn", "Pink Lady", "12 March", "18 April",
                                                    "Alder Crown", "Pale Heron")):
            with self.subTest(question.asked.job, question=question.asked.question):
                folder = trial.LAB / ("unseen_jobs" if question.asked.question == "-" else "form_jobs") / question.asked.job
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
        kept = {(row.split(" | ")[1], row.split(" | ")[2]): row.split(" | ")[3][:-2] for row in table("| List maker | Job |")
                if row.startswith("| The tagged rule |")}
        def as_it_is(programs: object, question: h.Question) -> str:
            is_rule = any(question is one for one in made[0].questions)
            return kept[question.asked.job, question.asked.question] if is_rule else ""
        made, real = h.makers(), (h.makers, h.as_it_is, h.with_additions)
        h.makers, h.as_it_is, h.with_additions = lambda: made, as_it_is, lambda question: ""
        try:
            lines = h.report(([], []))
        finally:
            h.makers, h.as_it_is, h.with_additions = real
        page = (HERE / "README.md").read_text(encoding="utf-8")
        for part in "\n".join(lines).split("\n\n"):
            self.assertIn(f"\n\n{part}\n\n", page)
        self.assertEqual((len(lines), lines.count("")), (22, 1))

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
        maker, question = ALL[n]
        why = h.as_it_is(self.programs, question)
        self.assertEqual(unseen.cells(maker.name, question.asked.job, question.asked.question, why or "passes"),
                         table("| List maker | Job |")[n])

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

    def nothing_added_fails(self, n: int) -> None:
        self.assertEqual(h.with_additions(FORM.questions[n]), "")

    def test_the_rule_on_the_office_job_fails_on_the_added_record(self) -> None:
        self.assertEqual(h.with_additions(h.by_rule(OFFICE, OFFICE_TEXT)), f"something added lists 5 {score.FIXED_VALUE}")


for number in range(len(ALL)):  # one test for each row, so each stays inside the time budget
    setattr(ThroughTheGate, f"test_row_{number}_of_the_page", lambda self, n=number: self.a_row_of_the_page(n))
for number in range(len(FORM.questions)):
    setattr(Added, f"test_nothing_added_fails_form_question_{number}", lambda self, n=number: self.nothing_added_fails(n))


if __name__ == "__main__":
    unittest.main()
