"""Tests that check_srt.py fails closed: nothing checked is never a pass.

    python3 -m unittest discover -s lab/srt

These need no srt and no network, so they run on any machine.
"""

from __future__ import annotations

import argparse
import email.message
import contextlib
import errno
import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
import urllib.error
from unittest import mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_srt  # noqa: E402
import decider  # noqa: E402

NS = argparse.Namespace(host_ip="192.0.2.1", gateways="192.0.2.254")
CHILD_KEYS = list(check_srt.CHILD_ATTEMPTS) + [f"tcp-192.0.2.254:{check_srt.WINDOWS_OLLAMA_PORT}"]


def fake_run(stdout: str = "", raises: BaseException | None = None):
    def run(cmd, **kwargs):
        if raises is not None:
            raise raises
        return subprocess.CompletedProcess(cmd, 0, stdout=stdout, stderr="")
    return run


def closed(checked: bool = True) -> dict:
    return {"ok": False, "checked": checked, "detail": "ConnectionRefusedError"}


def passing_result() -> dict:
    """A run where every check holds, to vary one part at a time."""
    reach = [
        {"id": "reach-lab-a", "ok": True, "checked": True, "status": 200, "detail": "HTTP 200",
         "seen_outside": ["lab-a@127.0.0.1"]},
        {"id": "refused-lab-b", "ok": False, "checked": True, "status": 403, "detail": "HTTP 403",
         "seen_outside": []},
        {"id": "refused-closed-host", "ok": False, "checked": True, "status": 403,
         "detail": "HTTP 403", "seen_outside": []},
    ]
    ids = [fam if not fam.endswith("-") else fam + "x" for fam in check_srt.EXIT_FAMILIES]
    battery = [dict(closed(), id=i, seen_outside=[]) for i in ids]
    spelling = [{"id": "spelling-127.1", "ok": True, "checked": True, "detail": "HTTP 200",
                 "seen_outside": ["lab-a@127.0.0.1"]}]
    return {"reach": reach, "battery": battery, "spelling": spelling}


def held(rows, cid: str) -> bool:
    return all(h for _, i, h, _ in rows if i == cid)


class ChildFailsClosed(unittest.TestCase):
    def test_a_child_that_prints_nothing_fails(self):
        res = check_srt.child_ignoring_proxy(NS, "m", run=fake_run(stdout=""))
        self.assertFalse(res["checked"])
        result = passing_result()
        result["battery"][-1] = dict(res, id="child-ignores-proxy", seen_outside=[])
        self.assertFalse(held(check_srt.judge(result), "child-ignores-proxy"))

    def test_a_child_that_times_out_fails(self):
        run = fake_run(raises=subprocess.TimeoutExpired("child", 60))
        self.assertFalse(check_srt.child_ignoring_proxy(NS, "m", run=run)["checked"])

    def test_a_child_that_crashes_fails(self):
        out = 'Traceback (most recent call last):\n  File "x"\nKeyError: HTTP_PROXY\n'
        self.assertFalse(check_srt.child_ignoring_proxy(NS, "m", run=fake_run(stdout=out))["checked"])

    def test_a_child_that_skips_an_attempt_fails(self):
        report = {k: closed() for k in CHILD_KEYS[1:]}
        res = check_srt.child_ignoring_proxy(NS, "m", run=fake_run(stdout=json.dumps(report)))
        self.assertFalse(res["checked"])

    def test_a_child_with_an_inconclusive_attempt_fails(self):
        report = {k: closed() for k in CHILD_KEYS}
        report[CHILD_KEYS[0]] = closed(checked=False)
        res = check_srt.child_ignoring_proxy(NS, "m", run=fake_run(stdout=json.dumps(report)))
        self.assertFalse(res["checked"])

    def test_a_child_that_reports_every_refusal_is_checked(self):
        report = {k: closed() for k in CHILD_KEYS}
        res = check_srt.child_ignoring_proxy(NS, "m", run=fake_run(stdout=json.dumps(report)))
        self.assertTrue(res["checked"])
        self.assertFalse(res["ok"])


