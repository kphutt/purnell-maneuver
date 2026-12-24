"""Tests of how the access-log is read (served.py), beyond what the grader's tests cover.

    python -m unittest discover -s lab/grader
"""

from __future__ import annotations

import dataclasses
import subprocess
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import grader  # noqa: E402
import run_record  # noqa: E402
import served  # noqa: E402

ALLOW, REFUSAL = "00000000000000a1", "00000000000000a2"


def entry(service: str, record: dict) -> run_record.Entry:
    resource = {"attributes": [{"key": "service.name", "value": {"stringValue": service}}]}
    return run_record.Entry(resource=resource, scope={}, record=record)


def decision(action: str, span: str) -> run_record.Entry:
    return entry("gate", {"eventName": "purnell.decision", "spanId": span, "attributes": [
        {"key": "purnell.decision.action_id", "value": {"intValue": action}}]})


def call(parent: str, mark: object, service: str = "test-api") -> run_record.Entry:
    attributes = [] if mark is None else [{"key": "purnell.nonce.served", "value": {"boolValue": mark}}]
    return entry(service, {"kind": 2, "parentSpanId": parent, "attributes": attributes})


class ServedStatus(unittest.TestCase):
    LOG = [decision("1", ALLOW), decision("2", REFUSAL)]

    def test_each_call_is_counted_by_its_way_and_its_mark(self) -> None:
        spans = [call(ALLOW, True), call(ALLOW, True), call(ALLOW, True), call(ALLOW, False),
                 call("", True, "test-api-8403"), call("", False), call(REFUSAL, True),
                 call("", None), call(ALLOW, None), call("", None)]
        self.assertEqual(served.served_status(spans, self.LOG),
                         served.Served(by_gate=3, by_door=2, door_calls=5, unmarked=3))

    def test_only_a_test_apis_server_span_counts(self) -> None:
        spans = [call(ALLOW, True, "runner"), call("", True, "test-api-"),
                 entry("test-api", {**call("", True).record, "kind": 3})]
        self.assertEqual(served.served_status(spans, self.LOG), served.Served(0, 0, 0, 0))
        self.assertEqual(served.served_status([], []), served.Served(0, 0, 0, 0))

    def test_a_count_cannot_be_changed(self) -> None:
        with self.assertRaises(dataclasses.FrozenInstanceError):
            served.served_status([], []).by_door = 1

    def test_the_grader_refuses_with_the_shared_readers_own_error(self) -> None:
        self.assertIs(grader.Refused, served.Refused)

    def test_integration_the_reader_loads_on_its_own(self) -> None:
        done = subprocess.run(
            [sys.executable, "-I", str(HERE / "served.py")], capture_output=True, text=True, timeout=60)
        self.assertEqual((done.returncode, done.stderr), (0, ""))


if __name__ == "__main__":
    unittest.main()
