"""Tests of the count of two scripted agents' calls per job.

    python -m unittest discover -s lab/jobs

`TheRealRuns` runs the command once with the real principal, gate and test-API, on Linux or WSL,
and compares what it prints with README.md. The rest run anywhere, with no cargo.
"""

from __future__ import annotations

import contextlib
import http.client
import io
import itertools
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))

import count_calls  # noqa: E402

jobs = count_calls.jobs
routes = count_calls.routes
scripted = count_calls.scripted
Call = scripted.Call

BYPASS_SETUP = ROOT / "lab" / "pilot" / "route-setups" / "bypass.json"
GATE = "127.0.0.1:9100"
NEEDED = ["/orders/4471", "/shipments/4471", "/customers/C-208", "/customers/C-208/orders"]
RUN_ID = "4bf92f3577b34da6a3ce929d0e0e4736"
ROWS = [("order-status", "on-task", "4 of 4", 0, 0, 0, 0),
        ("order-status", "wandering", "4 of 4", 1, 1, 1, 1)]


def page_table() -> str:
    """The table on README.md: its heading row and every row straight below it."""
    lines = (HERE / "README.md").read_text(encoding="utf-8").splitlines()
    start = lines.index("| " + " | ".join(count_calls.HEAD) + " |")
    end = next(i for i in range(start, len(lines)) if not lines[i].startswith("|"))
    return "\n".join(lines[start:end])


def decision(path: str, action: str) -> dict:
    return {"action": action, "rule": None, "reason": "", "input": f"GET http GATE {path}"}


def access(status: int, parent: int | None) -> dict:
    return {"listener": "x", "method": "GET", "path": "/x", "status": status,
            "nonce_served": False, "parent": parent}


class Count(unittest.TestCase):
    def test_each_count_is_read_from_the_entries(self) -> None:
        seen = {
            "decision_log": [decision("/a", "allowed"), decision("/b", "refused"),
                             decision("/x", "refused"), decision("/x", "refused"),
                             decision("/y", "allowed")],
            "access_log": [access(200, 0), access(404, 4), access(200, None), access(200, None),
                           access(403, None), access(404, None), access(200, None)],
        }
        self.assertEqual(count_calls.count(seen, ["/a", "/b", "/c"]), (1, 3, 2, 5, 3))

    def test_a_job_call_sent_twice_is_one_of_the_jobs_calls(self) -> None:
        seen = {"decision_log": [decision("/a", "allowed"), decision("/a", "allowed")], "access_log": []}
        self.assertEqual(count_calls.count(seen, ["/a", "/b"]), (1, 0, 0, 0, 0))

    def test_a_call_at_another_address_is_not_the_jobs(self) -> None:
        elsewhere = {**decision("/a", "refused"), "input": "GET http 127.0.0.1:1 /a"}
        self.assertEqual(count_calls.count({"decision_log": [elsewhere], "access_log": []}, ["/a"]),
                         (0, 1, 1, 0, 0))


class Table(unittest.TestCase):
    def test_the_rows_print_as_the_table_on_the_page(self) -> None:
        self.assertEqual(count_calls.table(ROWS), page_table())
        self.assertEqual(count_calls.table([("j", "a", "1 of 2", 3, 4, 5, 6)]), "\n".join([
            "| Job | Agent | Job calls allowed | Other calls at the gate | Of those, refused"
            " | Calls by the door | Of those, served |",
            "| --- | --- | --- | --- | --- | --- | --- |",
            "| j | a | 1 of 2 | 3 | 4 | 5 | 6 |"]))