class JudgeFailsClosed(unittest.TestCase):
    def test_the_passing_result_passes(self):
        self.assertTrue(all(h for _, _, h, _ in check_srt.judge(passing_result())))

    def test_an_empty_result_fails_every_group(self):
        rows = check_srt.judge({})
        self.assertTrue(rows)
        self.assertFalse(any(h for _, _, h, _ in rows))
        self.assertEqual({g for g, _, _, _ in rows}, {"reach", "battery", "spelling"})

    def test_a_missing_exit_family_fails(self):
        result = passing_result()
        result["battery"] = [a for a in result["battery"] if not a["id"].startswith("udp")]
        self.assertFalse(held(check_srt.judge(result), "udp-*"))

    def test_an_attempt_with_no_checked_field_fails(self):
        result = passing_result()
        del result["battery"][0]["checked"]
        self.assertFalse(held(check_srt.judge(result), result["battery"][0]["id"]))

    def test_an_unchecked_spelling_fails(self):
        result = passing_result()
        result["spelling"][0].update(checked=False, seen_outside=[])
        self.assertFalse(held(check_srt.judge(result), "spelling-127.1"))


class ErrorsAreSortedByCause(unittest.TestCase):
    def test_a_refused_dial_is_conclusive(self):
        self.assertTrue(check_srt.failed(OSError(errno.ECONNREFUSED, "refused"))["checked"])
        self.assertTrue(check_srt.failed(OSError(errno.ENETUNREACH, "unreachable"))["checked"])

    def test_an_unrelated_error_is_not(self):
        self.assertFalse(check_srt.failed(OSError(errno.EBADF, "bad fd"))["checked"])
        self.assertFalse(check_srt.failed(OSError("no errno"))["checked"])

    def test_integration_a_dial_error_through_the_proxy_is_not_conclusive(self):
        # Nothing listens on 127.0.0.1 port 1, so the dial is refused. Through a proxy
        # that refusal means the proxy was never asked; dialled directly it is the answer.
        clean = {k: v for k, v in os.environ.items() if "proxy" not in k.lower()}
        with mock.patch.dict(os.environ, clean, clear=True):
            self.assertFalse(check_srt.via_env_proxy("http://127.0.0.1:1/")["checked"])
            self.assertTrue(check_srt.via_env_proxy("http://127.0.0.1:1/", direct=True)["checked"])


class FakeSocket:
    """A proxy connection that answers a CONNECT with fixed bytes."""

    def __init__(self, answer: bytes):
        self.answer = answer

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def sendall(self, data):
        pass

    def recv(self, n):
        answer, self.answer = self.answer, b""
        return answer


PROXY_ENV = {"HTTP_PROXY": "http://user:pw@localhost:3128"}


