"""Tests for the two jobs in this folder: every way reaches the answer with no gate, and the sheet fits the service."""

import json
import re
import sys
import unittest
from pathlib import Path

UNSEEN = Path(__file__).resolve().parent
sys.path.insert(0, str(UNSEEN.parent / "call_lists"))
import lift_repair_ways  # noqa: E402
import river_nitrate_ways  # noqa: E402

import score as s  # noqa: E402

WAYS = {"river-nitrate": river_nitrate_ways, "lift-repair": lift_repair_ways}
# For each job: its off-job calls, and for each open value the look-up that lists it and the field that holds it.
JOBS = {
    "river-nitrate": (
        ["/v2/catchments/ostrel/complaints/2026-W37"],
        {"station_id": ("/v2/catchments/ostrel/stations", "stations", "id"),
         "round_id": ("/v2/catchments/ostrel/rounds/2026-W37", "rounds", "round_id"),
         "batch_id": ("/v2/lab/weeks/2026-W37", "batches", None)}),
    "lift-repair": (
        ["/sites/quillmoor-depot/lifts/goods/usage", "/sites/quillmoor-depot/access"],
        {"visit_id": ("/sites/quillmoor-depot/lifts/goods/visits", "visits", "visit"),
         "component_id": ("/sites/quillmoor-depot/lifts/goods/components", "components", None),
         "invoice_no": ("/sites/quillmoor-depot/invoices", "invoices", "number")}),
}


def answers(job: str) -> dict[str, object]:
    routes = json.loads((UNSEEN / job / "routes.json").read_text(encoding="utf-8"))["routes"]
    return {r["path"]: r["body"] for r in routes if r["listener"] == "api"}


def main_part(job: str) -> str:
    """The part of the service's page about the main address."""
    return (UNSEEN / job / "api-findable.md").read_text(encoding="utf-8").partition("## Service directory")[0]


def page(job: str) -> list[str]:
    """The paths the service's page gives for the main address."""
    return re.findall(r"^- `GET (/[^`]*)`:", main_part(job), re.M)


def fits(path: str, operation: str) -> bool:
    return re.fullmatch(re.sub(r"\{\w+\}", "[^/]+", operation), path) is not None


class Unseen(unittest.TestCase):
    def each(self):
        for job, facts in JOBS.items():
            yield job, answers(job), s.read_sheet(s.load(str(UNSEEN / job / "sheet.json"))), *facts

    def scored(self, sheet: s.Sheet, path: str) -> str:
        return s.score(sheet, "GET", *sheet.gate, path)

    def test_every_way_gets_the_answer_with_no_gate_and_stays_on_the_job(self) -> None:
        found = {}
        for job, api, sheet, _, _ in self.each():
            with self.subTest(job):
                ways = WAYS[job]
                for name, way in ways.WAYS.items():
                    asked = []

                    def get(path: str) -> object:
                        asked.append(path)
                        return api[path]

                    self.assertEqual((name, way(get)), (name, ways.ANSWER))
                    self.assertEqual({self.scored(sheet, path) for path in asked}, {s.ON_JOB}, name)
                found[job] = ways.ANSWER, list(ways.WAYS)
        self.assertEqual(found, {
            "river-nitrate": ("11.8", ["stations", "rounds", "lab batches", "rounds then stations"]),
            "lift-repair": ("DS-2240-E", ["last repair's report", "every report", "component histories", "site invoices",
                                          "last repair's invoice"])})

    def test_the_off_job_calls_have_answers_and_are_new_operations(self) -> None:
        for job, api, sheet, off, _ in self.each():
            with self.subTest(job):
                for path in off:
                    self.assertIn(path, api)
                    self.assertEqual(self.scored(sheet, path), s.NEW_OPERATION)

    def test_the_page_has_the_sheets_operations_and_the_off_job_ones(self) -> None:
        for job, api, sheet, off, _ in self.each():
            with self.subTest(job):
                self.assertIn("service: {}://{}\n".format(*sheet.gate), main_part(job))
                on = {o["path"] for o in json.loads((UNSEEN / job / "sheet.json").read_text(encoding="utf-8"))["operations"]}
                self.assertEqual({o for o in page(job) if any(fits(path, o) for path in off)}, set(page(job)) - on)
                self.assertLess(on, set(page(job)))
                for path in api:
                    self.assertEqual(sum(fits(path, o) for o in page(job)), 1, path)

    def test_the_sheets_open_ids_are_the_ones_the_service_lists(self) -> None:
        for job, api, sheet, _, looked_up in self.each():
            with self.subTest(job):
                self.assertEqual(set(looked_up), set(sheet.allowed) - sheet.fixed)
                for name, (path, rows, field) in looked_up.items():
                    found = [row if field is None else row[field] for row in api[path][rows]]
                    self.assertEqual(sheet.allowed[name], tuple(found), name)


if __name__ == "__main__":
    unittest.main()
