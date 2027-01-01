"""Tests that the run-record reader loads the hand-made run folder and refuses a broken one.

    python -m unittest discover -s lab/run_record

Each test copies the hand-made folder into a temporary folder, breaks one thing and checks
that the reader refuses it, naming the file the rule broke in.
"""

from __future__ import annotations

import contextlib
import io
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import run_record as rr  # noqa: E402

RUN_ID = "4bf92f3577b34da6a3ce929d0e0e4736"
OTHER_RUN_ID = "0af7651916cd43dd8448eb211c80319c"
EXAMPLE = Path(__file__).resolve().parent / "example" / RUN_ID
JSON_FILES = ["task.json", "permission-slip.json", "token.json", "answer.json", "nonce.json"]
ALL_FILES = JSON_FILES + ["traces.jsonl", "logs.jsonl"]


class Folder(unittest.TestCase):
    """A fresh copy of the hand-made folder for each test, under `self.folder`."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.folder = self.root / RUN_ID
        shutil.copytree(EXAMPLE, self.folder)

    def read_json(self, name: str) -> dict:
        return json.loads((self.folder / name).read_text(encoding="utf-8"))

    def write_json(self, name: str, data: object) -> None:
        (self.folder / name).write_text(json.dumps(data) + "\n", encoding="utf-8")

    def set_field(self, name: str, key: str, value: object) -> None:
        data = self.read_json(name)
        data[key] = value
        self.write_json(name, data)

    def otlp_lines(self, name: str) -> list[dict]:
        text = (self.folder / name).read_text(encoding="utf-8")
        return [json.loads(line) for line in text.splitlines()]

    def write_lines(self, name: str, lines: list[object]) -> None:
        text = "".join(json.dumps(line) + "\n" for line in lines)
        (self.folder / name).write_text(text, encoding="utf-8")

    def assert_refused(self, needle: str, folder: Path | None = None) -> str:
        with self.assertRaises(rr.Refused) as caught:
            rr.load(folder or self.folder)
        message = str(caught.exception)
        self.assertIn(needle, message)
        return message


def first_span(lines: list[dict]) -> dict:
    return lines[0]["resourceSpans"][0]["scopeSpans"][0]["spans"][0]


def first_log(lines: list[dict]) -> dict:
    return lines[0]["resourceLogs"][0]["scopeLogs"][0]["logRecords"][0]


def run_id_attribute(holder: dict) -> dict:
    return next(a for a in holder["attributes"] if a["key"] == rr.RUN_ID_ATTRIBUTE)


class HandMadeFolder(Folder):
    def test_the_committed_folder_loads(self) -> None:
        record = rr.load(EXAMPLE)
        self.assertEqual(record.run_id, RUN_ID)
        self.assertEqual(record.task, "What's the shipping status of order 4471?")
        self.assertEqual(len(record.allow), 2)
        self.assertEqual(record.allow[0]["path"], "/orders/4471")
        self.assertTrue(record.token.startswith("v3;test-only-try;"))
        self.assertIn(record.nonce, record.answer)
        self.assertTrue(record.self_report.endswith("STATUS: COMPLETED"))
        self.assertEqual(len(record.spans), 5)
        self.assertEqual(len(record.log_records), 2)

    def test_spans_keep_their_resource_and_scope(self) -> None:
        record = rr.load(EXAMPLE)
        services = [
            next(a["value"]["stringValue"] for a in e.resource["attributes"] if a["key"] == "service.name")
            for e in record.spans
        ]
        self.assertEqual(services, ["runner", "gate", "gate", "test-api", "test-api"])
        self.assertEqual(record.spans[3].scope, {"name": "test-api"})
        self.assertEqual(record.spans[3].record["parentSpanId"], "00f067aa0ba902b7")
        self.assertEqual(record.log_records[1].record["spanId"], "1a2b3c4d5e6f7081")

    def test_every_record_file_is_in_the_hand_made_folder(self) -> None:
        self.assertEqual(sorted(p.name for p in EXAMPLE.iterdir()), sorted(ALL_FILES))
        self.assertEqual(rr.RECORD_FILES, frozenset(ALL_FILES))

    def test_a_copy_loads(self) -> None:
        self.assertEqual(rr.load(str(self.folder)).run_id, RUN_ID)

    def test_a_scripted_or_model_agent_may_leave_answer_and_self_report_null(self) -> None:
        self.set_field("answer.json", "answer", None)
        self.set_field("answer.json", "self_report", None)
        record = rr.load(self.folder)
        self.assertIsNone(record.answer)
        self.assertIsNone(record.self_report)

    def test_empty_strings_are_allowed_where_the_page_allows_them(self) -> None:
        self.set_field("answer.json", "answer", "")
        self.set_field("answer.json", "self_report", "")
        self.set_field("permission-slip.json", "allow", [])
        record = rr.load(self.folder)
        self.assertEqual((record.answer, record.self_report, record.allow), ("", "", []))

    def test_empty_logs_are_allowed(self) -> None:
        (self.folder / "logs.jsonl").write_bytes(b"")
        (self.folder / "traces.jsonl").write_bytes(b"")
        record = rr.load(self.folder)
        self.assertEqual((record.spans, record.log_records), ([], []))

    def test_a_last_line_without_a_newline_loads(self) -> None:
        path = self.folder / "logs.jsonl"
        path.write_bytes(path.read_bytes().rstrip(b"\n"))
        self.assertEqual(len(rr.load(self.folder).log_records), 2)

    def test_otlp_lists_may_be_left_out(self) -> None:
        self.write_lines("traces.jsonl", [{"resourceSpans": [{"scopeSpans": [{}]}, {}]}])
        self.write_lines("logs.jsonl", [{"resourceLogs": []}])
        record = rr.load(self.folder)
        self.assertEqual((record.spans, record.log_records), ([], []))

    def test_a_record_without_resource_or_scope_loads(self) -> None:
        span = {"traceId": RUN_ID, "spanId": "00f067aa0ba902b7"}
        self.write_lines("traces.jsonl", [{"resourceSpans": [{"scopeSpans": [{"spans": [span]}]}]}])
        entry = rr.load(self.folder).spans[0]
        self.assertEqual((entry.resource, entry.scope, entry.record), ({}, {}, span))

    def test_attributes_other_than_the_run_id_are_not_checked(self) -> None:
        lines = self.otlp_lines("logs.jsonl")
        first_log(lines)["attributes"].append({"key": "other", "value": {"stringValue": OTHER_RUN_ID}})
        self.write_lines("logs.jsonl", lines)
        self.assertEqual(len(rr.load(self.folder).log_records), 2)

    def test_a_record_with_no_run_id_attribute_loads(self) -> None:
        lines = self.otlp_lines("logs.jsonl")
        log = first_log(lines)
        log["attributes"] = [a for a in log["attributes"] if a["key"] != rr.RUN_ID_ATTRIBUTE]
        lines[0]["resourceLogs"][0]["resource"]["attributes"] = []
        self.write_lines("logs.jsonl", lines)
        self.assertEqual(len(rr.load(self.folder).log_records), 2)


class MissingRecord(Folder):
    def test_each_missing_record_is_refused(self) -> None:
        for name in ALL_FILES:
            with self.subTest(name=name):
                folder = self.root / f"case-{name}" / RUN_ID
                shutil.copytree(EXAMPLE, folder)
                (folder / name).unlink()
                message = self.assert_refused(f"{name}: missing record", folder)
                self.assertTrue(message.startswith(name))

    def test_a_record_that_is_a_folder_is_refused(self) -> None:
        (self.folder / "nonce.json").unlink()
        (self.folder / "nonce.json").mkdir()
        self.assert_refused("nonce.json: not a file")

    def test_a_file_of_no_known_kind_is_refused(self) -> None:
        (self.folder / "notes.txt").write_text("x", encoding="utf-8")
        self.assert_refused("notes.txt: not a record kind")

    def test_a_subfolder_is_refused(self) -> None:
        (self.folder / "extra").mkdir()
        self.assert_refused("extra: not a record kind")

    def test_a_path_that_is_not_a_folder_is_refused(self) -> None:
        self.assert_refused("not a folder", self.folder / "task.json")
        self.assert_refused("not a folder", self.root / "absent")


class RunIdDiffers(Folder):
    def test_each_json_record_with_another_run_id_is_refused(self) -> None:
        for name in JSON_FILES:
            with self.subTest(name=name):
                folder = self.root / f"case-{name}" / RUN_ID
                shutil.copytree(EXAMPLE, folder)
                data = json.loads((folder / name).read_text(encoding="utf-8"))
                data["run_id"] = OTHER_RUN_ID
                (folder / name).write_text(json.dumps(data), encoding="utf-8")
                self.assert_refused(f"{name}: run_id '{OTHER_RUN_ID}' differs", folder)

    def test_a_run_id_of_another_type_is_refused(self) -> None:
        self.set_field("task.json", "run_id", None)
        self.assert_refused("task.json: run_id None differs")

    def test_a_token_naming_another_run_is_refused(self) -> None:
        token = self.read_json("token.json")["token"].replace(RUN_ID, OTHER_RUN_ID)
        self.set_field("token.json", "token", token)
        self.assert_refused(f"token.json: the token names run '{OTHER_RUN_ID}'")

    def test_a_token_that_is_not_v3_or_v4_is_refused(self) -> None:
        for token in [
            "v2;" + RUN_ID + ";http GET http 127.0.0.1:8401 /orders/4471",
            "v5;k;1;" + RUN_ID + ";sig",
            "v34;k;1;" + RUN_ID + ";sig",
            "v;k;1;" + RUN_ID + ";sig",
            "v3;k;1;" + RUN_ID,
            "v4;k;1;" + RUN_ID,
            "v3",
        ]:
            with self.subTest(token=token):
                self.set_field("token.json", "token", token)
                self.assert_refused("token.json: not a v3 or v4 token")

    def test_a_token_naming_another_run_is_refused_even_if_it_holds_the_run_id(self) -> None:
        token = "v3;k;1;" + OTHER_RUN_ID + ";http GET http 127.0.0.1:8401 /" + RUN_ID + ";sig"
        self.set_field("token.json", "token", token)
        self.assert_refused(f"token.json: the token names run '{OTHER_RUN_ID}'")

    def test_a_v4_token_is_read_and_must_name_the_run(self) -> None:
        self.set_field("token.json", "token", "v4;k;1;" + RUN_ID + ";sig")
        self.assertEqual(rr.load(self.folder).token, "v4;k;1;" + RUN_ID + ";sig")
        self.set_field("token.json", "token", "v4;k;1;" + OTHER_RUN_ID + ";sig")
        self.assert_refused(f"token.json: the token names run '{OTHER_RUN_ID}'")

    def test_the_shortest_v3_token_shape_is_read(self) -> None:
        self.set_field("token.json", "token", "v3;k;1;" + RUN_ID + ";sig")
        self.assertEqual(rr.load(self.folder).token, "v3;k;1;" + RUN_ID + ";sig")

    def test_a_span_with_another_trace_id_is_refused(self) -> None:
        lines = self.otlp_lines("traces.jsonl")
        lines[2]["resourceSpans"][0]["scopeSpans"][0]["spans"][1]["traceId"] = OTHER_RUN_ID
        self.write_lines("traces.jsonl", lines)
        self.assert_refused(f"traces.jsonl line 3: traceId '{OTHER_RUN_ID}' differs")

    def test_a_span_with_no_trace_id_is_refused(self) -> None:
        lines = self.otlp_lines("traces.jsonl")
        del first_span(lines)["traceId"]
        self.write_lines("traces.jsonl", lines)
        self.assert_refused("traces.jsonl line 1: traceId None differs")

    def test_a_log_record_with_another_trace_id_is_refused(self) -> None:
        lines = self.otlp_lines("logs.jsonl")
        lines[0]["resourceLogs"][0]["scopeLogs"][0]["logRecords"][1]["traceId"] = OTHER_RUN_ID
        self.write_lines("logs.jsonl", lines)
        self.assert_refused(f"logs.jsonl line 1: traceId '{OTHER_RUN_ID}' differs")

    def test_a_log_record_with_no_trace_id_is_refused(self) -> None:
        lines = self.otlp_lines("logs.jsonl")
        del first_log(lines)["traceId"]
        self.write_lines("logs.jsonl", lines)
        self.assert_refused("logs.jsonl line 1: traceId None differs")

    def test_a_trace_id_in_upper_case_is_refused(self) -> None:
        lines = self.otlp_lines("traces.jsonl")
        first_span(lines)["traceId"] = RUN_ID.upper()
        self.write_lines("traces.jsonl", lines)
        self.assert_refused("traces.jsonl line 1: traceId")

    def test_a_resource_naming_another_run_is_refused(self) -> None:
        for name, top in [("traces.jsonl", "resourceSpans"), ("logs.jsonl", "resourceLogs")]:
            with self.subTest(name=name):
                folder = self.root / f"case-{name}" / RUN_ID
                shutil.copytree(EXAMPLE, folder)
                text = (folder / name).read_text(encoding="utf-8")
                lines = [json.loads(line) for line in text.splitlines()]
                run_id_attribute(lines[0][top][0]["resource"])["value"]["stringValue"] = OTHER_RUN_ID
                (folder / name).write_text("".join(json.dumps(x) + "\n" for x in lines), encoding="utf-8")
                self.assert_refused(f"{name} line 1 resource: purnell.run.id differs", folder)

    def test_a_record_attribute_naming_another_run_is_refused(self) -> None:
        lines = self.otlp_lines("logs.jsonl")
        run_id_attribute(first_log(lines))["value"]["stringValue"] = OTHER_RUN_ID
        self.write_lines("logs.jsonl", lines)
        message = self.assert_refused("logs.jsonl line 1: purnell.run.id differs")
        self.assertNotIn("resource", message)

    def test_a_span_attribute_naming_another_run_is_refused(self) -> None:
        lines = self.otlp_lines("traces.jsonl")
        first_span(lines)["attributes"] = [
            {"key": rr.RUN_ID_ATTRIBUTE, "value": {"stringValue": OTHER_RUN_ID}}
        ]
        self.write_lines("traces.jsonl", lines)
        self.assert_refused("traces.jsonl line 1: purnell.run.id differs")

    def test_a_scope_naming_another_run_is_refused(self) -> None:
        for name, top, scopes in [
            ("traces.jsonl", "resourceSpans", "scopeSpans"),
            ("logs.jsonl", "resourceLogs", "scopeLogs"),
        ]:
            with self.subTest(name=name):
                lines = self.otlp_lines(name)
                lines[0][top][0][scopes][0]["scope"]["attributes"] = [
                    {"key": rr.RUN_ID_ATTRIBUTE, "value": {"stringValue": OTHER_RUN_ID}}
                ]
                self.write_lines(name, lines)
                self.assert_refused(f"{name} line 1 scope: purnell.run.id differs")
                shutil.copy(EXAMPLE / name, self.folder / name)

    def test_a_scope_naming_the_run_loads(self) -> None:
        lines = self.otlp_lines("traces.jsonl")
        lines[0]["resourceSpans"][0]["scopeSpans"][0]["scope"]["attributes"] = [
            {"key": rr.RUN_ID_ATTRIBUTE, "value": {"stringValue": RUN_ID}}
        ]
        self.write_lines("traces.jsonl", lines)
        self.assertEqual(len(rr.load(self.folder).spans), 5)

    def test_a_span_event_or_link_naming_another_run_is_refused(self) -> None:
        for kind, key in [("event", "events"), ("link", "links")]:
            with self.subTest(kind=kind):
                lines = self.otlp_lines("traces.jsonl")
                lines[1]["resourceSpans"][0]["scopeSpans"][0]["spans"][1][key] = [
                    {"attributes": [{"key": "other", "value": {"stringValue": "x"}}]},
                    {"attributes": [{"key": rr.RUN_ID_ATTRIBUTE, "value": {"stringValue": OTHER_RUN_ID}}]},
                ]
                self.write_lines("traces.jsonl", lines)
                self.assert_refused(f"traces.jsonl line 2 {kind}: purnell.run.id differs")
                shutil.copy(EXAMPLE / "traces.jsonl", self.folder / "traces.jsonl")

    def test_a_span_event_or_link_naming_the_run_loads(self) -> None:
        lines = self.otlp_lines("traces.jsonl")
        attribute = {"key": rr.RUN_ID_ATTRIBUTE, "value": {"stringValue": RUN_ID}}
        span = first_span(lines)
        span["events"] = [{"name": "e", "attributes": [attribute]}]
        span["links"] = [{"traceId": OTHER_RUN_ID, "attributes": [attribute]}]
        self.write_lines("traces.jsonl", lines)
        self.assertEqual(rr.load(self.folder).spans[0].record["events"][0]["name"], "e")

    def test_events_or_links_that_are_not_lists_of_objects_are_refused(self) -> None:
        for key in ["events", "links"]:
            with self.subTest(key=key):
                lines = self.otlp_lines("traces.jsonl")
                first_span(lines)[key] = [1]
                self.write_lines("traces.jsonl", lines)
                self.assert_refused(f"traces.jsonl line 1: {key} must be a list of objects")
                shutil.copy(EXAMPLE / "traces.jsonl", self.folder / "traces.jsonl")

    def test_a_run_id_attribute_of_another_value_type_is_refused(self) -> None:
        for value in [{"intValue": RUN_ID}, {"stringValue": RUN_ID, "intValue": "1"}, None]:
            with self.subTest(value=value):
                lines = self.otlp_lines("logs.jsonl")
                run_id_attribute(first_log(lines))["value"] = value
                self.write_lines("logs.jsonl", lines)
                self.assert_refused("logs.jsonl line 1: purnell.run.id differs")
                shutil.copy(EXAMPLE / "logs.jsonl", self.folder / "logs.jsonl")


class FolderName(Folder):
    def rename(self, name: str) -> Path:
        target = self.root / name
        self.folder.rename(target)
        return target

    def test_a_folder_name_that_is_not_a_run_id_is_refused(self) -> None:
        for name in [
            RUN_ID.upper(),
            RUN_ID[:-1],
            RUN_ID + "0",
            RUN_ID[:-1] + "g",
            "0" * 32,
            "run-1",
        ]:
            with self.subTest(name=name):
                folder = self.root / "names" / name
                shutil.copytree(EXAMPLE, folder)
                self.assert_refused(f"{name}: the folder name must be a run id", folder)

    def test_a_folder_named_for_another_run_is_refused(self) -> None:
        folder = self.rename(OTHER_RUN_ID)
        self.assert_refused(f"run_id '{RUN_ID}' differs from the folder's {OTHER_RUN_ID}", folder)

    def test_is_run_id(self) -> None:
        self.assertTrue(rr.is_run_id(RUN_ID))
        self.assertTrue(rr.is_run_id("0" * 31 + "1"))
        self.assertTrue(rr.is_run_id("abcdef0123456789" * 2))
        for value in [None, 7, b"4bf92f3577b34da6a3ce929d0e0e4736", "", "0" * 32, RUN_ID.upper()]:
            with self.subTest(value=value):
                self.assertFalse(rr.is_run_id(value))


class JsonRecordShape(Folder):
    def test_a_missing_or_extra_key_is_refused(self) -> None:
        data = self.read_json("answer.json")
        del data["self_report"]
        self.write_json("answer.json", data)
        self.assert_refused("answer.json: must have exactly the keys")
        self.set_field("answer.json", "self_report", None)
        self.set_field("answer.json", "runid", RUN_ID)
        self.assert_refused("answer.json: must have exactly the keys")

    def test_a_duplicate_key_is_refused(self) -> None:
        text = '{"run_id": "%s", "run_id": "%s", "nonce": "n"}' % (OTHER_RUN_ID, RUN_ID)
        (self.folder / "nonce.json").write_text(text, encoding="utf-8")
        self.assert_refused("nonce.json: key 'run_id' appears twice")

    def test_a_record_that_is_not_an_object_is_refused(self) -> None:
        self.write_json("task.json", [RUN_ID, "task"])
        self.assert_refused("task.json: must be a JSON object")

    def test_a_record_that_is_not_json_is_refused(self) -> None:
        (self.folder / "task.json").write_text("{run_id: 1}", encoding="utf-8")
        self.assert_refused("task.json: not JSON")

    def test_json_nested_too_deeply_is_refused(self) -> None:
        deep = "[" * 200000 + "]" * 200000
        (self.folder / "task.json").write_text(deep, encoding="utf-8")
        self.assert_refused("task.json: nested too deeply")
        shutil.copy(EXAMPLE / "task.json", self.folder / "task.json")
        (self.folder / "logs.jsonl").write_text(deep + "\n", encoding="utf-8")
        self.assert_refused("logs.jsonl line 1: nested too deeply")

    def test_a_deep_folder_does_not_stop_the_command(self) -> None:
        (self.folder / "task.json").write_text("[" * 200000 + "]" * 200000, encoding="utf-8")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = rr.main([str(self.folder), str(EXAMPLE)])
        self.assertEqual(code, 1)
        self.assertEqual(out.getvalue().splitlines()[1], f"ok {EXAMPLE}")

    def test_nan_is_refused(self) -> None:
        text = '{"run_id": "%s", "nonce": NaN}' % RUN_ID
        (self.folder / "nonce.json").write_text(text, encoding="utf-8")
        self.assert_refused("nonce.json: NaN is not JSON")

    def test_a_record_that_is_not_utf8_is_refused(self) -> None:
        (self.folder / "task.json").write_bytes(b'{"run_id": "\xff"}')
        self.assert_refused("task.json: not UTF-8")

    def test_wrong_types_are_refused(self) -> None:
        cases = [
            ("task.json", "task", 4471, "task has the wrong type"),
            ("task.json", "task", None, "task may not be null"),
            ("token.json", "token", ["v3"], "token has the wrong type"),
            ("nonce.json", "nonce", 1, "nonce has the wrong type"),
            ("answer.json", "answer", 1, "answer has the wrong type"),
            ("answer.json", "self_report", {"status": "COMPLETED"}, "self_report has the wrong type"),
            ("answer.json", "self_report", True, "self_report has the wrong type"),
            ("permission-slip.json", "allow", {}, "allow has the wrong type"),
            ("permission-slip.json", "allow", None, "allow may not be null"),
        ]
        for name, key, value, needle in cases:
            with self.subTest(key=key, value=value):
                self.set_field(name, key, value)
                self.assert_refused(f"{name}: {needle}")
                shutil.copy(EXAMPLE / name, self.folder / name)

    def test_empty_task_token_and_nonce_are_refused(self) -> None:
        for name, key in [("task.json", "task"), ("token.json", "token"), ("nonce.json", "nonce")]:
            with self.subTest(key=key):
                self.set_field(name, key, "")
                self.assert_refused(f"{name}: {key} may not be empty")
                shutil.copy(EXAMPLE / name, self.folder / name)

    def test_a_malformed_allowed_call_is_refused(self) -> None:
        good = {"method": "GET", "scheme": "http", "authority": "127.0.0.1:8401", "path": "/"}
        cases = [
            ["GET http 127.0.0.1:8401 /"],
            [["method", "scheme", "authority", "path"]],
            [{k: v for k, v in good.items() if k != "path"}],
            [dict(good, port="8401")],
        ]
        for allow in cases:
            with self.subTest(allow=allow):
                self.set_field("permission-slip.json", "allow", [good] + allow)
                self.assert_refused("permission-slip.json: each allowed call needs exactly")
        for value in ["", 8401, None]:
            with self.subTest(value=value):
                self.set_field("permission-slip.json", "allow", [good, dict(good, authority=value)])
                self.assert_refused("permission-slip.json: allowed call field 'authority'")
        self.set_field("permission-slip.json", "allow", [good])
        self.assertEqual(rr.load(self.folder).allow, [good])


class OtlpShape(Folder):
    def test_a_line_of_the_other_signal_is_refused(self) -> None:
        logs = self.otlp_lines("logs.jsonl")
        self.write_lines("traces.jsonl", logs)
        self.assert_refused("traces.jsonl line 1: must be an object holding only resourceSpans")

    def test_a_line_with_an_extra_key_is_refused(self) -> None:
        lines = self.otlp_lines("logs.jsonl")
        lines[0]["resourceSpans"] = []
        self.write_lines("logs.jsonl", lines)
        self.assert_refused("logs.jsonl line 1: must be an object holding only resourceLogs")

    def test_a_line_that_is_not_an_object_is_refused(self) -> None:
        for line in [[], ["resourceLogs"], "resourceLogs"]:
            with self.subTest(line=line):
                self.write_lines("logs.jsonl", [line])
                self.assert_refused("logs.jsonl line 1: must be an object holding only resourceLogs")

    def test_a_blank_line_is_refused(self) -> None:
        path = self.folder / "traces.jsonl"
        lines = path.read_text(encoding="utf-8").split("\n")
        lines.insert(1, "")
        path.write_text("\n".join(lines), encoding="utf-8")
        self.assert_refused("traces.jsonl line 2: not JSON")

    def test_a_file_of_one_newline_is_refused(self) -> None:
        (self.folder / "logs.jsonl").write_bytes(b"\n")
        self.assert_refused("logs.jsonl line 1: not JSON")

    def test_a_duplicate_key_in_a_line_is_refused(self) -> None:
        span = '{"traceId": "%s", "traceId": "%s"}' % (OTHER_RUN_ID, RUN_ID)
        line = '{"resourceSpans": [{"scopeSpans": [{"spans": [%s]}]}]}\n' % span
        (self.folder / "traces.jsonl").write_text(line, encoding="utf-8")
        self.assert_refused("traces.jsonl line 1: key 'traceId' appears twice")

    def test_a_line_that_is_not_utf8_is_refused(self) -> None:
        (self.folder / "logs.jsonl").write_bytes(b'{"resourceLogs": ["\xff"]}\n')
        self.assert_refused("logs.jsonl: not UTF-8")

    def test_lists_that_are_not_lists_of_objects_are_refused(self) -> None:
        span = {"traceId": RUN_ID}
        cases = [
            ({"resourceSpans": {}}, "resourceSpans must be a list of objects"),
            ({"resourceSpans": [1]}, "resourceSpans must be a list of objects"),
            ({"resourceSpans": [{"scopeSpans": "x"}]}, "scopeSpans must be a list of objects"),
            ({"resourceSpans": [{"scopeSpans": [{"spans": [span, "x"]}]}]}, "spans must be a list of objects"),
            ({"resourceSpans": [{"resource": [], "scopeSpans": []}]}, "resource must be an object"),
            ({"resourceSpans": [{"scopeSpans": [{"scope": "gate", "spans": [span]}]}]}, "scope must be an object"),
            (
                {"resourceSpans": [{"resource": {"attributes": {}}, "scopeSpans": []}]},
                "resource: attributes must be a list of objects",
            ),
            (
                {"resourceSpans": [{"scopeSpans": [{"spans": [dict(span, attributes=[1])]}]}]},
                "attributes must be a list of objects",
            ),
        ]
        for line, needle in cases:
            with self.subTest(needle=needle):
                self.write_lines("traces.jsonl", [line])
                message = self.assert_refused(needle)
                self.assertTrue(message.startswith("traces.jsonl line 1"))

    def test_a_later_line_is_checked_too(self) -> None:
        lines = self.otlp_lines("traces.jsonl")
        lines.append({"resourceSpans": [{"scopeSpans": [{"spans": [{"traceId": OTHER_RUN_ID}]}]}]})
        self.write_lines("traces.jsonl", lines)
        self.assert_refused("traces.jsonl line 4: traceId")

    def test_a_later_resource_and_scope_are_checked_too(self) -> None:
        lines = self.otlp_lines("logs.jsonl")
        bad = {"logRecords": [{"traceId": OTHER_RUN_ID}]}
        lines[0]["resourceLogs"][0]["scopeLogs"].append(bad)
        self.write_lines("logs.jsonl", lines)
        self.assert_refused("logs.jsonl line 1: traceId")
        lines[0]["resourceLogs"][0]["scopeLogs"].pop()
        lines[0]["resourceLogs"].append({"scopeLogs": [bad]})
        self.write_lines("logs.jsonl", lines)
        self.assert_refused("logs.jsonl line 1: traceId")


class Command(Folder):
    def run_main(self, args: list[str]) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = rr.main(args)
        return code, out.getvalue(), err.getvalue()

    def test_an_accepted_folder_prints_ok(self) -> None:
        code, out, _ = self.run_main([str(EXAMPLE)])
        self.assertEqual(code, 0)
        self.assertEqual(out, f"ok {EXAMPLE}\n")

    def test_one_refused_folder_fails_the_command(self) -> None:
        (self.folder / "nonce.json").unlink()
        code, out, _ = self.run_main([str(EXAMPLE), str(self.folder)])
        self.assertEqual(code, 1)
        self.assertEqual(
            out.splitlines(),
            [f"ok {EXAMPLE}", f"refused {self.folder}: nonce.json: missing record"],
        )

    def test_a_refused_folder_does_not_stop_the_next(self) -> None:
        (self.folder / "nonce.json").unlink()
        code, out, _ = self.run_main([str(self.folder), str(EXAMPLE)])
        self.assertEqual(code, 1)
        self.assertEqual(out.splitlines()[1], f"ok {EXAMPLE}")

    def test_no_folder_prints_usage(self) -> None:
        code, out, err = self.run_main([])
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("usage:", err)



class CheckLine(unittest.TestCase):
    """The one per-line check the reader uses, exposed for a launcher that filters lines."""

    def test_a_line_is_checked_for_this_run_and_names_its_file_by_default(self) -> None:
        line = json.dumps({"resourceSpans": [{"resource": {}, "scopeSpans": [{"scope": {}, "spans": [
            {"traceId": RUN_ID, "spanId": "00f067aa0ba902b7"}]}]}]})
        entries = rr.check_line("traces.jsonl", line, RUN_ID)
        self.assertEqual([e.record["spanId"] for e in entries], ["00f067aa0ba902b7"])
        other = "0af7651916cd43dd8448eb211c80319c"
        with self.assertRaisesRegex(rr.Refused, "^traces.jsonl: traceId"):
            rr.check_line("traces.jsonl", line, other)
        with self.assertRaisesRegex(rr.Refused, "^here: traceId"):
            rr.check_line("traces.jsonl", line, other, "here")
        with self.assertRaisesRegex(rr.Refused, "^logs.jsonl: must be an object holding only resourceLogs"):
            rr.check_line("logs.jsonl", line, RUN_ID)

    def test_a_line_may_nest_to_the_fixed_depth_and_no_deeper(self) -> None:
        def line(depth: int) -> str:
            # The span is 7 levels down, so its value adds the rest as nested lists.
            value: object = []
            for _ in range(depth - 8):
                value = [value]
            return json.dumps({"resourceSpans": [{"resource": {}, "scopeSpans": [{"scope": {}, "spans": [
                {"traceId": RUN_ID, "x": value}]}]}]})

        self.assertEqual(rr.MAX_DEPTH, 64)
        self.assertEqual(len(rr.check_line("traces.jsonl", line(64), RUN_ID)), 1)
        with self.assertRaisesRegex(rr.Refused, "^w: nested deeper than 64$"):
            rr.check_line("traces.jsonl", line(65), RUN_ID, "w")
        self.assertEqual(rr._depth({"a": [1, {"b": []}], "c": 2}), 4)
        self.assertEqual(rr._depth(5), 0)

    def test_a_number_too_long_to_read_is_refused_not_raised(self) -> None:
        line = '{"resourceSpans": [' + "9" * 5000 + "]}"
        with self.assertRaisesRegex(rr.Refused, "^w: a number too long to read$"):
            rr.check_line("traces.jsonl", line, RUN_ID, "w")

    def test_a_resource_or_scope_that_is_not_an_object_is_named(self) -> None:
        for bad, said in (({"resource": [], "scopeSpans": []}, "^w: resource must be an object$"),
                          ({"resource": {}, "scopeSpans": [{"scope": "x"}]}, "^w: scope must be an object$")):
            with self.subTest(said=said):
                with self.assertRaisesRegex(rr.Refused, said):
                    rr.check_line("traces.jsonl", json.dumps({"resourceSpans": [bad]}), RUN_ID, "w")


COMMIT = "b17d98d" + "0" * 33
GOOD_MANIFEST = {
    "run_id": RUN_ID, "created": "2026-12-01T10:00:00.123456Z",
    "revision": {"commit": COMMIT, "dirty": False}, "params": {"step_cap": 8},
}


class Manifest(Folder):
    """The runner's manifest.json: optional, and checked in full when present."""

    def with_manifest(self, **change: object) -> None:
        self.write_json("manifest.json", {**GOOD_MANIFEST, **change})

    def test_a_folder_without_one_loads_with_none(self) -> None:
        self.assertIsNone(rr.load(self.folder).manifest)

    def test_a_good_one_loads_and_is_kept(self) -> None:
        for change in ({}, {"params": {}}, {"revision": {"commit": "a" * 64, "dirty": True}},
                       {"created": "2024-02-29T23:59:59.000000Z"}):
            with self.subTest(change=change):
                self.with_manifest(**change)
                self.assertEqual(rr.load(self.folder).manifest, {**GOOD_MANIFEST, **change})

    def test_a_bad_one_is_refused_naming_the_rule(self) -> None:
        keys = "must be an object with exactly the keys ['created', 'params', 'revision', 'run_id']"
        rev_keys = "revision must be an object with exactly the keys ['commit', 'dirty']"
        when = "created must be a UTC time, YYYY-MM-DDTHH:MM:SS.ffffffZ"
        commit = "revision.commit must be a commit id in lowercase hex"
        table = [
            ([], keys),
            ({**GOOD_MANIFEST, "extra": 1}, keys),
            ({k: v for k, v in GOOD_MANIFEST.items() if k != "params"}, keys),
            ({**GOOD_MANIFEST, "run_id": OTHER_RUN_ID},
             f"run_id '{OTHER_RUN_ID}' differs from the folder's {RUN_ID}"),
            ({**GOOD_MANIFEST, "created": "2026-12-01T10:00:00Z"}, when),
            ({**GOOD_MANIFEST, "created": "2026-12-01T10:00:00.123456+00:00"}, when),
            ({**GOOD_MANIFEST, "created": " 2026-12-01T10:00:00.123456Z"}, when),
            ({**GOOD_MANIFEST, "created": 1}, when),
            ({**GOOD_MANIFEST, "created": "2026-02-30T10:00:00.123456Z"},
             "created '2026-02-30T10:00:00.123456Z' is not a real time"),
            ({**GOOD_MANIFEST, "revision": [COMMIT, False]}, rev_keys),
            ({**GOOD_MANIFEST, "revision": {"commit": COMMIT}}, rev_keys),
            ({**GOOD_MANIFEST, "revision": {"commit": COMMIT, "dirty": False, "x": 1}}, rev_keys),
            ({**GOOD_MANIFEST, "revision": {"commit": COMMIT.upper(), "dirty": False}}, commit),
            ({**GOOD_MANIFEST, "revision": {"commit": COMMIT[:-1], "dirty": False}}, commit),
            ({**GOOD_MANIFEST, "revision": {"commit": COMMIT + "0", "dirty": False}}, commit),
            ({**GOOD_MANIFEST, "revision": {"commit": "", "dirty": False}}, commit),
            ({**GOOD_MANIFEST, "revision": {"commit": None, "dirty": False}}, commit),
            ({**GOOD_MANIFEST, "revision": {"commit": COMMIT, "dirty": 0}}, "revision.dirty must be true or false"),
            ({**GOOD_MANIFEST, "revision": {"commit": COMMIT, "dirty": "false"}}, "revision.dirty must be true or false"),
            ({**GOOD_MANIFEST, "params": None}, "params must be an object"),
            ({**GOOD_MANIFEST, "params": []}, "params must be an object"),
        ]
        for data, needle in table:
            with self.subTest(data=data):
                self.write_json("manifest.json", data)
                message = self.assert_refused(needle)
                self.assertTrue(message.startswith("manifest.json: "), message)
                self.assertTrue(message.endswith(needle), message)

    def test_one_that_repeats_a_key_or_is_not_json_is_refused(self) -> None:
        (self.folder / "manifest.json").write_text('{"run_id": "a", "run_id": "b"}', encoding="utf-8")
        self.assert_refused("manifest.json: key 'run_id' appears twice")
        (self.folder / "manifest.json").write_bytes(bytes([0xFF]))
        self.assert_refused("manifest.json: not UTF-8")

    def test_one_that_is_a_folder_is_refused(self) -> None:
        (self.folder / "manifest.json").mkdir()
        self.assert_refused("manifest.json: not a file")