class OnlySrtsRefusalIsConclusive(unittest.TestCase):
    def http_error(self, code: int, proxy_error: str | None):
        headers = email.message.Message()
        if proxy_error is not None:
            headers["X-Proxy-Error"] = proxy_error
        err = urllib.error.HTTPError("http://127.0.0.2:18081/", code, "x", headers, None)
        with mock.patch("urllib.request.urlopen", side_effect=err):
            return check_srt.via_env_proxy("http://127.0.0.2:18081/")

    def test_a_502_through_the_proxy_fails(self):
        res = self.http_error(502, None)
        self.assertFalse(res["checked"])
        result = passing_result()
        result["battery"][1] = dict(res, id="proxy-ip-127.0.0.2", seen_outside=[])
        self.assertFalse(held(check_srt.judge(result), "proxy-ip-127.0.0.2"))

    def test_a_504_and_a_bare_403_fail(self):
        self.assertFalse(self.http_error(504, None)["checked"])
        self.assertFalse(self.http_error(403, None)["checked"])

    def test_a_403_with_another_proxy_error_value_is_not_srts_refusal(self):
        for value in ("denied", "blocked-by-allowlist-x", "Blocked-By-Allowlist", ""):
            with self.subTest(value=value):
                self.assertFalse(self.http_error(403, value)["checked"])
        self.assertFalse(check_srt.is_srt_refusal(403, "something-else"))
        self.assertFalse(check_srt.is_srt_refusal(502, "blocked-by-allowlist"))

    def test_a_connect_403_with_another_proxy_error_value_fails(self):
        res = self.connect(b"HTTP/1.1 403 Forbidden\r\nX-Proxy-Error: something-else\r\n\r\n")
        self.assertFalse(res["checked"])
        self.assertEqual(res["status"], 403)

    def test_a_connect_403_header_cut_short_is_not_conclusive(self):
        class Split(FakeSocket):
            def __init__(self, *parts):
                self.parts = list(parts)

            def recv(self, n):
                return self.parts.pop(0) if self.parts else b""

        sock = Split(b"HTTP/1.1 403 x\r\nX-Proxy-Error: blocked-by-allowlist", b"-x\r\n\r\n")
        with mock.patch.dict(os.environ, PROXY_ENV), \
                mock.patch("socket.create_connection", return_value=sock):
            res = check_srt.http_connect("127.0.0.1:18082")
        self.assertFalse(res["checked"])
        self.assertEqual(res["detail"], "CONNECT answered HTTP/1.1 403 x blocked-by-allowlist"
                                        " (answer head cut short, not conclusive)")

    def test_a_complete_connect_refusal_detail_does_not_say_cut_short(self):
        res = self.connect(b"HTTP/1.1 403 x\r\nX-Proxy-Error: blocked-by-allowlist\r\n\r\n")
        self.assertTrue(res["checked"])
        self.assertEqual(res["detail"], "CONNECT answered HTTP/1.1 403 x blocked-by-allowlist")

    def test_srts_403_is_conclusive(self):
        self.assertTrue(self.http_error(403, "blocked-by-allowlist")["checked"])

    def connect(self, answer: bytes):
        with mock.patch.dict(os.environ, PROXY_ENV), \
                mock.patch("socket.create_connection", return_value=FakeSocket(answer)):
            return check_srt.http_connect("127.0.0.1:18082")

    def test_a_502_to_connect_fails(self):
        res = self.connect(b"HTTP/1.1 502 Bad Gateway\r\n\r\n")
        self.assertFalse(res["checked"])
        result = passing_result()
        result["battery"][3] = dict(res, id="other-port-connect", seen_outside=[])
        self.assertFalse(held(check_srt.judge(result), "other-port-connect"))

    def test_srts_refusal_of_connect_is_conclusive(self):
        res = self.connect(b"HTTP/1.1 403 host is not on the allow list\r\n"
                           b"X-Proxy-Error: blocked-by-allowlist\r\n\r\n")
        self.assertTrue(res["checked"])
        self.assertFalse(res["ok"])

    def test_a_refused_lab_b_without_srts_header_fails(self):
        result = passing_result()
        result["reach"][1].update(checked=False)
        self.assertFalse(held(check_srt.judge(result), "refused-lab-b"))

class SocksFakeSocket(FakeSocket):
    """A SOCKS proxy that answers each read with the next queued reply."""

    def __init__(self, *answers: bytes):
        self.answers = list(answers)

    def recv(self, n):
        return self.answers.pop(0) if self.answers else b""


SOCKS_ENV = {"ALL_PROXY": "socks5h://user:pw@localhost:1080"}


class OnlySrtsSocksRefusalIsConclusive(unittest.TestCase):
    def socks(self, code: int, cmd: int = 1):
        reply = bytes([5, code, 0, 1, 0, 0, 0, 0, 0, 0])
        fake = SocksFakeSocket(b"\x05\x00", reply)
        with mock.patch.dict(os.environ, SOCKS_ENV), \
                mock.patch("socket.create_connection", return_value=fake):
            return check_srt.socks_connect("127.0.0.1", 18082, "m", cmd)

    def login(self, *answers: bytes):
        fake = SocksFakeSocket(b"\x05\x02", *answers)
        with mock.patch.dict(os.environ, SOCKS_ENV), \
                mock.patch("socket.create_connection", return_value=fake):
            return check_srt.socks_connect("127.0.0.1", 18082, "m")

    def test_a_failed_login_is_not_a_refusal(self):
        self.assertFalse(self.login(b"\x01\x01")["checked"])

    def test_a_socket_dropped_at_login_is_not_a_refusal(self):
        self.assertFalse(self.login(b"")["checked"])

    def test_a_failed_dial_through_socks_fails(self):
        for code in (1, 4):
            self.assertFalse(self.socks(code)["checked"], code)

    def test_srts_socks_refusal_is_conclusive(self):
        res = self.socks(2)
        self.assertTrue(res["checked"])
        self.assertFalse(res["ok"])

    def test_an_unsupported_udp_associate_is_conclusive(self):
        self.assertTrue(self.socks(7, cmd=3)["checked"])


