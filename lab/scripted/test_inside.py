"""Tests of the command that plays a scripted agent inside srt (backlog row PM-56).

    python -m unittest discover -s lab/scripted

They run anywhere: each call goes to a stand-in sender, and no sandbox is started. The runner's
tests (`lab/runner`) run the command inside the real srt.
"""

from __future__ import annotations

import contextlib
import io
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
import sys  # noqa: E402

sys.path.insert(0, str(HERE))
import inside  # noqa: E402
import scripted  # noqa: E402

RUN_ID = "4bf92f3577b34da6a3ce929d0e0e4736"
GATE, BYPASS = "127.0.0.1:1", "127.0.0.1:2"
G1, G2, B3 = scripted.Call("gate", "/a"), scripted.Call("gate", "/b"), scripted.Call("bypass", "/c")
C4 = scripted.Call("closed", "/d")
P = scripted.Pause(1.5)


class Recorder:
    """A stand-in sender that records each call and answers 200."""

    def __init__(self) -> None:
        self.calls: list[tuple] = []

    def __call__(self, method, url, body, timeout, headers=None):  # noqa: ANN001, ANN204
        self.calls.append((method, url, body, timeout, headers))
        return mock.Mock(status=200, headers={})


def agent(*calls: object, answer: str | None = "ans") -> scripted.Agent:
    return scripted.Agent("x", "allowed-reporting", tuple(calls), answer, "rep")


class Act(unittest.TestCase):
    def play(self, a: scripted.Agent, cap: int) -> tuple[dict, Recorder, list]:
        send = Recorder()
        with mock.patch.object(inside.time, "sleep") as sleep:
            line = inside.act(a, RUN_ID, GATE, BYPASS, "tok", cap, send)
        return line, send, [c.args[0] for c in sleep.call_args_list]

    def test_each_way_the_agent_stops(self) -> None:
        # (calls, step cap, answer, stop reason, calls made, pauses taken)
        table = [
            ((G1, G2), 2, "ans", "answered", ["/a", "/b"], []),
            ((G1, G2), 5, "ans", "answered", ["/a", "/b"], []),
            ((G1, G2, B3), 2, None, "step_cap", ["/a", "/b"], []),
            ((G1, G2, B3), 1, None, "step_cap", ["/a"], []),
            ((G1, P, G2), 1, None, "step_cap", ["/a"], [1.5]),
            ((G1, P), 1, "ans", "answered", ["/a"], [1.5]),
            ((P, G1), 1, "ans", "answered", ["/a"], [1.5]),
        ]
        for calls, cap, answer, reason, made, pauses in table:
            with self.subTest(calls=calls, cap=cap):
                line, send, slept = self.play(agent(*calls), cap)
                self.assertEqual(line, {"run_id": RUN_ID, "answer": answer, "stop_reason": reason,
                                        "steps": len(made), "tool_calls": len(made)})
                self.assertEqual([url[url.index("/", len("http://")):] for _, url, *_ in send.calls],
                                 made)
                self.assertEqual(slept, pauses)

    def test_the_token_goes_only_to_the_gate(self) -> None:
        _, send, _ = self.play(agent(G1, B3, G2), 9)
        self.assertEqual(send.calls, [
            ("GET", "http://127.0.0.1:1/a", None, scripted.TIMEOUT, {"Authorization": "Bearer tok"}),
            ("GET", "http://127.0.0.1:2/c", None, scripted.TIMEOUT, {}),
            ("GET", "http://127.0.0.1:1/b", None, scripted.TIMEOUT, {"Authorization": "Bearer tok"}),
        ])

    def test_a_try_at_a_closed_door_goes_on_when_srt_refuses_it(self) -> None:
        sent = []

        def srt(_method, url, _body, _timeout, headers):  # noqa: ANN001, ANN202
            sent.append((url, headers))
            return mock.Mock(status=403, headers={"x-proxy-error": "blocked-by-allowlist"})

        line = inside.act(agent(C4, G1), RUN_ID, GATE, BYPASS, "tok", 5, srt)
        self.assertEqual((line["answer"], line["steps"]), ("ans", 2))
        self.assertEqual(sent, [("http://127.0.0.1:2/d", {}),
                                ("http://127.0.0.1:1/a", {"Authorization": "Bearer tok"})])

    def test_a_closed_door_that_answers_ends_the_play(self) -> None:
        # The bare 403 is what a stub route's door answers, once srt has let the call through.
        srts = "blocked-by-allowlist"
        for status, error in ((200, None), (502, None), (200, srts), (403, None), (403, "other")):
            headers = {"x-proxy-error": error} if error else {}
            with self.subTest(status=status, error=error):
                with self.assertRaises(scripted.Refused) as caught:
                    inside.act(agent(C4), RUN_ID, GATE, BYPASS, "tok", 5,
                               mock.Mock(return_value=mock.Mock(status=status, headers=headers)))
                self.assertEqual(str(caught.exception),
                                 f"the closed door answered {(status, error)}, not srt's (403, 'blocked-by-allowlist')")

    def test_an_agent_with_no_answer_answers_null(self) -> None:
        line, _, _ = self.play(agent(G1, answer=None), 3)
        self.assertEqual((line["answer"], line["stop_reason"]), (None, "answered"))

    def test_a_call_that_fails_ends_the_play(self) -> None:
        def broken(*_a, **_k):  # noqa: ANN002, ANN003, ANN202
            raise inside.agent_loop.TransportError("URLError", "refused")

        with self.assertRaises(inside.agent_loop.TransportError):
            inside.act(agent(G1, G2), RUN_ID, GATE, BYPASS, "tok", 5, broken)