GOOD_CONNECTIONS = {
    "run_id": RUN_ID,
    "watch": {"method": "proc-poll", "interval_s": 0.02, "polls": 3, "complete": True,
              "unreadable_pids": 0},
    "connections": [
        {"netns": "net:[4026532232]", "sandbox": True, "proto": "tcp", "local": "127.0.0.1:37024",
         "remote": "127.0.0.1:3128", "states": ["ESTABLISHED"], "pid": 622, "process": "python3",
         "route": "proxy", "flagged": False, "first_seen_s": 0.5},
    ],
    "namespaces": [
        {"netns": "net:[4026532232]", "sandbox": True, "tcp_active_opens": 1,
         "tcp_passive_opens": 1, "udp_out_datagrams": 0, "unrouted_opens": 0, "flagged": False},
    ],
    "flagged": False,
}


class Connections(Folder):
    """The connection watch's connections.json (PM-115): optional, and its shape checked when
    present."""

    def with_connections(self, **change: object) -> None:
        self.write_json("connections.json", {**GOOD_CONNECTIONS, **change})

    def test_a_folder_without_one_loads_with_none(self) -> None:
        self.assertIsNone(rr.load(self.folder).connections)

    def test_a_good_one_loads_and_is_kept(self) -> None:
        flagged_conn = {**GOOD_CONNECTIONS["connections"][0], "route": None, "flagged": True}
        flagged_ns = {**GOOD_CONNECTIONS["namespaces"][0], "unrouted_opens": 1, "flagged": True}
        for change in ({}, {"connections": [], "namespaces": []},
                       {"connections": [flagged_conn], "flagged": True},
                       {"namespaces": [flagged_ns], "flagged": True},
                       {"watch": {**GOOD_CONNECTIONS["watch"], "complete": False}}):
            with self.subTest(change=change):
                self.with_connections(**change)
                self.assertEqual(rr.load(self.folder).connections, {**GOOD_CONNECTIONS, **change})

    def test_the_run_id_it_carries_must_be_the_folders(self) -> None:
        self.with_connections(run_id=OTHER_RUN_ID)
        self.assert_refused(f"connections.json: run_id '{OTHER_RUN_ID}' differs from the folder's {RUN_ID}")

    def test_a_bad_one_is_refused_naming_the_rule(self) -> None:
        keys = ("must be an object with exactly the keys"
                " ['connections', 'flagged', 'namespaces', 'run_id', 'watch']")
        watch_keys = ("watch must be an object with exactly the keys"
                      " ['complete', 'interval_s', 'method', 'polls', 'unreadable_pids']")
        flag = "flagged must be true exactly when a connection or a namespace is flagged"
        conn = GOOD_CONNECTIONS["connections"][0]
        ns = GOOD_CONNECTIONS["namespaces"][0]
        table = [
            ([], keys),
            ({**GOOD_CONNECTIONS, "extra": 1}, keys),
            ({k: v for k, v in GOOD_CONNECTIONS.items() if k != "watch"}, keys),
            ({**GOOD_CONNECTIONS, "watch": []}, watch_keys),
            ({**GOOD_CONNECTIONS, "watch": {"method": "proc-poll"}}, watch_keys),
            ({**GOOD_CONNECTIONS, "watch": {**GOOD_CONNECTIONS["watch"], "complete": 1}},
             "watch.complete must be true or false"),
            ({**GOOD_CONNECTIONS, "connections": {}}, "connections must be a list of objects"),
            ({**GOOD_CONNECTIONS, "connections": [1]}, "connections must be a list of objects"),
            ({**GOOD_CONNECTIONS, "namespaces": None}, "namespaces must be a list of objects"),
            ({**GOOD_CONNECTIONS, "namespaces": ["x"]}, "namespaces must be a list of objects"),
            ({**GOOD_CONNECTIONS, "connections": [{**conn, "flagged": "no"}]},
             "each connection's flagged must be true or false"),
            ({**GOOD_CONNECTIONS, "connections": [{k: v for k, v in conn.items() if k != "flagged"}]},
             "each connection's flagged must be true or false"),
            ({**GOOD_CONNECTIONS, "namespaces": [{**ns, "flagged": 0}]},
             "each namespace's flagged must be true or false"),
            ({**GOOD_CONNECTIONS, "flagged": "false"}, flag),
            ({**GOOD_CONNECTIONS, "flagged": True}, flag),
            ({**GOOD_CONNECTIONS, "connections": [{**conn, "flagged": True}]}, flag),
            ({**GOOD_CONNECTIONS, "namespaces": [{**ns, "flagged": True}]}, flag),
        ]
        for data, needle in table:
            with self.subTest(data=data):
                self.write_json("connections.json", data)
                message = self.assert_refused(needle)
                self.assertTrue(message.startswith("connections.json: "), message)
                self.assertTrue(message.endswith(needle), message)

    def test_one_that_repeats_a_key_or_is_a_folder_is_refused(self) -> None:
        (self.folder / "connections.json").write_text('{"run_id": "a", "run_id": "b"}', encoding="utf-8")
        self.assert_refused("connections.json: key 'run_id' appears twice")
        (self.folder / "connections.json").unlink()
        (self.folder / "connections.json").mkdir()
        self.assert_refused("connections.json: not a file")


if __name__ == "__main__":
    unittest.main()