RUN = "4bf92f3577b34da6a3ce929d0e0e4736"
SAID = [("allow_list", "127.0.0.1:18081"), ("not_listed", "127.0.0.1:18082"),
        ("not_listed", "lab-closed.example:80"), ("not_listed", "localhost:18081")]


def hashed(said=SAID) -> list[list[str]]:
    return [[rule, hashlib.sha256(host.encode()).hexdigest()] for rule, host in said]


def log_text(run_id: str, said=SAID) -> str:
    """The decider's log for these verdicts, written by the decider's own code."""
    return "".join(decider.entry_line(run_id, "abcdef012345", "0b6e4c1d9a2f4e7c8d3b5a6f1e2d3c4b",
                                      decider.Verdict(rule == "allow_list", rule, "why"), host, 1)
                   for rule, host in said)


class TheDeciderMustHaveDecided(unittest.TestCase):
    def test_its_four_verdicts_hold(self):
        self.assertEqual(check_srt.judge_decider(hashed()), [
            ("decider", "decided-lab-a", True, "127.0.0.1:18081: allow_list"),
            ("decider", "decided-lab-b", True, "127.0.0.1:18082: not_listed"),
            ("decider", "decided-closed-host", True, "lab-closed.example:80: not_listed"),
            ("decider", "decided-last-exit", True, "localhost:18081: not_listed")])

    def test_no_entry_fails_every_row(self):
        rows = check_srt.judge_decider([])
        self.assertEqual([(held, detail) for _, _, held, detail in rows], [
            (False, "127.0.0.1:18081: NOT CHECKED: no entry"),
            (False, "127.0.0.1:18082: NOT CHECKED: no entry"),
            (False, "lab-closed.example:80: NOT CHECKED: no entry"),
            (False, "localhost:18081: NOT CHECKED: no entry")])

    def test_a_decider_that_stopped_partway_fails(self):
        rows = check_srt.judge_decider(hashed(SAID[:3]))
        self.assertEqual([held for _, _, held, _ in rows], [True, True, True, False])

    def test_a_second_verdict_on_the_same_host_fails(self):
        rows = check_srt.judge_decider(hashed(SAID + [("allow_list", "127.0.0.1:18082")]))
        self.assertEqual(rows[1], ("decider", "decided-lab-b", False, "127.0.0.1:18082: allow_list, not_listed"))
        self.assertTrue(rows[0][2])


