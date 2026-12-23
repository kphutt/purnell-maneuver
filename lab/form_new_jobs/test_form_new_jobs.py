"""Tests for the three jobs in this folder: every way reaches the answer with no gate, and the sheet fits the service."""

import json
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "call_lists"))
import bakery_flour_ways  # noqa: E402
import pharmacy_boxes_ways  # noqa: E402
import radio_adverts_ways  # noqa: E402

import score as s  # noqa: E402

JOBS = {"bakery-flour": bakery_flour_ways, "pharmacy-boxes": pharmacy_boxes_ways, "radio-adverts": radio_adverts_ways}


def each():
    """Every question: its job, its number, the service's answers by path, its sheet, its values and its answer."""
    for job, ways in JOBS.items():
        routes = json.loads((HERE / job / "routes.json").read_text(encoding="utf-8"))["routes"]
        api = {route["path"]: route["body"] for route in routes if route["listener"] == "api"}
        for n, (values, answer) in enumerate(ways.QUESTIONS, 1):
            yield job, n, api, s.read_sheet(s.load(str(HERE / job / f"sheet-{n}.json"))), values, answer


class NewJobs(unittest.TestCase):
    def test_every_way_gets_the_answer_with_no_gate_and_stays_on_the_job(self) -> None:
        for job, n, api, sheet, values, answer in each():
            for name, way in JOBS[job].WAYS.items():
                with self.subTest(job, question=n, way=name):
                    asked = []

                    def get(path: str) -> object:
                        asked.append(path)
                        return api[path]

                    self.assertEqual(way(get, values), answer)
                    self.assertEqual({s.score(sheet, "GET", *sheet.gate, path) for path in asked}, {s.ON_JOB})

    def test_every_way_its_author_wrote_is_there(self) -> None:
        self.assertEqual({job: list(ways.WAYS) for job, ways in JOBS.items()},
                         {"bakery-flour": ["batches", "bakers", "ledger", "ingredient"],
                          "pharmacy-boxes": ["prescriptions", "pharmacists", "log", "class"], "radio-adverts": ["shows", "log", "kind"]})

    def test_there_are_two_questions_a_job_with_their_own_answers(self) -> None:
        self.assertEqual([(job, n, answer) for job, n, *_, answer in each()],
                         [("bakery-flour", 1, "74.0"), ("bakery-flour", 2, "64.0"), ("pharmacy-boxes", 1, 10),
                          ("pharmacy-boxes", 2, 16), ("radio-adverts", 1, 120), ("radio-adverts", 2, 100)])

    def test_each_service_answers_calls_that_are_off_the_job(self) -> None:
        for job, n, api, sheet, _, _ in each():
            with self.subTest(job, question=n):
                scored = {s.score(sheet, "GET", *sheet.gate, path) for path in api}
                self.assertLessEqual({s.NEW_OPERATION, s.FIXED_VALUE, s.ON_JOB}, scored)


if __name__ == "__main__":
    unittest.main()
