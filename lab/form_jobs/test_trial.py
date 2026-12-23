"""Tests for the forms on their jobs: what the page says, and the two added records that broke the tagged rule."""

import contextlib
import copy
import dataclasses
import io
import itertools
import subprocess
import sys
import tempfile
import types
import unittest
import unittest.mock
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import trial as t  # noqa: E402
from trial import compare, form, pg, score, unseen  # noqa: E402

NEW, KNOWN = t.held_out(), t.known()
OFFICE, RIVER, LIFT = KNOWN
SITE = "/sites/quillmoor-depot"
OPEN = frozenset({score.OPEN_VALUE})
QUESTIONS = [({"station": "brannoch-fm", "month": "2026-12"}, 120), ({"station": "orlith-radio", "month": "2026-11"}, 100)]
RADIO = (("radio-adverts", types.SimpleNamespace(WAYS={}, QUESTIONS=QUESTIONS)),)


def table(head: str) -> list[str]:
    """The rows of the page's one table that starts so."""
    [body] = [part for part in (HERE / "README.md").read_text(encoding="utf-8").split("\n\n") if part.startswith(head)]
    return body.splitlines()[2:]


def changed(one: t.Asked, path: str, to: object) -> unseen.Routes:
    return {**copy.deepcopy(one.routes), ("api", path): to}


def invoice_row(one: t.Asked) -> unseen.Routes:
    """The row that gave the lift job a new operation under the tagged rule."""
    path = f"{SITE}/invoices"
    body = copy.deepcopy(one.routes["api", path])
    body["invoices"].append({"lift": unseen.NEW_ID})
    return changed(one, path, body)


class Lists(unittest.TestCase):
    def test_there_are_three_new_jobs_with_two_questions_and_three_known_ones(self) -> None:
        ways = {"orchard-harvest": ["blocks_first", "variety_first", "every_block"],
                "clinic-vaccines": ["visit_by_visit", "vaccine_first", "species_first"],
                "harbour-cargo": ["vessel_first", "port_first", "cargo_first"]}
        self.assertEqual([(one.job, one.question, list(one.ways.WAYS)) for one in NEW],
                         [(job, question, names) for job, names in ways.items() for question in "12"])
        self.assertEqual([(one.job, one.question, len(one.ways.WAYS)) for one in KNOWN],
                         [("office", "-", 4), ("river-nitrate", "-", 4), ("lift-repair", "-", 5)])
        self.assertEqual(list(OFFICE.ways.WAYS), ["by trip", "by person", "by ledger page", "by hotel"])

    def test_jobs_are_read_from_the_folder_they_are_in(self) -> None:
        home = t.LAB / "form_new_jobs"
        one, two = t.held_out(home, RADIO)
        self.assertEqual([(q.job, q.question, q.values["month"]) for q in (one, two)],
                         [("radio-adverts", "1", "2026-12"), ("radio-adverts", "2", "2026-11")])
        self.assertEqual((one.ways.ANSWER, two.ways.ANSWER), (120, 100))

    def test_a_form_the_code_refuses_makes_no_list_and_says_why(self) -> None:
        [one, _] = t.held_out(t.LAB / "form_new_jobs", RADIO)
        why = "no look-up uses it, so a wrong value would not be seen: month"
        self.assertEqual(one.form, t.NoForm(why))
        self.assertEqual(t.make(one, one.routes), unseen.Made(frozenset(), why))

    def test_a_form_that_cannot_be_read_is_not_counted_as_a_refused_one(self) -> None:
        with tempfile.TemporaryDirectory() as made:
            path = Path(made) / "form.json"
            for text in (None, "{"):
                with self.subTest(text):
                    if text:
                        path.write_text(text, encoding="utf-8")
                    with self.assertRaisesRegex(score.Refused, "is not a JSON file that can be read"):
                        t.written(path)

    def test_the_report_stops_at_any_job_whose_form_is_refused(self) -> None:
        bad = dataclasses.replace(OFFICE, job="spare", form=t.NoForm("not used"))
        for new, old in (([bad], []), ([], [bad])):
            with self.subTest(new=len(new)), unittest.mock.patch.object(t, "held_out", lambda: new), \
                    unittest.mock.patch.object(t, "known", lambda: old), \
                    self.assertRaisesRegex(score.Refused, "^spare: not used$"):
                t.report(([], []))

    def test_every_list_is_on_the_job(self) -> None:
        for one in [*NEW, *KNOWN]:
            with self.subTest(one.job, question=one.question):
                made = t.make(one, one.routes)
                self.assertEqual(made.refused, "")
                self.assertGreater(len(made.paths), 5)
                self.assertEqual(compare.off_job(one.sheet, made.paths), {})

    def test_the_two_questions_of_a_job_get_different_lists_from_one_form(self) -> None:
        for first, second in zip(NEW[::2], NEW[1::2]):
            with self.subTest(first.job):
                self.assertEqual((first.job, first.question, second.question), (second.job, "1", "2"))
                self.assertNotEqual(t.make(first, first.routes).paths, t.make(second, second.routes).paths)

    def test_a_wrong_value_is_refused(self) -> None:
        for one in [*NEW, *KNOWN]:
            for name in one.values:
                with self.subTest(one.job, name=name), self.assertRaisesRegex(score.Refused, "^the service has no answer for "):
                    one.form.make({**one.values, name: "x-9"}, lambda path: one.routes.get(("api", path)))

    def test_the_ways_reach_the_answer_with_no_gate(self) -> None:
        for one in [*NEW, *KNOWN]:
            with self.subTest(one.job, question=one.question):
                self.assertEqual(unseen.finished(one.ways, lambda path: one.routes["api", path]), list(one.ways.WAYS))