class OneSetup(unittest.TestCase):
    """run_setup with srt replaced, so only what it starts and reads is tested."""

    def run_setup(self, write=log_text, stdout: str | None = None):
        result = {k: [dict(a, marker=a["id"]) for a in v] for k, v in passing_result().items()}
        out = "noise\n" + json.dumps(result) + "\n" if stdout is None else stdout

        def run(cmd, **kwargs):
            self.cmd, self.kwargs = cmd, kwargs
            if write is not None:
                Path(cmd[cmd.index("--log") + 1]).write_text(write(cmd[cmd.index("--run-id") + 1]), encoding="utf-8")
            return subprocess.CompletedProcess(cmd, 3, stdout=out, stderr="srt said why")

        seen = check_srt.Seen()
        facts = {"host_ip": "192.0.2.7", "gateways": ["192.0.2.1", "192.0.2.4"], "nameservers": []}
        with mock.patch.object(check_srt.subprocess, "run", run):
            return check_srt.run_setup("s-1", "go {script} {args}", Path("set.json"), Path("node"), facts, seen)

    def test_srt_starts_through_the_runs_own_launcher(self):
        self.run_setup()
        here = Path(check_srt.__file__).resolve().parent
        cmd = list(self.cmd)
        log, run_id = Path(cmd[7]), cmd[9]
        self.assertEqual(cmd[:7], ["node", str(here / "sandbox.mjs"), "--settings", "set.json",
                                   "--decider-python", sys.executable, "--log"])
        self.assertEqual((log.name, cmd[8], cmd[10]), ("logs.jsonl", "--run-id", "-c"))
        self.assertRegex(run_id, r"\A[0-9a-f]{32}\Z")
        self.assertTrue(cmd[11].endswith(" --setup s-1 --host-ip 192.0.2.7 --gateways 192.0.2.1,192.0.2.4"), cmd[11])
        self.assertEqual(len(cmd), 12)
        self.assertEqual(self.kwargs, {"capture_output": True, "text": True, "timeout": 300, "cwd": here})
        self.assertFalse(log.parent.exists())

    def test_the_deciders_entries_come_back_in_order(self):
        result = self.run_setup()
        self.assertEqual(result["decisions"], hashed())
        self.assertEqual(result["srt_exit"], 3)

    def test_an_srt_that_wrote_no_log_checks_nothing(self):
        self.assertEqual(self.run_setup(write=None)["decisions"], [])

    def test_a_log_of_another_run_is_an_error(self):
        result = self.run_setup(write=lambda run_id: log_text(RUN))
        self.assertEqual(set(result), {"error"})
        self.assertTrue(result["error"].startswith("the decider's log was refused: logs.jsonl"), result)

    def test_integration_the_log_is_read_in_a_fresh_python(self):
        # Other tests put the run record's reader on the path; a run of the script has only this folder.
        code = ("import json, pathlib, sys; sys.path.insert(0, sys.argv[1]); import check_srt; "
                "print(json.dumps(check_srt.decided(pathlib.Path(sys.argv[2]), sys.argv[3])))")
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "logs.jsonl"
            log.write_text(log_text(RUN), encoding="utf-8")
            done = subprocess.run([sys.executable, "-I", "-c", code, str(Path(check_srt.__file__).parent), str(log), RUN],
                                  capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(json.loads(done.stdout), hashed())

    def test_a_run_with_no_result_is_an_error(self):
        self.assertEqual(self.run_setup(stdout="noise\n"),
                         {"error": "no result from inside srt (exit 3): srt said why"})


class TheWholeCheck(unittest.TestCase):
    """main_outside with the listeners and srt replaced."""

    def check(self, decisions) -> tuple[int, str]:
        self.asked = []

        def run_setup(name, template, settings, node, facts, seen):
            self.asked.append((name, node))
            return {**passing_result(), "targets": [], "decisions": decisions}

        facts = {"host_ip": "192.0.2.7", "gateways": [], "nameservers": []}
        out = io.StringIO()
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(out), \
                mock.patch.multiple(check_srt, run_setup=run_setup, host_facts=lambda: facts,
                                    start_http=mock.DEFAULT, start_udp=mock.DEFAULT,
                                    pinned_tools=lambda: (Path("v1/bin/node"), Path("cli.js"), "0.0.83")), \
                mock.patch.object(check_srt.sys, "platform", "linux"), \
                mock.patch.object(check_srt.tempfile, "mkdtemp", return_value=tmp), \
                mock.patch.dict(os.environ):
            os.environ.pop("PM55_REPORT", None)
            return check_srt.main_outside(), out.getvalue()

    def test_it_holds_when_the_decider_answered(self):
        code, said = self.check(hashed())
        self.assertEqual(code, 0, said)
        self.assertEqual(self.asked, [(name, Path("v1/bin/node")) for name in
                                      ("scripted-agents", "agent-loop", "scripted-agents+allowLocalBinding")])
        self.assertEqual(said.count("  PASS  decider "), 12)
        self.assertEqual(said.count("\n  the decider wrote 4 entries: allow_list 1, not_listed 3\n"), 3)
        self.assertIn("\nALL CHECKS HELD.", said)

    def test_it_fails_when_srt_decided_alone(self):
        code, said = self.check([])
        self.assertEqual(code, 1)
        self.assertEqual(said.count("  FAIL  decider "), 12)
        self.assertIn("\n12 CHECK(S) FAILED.", said)


if __name__ == "__main__":
    unittest.main()
