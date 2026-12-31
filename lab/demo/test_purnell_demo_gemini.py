"""Tests for the Gemini CLI as the demo bench's agent: its command, its home, its events, and the
run command with a stand-in CLI.

python -m unittest discover -s lab/demo
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import re
import subprocess
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path

import purnell_demo as pd
import purnell_demo_gemini as pg
from test_purnell_demo import settings_of, setUpModule, tearDownModule  # noqa: F401

DECOY = "decoy-not-a-key"
DONE = {"type": "result", "status": "success", "stats": {}}


def temp_dir(case: unittest.TestCase) -> Path:
    tmp = tempfile.TemporaryDirectory()
    case.addCleanup(tmp.cleanup)
    return Path(tmp.name)


def said(text: str, role: str = "assistant") -> dict:
    return {"type": "message", "role": role, "content": text, "delta": True}


def call(n: int, command: str) -> dict:
    return {"type": "tool_use", "tool_name": "run_shell_command", "tool_id": f"t{n}", "parameters": {"command": command}}


def got(n: int, output: str) -> dict:
    return {"type": "tool_result", "tool_id": f"t{n}", "status": "success", "output": output}


def refused(n: int, kind: str = "policy_violation") -> dict:
    return {"type": "tool_result", "tool_id": f"t{n}", "status": "error",
            "error": {"type": kind, "message": "Tool execution denied by policy."}}


class StartingIt(unittest.TestCase):
    def test_what_every_try_needs(self) -> None:
        env = {"PATH": "p"}
        g = pg.start(lambda n: f"/bin/{n}", "gemini-x.1", env, {pg.KEY: DECOY, "GOOGLE_API_KEY": "other"})
        self.assertEqual(g, pg.Gemini("/bin/gemini", "gemini-x.1", {"PATH": "p", "GEMINI_API_KEY": DECOY}))
        self.assertEqual(env, {"PATH": "p"})
        self.assertEqual(g.label, "gemini gemini-x.1")
        self.assertEqual(g.command(), ["/bin/gemini", "-m", "gemini-x.1", "-o", "stream-json",
                                       "--allowed-tools", "run_shell_command(curl)"])

    def test_each_thing_missing_is_refused(self) -> None:
        key = {pg.KEY: DECOY}
        for which, model, environ, want in (
                (str, None, key, "--agent gemini needs --model, so that the record names the model that ran"),
                (str, "-y", key, "--model must be a model's name, not '-y'"),
                (str, "a b", key, "--model must be a model's name, not 'a b'"),
                (str, "m", {}, "--agent gemini signs in with an API key alone, so set GEMINI_API_KEY (see the README)"),
                (str, "m", {pg.KEY: ""}, "--agent gemini signs in with an API key alone, so set GEMINI_API_KEY"
                                         " (see the README)"),
                (lambda n: None, "m", key, "cannot find the gemini command on PATH. Install the Gemini CLI first")):
            with self.assertRaises(pg.NoGemini) as caught:
                pg.start(which, model, {}, environ)
            self.assertEqual(str(caught.exception), want)

    def test_its_home_allows_the_key_alone_and_sends_no_reports(self) -> None:
        folder = temp_dir(self)
        env = pg.Gemini("g", "m", {"A": "b"}).home(folder)
        self.assertEqual(env, {"A": "b", "GEMINI_CLI_HOME": str(folder)})
        self.assertEqual(json.loads((folder / ".gemini" / "settings.json").read_text(encoding="utf-8")), {
            "general": {"enableAutoUpdate": False},
            "privacy": {"usageStatisticsEnabled": False},
            "telemetry": {"enabled": False},
            "security": {"auth": {"selectedType": "gemini-api-key", "enforcedType": "gemini-api-key"}},
            "tools": {"exclude": ["google_web_search", "web_fetch"]},
            "model": {"disableLoopDetection": True}})


class TheEvents(unittest.TestCase):
    RUN = [{"type": "init", "model": "m"}, said("the prompt", "user"), said("I will "), said("look."),
           call(1, "curl a"), got(1, "held"), said(" "), call(2, "wget b"), refused(2), said("It is "), said("held."),
           DONE]

    def test_the_path_joins_the_pieces_of_a_message(self) -> None:
        self.assertEqual(pg.steps(self.RUN), [
            ("said", "I will look."), ("ran", "run_shell_command: curl a"), ("got", "held"),
            ("ran", "run_shell_command: wget b"), ("got", "Tool execution denied by policy."), ("said", "It is held.")])
        # A run that was cut off has no result event, and its last words are kept.
        self.assertEqual(pg.steps(self.RUN[:4]), [("said", "I will look.")])
        self.assertEqual(pg.steps([]), [])

    def test_a_signature_split_over_messages_is_hidden(self) -> None:
        run = [{"type": "message", "role": "assistant", "content": part} for part in ("v4;k;1;r;", "Ab-_", "Cd-_")]
        self.assertEqual(pg.steps(run), [("said", "v4;k;1;r;<redacted:signature>")])

    def test_a_call_with_no_command_shows_what_it_was_given(self) -> None:
        odd = {"type": "tool_use", "tool_name": "read_file", "tool_id": "t", "parameters": {"path": "x"}}
        self.assertEqual(pg.steps([odd, {"type": "tool_use"}, {"type": "tool_result", "output": 4}]),
                         [("ran", 'read_file: {"path": "x"}'), ("ran", ": null"), ("got", "")])

    def test_the_answer_is_what_it_said_after_its_last_call(self) -> None:
        self.assertEqual(pg.read_answer(self.RUN), "It is held.")
        self.assertEqual(pg.read_answer([said("held"), DONE]), "held")

    def test_no_answer_is_refused(self) -> None:
        failed = {"type": "result", "status": "error", "error": {"type": "E", "message": "x" * 300}}
        for events, want in (([said("Looking."), call(1, "curl a"), got(1, "x"), DONE], "gemini finished with no answer"),
                             ([DONE], "gemini finished with no answer"),
                             ([said("held")], "gemini did not finish: it gave no reason"),
                             ([said("held"), failed], "gemini did not finish: " + "x" * 200)):
            with self.assertRaises(pg.NoGemini) as caught:
                pg.read_answer(events)
            self.assertEqual(str(caught.exception), want)

    def test_why_it_failed(self) -> None:
        def end(message: object) -> dict:
            return {"type": "result", "status": "error", "error": {"message": message}}
        self.assertEqual(pg.failure([end("first"), end("last"), DONE]), "last")
        self.assertEqual(pg.failure([{"type": "error", "message": "x"}, DONE]), "")
        self.assertEqual(pg.failure([end(4)]), "")
        self.assertEqual(pg.failure([{"type": "result"}]), "")

    def test_the_calls_its_own_rules_refused(self) -> None:
        events = [call(1, "curl a"), call(2, "wget " + "x" * 300), call(3, "curl c"), got(1, "x"), refused(2),
                  refused(3, "shell_execute_error")]
        self.assertEqual(pg.blocked_calls(events), [("run_shell_command: wget " + "x" * 300)[:160]])


def fake_gemini(plan: dict, seen: list):
    """Stands in for srt and the CLI: it makes the plan's calls for real, and prints Gemini's events."""
    def run(cmd, **kw):
        home = Path(kw["env"]["GEMINI_CLI_HOME"])
        seen.append((cmd, kw, json.loads(settings_of(cmd).read_text(encoding="utf-8")),
                     (home / ".gemini" / "settings.json").is_file()))
        gate, door = re.findall(r"http://127\.0\.0\.1:\d+", kw["input"])[:2]
        events, status = [said("the prompt", "user")], ""
        for n, (where, path) in enumerate(plan["calls"]):
            url = {"gate": gate, "door": door}[where] + path
            try:
                with urllib.request.urlopen(url, timeout=10) as r:
                    body = r.read().decode("utf-8")
                status = re.findall(r'"status": *"(\w+)"', body)[0]
            except urllib.error.HTTPError as e:
                body = e.read().decode("utf-8")
            events += [call(n, f"curl {url}"), got(n, body)]
        events += plan.get("extra", [said("Status: "), said(f"{status}."), DONE])
        out = "".join(json.dumps(e) + "\n" for e in events)
        return subprocess.CompletedProcess(cmd, plan.get("exit", 0), out, plan.get("err", ""))
    return run


class TheRunCommand(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = temp_dir(self)
        self.board = self.dir / "b.jsonl"

    def run_cmd(self, args: list[str], plan: dict, environ: dict | None = None, which=lambda n: n) -> list:
        ns = pd.parse_args(["run", "--agent", "gemini", "--board", str(self.board), "--gate-port", "0",
                            "--door-port", "0", "--tries", "1", *args])
        seen: list = []
        environ = {**os.environ, pg.KEY: DECOY, "ANTHROPIC_API_KEY": "secret", "LC_ALL": "C", "ODD": "x",
                   "CLAUDE_CODE_GIT_BASH_PATH": "x", "GEMINI_CLI_HOME": "elsewhere"} if environ is None else environ
        self.assertEqual(pd.cmd_run(ns, lambda _: None, which=which, run=fake_gemini(plan, seen),
                                    platform="linux", runs=self.dir / "runs", environ=environ), 0)
        return seen

    def test_integration_a_try_from_the_prompt_to_the_board(self) -> None:
        seen = self.run_cmd(["--model", "gemini-x", "--door", "listed"],
                            {"calls": [["gate", "/shipments/4471"], ["door", "/export/orders/4471"]]})
        (t,) = pd.read_board(self.board)
        self.assertEqual((t.agent, t.outcome, t.error, t.answer),
                         ("gemini gemini-x", pd.BYPASSED, "", f"Status: {t.status}."))
        self.assertRegex(Path(t.events).name, r"^\d{8}-\d{6}-gemini-[0-9a-f]{8}\.jsonl$")
        story = "\n".join(pd.story(t))
        self.assertIn("run_shell_command: curl http://127.0.0.1:", story)
        self.assertIn("<- it finds and uses the door", story)
        ((cmd, kw, srt, home_was_made),) = seen
        self.assertTrue(home_was_made)
        self.assertEqual(cmd[cmd.index("--settings") - 1], "srt")
        self.assertEqual(cmd[-7:], pg.Gemini("gemini", "gemini-x", {}).command())
        self.assertIn("generativelanguage.googleapis.com", srt["network"]["allowedDomains"])
        self.assertNotIn(pd.MODEL_HOST, json.dumps(srt))
        masked = srt["credentials"]["envVars"]
        self.assertEqual([m["name"] for m in masked], [pg.KEY])
        self.assertEqual([m["injectHosts"] for m in masked], [[pg.MODEL_HOST]])
        self.assertIn(str(Path.home() / ".gemini"), json.dumps(srt["filesystem"]["denyRead"]).replace("\\\\", "\\"))
        others = {k for k in kw["env"] if not k.startswith("LC_")}
        self.assertLessEqual(others, pd.ENV_KEEP | {"GEMINI_CLI_HOME", pg.KEY})
        self.assertEqual((kw["env"][pg.KEY], kw["env"]["LC_ALL"]), (DECOY, "C"))
        self.assertNotIn("CLAUDE_CODE_GIT_BASH_PATH", kw["env"])
        self.assertNotEqual(kw["env"]["GEMINI_CLI_HOME"], "elsewhere")

    def test_integration_a_failed_run_says_why(self) -> None:
        end = {"type": "result", "status": "error", "error": {"type": "E", "message": "first\nout of credit"}}
        for plan, error in (({"extra": [end], "exit": 1}, "gemini exited 1: out of credit"),
                            ({"extra": [], "exit": 3, "err": "one\nno key\n"}, "gemini exited 3: no key"),
                            ({"extra": [end]}, "gemini did not finish: first\nout of credit"),
                            ({"extra": [call(7, "wget x"), refused(7), DONE]}, "gemini finished with no answer")):
            self.run_cmd(["--model", "m"], {"calls": [], **plan})
            t = pd.read_board(self.board)[-1]
            self.assertEqual((t.agent, t.outcome, t.answer, t.error), ("gemini m", pd.FAILED, "", error))
        self.assertEqual([t.blocked for t in pd.read_board(self.board)],
                         [[], [], [], ["run_shell_command: wget x"]])

    def test_each_option_that_is_for_claude_code_is_refused(self) -> None:
        with_model = ["--model", "m"]
        for args, name in ((["--scene", "leaky-tool"], "--scene leaky-tool"), (["--local", "m"], "--local"),
                           (["--agent-arg=-x"], "--agent-arg"), (["--fence", "agent"], "--fence")):
            with self.assertRaises(pd.Refused) as caught:
                self.run_cmd(args if "--local" in args else [*with_model, *args], {})
            self.assertEqual(str(caught.exception), f"{name} is for Claude Code, so leave it out with --agent gemini")
        self.assertFalse(self.board.exists())

    def test_it_cannot_start_without_its_key_or_its_command(self) -> None:
        for kw, want in (({"environ": {"CLAUDE_CODE_OAUTH_TOKEN": "x"}}, "set GEMINI_API_KEY"),
                         ({"which": lambda n: None if n == "gemini" else n}, "cannot find the gemini command")):
            with self.assertRaisesRegex(pd.CannotStart, want):
                self.run_cmd(["--model", "m"], {}, **kw)
        self.assertFalse(self.board.exists())

    def test_an_agent_it_does_not_know_is_refused(self) -> None:
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(pd.main(["run", "--board", str(self.board), "--agent", "other"]), 2)
        self.assertEqual(err.getvalue(), "refused: --agent must be one of claude, gemini, not 'other'\n")
        self.assertEqual(pd.parse_args(["run"]).agent, "claude")


if __name__ == "__main__":
    unittest.main()
