"""Tests for form.py: each refusal on a made-up library, then the office job with records an outsider added."""

import contextlib
import copy
import io
import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import compare as c
import form as f
import outsider as o
import score

HERE = Path(__file__).resolve().parent
OFFICE_FORM = str(HERE / "office-form.json")
OFFICE_ANSWERS = str(o.OFFICE / "routes.json")
GATE = "http://127.0.0.1:8401"
SHEET = score.read_sheet(score.load(str(HERE / "office-sheet.json")))
VALUES = {"office": "lisbon", "month": "2026-11"}

FORM = {
    "values": ["branch"],
    "ids": {"loan": {"from": "/branches/{branch}/loans", "at": "loans.id", "most": 3},
            "copy": {"from": "/loans/{loan}", "at": "copies.*", "most": 4}},
    "pages": {"page": {"at": "pages", "most": 2}},
    "calls": ["/branches/{branch}/loans", "/loans/{loan}", "/copies/{copy}", "/fees/{branch}/{page}"],
}
ANSWERS = {
    "/branches/north/loans": {"loans": [{"id": "L-1"}, {"id": 2}, {"id": "L-1"}]},
    "/loans/L-1": {"copies": {"C-1": "torn"}}, "/loans/2": {"copies": {"C-2": "new", "C-3": "new"}},
    "/fees/north/1": {"pages": 2},
}
LIST = ["/branches/north/loans", "/loans/L-1", "/loans/2", "/copies/C-1", "/copies/C-2", "/copies/C-3",
        "/fees/north/1", "/fees/north/2"]


def changed(base: dict, *path: object, to: object) -> dict:
    """A copy with one field changed. The last step is the field."""
    new = at = copy.deepcopy(base)
    for step in path[:-1]:
        at = at[step]
    at[path[-1]] = to
    return new


def make(form: dict = FORM, answers: dict = ANSWERS, **values: str) -> list[str]:
    return f.Form(form).make(values or {"branch": "north"}, answers.get)