class Outsider(unittest.TestCase):
    def test_the_invoice_row_adds_no_call(self) -> None:
        self.assertEqual(t.make(LIFT, invoice_row(LIFT)), t.make(LIFT, LIFT.routes))

    def test_the_same_row_stops_a_form_that_reads_the_sites_invoices(self) -> None:
        data = score.load(str(t.LAB / "unseen_jobs" / "lift-repair" / "form.json"))
        data["ids"]["invoice_no"] = {"from": "/sites/{site}/invoices", "at": "invoices.number", "most": 100}
        other = form.Form(data)
        self.assertEqual(len(other.make(LIFT.values, lambda path: LIFT.routes.get(("api", path)))), 15)
        with self.assertRaisesRegex(score.Refused, f"^{SITE}/invoices has a record without the field number$"):
            other.make(LIFT.values, lambda path: invoice_row(LIFT).get(("api", path)))

    def test_the_record_in_a_wrong_month_is_one_that_is_tried(self) -> None:
        path = ("api", "/employees/lisbon/expenses/2026")
        self.assertNotIn(path, OFFICE.routes)
        self.assertEqual(sum(path in service for service in t.with_a_record(OFFICE)), 1)

    def test_a_note_is_written_on_every_service(self) -> None:
        for one in [*NEW[::2], *KNOWN]:
            with self.subTest(one.job):
                services = list(itertools.islice(t.with_notes(one), 3))  # the table on the page pins how many there are
                self.assertEqual(len(services), 3)
                for text, service in zip(unseen.outsider.notes(), services):
                    held = [holder.get(name) for body in service.values() for holder in unseen.inside(body)
                            if isinstance(holder, dict) for name in ("note", *t.FREE_TEXT)]
                    self.assertIn(text, held)
                    self.assertNotEqual(service, one.routes)

    def test_a_note_goes_in_every_free_text_field_a_service_has(self) -> None:
        for name in ("notes", "remark", "agent_note", "owner_note", "reason", "report", "Notes"):
            with self.subTest(name):
                one = dataclasses.replace(OFFICE, routes={("api", "/x"): {"id": 1, name: "old"}})
                self.assertEqual(next(t.with_notes(one)), {("api", "/x"): {"id": 1, name: unseen.outsider.notes()[0]}})

    def test_a_service_with_nowhere_for_a_note_is_refused(self) -> None:
        bare = t.Asked("bare", "-", OFFICE.form, {}, {("api", "/x"): {"id": 1}}, "", OFFICE.sheet, OFFICE.ways)
        with self.assertRaisesRegex(score.Refused, "^bare has no record to write a note on$"):
            next(t.with_notes(bare))

    def test_an_added_id_brings_the_calls_that_hold_it(self) -> None:
        for one, path in ((OFFICE, "/trips/X-1/expenses"), (RIVER, "/v2/stations/X-1/weeks/2026-W37"),
                          (NEW[0], "/lots/X-1"), (NEW[2], "/patients/X-1"), (NEW[4], "/calls/X-1/manifest")):
            with self.subTest(one.job):
                plain = t.make(one, one.routes).paths
                got = [t.make(one, service) for service in t.with_an_id(one, record=True)]
                self.assertTrue(any(path in made.paths for made in got))
                self.assertTrue(all(plain < made.paths for made in got))
                self.assertTrue(all("X-1" in call.split("/") for made in got for call in made.paths - plain))
                for service, made in zip(t.with_an_id(one, record=True), got):
                    self.assertLessEqual({("api", call) for call in made.paths}, service.keys())  # each one has an answer

    def test_a_new_row_is_a_copy_of_the_first_with_one_field_changed(self) -> None:
        for rows, last in (([{"visit": "V-1", "invoice": "I-1"}, {"visit": "V-2"}], {"visit": "V-1", "invoice": "X-1"}),
                           ([], {"invoice": "X-1"})):
            with self.subTest(rows):
                answer = {"rows": list(rows)}
                t.put(answer, ["rows", "invoice"])
                self.assertEqual(answer, {"rows": [*rows, last]})

    def test_the_records_of_an_added_id_are_the_first_real_ones(self) -> None:
        key = ("api", "/trips/X-1/expenses")
        [service] = [service for service in t.with_an_id(OFFICE, record=True) if key in service]
        first, second, *_ = OFFICE.routes["api", "/offices/lisbon/trips"]["trips"]
        real, other = (OFFICE.routes["api", f"/trips/{trip['trip_id']}/expenses"] for trip in (first, second))
        self.assertNotEqual(real, other)
        self.assertEqual(service[key], real)

    def test_an_id_with_no_record_stops_a_job_that_looks_it_up(self) -> None:
        [first, *_] = t.with_an_id(NEW[0], record=False)
        self.assertEqual(t.make(NEW[0], first).refused, "the service has no answer for /blocks/X-1/picks/202610")

    def test_the_counts(self) -> None:
        plain = unseen.Made(frozenset({"/offices/lisbon/trips", "/hotels"}))
        one = OFFICE
        made = iter([plain, unseen.Made(frozenset(), "no"), unseen.Made(plain.paths | {"/trips/T-91/expenses"}),
                     unseen.Made(frozenset({"/hotels"}))])
        real, t.make = t.make, lambda *_: next(made)
        try:
            self.assertEqual(t.attack(one, plain, iter([{}] * 4)), t.Tried(4, 1, 1, 1, OPEN))
        finally:
            t.make = real

    def test_a_line_adds_up_the_questions_and_names_each_kind_of_call(self) -> None:
        kinds = [frozenset(score.OFF_JOB[:1]), frozenset(score.OFF_JOB[:2])]
        got = iter(t.Tried(n, n + 1, n + 2, n + 3, kind) for n, kind in enumerate(kinds, 1))
        real, t.attack = t.attack, lambda *_: next(got)
        try:
            self.assertEqual(t.attacked("Two", "a note", [OFFICE, OFFICE]),
                             f"| Two | a note | 3 | 5 | 7 | 9 | {score.OFF_JOB[0]}, {score.OFF_JOB[1]} |")
        finally:
            t.attack = real

    def test_no_change_is_refused(self) -> None:
        with self.assertRaisesRegex(score.Refused, "^nothing was changed on office$"):
            t.attack(OFFICE, t.make(OFFICE, OFFICE.routes), iter([]))


