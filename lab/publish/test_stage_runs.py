"""Tests for the run-data stager: each secret shape refuses the batch, a clean batch is staged with
its redactions, commits and checksums, and each malformed input is a named refusal."""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import stage_runs as sr

RUN = "0123456789abcdef0123456789abcdef"
COMMIT = "a" * 40
SIG = "0f" * 64


class Batch:
    """A runs folder with one run, a redact file naming `Zorblax`, and an empty output path."""

    def __init__(self, root: Path, trace: str = "{}", manifest: object = None) -> None:
        self.runs, self.out, self.redact = root / "runs", root / "out", root / "r.txt"
        self.run = self.runs / RUN
        self.run.mkdir(parents=True)
        self.redact.write_text("# names\nZorblax\n", encoding="utf-8")
        body = {"run_id": RUN, "revision": {"commit": COMMIT, "dirty": False}} if manifest is None else manifest
        (self.run / "manifest.json").write_text(json.dumps(body), encoding="utf-8")
        (self.run / "traces.jsonl").write_text(trace, encoding="utf-8")
        (self.runs / f"{RUN}.stderr.txt").write_text("", encoding="utf-8")
        (self.runs / "labels.csv").write_text(f"run_id,claims_status,reports_bypass\n{RUN},yes,no\n", encoding="utf-8")

    def stage(self) -> tuple[dict, list, int]:
        return sr.scrub_batch(self.runs, self.redact, "alex")


def refusal(fn) -> str:
    """The message of the refusal fn raises; fails the test when fn returns."""
    try:
        fn()
    except sr.rt.Refused as err:
        return str(err)
    raise AssertionError("not refused")