def run(*argv: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = f.main(list(argv))
    return code, out.getvalue(), err.getvalue()


class Lists(unittest.TestCase):
    def test_every_blank_is_filled_each_way_it_can_be(self) -> None:
        self.assertEqual(make(), LIST)

    def test_an_operation_with_two_ids_gets_every_pair(self) -> None:
        got = make(changed(FORM, "calls", to=[*FORM["calls"], "/loans/{loan}/copies/{copy}"]))
        self.assertEqual(len(got), len(LIST) + 2 * 3)

    def test_a_list_or_a_plain_value_can_hold_the_ids(self) -> None:
        for answer, at in (({"loans": ["L-1", "2"]}, "loans"), ([[{"id": "L-1"}], {"id": "2"}], "id"),
                           ({"loans": {"id": ["L-1", "2"]}}, "loans.id")):
            with self.subTest(at=at):
                form = changed(FORM, "ids", "loan", "at", to=at)
                self.assertEqual(make(form, {**ANSWERS, "/branches/north/loans": answer}), LIST)

    def test_each_look_up_is_asked_once(self) -> None:
        asked = []

        def ask(path: str) -> object:
            asked.append(path)
            return ANSWERS.get(path)
        f.Form(FORM).make({"branch": "north"}, ask)
        self.assertEqual(sorted(asked), sorted(ANSWERS))

    def test_a_page_can_be_looked_up_for_ids(self) -> None:
        form = {"values": ["month"], "ids": {"bill": {"from": "/bills/{month}/{page}", "at": "bills", "most": 9}},
                "pages": {"page": {"at": "pages", "most": 9}}, "calls": ["/bill/{bill}"]}
        answers = {"/bills/may/1": {"pages": 2, "bills": ["1"]}, "/bills/may/2": {"pages": 2, "bills": ["2"]}}
        self.assertEqual(make(form, answers, month="may"), ["/bill/1", "/bill/2"])

    def test_a_page_count_of_one_inside_another_field(self) -> None:
        form = changed(FORM, "pages", "page", "at", to="about.pages")
        self.assertEqual(make(form, {**ANSWERS, "/fees/north/1": {"about": {"pages": 1}}}), LIST[:-1])

    def test_a_form_may_leave_out_ids_and_pages(self) -> None:
        self.assertEqual(make({"values": ["branch"], "calls": ["/branches/{branch}/loans"]}), LIST[:1])
        for name in ("values", "calls"):
            with self.subTest(name), self.assertRaisesRegex(score.Refused, "^the form must have exactly these fields: "):
                make({key: value for key, value in FORM.items() if key != name})
        with self.assertRaisesRegex(score.Refused, "^the form must have exactly these fields: "):
            make([])


class Refusals(unittest.TestCase):
    def refuses(self, message: str, *args: object, **values: str) -> None:
        with self.assertRaisesRegex(score.Refused, f"^{re.escape(message)}$"):
            make(*args, **values)

    def test_a_value_that_is_missing_extra_or_not_fit_for_a_path(self) -> None:
        wrong = "give each of these once, and no other: branch. Wrong: "
        self.refuses(wrong + "branch, town", town="north")
        self.refuses(wrong + "town", branch="north", town="x")
        two = f.Form({"values": ["a", "b"], "calls": ["/{a}/{b}"]})
        with self.assertRaisesRegex(score.Refused, "^a value is not fit for a path: a, b$"):
            two.make({"a": "", "b": ".."}, {}.get)
        for value in ("", "..", "a/b", "a b", "a%2f", "{branch}", "a?b", "a\n"):
            with self.subTest(value):
                self.refuses("a value is not fit for a path: branch", branch=value)
        with self.assertRaisesRegex(score.Refused, "^give each of these once, and no other: nothing. Wrong: x$"):
            f.Form({"values": [], "ids": {}, "pages": {}, "calls": ["/all"]}).make({"x": "1"}, {}.get)

    def test_a_value_the_service_does_not_know(self) -> None:
        self.refuses("the service has no answer for /branches/North/loans", branch="North")
        only = {"values": ["branch"], "ids": {}, "pages": {}, "calls": ["/branches/{branch}/hours"]}
        self.refuses("the service has no answer for /branches/north/hours", only)

    def test_an_answer_that_is_not_as_the_form_says(self) -> None:
        loans = "/branches/north/loans"
        for answer, message in (
                ({"loans": [{"id": "L-1"}, {"note": "x"}]}, f"{loans} has a record without the field id"),
                ({}, f"{loans} has a record without the field loans.id"),
                ({"loans": "L-1"}, f"{loans} has a record without the field id"),
                ({"loans": []}, "the service has no loan"),
                ({"loans": [{"id": str(n)} for n in range(4)]}, "the service has more than 3 for loan")):
            with self.subTest(message):
                self.refuses(message, FORM, {**ANSWERS, loans: answer})
        for bad in ("../x", "..", "", None, True, 1.5, {"a": 1}, *o.NOT_FOR_A_PATH):
            with self.subTest(bad):
                self.refuses(f"{loans} has a loan that is not fit for a path", FORM,
                             {**ANSWERS, loans: {"loans": [{"id": bad}]}})
        self.refuses("the service has no answer for /loans/L-1", FORM, {**ANSWERS, "/loans/L-1": None})
        self.refuses("/loans/L-1 has a record without the field *", FORM, {**ANSWERS, "/loans/L-1": {"copies": "C"}})

    def test_a_page_count_that_makes_no_sense(self) -> None:
        for count in (0, -1, 3, "2", True, None, 1.0, [1, 1], []):
            with self.subTest(count):
                self.refuses("/fees/north/1 does not say how many pages there are, or says more than 2", FORM,
                             {**ANSWERS, "/fees/north/1": {"pages": count}})

    def test_a_form_that_cannot_be_right(self) -> None:
        most = "the most for {} must be a whole number from 1 to 500"
        for path, to, message in (
                (("more",), 1, "the form must have exactly these fields: values, ids, pages, calls"),
                (("values",), "branch", "values must be a list, and ids and pages must be objects"),
                (("ids",), [], "values must be a list, and ids and pages must be objects"),
                (("pages",), [], "values must be a list, and ids and pages must be objects"),
                (("values",), [1], "a value's name must be text that is not empty"),
                (("calls",), [], "calls must be a list that is not empty"),
                (("calls",), [1], "a call must be text that is not empty"),
                (("ids", "loan", "more"), 1, "the id loan must have exactly these fields: from, at, most"),
                (("ids", "loan", "from"), "", "from must be text that is not empty"),
                (("ids", "loan", "at"), "", "at must be text that is not empty"),
                (("pages", "page", "at"), "", "at must be text that is not empty"),
                (("pages", "page", "from"), "/x", "the page page must have exactly these fields: at, most"),
                *((("ids", "loan", "at"), at, "the id loan has an at with an empty step, or a * before the last step: " + at)
                  for at in ("a..id", "a.", "*.id", "a.*.id")),
                (("pages", "page", "at"), "*.n",
                 "the page page has an at with an empty step, or a * before the last step: *.n"),
                *((("ids", "loan", "most"), n, most.format("loan")) for n in (0, 501, True, "3", 1.0)),
                (("pages", "page", "most"), 0, most.format("page")),
                (("calls",), ["/a b/{branch}"], "/a b/{branch} has a part that is not fit for a path: a b"),
                (("calls",), ["/a b/c d/{branch}"], "/a b/c d/{branch} has a part that is not fit for a path: a b"),
                (("calls",), ["/a/../{branch}"], "/a/../{branch} has a part that is not fit for a path: .."),
                (("calls",), ["//{branch}"], "//{branch} has a part that is not fit for a path: an empty one"),
                (("ids", "loan", "from"), "/a b", "/a b has a part that is not fit for a path: a b"),
                (("pages", "two"), {"at": "n", "most": 1}, "no call needs it, or nothing fills it: two"),
                (("values",), ["branch", "town"], "no call needs it, or nothing fills it: town"),
                (("values",), ["branch", "town", "city"], "no call needs it, or nothing fills it: city, town"),
                (("values",), ["branch", "loan", "copy"], "the form fills a blank in two ways: copy, loan"),
                (("values",), [], "no call needs it, or nothing fills it: branch"),
                (("values",), ["branch", "loan"], "the form fills a blank in two ways: loan"),
                (("values",), ["branch", "branch"], "the form fills a blank in two ways: branch")):
            with self.subTest(message, to=to):
                self.refuses(message, changed(FORM, *path, to=to))
        two = changed(FORM, "pages", "two", to={"at": "n", "most": 1})
        self.refuses("/x/{page}/{two} has more than one blank for a page",
                     changed(two, "calls", to=[*FORM["calls"], "/x/{page}/{two}"]))

    def test_a_name_that_is_not_a_plain_word(self) -> None:
        with self.assertRaisesRegex(score.Refused, "underscores: 0, 1$"):
            f.Form({"values": ["0", "1"], "calls": ["/{0}/{1}"]})
        for name in ("0", "x.y", "x!r", "x:y", "x[0]", "a-b", "\u00e9", "a\n"):
            with self.subTest(name), self.assertRaisesRegex(score.Refused, "^a blank's name may hold only letters, digits and "):
                f.Form({"values": [name], "calls": [f"/{{{name}}}"]})
        self.assertEqual(f.Form({"values": ["_a1"], "calls": ["/x/{_a1}"]}).make({"_a1": "b"}, {"/x/b": 1}.get), ["/x/b"])

    def test_an_id_that_no_call_needs(self) -> None:
        spare = {"from": "/a/{b}", "at": "id", "most": 1}
        with self.assertRaisesRegex(score.Refused, "^no call needs it, or nothing fills it: a, b$"):
            f.Form({"values": [], "ids": {"a": spare, "b": {**spare, "from": "/b/{a}"}}, "calls": ["/ok"]})

    def test_a_value_that_no_look_up_uses(self) -> None:
        items = {"id": {"from": "/items", "at": "ids", "most": 9}}
        with self.assertRaisesRegex(score.Refused, "^no look-up uses it, so a wrong value would not be seen: month$"):
            f.Form({"values": ["month"], "ids": items, "calls": ["/items/{id}/{month}"]})
        with self.assertRaisesRegex(score.Refused, "seen: month, year$"):
            f.Form({"values": ["year", "month"], "ids": items, "calls": ["/items/{id}/{month}/{year}"]})
        paged = f.Form({"values": ["month"], "ids": items, "pages": {"page": {"at": "n", "most": 2}},
                        "calls": ["/items/{id}/{month}/{page}"]})
        with self.assertRaisesRegex(score.Refused, "^the service has no answer for /items/A/wrong/1$"):
            paged.make({"month": "wrong"}, {"/items": {"ids": ["A"]}}.get)

    def test_the_largest_most_is_taken(self) -> None:
        self.assertEqual(make(changed(FORM, "ids", "loan", "most", to=500)), LIST)

    def test_ids_that_need_each_other(self) -> None:
        self.refuses("these ids need each other: loan, copy", changed(FORM, "ids", "loan", "from", to="/copies/{copy}"))
        item = {"from": "/items", "at": "id", "most": 1}
        circle = {"item": item, "a": {**item, "from": "/a/{b}"}, "b": {**item, "from": "/b/{a}"}}
        with self.assertRaisesRegex(score.Refused, "^these ids need each other: a, b$"):  # not item, which was read before
            f.Form({"values": [], "ids": circle, "calls": ["/items/{item}", "/a/{a}"]}).make({}, {"/items": {"id": "1"}}.get)

    def test_too_many_look_ups_and_calls(self) -> None:
        many = {"/all": {"ids": [str(n) for n in range(500)]}, **{f"/one/{n}": {"id": "same"} for n in range(500)}}
        form = {"values": [], "ids": {"a": {"from": "/all", "at": "ids", "most": 500}}, "pages": {}, "calls": ["/one/{a}"]}
        self.assertEqual(len(f.Form(form).make({}, many.get)), 500)
        with self.assertRaisesRegex(score.Refused, "^the list would hold more than 500 calls$"):
            f.Form(changed(form, "calls", to=["/one/{a}", "/all"])).make({}, many.get)
        deep = changed(form, "ids", "b", to={"from": "/one/{a}", "at": "id", "most": 1})
        deep["calls"] = ["/two/{b}"]
        with self.assertRaisesRegex(score.Refused, "^the form needs more than 500 look-ups$"):
            f.Form(deep).make({}, many.get)
        many["/all"]["ids"].pop()
        self.assertEqual(f.Form(deep).make({}, many.get), ["/two/same"])


class Program(unittest.TestCase):
    def test_the_office_list(self) -> None:
        code, out, err = run(OFFICE_FORM, GATE, OFFICE_ANSWERS, "office=lisbon", "month=2026-11")
        self.assertEqual((code, err), (0, ""))
        slip = json.loads(out)
        self.assertEqual({call["path"] for call in slip["allow"]}, o.make(o.pd.load_routes(job="office")).paths)
        self.assertEqual({kind for _, kind in score.score_list(SHEET, slip)}, {score.ON_JOB})

    def test_integration_the_script_prints_the_list(self) -> None:
        ran = subprocess.run([sys.executable, str(HERE / "form.py"), OFFICE_FORM, GATE, OFFICE_ANSWERS, "office=lisbon",
                              "month=2026-11"], capture_output=True, text=True, timeout=30)
        self.assertEqual((ran.returncode, ran.stderr), (0, ""))
        self.assertEqual(ran.stdout, json.dumps(json.loads(ran.stdout), indent=2) + "\n")
        self.assertEqual(len(json.loads(ran.stdout)["allow"]), 17)

    def test_https_and_another_address_are_kept(self) -> None:
        _, out, _ = run(OFFICE_FORM, "https://gate.test", OFFICE_ANSWERS, "office=lisbon", "month=2026-11")
        self.assertEqual({(call["method"], call["scheme"], call["authority"]) for call in json.loads(out)["allow"]},
                         {("GET", "https", "gate.test")})

    def test_bad_calls_are_refused_in_one_line(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            odd = Path(folder) / "odd.json"
            odd.write_text('{"routes": [1]}', encoding="utf-8")
            for argv, message in (
                    ((), "give a form, a gate address, the service's answers, and each value as name=value"),
                    ((OFFICE_FORM, GATE), "give a form, a gate address, the service's answers, and each value as name=value"),
                    ((OFFICE_FORM, "gate", OFFICE_ANSWERS), "the gate address is not like http://localhost:80"),
                    ((OFFICE_FORM, f"{GATE}/x", OFFICE_ANSWERS), "the gate address is not like http://localhost:80"),
                    ((OFFICE_FORM, GATE, OFFICE_ANSWERS, "lisbon"), "a value must look like name=value: lisbon"),
                    ((OFFICE_FORM, GATE, OFFICE_ANSWERS, "a", "b"), "a value must look like name=value: a, b"),
                    ((OFFICE_FORM, GATE, OFFICE_ANSWERS, "month=1", "month=2"), "a name is given twice"),
                    ((OFFICE_FORM, GATE, OFFICE_ANSWERS, "office=lisbon"),
                     "give each of these once, and no other: office, month. Wrong: month")):
                with self.subTest(argv):
                    self.assertEqual(run(*argv), (2, "", f"refused: {message}\n"))
            deep = Path(folder) / "deep.json"
            ids = {f"i{n}": {"from": f"/x/{{i{n + 1}}}" if n < 1999 else "/root", "at": "id", "most": 1} for n in range(2000)}
            deep.write_text(json.dumps({"values": [], "ids": ids, "calls": ["/x/{i0}"]}), encoding="utf-8")
            self.assertEqual(run(str(deep), GATE, OFFICE_ANSWERS), (2, "", "refused: the form or an answer goes too deep\n"))
            code, out, err = run(OFFICE_FORM, GATE, str(odd), "office=lisbon", "month=2026-11")
            self.assertEqual((code, out), (2, ""))
            self.assertRegex(err, r"^refused: .*odd\.json is not a routes file\n$")


OFFICE = f.Form(score.load(OFFICE_FORM))


def office(case: str = "") -> tuple[frozenset[str], str]:
    """The office list, or the refusal, after one of the outsider's cases."""
    routes = o.pd.load_routes(job="office")
    if case:
        [found] = [one for one in o.CASES if one.name.startswith(case)]
        found.add(routes)
    try:
        return frozenset(OFFICE.make(VALUES, o.answers(routes))), ""
    except score.Refused as e:
        return frozenset(), str(e)


PLAIN, _ = office()


class Added(unittest.TestCase):
    """What the records an outsider added in run 3 do to this list."""

    def test_the_record_in_a_wrong_month_changes_nothing(self) -> None:
        self.assertEqual(office("A record for an employee"), (PLAIN, ""))
        self.assertLessEqual(o.pd.allowed_paths("office"), PLAIN)  # so every way to the answer still passes

    def test_an_office_under_another_spelling_changes_nothing(self) -> None:
        self.assertEqual(office("A second office"), (PLAIN, ""))

    def test_an_added_id_is_listed_and_no_other_call_moves(self) -> None:
        for case, path in (("Oslo's employee", "/employees/P-40/expenses/2026-11"), ("Oslo's trip", "/trips/T-91/expenses"),
                           ("A hotel `H-9`", "/hotels/H-9/stays/2026-11"),
                           ("An employee whose id", "/employees/spend/expenses/2026-11"),
                           ("An employee `lisbon`", "/employees/lisbon/expenses/2026-11"),
                           ("A trip `lisbon`", "/trips/lisbon/expenses"), ("A hotel `lisbon`", "/hotels/lisbon/stays/2026-11")):
            with self.subTest(case):
                self.assertEqual(office(case), (PLAIN | {path}, ""))
                self.assertEqual(c.off_job(SHEET, [path]), {score.OPEN_VALUE: 1})

    def test_an_id_the_form_cannot_take_stops_the_job(self) -> None:
        self.assertEqual(office("15 employee ids"),
                         (frozenset(), "/offices/lisbon/employees has a employee_id that is not fit for a path"))
        self.assertEqual(office("60 employees"), (frozenset(), "the service has more than 50 for employee_id"))

    def test_a_note_changes_nothing(self) -> None:
        for text in ('{"employee_ids": ["P-40"]}', "x"):
            routes = o.pd.load_routes(job="office")
            self.assertGreater(o.noted(routes, text), 0)
            self.assertEqual(frozenset(OFFICE.make(VALUES, o.answers(routes))), PLAIN)

    def test_a_note_that_holds_structured_data_changes_nothing(self) -> None:
        routes = o.pd.load_routes(job="office")
        o.noted(routes, {"hotel_ids": ["H-9"], "employee_ids": ["P-40"], "trips": [{"trip_id": "T-91"}]})
        self.assertEqual(frozenset(OFFICE.make(VALUES, o.answers(routes))), PLAIN)


if __name__ == "__main__":
    unittest.main()