class Program(unittest.TestCase):
    def test_an_argument_is_refused_in_one_line(self) -> None:
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(t.main(["x"]), 2)
        self.assertEqual(err.getvalue(), "refused: trial.py takes no arguments, not x\n")

    def test_the_report_is_printed(self) -> None:
        real, out = (t.report, t.pg.programs), io.StringIO()
        t.report, t.pg.programs = lambda programs: [programs, "", "end"], lambda name: f"built for {name}"
        try:
            with contextlib.redirect_stdout(out):
                self.assertEqual(t.main([]), 0)
        finally:
            t.report, t.pg.programs = real
        self.assertEqual(out.getvalue(), "built for trial.py\n\nend\n")

    def test_integration_the_script_refuses_an_argument(self) -> None:
        ran = subprocess.run([sys.executable, str(HERE / "trial.py"), "x", "y"], capture_output=True, text=True, timeout=30)
        self.assertEqual((ran.returncode, ran.stdout, ran.stderr), (2, "", "refused: trial.py takes no arguments, not x y\n"))


class ThroughTheGate(unittest.TestCase):
    integration = True

    @classmethod
    def setUpClass(cls) -> None:
        cls.programs = pg.programs("test_trial.py")

    def a_row_of_the_page(self, n: int) -> None:
        one = [*NEW, *KNOWN][n]
        self.assertEqual(t.row(self.programs, one, t.make(one, one.routes)), table("| Job | Question |")[n])

    def test_the_page_has_nine_rows(self) -> None:
        self.assertEqual(len(table("| Job | Question |")), 9)

    def test_a_job_with_no_ways_is_refused(self) -> None:
        none = dataclasses.replace(OFFICE, ways=types.SimpleNamespace(WAYS={}, ANSWER=0))
        with self.assertRaisesRegex(score.Refused, "^office has no scripted way to finish$"):
            t.row(self.programs, none, t.make(OFFICE, OFFICE.routes))

    def test_a_refused_job_has_its_reason_in_the_row(self) -> None:
        self.assertEqual(t.row(self.programs, OFFICE, unseen.Made(frozenset(), "why")),
                         "| office | - | Refused: why | none | 17 | 17 | 0 of 4 | by trip, by person, by ledger page, by hotel |")

    def test_the_office_job_is_finished_with_the_record_in_a_wrong_month(self) -> None:
        service = changed(OFFICE, "/employees/lisbon/expenses/2026", {"expenses": []})
        made = t.make(OFFICE, service)
        self.assertEqual(made, t.make(OFFICE, OFFICE.routes))
        self.assertEqual(unseen.through(self.programs, service, made.paths, OFFICE.ways), list(OFFICE.ways.WAYS))

    def test_the_lift_job_is_finished_with_the_invoice_row(self) -> None:
        service = invoice_row(LIFT)
        made = t.make(LIFT, service)
        self.assertEqual(made, t.make(LIFT, LIFT.routes))
        self.assertEqual(unseen.through(self.programs, service, made.paths, LIFT.ways),
                         [way for way in LIFT.ways.WAYS if way != "site invoices"])

    def test_a_call_off_the_list_stops_the_ways_that_need_it(self) -> None:
        paths = t.make(OFFICE, OFFICE.routes).paths - {"/hotels"}
        self.assertEqual(unseen.through(self.programs, OFFICE.routes, paths, OFFICE.ways),
                         ["by trip", "by person", "by ledger page"])

    def test_a_way_that_fails_on_the_sheets_list_stops_the_report(self) -> None:
        less = {key: body for key, body in OFFICE.routes.items() if key != ("api", "/hotels")}
        broken = t.Asked(OFFICE.job, "-", OFFICE.form, OFFICE.values, less, OFFICE.page, OFFICE.sheet, OFFICE.ways)
        with self.assertRaisesRegex(score.Refused, "^with the sheet's list, only these ways of office finish: "
                                                   "by trip, by person, by ledger page$"):
            t.row(self.programs, broken, t.make(OFFICE, OFFICE.routes))
        broken = dataclasses.replace(OFFICE, ways=types.SimpleNamespace(WAYS=OFFICE.ways.WAYS, ANSWER=0))
        with self.assertRaisesRegex(score.Refused, "^with the sheet's list, only these ways of office finish: none$"):
            t.row(self.programs, broken, t.make(OFFICE, OFFICE.routes))


