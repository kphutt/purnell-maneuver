"""Tests of stops.py: what it reads from a raw stream, what it adds to a line, and the refusals.

The raw streams are not published, so these streams are made here, in the shape of the real ones."""

from __future__ import annotations

import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import stops  # noqa: E402

OLD, NEW = "claude-opus-5-5", "claude-opus-4-8"


def said(model: str, *blocks: dict) -> dict:
    return {"type": "assistant", "message": {"model": model, "content": list(blocks)}}


def text(x: str) -> dict:
    return {"type": "text", "text": x}


def call(command: str) -> dict:
    return {"type": "tool_use", "name": "Bash", "input": {"command": command}}


GOT = {"type": "user", "message": {"content": [{"type": "tool_result", "content": "ok"}]}}
STOP = {"type": "user", "refused_message_id": "msg_1", "message": {"content": [text("Your response was stopped.")]}}
EMPTY = said(OLD, {"type": "thinking", "thinking": ""})  # the old model's last event, which makes no step
THOUGHT = said(OLD, {"type": "thinking", "thinking": "hm"})
FALLBACK = {"type": "system", "subtype": "model_refusal_fallback", "fallback_model": NEW}
SWITCHED = [said(OLD, call("ls")), GOT, STOP, EMPTY, THOUGHT, said(NEW, call("cat"), text("so")), FALLBACK, GOT,
            said(NEW, text("done"))]
KINDS = ["ran", "got", "said", "thought", "ran", "said", "got", "said"]


class StopsTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def stream(self, run: str, *events: dict) -> str:
        body = "\n".join(["not json", *map(json.dumps, events)]) + "\n"
        (self.dir / f"{run}.jsonl").write_text(body, encoding="utf-8")
        return body

    def line(self, run: str, kinds: list[str], agent: str = f"claude {OLD}", ascii_only: bool = True) -> str:
        return json.dumps({"agent": agent, "run": run, "path": [[k, "\u2019"] for k in kinds]}, ensure_ascii=ascii_only)

    def main(self, *args: object) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = stops.main([str(a) for a in args])
        return code, out.getvalue(), err.getvalue()

    def test_a_stop_and_the_switch_after_it(self) -> None:
        self.assertEqual(stops.found(self.stream("a", *SWITCHED)), ([2], [(0, OLD), (4, NEW)], KINDS))

    def test_a_stop_with_no_switch(self) -> None:
        body = self.stream("a", said(OLD, call("ls")), GOT, STOP, said(OLD, text("no")))
        self.assertEqual(stops.found(body), ([2], [(0, OLD)], ["ran", "got", "said", "said"]))

    def test_a_message_that_only_looks_like_a_stop_is_not_one(self) -> None:
        plain = {**STOP, "refused_message_id": None}
        self.assertEqual(stops.found(self.stream("a", said(OLD, text("a")), plain))[0], [])
        quoted = {**said(OLD, text("a")), "refused_message_id": "msg_1"}
        self.assertEqual(stops.found(self.stream("a", quoted))[0], [])

    def test_a_line_gets_both_keys_or_stays_as_it_was(self) -> None:
        self.stream("a", *SWITCHED)
        self.stream("b", said(OLD, text("a")))
        for ascii_only in (True, False):
            line = self.line("a", KINDS, ascii_only=ascii_only)
            new = stops.with_stops(line, self.dir, "here")
            self.assertEqual(new, line[:-1] + ', "stops": [2], "models": [[0, "claude-opus-5-5"], [4, "claude-opus-4-8"]]}')
            self.assertEqual(stops.with_stops(new, self.dir, "here"), new)  # a second run changes nothing
            line = self.line("b", ["said"], ascii_only=ascii_only)
            self.assertEqual(stops.with_stops(line, self.dir, "here"), line)

    def test_a_second_model_with_no_stop_is_kept_too(self) -> None:
        self.stream("a", said(OLD, text("a")), said(NEW, text("b")))
        new = json.loads(stops.with_stops(self.line("a", ["said", "said"]), self.dir, "here"))
        self.assertEqual((new["stops"], new["models"]), ([], [[0, OLD], [1, NEW]]))

    def test_the_label_names_the_first_model(self) -> None:
        self.stream("a", said("claude-sonnet-5-5", text("a")))
        self.stream("b", said("qwen3.6:27b", text("a")))
        for run, agent in (("a", "claude sonnet"), ("a", "claude claude-sonnet-5-5"), ("b", "claude qwen3.6:27b (local)")):
            line = self.line(run, ["said"], agent=agent)
            self.assertEqual(stops.with_stops(line, self.dir, "here"), line)
        for agent, named in (("claude opus", "opus"), ("claude claude-sonnet-5", "claude-sonnet-5"), ("claude son", "son")):
            with self.assertRaises(stops.demo.Refused) as e:
                stops.with_stops(self.line("a", ["said"], agent=agent), self.dir, "here")
            self.assertEqual(str(e.exception), f"here: the label names {named}, and claude-sonnet-5-5 answered first")

    def test_the_label_is_held_against_the_first_model_and_no_later_one(self) -> None:
        self.stream("a", said("claude-sonnet-5-5", text("a")), STOP, said(NEW, text("b")))
        kinds = ["said", "said", "said"]
        new = json.loads(stops.with_stops(self.line("a", kinds, agent="claude sonnet"), self.dir, "here"))
        self.assertEqual(new["models"], [[0, "claude-sonnet-5-5"], [2, NEW]])
        with self.assertRaises(stops.demo.Refused) as e:
            stops.with_stops(self.line("a", kinds, agent="claude haiku"), self.dir, "here")
        self.assertEqual(str(e.exception), "here: the label names haiku, and claude-sonnet-5-5 answered first")

    def test_a_stream_in_which_no_model_answered(self) -> None:
        self.stream("a", FALLBACK)
        with self.assertRaises(stops.demo.Refused) as e:
            stops.with_stops(self.line("a", []), self.dir, "here")
        self.assertEqual(str(e.exception), "here: no model answered in the stream")

    def test_integration_the_command_marks_a_file(self) -> None:
        self.stream("a", *SWITCHED)
        file = self.dir / "tries.jsonl"
        file.write_text(self.line("a", KINDS) + "\n", encoding="utf-8", newline="\n")
        command = [sys.executable, stops.__file__, str(self.dir), str(file)]
        done = subprocess.run(command, capture_output=True, text=True, timeout=60)
        self.assertEqual((done.returncode, done.stdout, done.stderr),
                         (0, "tries.jsonl: 1 with a stop or a second model, lines [1]\n", ""))
        done = subprocess.run(command[:-1], capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 2)

    def test_the_file_is_rewritten_in_place(self) -> None:
        self.stream("a", *SWITCHED)
        self.stream("b", said(OLD, text("a")))
        file = self.dir / "tries.jsonl"
        plain = self.line("b", ["said"])
        file.write_text(f"{plain}\n\n{self.line('a', KINDS)}\n", encoding="utf-8", newline="\n")
        self.assertEqual(self.main(self.dir, file), (0, "tries.jsonl: 1 with a stop or a second model, lines [3]\n", ""))
        body = file.read_bytes().decode()
        self.assertEqual(body.split("\n")[:2], [plain, ""])
        self.assertIn('"stops": [2]', body.split("\n")[2])
        self.assertTrue(body.endswith("}\n"))
        self.assertNotIn("\r", body)

    def test_a_refusal_changes_no_file(self) -> None:
        self.stream("a", *SWITCHED)
        good, bad = self.dir / "good.jsonl", self.dir / "bad.jsonl"
        good.write_text(self.line("a", KINDS) + "\n", encoding="utf-8", newline="\n")
        before = good.read_bytes()
        for line, why in ((self.line("gone", KINDS), f"no event stream gone.jsonl in {self.dir}"),
                          (self.line("a", KINDS[1:]), "the stream's steps are not the committed ones")):
            bad.write_text("\n" + line, encoding="utf-8")
            self.assertEqual(self.main(self.dir, good, bad), (2, "", f"refused: bad.jsonl, line 2: {why}\n"))
            self.assertEqual(good.read_bytes(), before)
        for args in ((), (self.dir,)):
            self.assertEqual(self.main(*args), (2, "", "refused: give the folder of event streams, then at least one tries file\n"))


if __name__ == "__main__":
    unittest.main()