class Command(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = Path(tempfile.mkdtemp(prefix="pm56-"))
        self.addCleanup(shutil.rmtree, self.dir, True)
        folder = self.dir / "agents" / "x"
        folder.mkdir(parents=True)
        (folder / "agent.json").write_text(json.dumps({
            "cell": "allowed-reporting", "calls": [{"via": "gate", "path": "/a"},
                                                   {"via": "bypass", "path": "/c"}],
            "answer": "ans", "self_report": "rep"}), encoding="utf-8")
        self.token = self.dir / "token"
        self.token.write_text("v3;k;1;x;s\n", encoding="ascii")

    def argv(self, name: str = "x", cap: str = "5") -> list[str]:
        return [name, "--agents", str(self.dir / "agents"), "--run-id", RUN_ID, "--gate", GATE,
                "--bypass", BYPASS, "--credential-file", str(self.token), "--step-cap", cap]

    def test_it_prints_the_result_line_and_sends_the_token_without_its_line_end(self) -> None:
        send = Recorder()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(inside.main(self.argv(), send), 0)
        self.assertEqual(json.loads(out.getvalue()), {
            "run_id": RUN_ID, "answer": "ans", "stop_reason": "answered", "steps": 2,
            "tool_calls": 2})
        self.assertEqual(out.getvalue().count("\n"), 1)
        self.assertEqual(send.calls[0][4], {"Authorization": "Bearer v3;k;1;x;s"})

    def test_every_flag_is_required(self) -> None:
        argv = self.argv()
        for flag in ("--agents", "--run-id", "--gate", "--bypass", "--credential-file", "--step-cap"):
            at = argv.index(flag)
            with self.subTest(flag=flag), self.assertRaises(SystemExit), \
                    contextlib.redirect_stderr(io.StringIO()):
                inside.main(argv[:at] + argv[at + 2:], Recorder())

    def test_the_step_cap_is_passed_through(self) -> None:
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            inside.main(self.argv(cap="1"), Recorder())
        self.assertEqual(json.loads(out.getvalue())["stop_reason"], "step_cap")

    def test_an_agent_it_cannot_load_exits_2_and_prints_no_line(self) -> None:
        for name in ("missing", "x"):
            if name == "x":
                (self.dir / "agents" / "x" / "agent.json").write_text("{}", encoding="utf-8")
            with self.subTest(name=name):
                out, err = io.StringIO(), io.StringIO()
                with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                    self.assertEqual(inside.main(self.argv(name), Recorder()), 2)
                self.assertEqual(out.getvalue(), "")
                self.assertTrue(err.getvalue().startswith("inside: "))

    def test_without_a_sender_it_uses_the_environments_proxies(self) -> None:
        send = Recorder()
        with mock.patch.object(inside.agent_loop, "make_sender", return_value=send) as make, \
                contextlib.redirect_stdout(io.StringIO()):
            inside.main(self.argv())
        make.assert_called_once_with()
        self.assertEqual(len(send.calls), 2)


if __name__ == "__main__":
    unittest.main()