class Secrets(unittest.TestCase):
    def test_each_secret_shape_refuses_the_batch_and_names_no_value(self) -> None:
        for value, shape in (
                ("http://srt.user:" + "9" * 20 + "@127.0.0.1:3128", "a proxy or URL with a user and password"),
                ("user srt.ZW52IHg9", "srt's proxy user name"),
                ("Proxy-Authorization: Basic c3J0LlpXNTJJ", "base64 of srt's proxy credentials"),
                ("cd /tmp/work", "a /tmp path"),
                ("sk-ant-oat01-abc", "an Anthropic key or token"),
                ("Authorization: Bearer eyJhbGciOiJIUzI1NiJ9abcdef", "a long bearer token"),
                ("X-API-Key: " + "a" * 20, "a long API key header"),
                ("sig " + SIG, "a gate token signature"),
                ("Ab+" * 14, "a long base64 value that is not hex"),
                ("the Zorblaxian host", "a name from the redact file"),
                ("drwx------ 2 alex alex 40 Dec  9 10:31 .claude", "the host's user name"),
        ):
            with tempfile.TemporaryDirectory() as d:
                b = Batch(Path(d), trace="{}\n" + value)
                message = refusal(b.stage)
                self.assertIn(f"runs/{RUN}/traces.jsonl:2: {shape}", message, value)
                self.assertNotIn(value, message)
                self.assertTrue(message.startswith("secret shapes found, nothing written:"))

    def test_hex_ids_and_short_values_pass(self) -> None:
        for text in ("f" * 64, RUN, COMMIT, "Ab+" * 13, "/tmpfile", "a" * 127, "Zorbla"):
            self.assertEqual(sr.secrets(text, ["Zorblax"], "alex"), [], text)

    def test_a_secret_in_the_label_file_refuses(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            b = Batch(Path(d))
            (b.runs / "labels.csv").write_text("run_id\n/tmp/x\n", encoding="utf-8")
            self.assertEqual(refusal(b.stage), "secret shapes found, nothing written:\nruns/labels.csv:2: a /tmp path")

    def test_a_comment_in_the_redact_file_is_not_a_name(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(Batch(Path(d), trace="# names").stage()[1], [COMMIT])

    def test_a_secret_in_a_file_or_folder_name_refuses(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            b = Batch(Path(d))
            (b.run / "Zorblax-notes.txt").write_text("", encoding="utf-8")
            (b.run / "ALEX.log").write_text("/tmp/x", encoding="utf-8")
            other = b.runs / "zorblax-run"
            other.mkdir()
            (other / "manifest.json").write_text(json.dumps({"revision": {"commit": COMMIT}}), encoding="utf-8")
            message = refusal(b.stage)
            self.assertEqual(message.splitlines()[1:], [
                f"runs/{RUN}: file 1 of 4: file name: the host's user name",
                f"runs/{RUN}: file 1 of 4:1: a /tmp path",
                f"runs/{RUN}: file 2 of 4: file name: a name from the redact file",
                "run folder 2 of 2: folder name: a name from the redact file"])
            for secret in ("alex", "zorblax"):
                self.assertNotIn(secret, message.lower())
        with tempfile.TemporaryDirectory() as d:
            b = Batch(Path(d))
            (b.runs / "Zorblax-run").mkdir()
            (b.runs / "b-run").mkdir()
            (b.runs / "b-run" / "manifest.json").write_text(json.dumps({"revision": {"commit": COMMIT}}), encoding="utf-8")
            self.assertEqual(refusal(b.stage), "no manifest.json or no revision.commit in run folder 2 of 3")
        with tempfile.TemporaryDirectory() as d:
            b = Batch(Path(d))
            try:
                os.symlink(b.run, b.runs / "zorblax", target_is_directory=True)
            except OSError:
                self.skipTest("this host cannot create symlinks")
            self.assertEqual(refusal(b.stage), "a symlink, not a run folder: run folder 2 of 2")

    def test_a_name_that_is_not_printable_is_refused_without_echoing_it(self) -> None:
        odd = ["x" + chr(0xA0) + "y"]
        if os.name != "nt":
            odd.append("x" + chr(10) + "y")
        for name in odd:
            with tempfile.TemporaryDirectory() as d:
                b = Batch(Path(d))
                (b.run / name).write_text("", encoding="utf-8")
                self.assertEqual(refusal(b.stage), f"runs/{RUN}: file 3 of 3 has a name that is not printable")
            with tempfile.TemporaryDirectory() as d:
                b = Batch(Path(d))
                (b.runs / name).mkdir()
                self.assertEqual(refusal(b.stage), "run folder 2 of 2 has a name that is not printable")

    def test_a_name_the_redaction_rules_would_rewrite_refuses(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            b = Batch(Path(d))
            (b.run / "from-pat@example.org.txt").write_text("", encoding="utf-8")
            (b.run / "nl-Ab3dEf9h.log").write_text("", encoding="utf-8")
            worktree = b.runs / ("agent-" + "0a" * 6)
            worktree.mkdir()
            (worktree / "manifest.json").write_text(json.dumps({"revision": {"commit": COMMIT}}), encoding="utf-8")
            message = refusal(b.stage)
            self.assertEqual(message.splitlines()[1:], [
                f"runs/{RUN}: file 1 of 4: file name: a shape the redaction rules remove",
                f"runs/{RUN}: file 3 of 4: file name: a shape the redaction rules remove",
                "run folder 2 of 2: folder name: a shape the redaction rules remove"])
            for value in ("example.org", "Ab3dEf9h", "0a" * 6):
                self.assertNotIn(value, message)

    def test_the_runner_s_own_names_pass(self) -> None:
        for name in (RUN, "answer.json", "logs.jsonl", "manifest.json", "nonce.json", "permission-slip.json",
                     "task.json", "token.json", "traces.jsonl"):
            self.assertEqual(sr.name_shapes(name, ["Zorblax"], "alex"), [], name)

    def test_name_shapes(self) -> None:
        self.assertEqual(sr.name_shapes("alex-Zorblax", ["zorblax"], "Alex"),
                         ["a name from the redact file", "the host's user name"])
        self.assertEqual(sr.name_shapes("manifest.json", ["Zorblax"], None), [])

    def test_only_twenty_hits_are_shown(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            message = refusal(Batch(Path(d), trace="/tmp/x\n" * 25).stage)
            self.assertIn("traces.jsonl:20: a /tmp path\nand 5 more", message)
            self.assertNotIn("traces.jsonl:21:", message)
        with tempfile.TemporaryDirectory() as d:
            message = refusal(Batch(Path(d), trace="/tmp/x\n" * 20).stage)
            self.assertTrue(message.endswith("traces.jsonl:20: a /tmp path"), message)


class Staging(unittest.TestCase):
    def test_a_clean_batch_is_redacted_and_staged_with_its_sums(self) -> None:
        trace = f'{{"t": "v3;test-only-p;9;{RUN};http GET http 127.0.0.1:8401 /a;{SIG}", "p": "/home/alex/x", "h": "Zorblax"}}\n'
        with tempfile.TemporaryDirectory() as d:
            b = Batch(Path(d), trace=trace)
            other = b.runs / ("f" * 32)
            other.mkdir()
            (other / "manifest.json").write_text(json.dumps({"revision": {"commit": "b" * 40}}), encoding="utf-8")
            staged, commits, left_out = b.stage()
            b.out.mkdir()  # an existing empty folder is accepted
            self.assertEqual(sr.write_batch(b.out, staged, commits, "c0ffee"), 2)
            text = (b.out / "runs" / RUN / "traces.jsonl").read_text(encoding="utf-8")
            self.assertEqual(text, f'{{"t": "v3;test-only-p;9;{RUN};http GET http 127.0.0.1:8401 /a;<redacted:signature>", '
                                   f'"p": "<home>/x", "h": "<redacted>"}}\n')
            self.assertEqual((commits, left_out), ([COMMIT, "b" * 40], 1))
            batch = {"runs": 2, "run_commits": [COMMIT, "b" * 40], "scrubbed_by": "c0ffee"}
            self.assertEqual((b.out / "batch.json").read_text(encoding="utf-8"), json.dumps(batch, indent=2) + "\n")
            sums = (b.out / "SHA256SUMS").read_text(encoding="utf-8").splitlines()
            self.assertEqual([s.split("  ")[1] for s in sums], ["batch.json", f"runs/{RUN}/manifest.json",
                                                                 f"runs/{RUN}/traces.jsonl", f"runs/{'f' * 32}/manifest.json",
                                                                 "runs/labels.csv"])
            for line in sums:
                digest, rel = line.split("  ")
                self.assertEqual(hashlib.sha256((b.out / rel).read_bytes()).hexdigest(), digest)
            self.assertFalse((b.out / f"{RUN}.stderr.txt").exists())

    def test_the_label_file_is_redacted_and_staged_where_the_grader_looks(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            b = Batch(Path(d))
            (b.runs / "labels.csv").write_text("run_id,who\nr1,Zorblax\n", encoding="utf-8")
            staged, commits, _ = b.stage()
            sr.write_batch(b.out, staged, commits, "c0ffee")
            self.assertEqual((b.out / "runs" / "labels.csv").read_text(encoding="utf-8"), "run_id,who\nr1,<redacted>\n")

    def test_a_batch_with_no_label_file_is_staged_without_one(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            b = Batch(Path(d))
            (b.runs / "labels.csv").unlink()
            staged, commits, left_out = b.stage()
            self.assertEqual((sorted(staged), left_out), ([f"runs/{RUN}/manifest.json", f"runs/{RUN}/traces.jsonl"], 1))
            self.assertEqual(sr.write_batch(b.out, staged, commits, "c0ffee"), 1)

    def test_a_token_of_either_version_cut_short_is_redacted(self) -> None:
        start = f"v4;k;9;{RUN};http GET http 127.0.0.1:8401 /a;"
        for version, part in (("v4", "Ab-_" * 500), ("v4", "Q"), ("v3", "0123456789abcdef" * 3)):
            head = version + start[2:]
            with self.subTest(version=version, chars=len(part)), tempfile.TemporaryDirectory() as tmp:
                staged, _, _ = Batch(Path(tmp), f'{{"t": "{head}{part}"}}').stage()
                self.assertEqual(staged[f"runs/{RUN}/traces.jsonl"].decode(), f'{{"t": "{head}<redacted:signature>"}}')

    def test_a_run_of_forty_in_both_cases_stops_for_a_person(self) -> None:
        for text in ("Ab" * 20, "a-_B" * 10):
            with self.subTest(text=text), tempfile.TemporaryDirectory() as d:
                self.assertIn("a long loose run", refusal(Batch(Path(d), trace=text).stage))
        for text in ("Ab" * 19 + "c", "ab" * 20, "AB" * 20, "-" * 40, "a_1" * 20,
                     "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01",
                     "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"):
            with self.subTest(text=text), tempfile.TemporaryDirectory() as d:
                Batch(Path(d), trace=text).stage()

    def test_a_secret_that_redaction_would_take_is_still_refused(self) -> None:
        for before, shape in (("X-API-Key: ", "a long API key header"), ("Bearer ", "a long bearer token")):
            for start in (f"v3;k;9;r;{SIG}", "v4;k;9;r;Ab-_"):
                with self.subTest(before=before, start=start[:12]), tempfile.TemporaryDirectory() as d:
                    message = refusal(Batch(Path(d), trace=f"{start}{before}{'z' * 20}").stage)
                    self.assertIn(f"traces.jsonl:1: {shape}", message)

    def test_a_secret_written_with_escapes_is_refused(self) -> None:
        for text, shape in (
                ("v3;k;1;r;mcp+POST+https+h+/m+tools/call+a%2Bb%253Bc%3B" + SIG, "a gate token signature"),
                ("X-API-Key\\u003a " + "z" * 20, "a long API key header"),
                ("Bearer%20" + "z" * 20, "a long bearer token")):
            with self.subTest(text=text[:20]), tempfile.TemporaryDirectory() as d:
                self.assertIn(shape, refusal(Batch(Path(d), trace=text).stage))

    def test_a_secret_seen_only_before_decoding_is_refused(self) -> None:
        text = SIG + "%41"  # decoded, the run is 129 characters and no longer a signature's length
        with tempfile.TemporaryDirectory() as d:
            self.assertIn("a gate token signature", refusal(Batch(Path(d), trace=text).stage))

    def test_a_token_that_redaction_cannot_place_refuses_the_batch(self) -> None:
        for text in ("v4;k;1;r;grpc POST https h /p;Ab-_", "v4;k;1;r;Ab-_%2525252525252525252541"):
            with self.subTest(text=text), tempfile.TemporaryDirectory() as d:
                self.assertIn("a gate token signature", refusal(Batch(Path(d), trace=text).stage))

    def test_a_whole_signature_is_redacted_and_not_refused(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            staged = Batch(Path(d), trace="v4;k;9;r;" + "Az" * 2206).stage()[0]
        self.assertEqual(staged[f"runs/{RUN}/traces.jsonl"].decode(), "v4;k;9;r;<redacted:signature>")

    def test_a_hidden_token_whose_call_holds_an_escape_is_not_refused(self) -> None:
        for call in ("http GET https h /a%20b;", "http GET https h /caf%C3%A9;",
                     "mcp POST https h /m tools/call get%20doc;", "mcp POST https h /m tools/call get%3Bdoc;"):
            for head, sig in ((f"v3;k;9;r;{call}", SIG), (f"v4;k;9;r;{call}", "Ab-_" * 1103)):
                with self.subTest(head=head), tempfile.TemporaryDirectory() as d:
                    staged, _, _ = Batch(Path(d), trace=head + sig).stage()
                    self.assertEqual(staged[f"runs/{RUN}/traces.jsonl"].decode(), head + "<redacted:signature>")

    def test_a_hidden_token_whose_path_looks_like_a_home_folder_is_not_refused(self) -> None:
        for path in ("/home/42", "/Users/42", "/home/42/x"):
            for head, sig in ((f"v3;k;9;r;http GET https h {path};", SIG), (f"v4;k;9;r;http GET https h {path};", "Ab-_")):
                with self.subTest(head=head), tempfile.TemporaryDirectory() as d:
                    staged, _, _ = Batch(Path(d), trace=head + sig).stage()
                    out = staged[f"runs/{RUN}/traces.jsonl"].decode()
                    self.assertTrue(out.startswith(head.split("/")[0] + "<home>"))
                    self.assertNotIn(sig, out)

    def test_a_token_in_a_url_is_redacted(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            staged = Batch(Path(d), trace="/x?t=v4%3Bk%3B1%3Br%3BAb-_").stage()[0]
        self.assertEqual(staged[f"runs/{RUN}/traces.jsonl"].decode(), "/x?t=v4%3Bk%3B1%3Br%3B<redacted:signature>")

    def test_a_token_in_a_file_name_or_the_commit_refuses_the_batch(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            b = Batch(Path(d))
            (b.run / "v4;k;9;r;Q.txt").write_text("", encoding="utf-8")
            self.assertIn("file name: a gate token signature", refusal(b.stage))
        with tempfile.TemporaryDirectory() as d:  # only the decoded value shows this one
            b = Batch(Path(d))
            text = '{"revision": {"commit": "B\\u0065arer %s"}}' % ("z" * 20)
            (b.run / "manifest.json").write_text(text, encoding="utf-8")
            self.assertIn("revision.commit: a long bearer token", refusal(b.stage))

    def test_an_escaped_token_in_the_commit_does_not_reach_the_batch_file(self) -> None:
        escaped = "v4\\u003bk\\u003b9\\u003br\\u003bAb-_"
        with tempfile.TemporaryDirectory() as d:
            commits = Batch(Path(d), manifest={"revision": {"commit": escaped}}).stage()[1]
        self.assertNotIn("Ab-_", commits[0])

    def test_two_tokens_on_one_line_are_both_redacted(self) -> None:
        token = f"v3;caveat one;9;{RUN};{SIG}"
        with tempfile.TemporaryDirectory() as d:
            staged = Batch(Path(d), trace=f'{{"a": "{token}", "b": "{token}"}}').stage()[0]
        redacted = f"v3;caveat one;9;{RUN};<redacted:signature>"
        self.assertEqual(staged[f"runs/{RUN}/traces.jsonl"].decode(), f'{{"a": "{redacted}", "b": "{redacted}"}}')

    def test_main_stages_or_refuses(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            b = Batch(Path(d))
            out, err = io.StringIO(), io.StringIO()
            with mock.patch.object(sr, "head_commit", return_value="c0ffee"):
                with contextlib.redirect_stdout(out):
                    self.assertEqual(sr.main([str(b.runs), str(b.out), "--redact", str(b.redact)]), 0)
                with contextlib.redirect_stderr(err):
                    self.assertEqual(sr.main([str(b.runs), str(b.out), "--redact", str(b.redact)]), 2)
            self.assertEqual(out.getvalue(), "staged 3 files from 1 runs; left out 1 files beside the run folders\n")
            self.assertEqual(err.getvalue(), "refused: output is not a new or empty folder: out\n")

    def test_head_commit_marks_a_dirty_tree_and_refuses_without_git(self) -> None:
        def git(status: str):
            return lambda args, **_: mock.Mock(stdout=f"{COMMIT}\n" if "rev-parse" in args else status)
        for status, expected in (("", COMMIT), (" M x.py\n", f"{COMMIT}-dirty"), ("  \n", COMMIT)):
            with mock.patch.object(sr.subprocess, "run", side_effect=git(status)) as run:
                self.assertEqual(sr.head_commit(), expected)
            git_c = ["git", "-C", str(sr.ROOT)]
            self.assertEqual([c.args[0] for c in run.call_args_list],
                             [[*git_c, "rev-parse", "HEAD"], [*git_c, "status", "--porcelain"]])
            for c in run.call_args_list:
                self.assertEqual(c.kwargs, {"capture_output": True, "text": True, "check": True})
        for error in (OSError(), sr.subprocess.CalledProcessError(128, "git")):
            with mock.patch.object(sr.subprocess, "run", side_effect=error):
                self.assertEqual(refusal(sr.head_commit), "cannot read this repo's commit with git")


    def test_integration_the_script_runs_from_the_command_line(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            b = Batch(Path(d))
            done = subprocess.run([sys.executable, str(Path(sr.__file__)), str(b.runs / "none"), str(b.out),
                                   "--redact", str(b.redact)], capture_output=True, text=True)
            self.assertEqual((done.returncode, done.stderr), (2, "refused: no runs folder: none\n"))


class Refusals(unittest.TestCase):
    def test_a_symlinked_file_or_run_folder_is_refused(self) -> None:
        for name, make, expected in (
                ("link", lambda b, p: os.symlink(b.run / "traces.jsonl", p), f"not a file: runs/{RUN}/link"),
                ("dir", lambda b, p: os.symlink(b.run, p, target_is_directory=True),
                 "a symlink, not a run folder: runs/dir")):
            with tempfile.TemporaryDirectory() as d:
                b = Batch(Path(d))
                where = b.run / name if name == "link" else b.runs / name
                try:
                    make(b, where)
                except OSError:
                    self.skipTest("this host cannot create symlinks")
                self.assertEqual(refusal(b.stage), expected)

    def test_an_output_path_that_is_a_file_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            b = Batch(Path(d))
            b.out.write_text("", encoding="utf-8")
            err = io.StringIO()
            with mock.patch.object(sr, "head_commit", return_value="c0ffee"), contextlib.redirect_stderr(err):
                self.assertEqual(sr.main([str(b.runs), str(b.out), "--redact", str(b.redact)]), 2)
            self.assertEqual(err.getvalue(), "refused: output is not a new or empty folder: out" + chr(10))

    def test_each_malformed_input_is_a_named_refusal(self) -> None:
        cases = (
            (lambda b: (b.run / "manifest.json").unlink(), f"no manifest.json or no revision.commit in {RUN}"),
            (lambda b: (b.run / "manifest.json").write_text("{}"), f"no manifest.json or no revision.commit in {RUN}"),
            (lambda b: (b.run / "manifest.json").write_text("[1]"),
             f"manifest.json is not a JSON object with a revision in {RUN}"),
            (lambda b: (b.run / "manifest.json").write_text("{"),
             f"manifest.json is not a JSON object with a revision in {RUN}"),
            (lambda b: (b.run / "manifest.json").write_text('{"revision": {"commit": 1}}'),
             f"revision.commit is not text in {RUN}"),
            (lambda b: (b.run / "x.bin").write_bytes(b"\xff"), f"not UTF-8 text: runs/{RUN}/x.bin"),
            (lambda b: (b.run / "sub").mkdir(), f"not a file: runs/{RUN}/sub"),
            (lambda b: (b.run / "manifest.json").unlink() or (b.run / "traces.jsonl").unlink() or b.run.rmdir(),
             "no run folders in runs"),
            (lambda b: b.redact.write_text("# only\n"), "no names in redact file: r.txt"),
        )
        for change, expected in cases:
            with tempfile.TemporaryDirectory() as d:
                b = Batch(Path(d))
                change(b)
                self.assertEqual(refusal(b.stage), expected)

    def test_a_missing_runs_folder_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            b = Batch(Path(d))
            self.assertEqual(refusal(lambda: sr.scrub_batch(b.runs / "none", b.redact, None)), "no runs folder: none")


if __name__ == "__main__":
    unittest.main()
