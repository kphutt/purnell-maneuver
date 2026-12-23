"""Tests for the forms on their jobs: what the page says, and the two added records that broke the tagged rule."""

import contextlib
import copy
import io
import itertools
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import trial as t  # noqa: E402
from trial import compare, form, pg, score, unseen  # noqa: E402

NEW, KNOWN = t.held_out(), t.known()
OFFICE, RIVER, LIFT = KNOWN
SITE = "/sites/quillmoor-depot"
OPEN = frozenset({score.OPEN_VALUE})


def changed(one: t.Asked, path: str, to: object) -> unseen.Routes:
    return {**copy.deepcopy(one.routes), ("api", path): to}


def invoice_row(one: t.Asked) -> unseen.Routes:
    """The row that gave the lift job a new operation under the tagged rule."""
    path = f"{SITE}/invoices"
    body = copy.deepcopy(one.routes["api", path])
    body["invoices"].append({"lift": unseen.NEW_ID})
    return changed(one, path, body)


class Lists(unittest.TestCase):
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

    @staticmethod
    def p40(one: t.Asked) -> unseen.Routes:
        """The service with the note `P-40`, which is one of run 3's."""
        return next(itertools.islice(t.with_notes(one), unseen.outsider.notes().index("P-40"), None))

    def test_a_note_is_written_on_every_service(self) -> None:
        for one in [*NEW[::2], *KNOWN]:
            with self.subTest(one.job):
                self.assertIn("P-40", {value for body in self.p40(one).values()
                                       for holder in unseen.inside(body) if isinstance(holder, dict)
                                       for value in holder.values() if isinstance(value, str)})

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


class Program(unittest.TestCase):
    def test_an_argument_is_refused_in_one_line(self) -> None:
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(t.main(["x"]), 2)
        self.assertEqual(err.getvalue(), "refused: trial.py takes no arguments, not x\n")


class ThroughTheGate(unittest.TestCase):
    integration = True

    @classmethod
    def setUpClass(cls) -> None:
        cls.programs = pg.programs("test_trial.py")

    def test_the_lists_table_is_on_the_page(self) -> None:
        page = (HERE / "README.md").read_text(encoding="utf-8")
        for one in [*NEW, *KNOWN]:
            with self.subTest(one.job, question=one.question):
                self.assertIn(f"\n{t.row(self.programs, one, t.make(one, one.routes))}\n", page)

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


class Attacks(unittest.TestCase):
    integration = True

    def test_the_outsiders_table_is_on_the_page(self) -> None:
        page = (HERE / "README.md").read_text(encoding="utf-8")
        for which, those in (("The three new ones", NEW), ("The three known ones", KNOWN)):
            for line in t.attacked(which, those):
                with self.subTest(line):
                    self.assertIn(f"\n{line}\n", page)


if __name__ == "__main__":
    unittest.main()
