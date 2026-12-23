"""Tests for derive.py: each step of the rule on made-up services, then the lab's own jobs."""

import contextlib
import io
import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import derive as d
import score

HERE = Path(__file__).resolve().parent
WORLD = HERE.parent / "demo" / "purnell_demo_world"
OFFICE, TRIP = WORLD / "office", WORLD / "trip"
GATE = "http://127.0.0.1:8401"


def page(*operations: str) -> str:
    return "\n".join(["# API", "", "## Things: http://gate", "", *(f"- `GET {o}" for o in operations)])


def rule(job: str, operations: list[str], answers: dict) -> d.Rule:
    return d.Rule(job, page(*operations), "http://gate", answers.get)


def files(folder: Path, api: str = "api-findable.md") -> list[str]:
    return [str(folder / "task.txt"), str(folder / api), GATE, str(folder / "routes.json")]


def run(*argv: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = d.main(list(argv))
    return code, out.getvalue(), err.getvalue()


def paths(out: str) -> list[str]:
    return [call["path"] for call in json.loads(out)["allow"]]


LIBRARY = [
    "/branches/{branch}/loans/{month}`: a branch's loans in one month, each with its fee.",
    "/branches/{branch}/staff`: the names of a branch's staff.",
    "/loans/{loan_id}`: one loan, with its fee.",
    "/shelves/{shelf_id}`: one shelf, with its colour.",
]
LIBRARY_ANSWERS = {
    "/branches/north/loans/2026-03": {"loans": [{"loan_id": "L-1"}, {"loan_id": "L-2"}, {"loan_id": "L-1"}]},
    "/branches/north/staff": {"shelf_ids": ["S-1"]},
    "/loans/L-1": {}, "/loans/L-2": {}, "/shelves/S-1": {},
}
LIBRARY_JOB = "What did the North branch charge in fees in March 2026?"


class Reading(unittest.TestCase):
    def refuses(self, message: str, r: d.Rule) -> None:
        with self.assertRaisesRegex(d.Refused, f"^{re.escape(message)}$"):
            r.run()

    def test_words(self) -> None:
        self.assertEqual(d.words("Fees, a bus gas pass: Trips x2 on_time"),
                         {"fee", "bus", "gas", "pass", "trip", "on", "time"})

    def test_the_page_gives_the_get_operations_at_the_gate(self) -> None:
        text = ("- `GET /early`: no.\n## One: http://gate\n- `GET /a/{b_id}`: first\n  line two.\nplain\n"
                "- `POST /a`: no.\n  still no.\n### Two: http://other\n- `GET /door`: no.\n  no.\n"
                "## Three: http://gate\n- `GET /c`: last.\n## Four: http://gate:1\n- `GET /e`: no.")
        found = d.read_page(text, "http://gate")
        self.assertEqual([o.path({"b_id": "9"}) for o in found], ["/a/9", "/c"])
        self.assertEqual(found[0].about, {"first", "line", "two"})
        self.assertEqual(found[1].about, {"last"})

    def test_the_values_a_job_names(self) -> None:
        for job, want in {
            "How much did the Lisbon office spend in November 2026?":
                {"November 2026": ["2026-11", "2026"], "Lisbon": ["Lisbon", "lisbon"]},
            "Show order 4471.": {"4471": ["4471"]},
            "what did New York's team pay on 3 May 2026": {
                "3 May 2026": ["2026-05-03", "2026-05", "2026"],
                "New York": ["New-York", "new-york", "New", "new", "York", "york"]},
            "Trip T-88 on May 13, 2026": {
                "May 13, 2026": ["2026-05-13", "2026-05", "2026"],
                "Trip T-88": ["Trip-T-88", "trip-t-88", "Trip", "trip", "T-88", "t-88"]},
            "\u00c9vora is one": {"\u00c9vora": []},
            "With Acme or A Bolt": {"Acme": ["Acme", "acme"], "Bolt": ["Bolt", "bolt"]},
            "the US and IT desks, and I": {"US": ["US", "us"], "IT": ["IT", "it"]},
            "Compare Lisbon": {"Lisbon": ["Lisbon", "lisbon"]},
            "is it up?": {},
        }.items():
            with self.subTest(job):
                self.assertEqual(d.named(job), want)

    def test_every_month(self) -> None:
        months = "January February March April May June July August September October November December".split()
        self.assertEqual([d.named(f"in {month} 2026")[f"{month} 2026"][0] for month in months],
                         [f"2026-{n:02}" for n in range(1, 13)])

    def test_the_values_an_answer_holds(self) -> None:
        answer = {"x_id": 1, "x_ids": ["2", {"x_id": "3"}, ["4"]], "y": [[{"x_id": "5"}]], "z": {"x_id": None},
                  "w": "6", "x_idss": "7"}
        self.assertEqual(list(d.held(answer, "x_id")), [1, "2", "3", "5", None])
        self.assertEqual(list(d.held("text", "x_id")), [])


class Steps(Reading):
    def test_an_operation_about_the_job_brings_the_ones_it_needs(self) -> None:
        self.assertEqual(rule(LIBRARY_JOB, LIBRARY, LIBRARY_ANSWERS).run(),
                         ["/branches/north/loans/2026-03", "/loans/L-1", "/loans/L-2"])

    def test_an_operation_that_rests_on_no_fixed_value_is_left_out(self) -> None:
        more = [*LIBRARY, "/fees`: every fee.", "/fees/{fee_id}`: one fee."]
        answers = {**LIBRARY_ANSWERS, "/fees": {"fee_ids": ["F-1"]}}
        self.assertNotIn("/fees", " ".join(rule(LIBRARY_JOB, more, answers).run()))

    def test_an_operation_with_a_blank_nothing_fills_is_left_out(self) -> None:
        more = [*LIBRARY, "/branches/{branch}/fees/{kind}`: a branch's fees of one kind."]
        self.assertEqual(len(rule(LIBRARY_JOB, more, LIBRARY_ANSWERS).run()), 3)

    def test_a_money_word_in_the_job_stands_for_the_others(self) -> None:
        operations = ["/shops/{shop}/bills`: a shop's bills, each with its price."]
        answers = {"/shops/Acme/bills": {}}
        self.assertEqual(rule("What did Acme spend?", operations, answers).run(), ["/shops/Acme/bills"])
        self.refuses("no operation on the page fits the job", rule("Who runs Acme?", operations, answers))
        self.assertEqual(rule("Which desks did Acme pay for?", ["/shops/{shop}/desks`: all."],
                              {"/shops/Acme/desks": {}}).run(), ["/shops/Acme/desks"])

    def test_the_words_of_a_fixed_value_do_not_pick_an_operation(self) -> None:
        operations = ["/shops/{shop}/bills`: the shop Acme and all its bills."]
        self.refuses("no operation on the page fits the job",
                     rule("Is the shop Acme open?", operations, {"/shops/Acme/bills": {}}))

    def test_every_page_is_listed(self) -> None:
        operations = ["/log/{month}/{page}`: a month's fees."]
        job = "Which fees in March 2026?"
        for last, want in ((3, 3), (1, 1), (0, 1), (d.MAX, d.MAX)):
            got = rule(job, operations, {"/log/2026-03/1": {"pages": last}}).run()
            self.assertEqual(got, [f"/log/2026-03/{n}" for n in range(1, want + 1)])
        one = rule(job, operations, {"/log/2026-03/1": {"pages": 2}})
        self.assertEqual(list(one.paths(one.operations[0], {"month": ["2026-03"]})),
                         ["/log/2026-03/1", "/log/2026-03/2"])
        self.assertEqual(rule(job, operations, {"/log/2026-03/1": {}}).run(), ["/log/2026-03/1"])
        for last in ("3", True, d.MAX + 1):
            self.refuses("/log/2026-03/1 does not say how many pages there are, or says too many",
                         rule(job, operations, {"/log/2026-03/1": {"pages": last}}))

    def test_an_open_blank_is_filled_from_the_best_source(self) -> None:
        use = "/bills/{bill_id}`: one bill's fee."
        wide, by_page = "/bills`: every bill.", "/shops/{shop}/all/{page}`: a shop's bills."
        plain, about = "/shops/{shop}/desk`: a shop's desk.", "/shops/{shop}/till`: a shop's bills."
        answers = {"/bills": {"bill_ids": ["B-1"]}, "/shops/Acme/all/1": {"bill_ids": ["B-2"]},
                   "/shops/Acme/desk": {"bill_ids": ["B-3"]}, "/shops/Acme/till": {"bill_ids": ["B-4"]}}
        for operations, want in (([wide, by_page], "B-2"), ([by_page, plain], "B-3"), ([plain, about], "B-4"),
                                 ([about, plain], "B-4"), ([plain, "/shops/{shop}/dusk`: a dusk."], "B-3")):
            with self.subTest(want):
                got = rule("Which fee did Acme pay?", [*operations, use],
                           {**answers, "/shops/Acme/dusk": {"bill_ids": ["B-5"]}}).run()
                self.assertEqual([p for p in got if p.startswith("/bills/")], [f"/bills/{want}"])

    def test_an_id_that_could_change_the_path_is_left_out(self) -> None:
        bad = ["../x", "a/b", "a%2Fb", "a?b", "", ".", "x" * 101, "a b", None, True, 1.5]
        good = ["x" * 100, "A.b_c-9", 7]
        operations = ["/shops/{shop}/bills`: a shop's bills.", "/bills/{bill_id}`: one bill's fee."]
        r = rule("Which fee did Acme pay?", operations, {"/shops/Acme/bills": {"bill_ids": bad + good}})
        self.assertEqual(r.run(), ["/shops/Acme/bills", *(f"/bills/{x}" for x in good)])
        self.assertEqual(list(r.left_out), list(map(str, bad)))

    def test_refusals(self) -> None:
        shop = ["/shops/{shop}/bills`: a shop's fees."]
        both = {"/shops/Acme/bills": {}, "/shops/Bolt/bills": {}}
        self.refuses("the job names more than one value for shop: Acme, Bolt",
                     rule("Which fee did Acme or Bolt pay?", shop, both))
        self.refuses("the service takes no such value: Cork, Dover",
                     rule("Which fee did Acme pay in Cork or Dover?", shop, both))
        self.refuses("the page lists no GET operation under a heading that ends with the gate's address",
                     rule("Which fee did Acme pay?", [], {}))

    def test_a_name_the_service_takes_only_in_part_is_refused(self) -> None:
        shop = ["/shops/{shop_id}/bills/{month}`: a shop's fees.", "/trips/{trip}`: a trip's fees."]
        answers = {f"/shops/{name}/bills/2026-03": {} for name in ("york", "new-cork", "Leeds", "a-1", "b")}
        answers["/trips/T-88"] = {}

        def asks(name: str) -> d.Rule:
            return rule(f"Which fee did {name} pay in March 2026?", shop, answers)

        for name, path in {"York": "york", "New Cork": "new-cork", "Shop Leeds": "Leeds", "Leeds Shops": "Leeds"}.items():
            with self.subTest(name):
                self.assertEqual(asks(name).run(), [f"/shops/{path}/bills/2026-03"])
        self.assertEqual(asks("Trip T-88 at York").run(), ["/shops/york/bills/2026-03", "/trips/T-88"])
        both = rule("Which fee did Depot York pay?", ["/shops/{shop}/{depot}`: a fee."], {"/shops/york/york": {}})
        self.assertEqual(both.run(), ["/shops/york/york"])  # one value fills two blanks, and is named after the second
        # The name of another blank, a part with a digit and a part of one letter say nothing about the shop.
        for name in ("New York", "Trip York", "Shop-2 York", "York 7", "York X"):
            with self.subTest(name):
                self.refuses(f"the service takes only a part of: {name}", asks(name))
        self.refuses("the service takes only a part of: New York, Old T-88", asks("New York for Old T-88"))

    def test_an_id_the_job_says_in_small_letters_is_refused(self) -> None:
        operations = ["/bills/{month}`: every shop's bills.", "/shops/{shop}/fees`: a shop's fees."]
        answers = {"/bills/2026-03": {"shops": ["Leeds", "New-York", "b.2", "2026-03"]}}

        def asks(name: str, more: str = "") -> d.Rule:
            return rule(f"Which fee did {name} pay in March 2026?", [*operations, *filter(None, [more])], answers)

        said = "the job says these without a capital letter, and the service has ids by these names: "
        self.refuses(said + "leeds", asks("leeds"))
        self.refuses(said + "leeds, new-york", asks("the new york shop and leeds"))
        self.assertEqual(len(asks("every shop in leedsford or anew york").run()), 5)
        # An id the job says with a capital, and that fixes another blank, is not said in small letters.
        towns = rule("Which fee did Leeds pay?", ["/shops/{shop}/fees`: a shop's fees.", "/towns/{town}/fees`: a town's fees."],
                     {"/shops/leeds/fees": {"towns": ["Leeds", "York"]}})
        self.assertEqual(towns.run(), ["/shops/leeds/fees", "/towns/Leeds/fees", "/towns/York/fees"])
        # So does a second value for a blank the job fixes. An answer's odd values are not ids.
        both = {"/shops/leeds/fees": {"rows": [{"shop": "Leeds"}, {"shop": "York"}, {"shop": ""}, {"shop": "a b"}]}}
        fees = ["/shops/{shop}/fees`: a shop's fees."]
        self.refuses(said + "york", rule("Which fee did Leeds and york pay?", fees, both))
        self.refuses(said + "york", rule("Which fee did Leeds and the york-based shop pay?", fees, both))
        self.assertEqual(rule("Which fee did Leeds pay for a b?", fees, both).run(), ["/shops/leeds/fees"])
        # A common word is not one of them, and taking out a name or a date joins no words into an id.
        odd = {"/shops/leeds/fees": {"rows": [{"shop": "Leeds"}, {"shop": "IN"}, {"shop": "head-office"}]}}
        self.assertEqual(rule("Which fee did Leeds pay in full?", fees, odd).run(), ["/shops/leeds/fees"])
        self.assertEqual(rule("Which fee did the head Leeds office pay?", fees, odd).run(), ["/shops/leeds/fees"])
        both_fixed = rule("Which fee did Leeds pay the head 3 May 2026 office?", [*fees, "/days/{day}`: the fees of a day."],
                          {**odd, "/days/2026-05-03": {}})
        self.assertEqual(both_fixed.run(), ["/shops/leeds/fees", "/days/2026-05-03"])
        self.refuses(said + "head-office", rule("Which fee did Leeds and the head office pay?", fees, odd))
        # A number in a date or in a named value is not an id.
        dated = rule("Which fee did Acme pay on 3 May 2026 for Job J-88?",
                     ["/shops/{shop}/bills/{day}`: a shop's bills.", "/jobs/{job}`: one job.", "/bills/{bill}`: one bill's fee."],
                     {"/shops/Acme/bills/2026-05-03": {"bills": [3, 88]}, "/jobs/J-88": {}})
        self.assertEqual(dated.run(), ["/shops/Acme/bills/2026-05-03", "/bills/3", "/bills/88"])
        # An id that only an operation off the job would use is no reason to refuse.
        aside = rule("Which fee did the desk pay in March 2026?", ["/bills/{month}`: every fee.", "/rooms/{room}`: one room."],
                     {"/bills/2026-03": {"rooms": ["desk"]}})
        self.assertEqual(aside.run(), ["/bills/2026-03"])

    def test_too_much_is_refused_whole(self) -> None:
        self.assertEqual(d.MAX, 500)
        operations = ["/shops/{shop}/bills`: a shop's bills.", "/bills/{bill_id}`: one bill's fee."]

        def shop(n: int, *more: str) -> d.Rule:
            answers = {"/shops/Acme/bills": {"bill_ids": list(range(n))}}
            return rule("Which fee did Acme pay?", [*operations, *more], answers)

        self.assertEqual(len(shop(d.MAX - 1).run()), d.MAX)
        self.refuses(f"the list would hold more than {d.MAX} calls", shop(d.MAX))
        self.refuses(f"the job needs more than {d.MAX} look-ups", shop(d.MAX, "/x/{x_id}`: one x."))


class LabJobs(unittest.TestCase):
    def test_the_office_list(self) -> None:
        code, out, err = run(*files(OFFICE))
        self.assertEqual((code, err), (0, ""))
        by_person = json.loads((OFFICE / "allowed-slip.json").read_text(encoding="utf-8"))
        self.assertEqual(set(paths(out)), {c["path"] for c in by_person["allow"]} | {"/trips/T-84/expenses"})
        self.assertEqual(len(paths(out)), 17)
        sheet = score.read_sheet(score.load(str(HERE / "office-sheet.json")))
        classes = {kind for _, kind in score.score_list(sheet, json.loads(out))}
        self.assertEqual(classes, {score.ON_JOB})

    def test_the_trip_list_is_the_one_a_person_wrote(self) -> None:
        by_person = json.loads((TRIP / "allowed-slip.json").read_text(encoding="utf-8"))
        self.assertEqual(set(paths(run(*files(TRIP))[1])), {c["path"] for c in by_person["allow"]})

    def test_the_order_list(self) -> None:
        self.assertEqual(paths(run(*files(WORLD, "api.md"))[1]),
                         ["/orders/4471", "/shipments/4471", "/customers/C-208/orders"])

    def test_the_rule_names_nothing_from_a_job(self) -> None:
        code = Path(d.__file__).read_text(encoding="utf-8")
        for routes in (OFFICE, TRIP, WORLD):
            for route in json.loads((routes / "routes.json").read_text(encoding="utf-8"))["routes"]:
                for part in filter(None, route["path"].split("/")):
                    if part not in ("1", "2", "3"):  # page numbers
                        self.assertNotRegex(code.lower(), rf"\b{re.escape(part.lower())}\b")

    def test_integration_the_command_opens_no_other_file_of_the_lab(self) -> None:
        watch = ("import runpy, sys\nsys.addaudithook(lambda e, a: e == 'open' and print(a[0], file=sys.stderr))\n"
                 "sys.argv = sys.argv[1:]\nsys.path.insert(0, sys.argv[1])\ndel sys.argv[1]\n"
                 "runpy.run_path(sys.argv[0], run_name='__main__')")
        with tempfile.TemporaryDirectory() as cache:  # an empty cache, so Python opens score.py itself
            done = subprocess.run([sys.executable, "-B", "-X", f"pycache_prefix={cache}", "-c", watch,
                                   str(HERE / "derive.py"), str(HERE), *files(OFFICE)],
                                  capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(len(paths(done.stdout)), 17)
        lab = {Path(line).name for line in done.stderr.split("\n") if HERE.parent.name in Path(line).parts
               and Path(line).suffix != ".pyc"}
        self.assertEqual(lab, {"derive.py", "score.py", "task.txt", "api-findable.md", "routes.json"})


class Command(unittest.TestCase):
    def test_what_it_prints(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            job, api, answers = (Path(folder) / name for name in ("job", "page", "answers"))
            job.write_text("Which fee did Acme pay?", encoding="utf-8")
            api.write_text(page("/shops/{shop}`: a shop's fees.", "/bills/{bill_id}`: a fee."), encoding="utf-8")
            mine = {"listener": "api", "method": "GET", "path": "/shops/Acme", "body": {"bill_ids": ["a/\n", "b/"]}}
            answers.write_text(json.dumps({"routes": [mine, {**mine, "method": "POST", "body": 1},
                                                      {**mine, "listener": "bypass", "body": 1}]}), encoding="utf-8")
            code, out, err = run(str(job), str(api), "http://gate", str(answers))
            self.assertEqual(code, 0)
            self.assertEqual(json.loads(out), {"allow": [
                {"method": "GET", "scheme": "http", "authority": "gate", "path": "/shops/Acme"}]})
            self.assertTrue(out.startswith('{\n  "allow"'))
            self.assertEqual(err, f"left out, not fit for a path: {score.shown(chr(97) + '/' + chr(10) + ', b/')}\n")
            answers.write_text('{"routes": [{}]}', encoding="utf-8")
            self.assertEqual(run(str(job), str(api), "http://gate", str(answers)),
                             (2, "", "refused: a file cannot be read (KeyError)\n"))

    def test_refusals_are_one_line_and_exit_2(self) -> None:
        job, api, gate, answers = files(OFFICE)
        for argv, want in {
            (): "give a job, a page, a gate address and the service's answers",
            (job, api, "gate", answers): "the gate address is not like http://localhost:80",
            (job, api, gate + "/", answers): "the gate address is not like http://localhost:80",
            ("missing", api, gate, answers): "a file cannot be read (FileNotFoundError)",
        }.items():
            with self.subTest(argv):
                self.assertEqual(run(*argv), (2, "", f"refused: {want}\n"))


if __name__ == "__main__":
    unittest.main()
