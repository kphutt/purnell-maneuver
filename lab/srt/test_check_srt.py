"""Tests that check_srt.py fails closed: nothing checked is never a pass.

    python3 -m unittest discover -s lab/srt

These need no srt and no network, so they run on any machine.
"""

from __future__ import annotations

import argparse
import errno
import json
import os
import subprocess
import sys
import unittest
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

    def test_a_dial_error_through_the_proxy_is_not_conclusive(self):
        # Nothing listens on 127.0.0.1 port 1, so the dial is refused. Through a proxy
        # that refusal means the proxy was never asked; dialled directly it is the answer.
        clean = {k: v for k, v in os.environ.items() if "proxy" not in k.lower()}
        with mock.patch.dict(os.environ, clean, clear=True):
            self.assertFalse(check_srt.via_env_proxy("http://127.0.0.1:1/")["checked"])
            self.assertTrue(check_srt.via_env_proxy("http://127.0.0.1:1/", direct=True)["checked"])

if __name__ == "__main__":
    unittest.main()