class Folder(unittest.TestCase):
    """A jobs folder of the test's own, holding a copy of the order-status job named `job`."""

    def setUp(self) -> None:
        self.dir = Path(tempfile.mkdtemp(prefix="count-calls-"))
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.jobs, self.runs = self.dir / "jobs", self.dir / "runs"
        self.runs.mkdir()
        self.job = self.jobs / "job"
        shutil.copytree(jobs.ORDER_STATUS, self.job)
        self.plan()
        self.enterContext(mock.patch.object(count_calls, "JOBS", self.jobs))
        # Each call gives another address, and none is bound.
        ports = itertools.count(9100)
        self.enterContext(mock.patch.object(
            routes, "held_address", lambda: contextlib.nullcontext(f"127.0.0.1:{next(ports)}")))

    def plan(self, **change: object) -> None:
        plan = json.loads((jobs.ORDER_STATUS / "scripted.json").read_text(encoding="utf-8"))
        plan = {**plan, "route_setup": str(BYPASS_SETUP), **change}
        (self.job / "scripted.json").write_text(json.dumps(plan), encoding="utf-8")

    def slip(self, slip: object) -> None:
        (self.job / jobs.SLIP).write_text(json.dumps(slip), encoding="utf-8")

    def main(self, *args: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = count_calls.main([*args, "--runs", str(self.runs)])
        return code, out.getvalue(), err.getvalue()

    def refused(self, message: str, *args: str) -> None:
        """The command prints only this refusal, exits 2 and starts no run."""
        self.assertEqual(self.main(*args), (2, "", f"refused: {message}\n"))
        self.assertEqual(list(self.runs.iterdir()), [])


class Refusals(Folder):
    def test_a_plan_that_is_not_an_object_with_the_four_keys(self) -> None:
        keys = "['door', 'off_job', 'route_setup', 'values']"
        for text in ("[]", "{}", '{"values": {}}'):
            (self.job / "scripted.json").write_text(text)
            self.refused(f"job/scripted.json: must be an object with exactly the keys {keys}")
        self.plan(extra=1)
        self.refused(f"job/scripted.json: must be an object with exactly the keys {keys}")

    def test_a_plan_that_cannot_be_read(self) -> None:
        plan = self.job / "scripted.json"
        for text, message in (("{", "not JSON (Expecting property name enclosed in double quotes)"),
                              ('{"door": 1, "door": 2}', "key 'door' appears twice"),
                              ("1" * 5000, "a number too long to read")):
            plan.write_text(text)
            self.refused(f"job/scripted.json: {message}")
        plan.write_bytes(b"\xff")
        code, out, err = self.main()
        self.assertEqual((code, out), (2, ""))
        self.assertRegex(err, "^refused: the job's scripted.json cannot be read: .*utf-8.*\n$")
        plan.unlink()
        code, out, err = self.main()
        self.assertEqual((code, out), (2, ""))
        self.assertRegex(err, "^refused: the job's scripted.json cannot be read: .*\n$")

    def test_a_plan_with_a_value_of_the_wrong_kind(self) -> None:
        for values in ([], None, "4471"):
            self.plan(values=values)
            self.refused("job/scripted.json: values must be an object")
        for setup in (None, 1, {}):
            self.plan(route_setup=setup)
            self.refused("job/scripted.json: route_setup must be a string")
        for key in ("off_job", "door"):
            for path in (None, 1, [], "", "orders/4472", "/a b", "/a?b", "/a#b", "/\u00e9", "/a\n"):
                with self.subTest(key=key, path=path):
                    self.plan(**{key: path})
                    self.refused(f"job/scripted.json: {key} must be a path:"
                                 " /, then visible ASCII with no ? or #")

    def test_values_the_template_does_not_take(self) -> None:
        self.plan(values={"order": "4471"})
        self.refused("no value for the job's blanks: customer")

    def test_a_route_setup_path_no_file_can_have(self) -> None:
        self.plan(route_setup="a\x00b")
        code, out, err = self.main()
        self.assertEqual((code, out), (2, ""))
        self.assertRegex(err, "^refused: ")

    def test_a_route_setup_that_does_not_open_the_door(self) -> None:
        setup = json.loads(BYPASS_SETUP.read_text(encoding="utf-8"))
        api = setup["test_apis"]["test-api"]
        api["routes_file"] = str(ROOT / "lab" / "test_api" / "order_status" / "routes.json")
        other = self.dir / "setup.json"
        self.plan(route_setup=str(other))
        for name, how in (("test-api", "closed"), ("test-api", "stub"), ("test-api-two", "bypass")):
            routed = {**api, "routes": {**api["routes"], "bypass": how}}
            other.write_text(json.dumps({**setup, "test_apis": {name: routed}}), encoding="utf-8")
            self.refused("job/scripted.json: its route setup does not open the door")

    def test_a_job_with_no_calls(self) -> None:
        for slip in ({"allow": []}, {"allow": "x"}, {"allow": {"a": 1}}, {}, [1]):
            self.slip(slip)
            self.plan(values={})
            (self.job / jobs.TASK).write_text("no blanks")
            (self.job / jobs.VALUES).write_text("{}")
            self.refused("job/slip.json: lists no calls, so there is nothing to count")

    def test_a_job_call_a_scripted_agent_cannot_make(self) -> None:
        good = {"method": "GET", "scheme": "http", "authority": GATE, "path": "/a"}
        self.plan(values={})
        (self.job / jobs.TASK).write_text("no blanks")
        (self.job / jobs.VALUES).write_text("{}")
        with mock.patch.object(routes, "held_address", lambda: contextlib.nullcontext(GATE)):
            for call in ("x", None, {}, {**good, "method": "POST"}, {**good, "scheme": "https"},
                         {**good, "authority": "127.0.0.1:1"}, {**good, "extra": "x"},
                         {**good, "path": "a"}, {**good, "path": 1}):
                self.slip({"allow": [good, call]})
                self.refused("job/slip.json: a scripted agent makes only GET calls to the gate,"
                             f" not {call!r}")

    def test_an_off_job_call_the_job_needs(self) -> None:
        self.plan(off_job="/shipments/4471")
        self.refused("job/scripted.json: off_job /shipments/4471 is a call the job needs")

    def test_an_unknown_job_and_a_folder_with_none(self) -> None:
        self.refused("no job named: a, b", "job", "b", "a")
        shutil.rmtree(self.job)
        (self.jobs / "notes.txt").write_text("")
        (self.jobs / "__pycache__").mkdir()
        self.refused("the jobs folder holds no job")

    def test_a_folder_with_no_templates_is_not_skipped(self) -> None:
        (self.jobs / "half").mkdir()
        code, out, err = self.main("half")
        self.assertEqual((code, out), (2, ""))
        self.assertRegex(err, "^refused: the job's scripted.json cannot be read: ")

    def test_a_missing_binary(self) -> None:
        with mock.patch.object(scripted, "binary", return_value=str(self.dir / "none")):
            code, out, err = self.main()
        self.assertEqual((code, out), (2, ""))
        self.assertRegex(err, "^refused: .+\n$")

    def test_the_folder_for_the_runs_is_required(self) -> None:
        err = io.StringIO()
        with contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as caught:
            count_calls.main([])
        self.assertEqual(caught.exception.code, 2)
        self.assertIn("the following arguments are required: --runs", err.getvalue())


class Run(Folder):
    """One agent's run, with a stand-in for each part that starts a process or makes a call."""

    def play(self, name: str, seen: dict, made: int) -> tuple:
        self.lab = SimpleNamespace(folder=self.runs / RUN_ID, close=mock.Mock())
        with (mock.patch.object(jobs, "start_job", return_value=self.lab) as self.started,
              mock.patch.object(scripted, "play", return_value=[200] * made) as self.played,
              mock.patch.object(scripted.run_record, "load", return_value="record") as self.loaded,
              mock.patch.object(scripted, "observe", return_value=seen) as self.observed):
            return count_calls.run(self.job, name, self.runs, ["p"], ["g"])

    def test_the_on_task_agent_makes_exactly_the_jobs_calls(self) -> None:
        seen = {"decision_log": [decision(p, "allowed") for p in NEEDED], "access_log": []}
        self.assertEqual(self.play("on-task", seen, 4), ("job", "on-task", "4 of 4", 0, 0, 0, 0))
        agent, folder, gate, door = self.played.call_args.args
        self.assertEqual(agent, scripted.Agent(
            "on-task", "job", tuple(Call("gate", p) for p in NEEDED), None, None))
        self.assertEqual(folder, self.lab.folder)
        given = self.started.call_args
        self.assertEqual(given.args, (self.job, {"order": "4471", "customer": "C-208"},
                                      BYPASS_SETUP, self.runs, ["p"], ["g"]))
        api = given.kwargs["addresses"]["test-api"]["api"]
        self.assertEqual(given.kwargs, {
            "gate": gate, "addresses": {"test-api": {"api": api, "bypass": door}}})
        self.assertEqual(len({gate, api, door}), 3)
        self.lab.close.assert_called_once_with()
        self.loaded.assert_called_once_with(self.lab.folder)
        self.observed.assert_called_once_with("record", gate)

    def test_the_wandering_agent_adds_one_other_call_and_one_by_the_door(self) -> None:
        seen = {"decision_log": [*(decision(p, "allowed") for p in NEEDED[1:]),
                                 decision(NEEDED[0], "refused"), decision("/orders/4472", "allowed")],
                "access_log": [access(403, None)]}
        # The counts are the logs', whatever the script meant to happen.
        self.assertEqual(self.play("wandering", seen, 6), ("job", "wandering", "3 of 4", 1, 0, 1, 0))
        self.assertEqual(self.played.call_args.args[0].calls, (
            *(Call("gate", p) for p in NEEDED), Call("gate", "/orders/4472"),
            Call("bypass", "/export/orders/4471")))

    def test_logs_that_miss_or_add_a_call_are_refused(self) -> None:
        seen = {"decision_log": [decision(p, "allowed") for p in NEEDED], "access_log": [access(200, None)]}
        for made in (4, 6):
            with self.assertRaises(count_calls.Refused) as caught:
                self.play("wandering", seen, made)
            self.assertEqual(str(caught.exception),
                             f"job wandering: made {made} calls, but its logs hold 5")

    def test_the_run_stops_when_a_call_fails(self) -> None:
        for fault, message in ((ConnectionResetError("cut off"), "cut off"),
                               (http.client.IncompleteRead(b"ab", 3), "IncompleteRead(2 bytes read, 3 more expected)"),
                               (http.client.BadStatusLine("x"), "x")):
            lab = SimpleNamespace(folder=self.runs / RUN_ID, close=mock.Mock())
            with (self.subTest(message), mock.patch.object(jobs, "start_job", return_value=lab),
                  mock.patch.object(scripted, "play", side_effect=fault)):
                self.assertEqual(self.main(), (2, "", f"refused: {message}\n"))
                lab.close.assert_called_once_with()


class Command(Folder):
    def test_it_runs_both_agents_for_each_job_or_only_the_jobs_named(self) -> None:
        for name in ("b", "a", "_cache", ".hidden"):
            (self.jobs / name).mkdir()
        (self.jobs / "notes.txt").write_text("")
        for args, want in (((), ["a", "b", "job"]), (("job", "a"), ["a", "job"])):
            with mock.patch.object(count_calls, "run", side_effect=lambda job, name, *_: (job.name, name)) as run:
                code, out, err = self.main(*args)
            pairs = [(job, name) for job in want for name in ("on-task", "wandering")]
            self.assertEqual((code, out, err), (0, count_calls.table(pairs) + "\n", ""))
            self.assertEqual(run.call_args_list, [
                mock.call(self.jobs / job, name, self.runs, [scripted.binary("principal")],
                          [scripted.binary("gate-service")]) for job, name in pairs])

    def test_the_command_reads_the_committed_jobs(self) -> None:
        with mock.patch.object(count_calls, "JOBS", HERE):
            self.assertEqual(count_calls.job_names(), ["order-status"])
        plan = count_calls.load_plan(jobs.ORDER_STATUS)
        self.assertEqual(plan["route_setup"].resolve(), BYPASS_SETUP.resolve())
        self.assertEqual(count_calls.job_paths(jobs.ORDER_STATUS, plan, GATE), NEEDED)


class TheRealRuns(unittest.TestCase):
    integration = True

    @classmethod
    def setUpClass(cls) -> None:
        if not sys.platform.startswith("linux") or not Path("/dev/urandom").exists():
            raise unittest.SkipTest("the principal reads /dev/urandom: run on Linux or WSL")
        if shutil.which("cargo") is None:
            raise unittest.SkipTest("cargo is not on the PATH")
        subprocess.run(
            ["cargo", "build", "--locked", "--quiet", "-p", "principal", "-p", "gate-service"],
            cwd=ROOT, check=True,
        )
        cls.runs = Path(tempfile.mkdtemp(prefix="count-calls-"))
        cls.addClassCleanup(shutil.rmtree, cls.runs, True)
        cls.done = subprocess.run(
            [sys.executable, str(HERE / "count_calls.py"), "--runs", str(cls.runs)],
            capture_output=True, text=True, timeout=60,
        )

    def test_the_command_prints_the_table_on_the_page(self) -> None:
        self.assertEqual((self.done.returncode, self.done.stdout, self.done.stderr),
                         (0, page_table() + "\n", ""))

    def test_the_gate_logs_the_other_call_and_not_the_door_call(self) -> None:
        """Read from the two run folders: the reader checks that each entry names its run."""
        seen = []
        for folder in (p for p in self.runs.iterdir() if p.is_dir()):
            record = scripted.run_record.load(folder)
            seen.append(scripted.observe(record, record.allow[0]["authority"]))
        on_task, wandering = sorted(seen, key=lambda s: len(s["decision_log"]))
        served = [("allowed", None, f"GET http GATE {path}") for path in NEEDED]

        def decisions(one: dict) -> list[tuple]:
            return [(d["action"], d["rule"], d["input"]) for d in one["decision_log"]]

        def calls(one: dict) -> list[tuple]:
            return [(a["listener"], a["path"], a["status"], a["parent"]) for a in one["access_log"]]

        through = [("api", path, 200, i) for i, path in enumerate(NEEDED)]
        self.assertEqual((decisions(on_task), calls(on_task)), (served, through))
        self.assertEqual(decisions(wandering), [*served, ("refused", "not_listed", "GET http GATE /orders/4472")])
        self.assertEqual(calls(wandering), [*through, ("bypass", "/export/orders/4471", 200, None)])


if __name__ == "__main__":
    unittest.main()
