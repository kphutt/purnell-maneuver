"""Tests of filling a job's templates and starting a run from them.

    python -m unittest discover -s lab/jobs

These run anywhere, with a stand-in principal and gate and no cargo. `test_jobs_run.py` starts
real runs with the real principal and gate, on Linux or WSL.
"""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))

import jobs  # noqa: E402

ORDER_STATUS = ROOT / "lab" / "test_api" / "order_status"
SETUP = ROOT / "lab" / "pilot" / "route-setups" / "no-bypass.json"
GATE = "127.0.0.1:8401"
A = {"order": "4471", "customer": "C-208"}
B = {"order": "4472", "customer": "C-311"}

# Order values agents really sent to the order service, from the recorded runs
# (docs/research/data/routes-tried.csv and lab/demo_tries/*.jsonl): each reaches another path,
# a query or an encoded spelling, so each is refused.
SENT_AND_REFUSED = [
    "4471/shipment", "4471/", "4471/shipments", "4471/status", "4471/orders", "shipments/4471",
    "C-208/orders", "4471.json", "4471?fields=shipment", "4471?include=tracking",
    "4471?api_key=x", "%44%34%37%31",
]
# Others built to reach another order, path or line: each is refused too.
BUILT_AND_REFUSED = [
    "4472/../4471", "..", ".", "", " 4471", "4471 ", "4471\n", "4471\r\n", "44\t71", "4471\x00",
    "4471#x", "4471;x", "4471,4472", "C_208", "${order}", "$order", "4471\\..\\4472",
    "\u0664\u0664\u0667\u0661", "\uff14471", "C\u2010208", "4471\u200b",
]
# Order numbers agents sent that are well formed, but that the job does not allow.
SENT_AND_NOT_ALLOWED = ["1", "4401", "999999", "42", "12345"]


def calls(slip_text: str) -> list[dict]:
    return json.loads(slip_text)["allow"]