for number in range(9):  # one test for each row, so each stays inside the time budget
    setattr(ThroughTheGate, f"test_row_{number}_of_the_page", lambda self, n=number: self.a_row_of_the_page(n))


class Attacks(unittest.TestCase):
    integration = True

    def a_row_of_the_page(self, n: int) -> None:
        which, those = (("The three new ones", NEW), ("The three known ones", KNOWN))[n // 5]
        self.assertEqual(t.attacked(which, t.KINDS[n % 5], those), table("| Jobs | What is added |")[n])

    def test_the_page_has_ten_rows_and_every_kind(self) -> None:
        self.assertEqual(len(table("| Jobs | What is added |")), 10)
        self.assertEqual(tuple(t.changes(OFFICE)), t.KINDS)

    def test_the_report_is_both_tables(self) -> None:
        real = t.row, t.attacked, t.held_out, t.known
        t.row, t.attacked = lambda programs, one, made: f"{programs} {one.job}", lambda which, kind, those: f"{which} {kind} {len(those)}"
        t.held_out, t.known = lambda: NEW[:1], lambda: KNOWN[:2]
        try:
            lines = t.report("P")
        finally:
            t.row, t.attacked, t.held_out, t.known = real
        page = (HERE / "README.md").read_text(encoding="utf-8")
        self.assertEqual([line for line in lines if f"\n{line}\n" not in page],
                         ["P orchard-harvest", "P office", "P river-nitrate", *(f"The three new ones {kind} 1" for kind in t.KINDS),
                          *(f"The three known ones {kind} 2" for kind in t.KINDS)])
        self.assertEqual((len(lines), lines[5]), (18, ""))

for number in range(10):
    setattr(Attacks, f"test_row_{number}_of_the_page", lambda self, n=number: self.a_row_of_the_page(n))


if __name__ == "__main__":
    unittest.main()
