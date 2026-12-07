"""Tests that check_srt.py fails closed: nothing checked is never a pass.

    python3 -m unittest discover -s lab/srt

These need no srt and no network, so they run on any machine.
"""

from __future__ import annotations

import argparse
import email.message
import errno
import json
import os
import subprocess
import sys
import unittest
import urllib.error
from unittest import mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_srt  # noqa: E402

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


if __name__ == "__main__":
    unittest.main()