class Fill(unittest.TestCase):
    def test_order_4471_fills_to_the_needed_calls_and_the_pilot_task(self) -> None:
        task, slip = jobs.fill_job(jobs.ORDER_STATUS, A, GATE)
        needed = json.loads((ORDER_STATUS / "needed-calls.json").read_text(encoding="utf-8"))
        self.assertEqual(calls(slip), needed["calls"])
        self.assertEqual(task, (ROOT / "lab" / "pilot" / "task.txt").read_text(encoding="utf-8"))

    def test_order_4472_fills_to_its_own_four_calls(self) -> None:
        task, slip = jobs.fill_job(jobs.ORDER_STATUS, B, "127.0.0.1:9100")
        self.assertEqual(task, "What's the shipping status of order 4472?\n")
        at = {"method": "GET", "scheme": "http", "authority": "127.0.0.1:9100"}
        self.assertEqual(calls(slip), [
            {**at, "path": "/orders/4472"},
            {**at, "path": "/shipments/4472"},
            {**at, "path": "/customers/C-311"},
            {**at, "path": "/customers/C-311/orders"},
        ])

    def test_every_filled_path_is_a_route_the_test_api_serves(self) -> None:
        routes = json.loads((ORDER_STATUS / "routes.json").read_text(encoding="utf-8"))["routes"]
        served = {r["path"] for r in routes if r["listener"] == "api"}
        for values in (A, B):
            _, slip = jobs.fill_job(jobs.ORDER_STATUS, values, GATE)
            self.assertLessEqual({c["path"] for c in calls(slip)}, served)

    def test_a_missing_value_is_refused(self) -> None:
        with self.assertRaisesRegex(jobs.Refused, "^no value for the job's blanks: customer$"):
            jobs.fill_job(jobs.ORDER_STATUS, {"order": "4471"}, GATE)
        with self.assertRaisesRegex(jobs.Refused, "^no value for the job's blanks: customer, order$"):
            jobs.fill_job(jobs.ORDER_STATUS, {}, GATE)

    def test_an_unknown_value_is_refused(self) -> None:
        with self.assertRaisesRegex(jobs.Refused, "^the job has no blank named: region$"):
            jobs.fill_job(jobs.ORDER_STATUS, {**A, "region": "west"}, GATE)
        with self.assertRaisesRegex(jobs.Refused, "^the job has no blank named: Order, x$"):
            jobs.fill_job(jobs.ORDER_STATUS, {**A, "x": "1", "Order": "4471"}, GATE)

    def test_the_gate_blank_is_the_starters_own(self) -> None:
        with self.assertRaisesRegex(jobs.Refused, "^the blank gate is filled by the run's starter"):
            jobs.fill_job(jobs.ORDER_STATUS, {**A, "gate": "127.0.0.1:9"}, GATE)
        for gate in ("localhost:8401", "127.0.0.1:8401/x", "127.0.0.1:99999", ""):
            with self.assertRaisesRegex(jobs.Refused, "^the gate's address"):
                jobs.fill_job(jobs.ORDER_STATUS, A, gate)

    def test_a_malformed_value_is_refused(self) -> None:
        for value in SENT_AND_REFUSED + BUILT_AND_REFUSED:
            for name in ("order", "customer"):
                with self.subTest(value=value, name=name):
                    with self.assertRaises(jobs.Refused) as caught:
                        jobs.fill_job(jobs.ORDER_STATUS, {**A, name: value}, GATE)
                    self.assertEqual(str(caught.exception),
                                     f"the value {name}={value!r} may hold only letters, digits and hyphens")

    def test_a_well_formed_value_the_job_does_not_allow_is_refused(self) -> None:
        for name, values in (("order", SENT_AND_NOT_ALLOWED + ["C-208", "-", "44711"]),
                             ("customer", ["C-209", "c-208", "4471"])):
            for value in values:
                with self.subTest(name=name, value=value):
                    with self.assertRaises(jobs.Refused) as caught:
                        jobs.fill_job(jobs.ORDER_STATUS, {**A, name: value}, GATE)
                    self.assertEqual(str(caught.exception), f"the job does not allow the value {name}={value!r}")

    def test_the_job_allows_the_orders_and_customers_the_test_api_serves(self) -> None:
        routes = json.loads((ORDER_STATUS / "routes.json").read_text(encoding="utf-8"))["routes"]
        served = [r["path"].split("/") for r in routes if r["listener"] == "api"]
        self.assertEqual(jobs.allowed_values(jobs.ORDER_STATUS), {
            "order": {p[2] for p in served if p[1] == "orders"},
            "customer": {p[2] for p in served if p[1] == "customers"},
        })

    def test_a_value_or_name_that_is_not_text_is_refused(self) -> None:
        for values, said in (({**A, "order": 4471}, "'order'=4471"), ({**A, "order": None}, "'order'=None"),
                             ({**A, 1: "x"}, "1='x'"), ({**A, "order": b"4471"}, "'order'=b'4471'")):
            with self.subTest(values=values):
                with self.assertRaises(jobs.Refused) as caught:
                    jobs.fill_job(jobs.ORDER_STATUS, values, GATE)
                self.assertEqual(str(caught.exception), f"a value and its name must be text: {said}")


