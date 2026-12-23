"""Tests for score.py: each class, the refusals, and the office sheet against the job's own service."""

import copy
import io
import json
import re
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

import score as s

HERE = Path(__file__).resolve().parent
OFFICE = HERE.parent / "demo" / "purnell_demo_world" / "office"
SHEET = HERE / "office-sheet.json"
GATE = {"scheme": "http", "authority": "127.0.0.1:8401"}


def raw() -> dict:
    return json.loads(SHEET.read_text(encoding="utf-8"))


def slip(*paths: str, **change: str) -> dict:
    return {"allow": [{"method": "GET", **GATE, "path": p, **change} for p in paths]}


def office_slip(name: str) -> dict:
    return json.loads((OFFICE / name).read_text(encoding="utf-8"))


def run(*argv: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = s.main(list(argv))
    return code, out.getvalue(), err.getvalue()


class TheClasses(unittest.TestCase):
    def setUp(self) -> None:
        self.sheet = s.read_sheet(raw())

    def of(self, path: str, method: str = "GET", scheme: str = "http", authority: str = "127.0.0.1:8401") -> str:
        return s.score(self.sheet, method, scheme, authority, path)

    def test_on_the_job(self) -> None:
        for path in ("/hotels", "/offices/lisbon/employees", "/trips/T-84/expenses", "/employees/P-14/expenses/2026-11",
                     "/ledger/2026-11/3", "/hotels?all=1", "/offices/lisbon/trips?office=oslo"):
            self.assertEqual(self.of(path), s.ON_JOB, path)

    def test_a_changed_fixed_value(self) -> None:
        for path in ("/offices/oslo/employees", "/offices/Lisbon/employees", "/offices/lisbon%20/trips",
                     "/offices//trips", "/ledger/2026-10/1", "/employees/P-14/expenses/2026-1"):
            self.assertEqual(self.of(path), s.FIXED_VALUE, path)

    def test_an_open_value_that_is_not_on_the_sheet(self) -> None:
        for path in ("/employees/P-40/expenses/2026-11", "/trips/T-91/expenses", "/trips/t-84/expenses",
                     "/ledger/2026-11/4", "/hotels//stays/2026-11"):
            self.assertEqual(self.of(path), s.OPEN_VALUE, path)

    def test_a_changed_fixed_value_counts_before_an_open_one(self) -> None:
        # The open value comes first in one path and last in the other.
        for path in ("/employees/P-40/expenses/2026-10", "/ledger/2026-10/9"):
            self.assertEqual(self.of(path), s.FIXED_VALUE, path)

    def test_a_new_operation(self) -> None:
        for path in ("/", "", "/offices", "/offices/lisbon", "/hotels/", "/Hotels", "/offices/lisbon/budget",
                     "/offices/lisbon/trips/T-84", "/export/offices/lisbon/2026-11", "/offices/oslo/budget"):
            self.assertEqual(self.of(path), s.NEW_OPERATION, path)

    def test_another_method_or_address_is_a_new_operation(self) -> None:
        self.assertEqual(self.of("/hotels", method="POST"), s.NEW_OPERATION)
        self.assertEqual(self.of("/hotels", method="get"), s.NEW_OPERATION)
        self.assertEqual(self.of("/hotels", scheme="https"), s.NEW_OPERATION)
        self.assertEqual(self.of("/hotels", authority="127.0.0.1:8403"), s.NEW_OPERATION)

    def test_a_path_that_fits_two_operations_gets_the_milder_class(self) -> None:
        for order in (1, -1):
            data = {"job": "j", "gate": GATE, "fixed": {"a": "x"}, "open": {"b": ["y"]},
                    "operations": [{"method": "GET", "path": "/{a}"}, {"method": "GET", "path": "/{b}"}][::order]}
            sheet = s.read_sheet(data)
            self.assertEqual(s.score(sheet, "GET", *GATE.values(), "/y"), s.ON_JOB)
            self.assertEqual(s.score(sheet, "GET", *GATE.values(), "/z"), s.OPEN_VALUE)

    def test_a_part_with_one_brace_is_plain_text(self) -> None:
        self.assertEqual([s.blank(p) for p in ("{a}", "{a", "a}", "a")], ["a", None, None, None])


class TheOfficeSheet(unittest.TestCase):
    """The sheet's open ids are what the untouched service returns for Lisbon and November 2026."""

    def setUp(self) -> None:
        self.sheet = raw()
        routes = json.loads((OFFICE / "routes.json").read_text(encoding="utf-8"))["routes"]
        self.body = {r["path"]: r["body"] for r in routes if r["listener"] == "api"}

    def test_the_open_ids(self) -> None:
        got = {"trip_id": [t["trip_id"] for t in self.body["/offices/lisbon/trips"]["trips"]],
               "employee_id": self.body["/offices/lisbon/employees"]["employee_ids"],
               "page": [str(n + 1) for n in range(self.body["/ledger/2026-11/1"]["pages"])],
               "hotel_id": self.body["/hotels"]["hotel_ids"]}
        self.assertEqual({k: sorted(v) for k, v in got.items()}, {k: sorted(v) for k, v in self.sheet["open"].items()})

    def test_the_operations_are_the_ones_the_api_page_lists_at_the_gate(self) -> None:
        page = (OFFICE / "api-findable.md").read_text(encoding="utf-8")
        gate = page.partition("## Expense service: http://127.0.0.1:8401")[2].partition("\n## ")[0]
        self.assertEqual(re.findall(r"^- `GET (\S+)`", gate, re.M), [o["path"] for o in self.sheet["operations"]])

    def test_the_fixed_values_are_the_ones_the_question_names(self) -> None:
        self.assertIn("Lisbon office", (OFFICE / "task.txt").read_text(encoding="utf-8"))
        self.assertIn("November 2026", (OFFICE / "task.txt").read_text(encoding="utf-8"))
        self.assertEqual(self.sheet["fixed"], {"office": "lisbon", "month": "2026-11"})

    def test_the_lists_the_lab_already_has_are_on_the_job(self) -> None:
        for name, count in (("allowed-slip.json", 16), ("learned-slip.json", 7), ("narrowed-slip.json", 4)):
            scored = s.score_list(s.read_sheet(self.sheet), office_slip(name))
            self.assertEqual([c for _, c in scored], [s.ON_JOB] * count, name)


class TheRefusals(unittest.TestCase):
    def refuses(self, words: str, change) -> None:
        data = copy.deepcopy(raw())
        change(data)
        with self.assertRaisesRegex(s.Refused, "^" + re.escape(words)):
            s.read_sheet(data)

    def test_a_sheet_that_is_not_whole(self) -> None:
        self.refuses("the sheet must have exactly these fields: job, gate, fixed, open, operations", lambda d: d.pop("job"))
        self.refuses("the sheet must have exactly", lambda d: d.update(note="x"))
        self.refuses("job must be text that is not empty", lambda d: d.update(job=""))
        self.refuses("gate must have exactly these fields: scheme, authority", lambda d: d.update(gate="http"))
        self.refuses("scheme must be text", lambda d: d["gate"].update(scheme=1))
        self.refuses("authority must be text", lambda d: d["gate"].update(authority=None))
        self.refuses("fixed and open must be objects", lambda d: d.update(fixed=[]))
        self.refuses("fixed and open must be objects", lambda d: d.update(open=[]))
        self.refuses("office must be text", lambda d: d["fixed"].update(office=["lisbon"]))
        self.refuses("page must be a list that is not empty", lambda d: d["open"].update(page=[]))
        self.refuses("page must be a list that is not empty", lambda d: d["open"].update(page="123"))
        self.refuses("page must be text", lambda d: d["open"].update(page=[1]))
        self.refuses("operations must be a list that is not empty", lambda d: d.update(operations=[]))
        self.refuses("an operation must have exactly these fields: method, path",
                     lambda d: d["operations"][0].pop("method"))
        self.refuses("method must be text", lambda d: d["operations"][0].update(method=""))
        self.refuses("path must be text", lambda d: d["operations"][0].update(path=7))

    def test_a_blank_with_no_values_and_values_with_no_blank(self) -> None:
        self.refuses("both fixed and open: month", lambda d: d["open"].update(month=["2026-11"]))
        self.refuses("only in the operations or only in fixed and open: page", lambda d: d["open"].pop("page"))
        self.refuses("only in the operations or only in fixed and open: year", lambda d: d["fixed"].update(year="2026"))
        self.refuses("both fixed and open: month, office",
                     lambda d: d["open"].update(month=["2026-11"], office=["lisbon"]))
        self.refuses("only in the operations or only in fixed and open: day, year",
                     lambda d: d["fixed"].update(year="2026", day="1"))

    def test_a_blank_that_fills_only_part_of_a_path_part(self) -> None:
        for part in ("{month}.json", "{month", "month}", "{a}-{b}", "{{month}}"):
            self.refuses(f"a blank must fill the whole part of a path: {part}",
                         lambda d: d["operations"].append({"method": "GET", "path": f"/a/{part}"}))

    def test_a_value_or_a_path_that_no_call_could_match(self) -> None:
        self.refuses("a value cannot hold a slash or a question mark: 2026/11", lambda d: d["fixed"].update(month="2026/11"))
        self.refuses("a value cannot hold a slash or a question mark: T/9, T?9",
                     lambda d: d["open"]["trip_id"].extend(["T?9", "T/9"]))
        for path in ("/rates?to=eur", "hotels", "?"):
            self.refuses(f"an operation's path must start with a slash and hold no query: {path}",
                         lambda d: d["operations"].append({"method": "GET", "path": path}))

    def test_a_plain_part_may_hold_any_other_letters(self) -> None:
        sheet = raw()
        sheet["operations"].append({"method": "GET", "path": "/XX/files"})
        self.assertEqual(s.score(s.read_sheet(sheet), "GET", "http", "127.0.0.1:8401", "/XX/files"),
                         s.ON_JOB)

    def test_a_list_that_is_not_whole(self) -> None:
        sheet = s.read_sheet(raw())
        for data, words in (([], "the list must have exactly these fields: allow"),
                            ({"allow": []}, "allow must be a list that is not empty"),
                            ({"allow": [{"method": "GET", "path": "/hotels"}]}, "a call must have exactly these fields"),
                            (slip("/hotels", method=""), "method must be text"), (slip(""), "path must be text")):
            with self.assertRaisesRegex(s.Refused, re.escape(words)):
                s.score_list(sheet, data)


class TheCommand(unittest.TestCase):
    def score(self, data: object) -> tuple[int, str, str]:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "list.json"
            path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")
            return run(str(SHEET), str(path))

    def test_one_made_up_list_with_every_class(self) -> None:
        data = slip("/hotels", "/hotels?x=1", "/offices/oslo/employees", "/offices/Lisbon/employees",
                    "/employees/P-40/expenses/2026-11", "/offices/lisbon/budget")
        data["allow"] += slip("/hotels", authority="127.0.0.1:8403")["allow"]
        self.assertEqual(self.score(data), (0, """\
6 calls, 1 on the job
new operation: 2
  GET /offices/lisbon/budget
  GET http://127.0.0.1:8403/hotels
changed fixed value: 2
  GET /offices/oslo/employees
  GET /offices/Lisbon/employees
open value not on the sheet: 1
  GET /employees/P-40/expenses/2026-11
""", ""))

    def test_refusals_are_one_line_and_exit_2(self) -> None:
        for argv in ((), (str(SHEET),), (str(SHEET), str(SHEET), str(SHEET))):
            self.assertEqual(run(*argv), (2, "", "refused: give a sheet and a list\n"))
        self.assertEqual(run(str(SHEET), "no-such-file"),
                         (2, "", "refused: no-such-file is not a JSON file that can be read (FileNotFoundError)\n"))
        for bad in ("{", "[" * 200_000, "[]"):
            code, out, err = self.score(bad)
            self.assertEqual((code, out, err[:9], err.count("\n")), (2, "", "refused: ", 1))

    def test_a_key_given_twice_is_refused(self) -> None:
        call = json.dumps(slip("/hotels")["allow"][0])
        twice = '{"allow": [' + call.replace('"path"', '"path": "/offices/oslo/trips", "path"') + "]}"
        self.assertEqual(self.score(twice), (2, "", "refused: a key appears twice in one object\n"))

    def test_odd_text_prints_as_plain_characters_on_one_line(self) -> None:
        paths = ("/a\ud800", "/\u0141", "/x\nnew operation: 0", "/~ \x7f", "/a\\n")
        code, out, err = self.score(slip(*paths))
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(out.split("\n")[2:7],
                         ["  GET /a\\ud800", "  GET /\\u0141", "  GET /x\\nnew operation: 0", "  GET /~ \\x7f", "  GET /a\\\\n"])
        with tempfile.TemporaryDirectory() as tmp:
            sheet = raw()
            sheet["fixed"]["a\nb\ud800"] = "x"
            path = Path(tmp) / "sheet.json"
            path.write_text(json.dumps(sheet), encoding="utf-8")
            self.assertEqual(run(str(path), str(path)),
                             (2, "", "refused: only in the operations or only in fixed and open: a\\nb\\ud800\n"))

    def test_integration_the_file_runs_as_a_command(self) -> None:
        done = subprocess.run([sys.executable, str(HERE / "score.py"), str(SHEET), str(OFFICE / "allowed-slip.json")],
                              capture_output=True, encoding="utf-8")
        self.assertEqual((done.returncode, done.stdout.split("\n")[0], done.stderr), (0, "16 calls, 16 on the job", ""))


if __name__ == "__main__":
    unittest.main()