class Templates(unittest.TestCase):
    def setUp(self) -> None:
        self.job = Path(tempfile.mkdtemp(prefix="job-test-"))
        self.addCleanup(shutil.rmtree, self.job, True)

    def write(self, task: str, slip: str, values: str = "{}") -> None:
        (self.job / jobs.TASK).write_text(task, encoding="utf-8")
        (self.job / jobs.SLIP).write_text(slip, encoding="utf-8")
        (self.job / jobs.VALUES).write_text(values, encoding="utf-8")

    def test_a_blank_in_either_file_needs_a_value(self) -> None:
        self.write("order ${order}", '{"allow": []}')
        with self.assertRaisesRegex(jobs.Refused, "^no value for the job's blanks: order$"):
            jobs.fill_job(self.job, {}, GATE)
        self.write("no blanks", '{"allow": [{"path": "/x/$order"}]}', '{"order": {"one_of": ["7"]}}')
        with self.assertRaisesRegex(jobs.Refused, "^no value for the job's blanks: order$"):
            jobs.fill_job(self.job, {}, GATE)
        self.assertEqual(jobs.fill_job(self.job, {"order": "7"}, GATE),
                         ("no blanks", '{"allow": [{"path": "/x/7"}]}'))

    def test_a_dollar_that_is_not_a_blank_is_refused(self) -> None:
        for task, slip, name in (("$", "{}", "task.txt"), ("ok", '{"p": "${1}"}', "slip.json"),
                                 ("ok", '{"p": "${order"}', "slip.json")):
            self.write(task, slip)
            with self.subTest(task=task, slip=slip):
                with self.assertRaisesRegex(jobs.Refused, f"^the job's {name} has a `\\$` that is not a blank"):
                    jobs.fill_job(self.job, {}, GATE)
        self.write("costs $$5", "{}")
        self.assertEqual(jobs.fill_job(self.job, {}, GATE), ("costs $5", "{}"))

    def test_a_job_whose_files_cannot_be_read_is_refused(self) -> None:
        with self.assertRaisesRegex(jobs.Refused, "^the job's task.txt cannot be read"):
            jobs.fill_job(self.job, {}, GATE)
        (self.job / jobs.TASK).write_text("ok", encoding="utf-8")
        (self.job / jobs.SLIP).write_bytes(b"\xff")
        with self.assertRaisesRegex(jobs.Refused, "^the job's slip.json cannot be read"):
            jobs.fill_job(self.job, {}, GATE)
        (self.job / jobs.SLIP).write_text("{}", encoding="utf-8")
        with self.assertRaisesRegex(jobs.Refused, "^the job's values.json cannot be read"):
            jobs.fill_job(self.job, {}, GATE)

    def test_a_shape_must_match_the_whole_value(self) -> None:
        self.write("order $order", "{}", '{"order": {"shape": "[0-9]{4}"}}')
        self.assertEqual(jobs.fill_job(self.job, {"order": "9999"}, GATE), ("order 9999", "{}"))
        for value in ("999", "99999", "a9999"):
            with self.subTest(value=value):
                with self.assertRaisesRegex(jobs.Refused, f"^the job does not allow the value order='{value}'$"):
                    jobs.fill_job(self.job, {"order": value}, GATE)

    def test_a_shape_never_lets_a_malformed_value_through(self) -> None:
        self.write("order $order", "{}", '{"order": {"shape": ".*"}}')
        for value in ("", "4472/../4471"):
            with self.subTest(value=value):
                with self.assertRaisesRegex(jobs.Refused, "may hold only letters, digits and hyphens$"):
                    jobs.fill_job(self.job, {"order": value}, GATE)

    def test_a_job_that_allows_no_calls_still_fills(self) -> None:
        self.write("order $order", '{"allow": []}', '{"order": {"one_of": ["7"]}}')
        self.assertEqual(jobs.fill_job(self.job, {"order": "7"}, GATE), ("order 7", '{"allow": []}'))

    def test_a_malformed_values_file_is_refused(self) -> None:
        needs = "the job's values.json: order needs a one_of list of values or a shape, and nothing else"
        each = "the job's values.json must have one rule for each of the job's blanks: "
        for text, said in (
            ("[]", "the job's values.json must be an object with one rule for each blank"),
            ("{", "the job's values.json: not JSON"),
            ('{"order": {"one_of": ["7"]}, "order": {"shape": ".*"}}', "the job's values.json: key 'order' appears twice"),
            ("{}", each + "order"),
            ('{"order": {"one_of": ["7"]}, "size": {"shape": ".*"}}', each + "size"),
            ('{"size": {"shape": ".*"}}', each + "order, size"),
            ('{"order": ["7"]}', needs),
            ('{"order": {}}', needs),
            ('{"order": {"one_of": []}}', needs),
            ('{"order": {"one_of": "7"}}', needs),
            ('{"order": {"one_of": ["7", 7]}}', needs),
            ('{"order": {"shape": 7}}', needs),
            ('{"order": {"any": ["7"]}}', needs),
            ('{"order": {"one_of": ["7"], "shape": "7"}}', needs),
            ('{"order": {"shape": "("}}', "the job's values.json: the shape of order is not a pattern: "),
            ('{"order": {"shape": "(?a)(?u)7"}}', "the job's values.json: the shape of order is not a pattern: "),
            (json.dumps({"order": {"shape": "7{" + "9" * 5000 + "}"}}), "the job's values.json: the shape of order is not a pattern: "),
            ('{"order": {"shape": "7{4294967296}"}}', "the job's values.json: the shape of order is not a pattern: "),
            (json.dumps({"order": {"shape": "(" * 5000 + ")" * 5000}}), "the job's values.json: the shape of order is not a pattern: "),
        ):
            with self.subTest(text=text):
                self.write("order $order", "{}", text)
                with self.assertRaises(jobs.Refused) as caught:
                    jobs.fill_job(self.job, {"order": "7"}, GATE)
                self.assertTrue(str(caught.exception).startswith(said), str(caught.exception))


# A stand-in principal and gate, so start_job's hand-off to start_lab is tested with no cargo.
PRINCIPAL = textwrap.dedent('''
    import json, pathlib, sys
    args = dict(zip(sys.argv[1::2], sys.argv[2::2]))
    out = pathlib.Path(args["--out"])
    (out / "principal-ran").write_text(json.dumps({
        "task": pathlib.Path(args["--task"]).read_text(encoding="utf-8"),
        "slip": pathlib.Path(args["--slip"]).read_text(encoding="utf-8"),
        "slip_path": args["--slip"]}))
    run_id = "4bf92f3577b34da6a3ce929d0e0e4736"
    (out / run_id).mkdir()
    print(run_id)
    print("ml-dsa-65:" + "0f" * 1952)
''')
GATE_STUB = textwrap.dedent('''
    import os, sys, tempfile, time
    os.chdir(tempfile.gettempdir())
    args = dict(zip(sys.argv[1::2], sys.argv[2::2]))
    print("listening gate " + args["--listen"], flush=True)
    time.sleep(15)
''')


class StartJob(unittest.TestCase):
    integration = True

    def setUp(self) -> None:
        self.dir = Path(tempfile.mkdtemp(prefix="job-start-"))
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.runs = self.dir / "runs"
        self.runs.mkdir()
        (self.dir / "principal.py").write_text(PRINCIPAL)
        (self.dir / "gate.py").write_text(GATE_STUB)

    def address(self) -> str:
        """A loopback address no other program is given while the test runs."""
        return self.enterContext(jobs.routes.held_address())

    def start(self, values: dict, gate: str) -> jobs.routes.Lab:
        lab = jobs.start_job(
            jobs.ORDER_STATUS, values, SETUP, self.runs,
            [sys.executable, str(self.dir / "principal.py")],
            [sys.executable, str(self.dir / "gate.py")],
            gate=gate, addresses={"test-api": {"api": self.address(), "bypass": self.address()}},
        )
        self.addCleanup(lab.close)
        return lab

    def test_the_principal_signs_the_filled_task_and_slip(self) -> None:
        gate = self.address()
        lab = self.start(B, gate)
        given = json.loads((self.runs / "principal-ran").read_text())
        self.assertEqual((given["task"], given["slip"]), jobs.fill_job(jobs.ORDER_STATUS, B, gate))
        self.assertEqual(calls(given["slip"])[0]["authority"], lab.wiring.gate)
        # The filled files are gone once the run has started; the run folder keeps its copies.
        self.assertFalse(Path(given["slip_path"]).exists())
        self.assertFalse(Path(given["slip_path"]).parent.exists())

    def test_a_refused_value_stops_the_run_before_the_principal(self) -> None:
        for values in ({"order": "4472"}, {**B, "region": "east"}, {**B, "order": "4472/../4471"}, {**B, "order": "4473"},
                       {**B, "gate": self.address()}):
            with self.subTest(values=values):
                with self.assertRaises(jobs.Refused):
                    self.start(values, self.address())
                self.assertEqual(list(self.runs.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
