"""Tests of srt's decider (backlog row PM-110).

    python3 -m unittest discover -s lab/srt

`Pieces` tests the decider's rules, its decision-log entry and its answers, and runs anywhere.
`UnderRealSrt` runs `sandbox.mjs` with the pinned srt in WSL or Linux: a client inside srt asks
for one allowed host, one host the settings deny and one they do not list, and every request
srt asks the decider about must leave one entry, marked as srt's, with the run id and the
verdict. It is skipped where the pinned srt or `rg` is missing.
"""

from __future__ import annotations

import hashlib
import http.server
import io
import json
import os
import shutil
import socket
import socketserver
import subprocess
import sys
import tempfile
import threading
import unittest
import unittest.mock
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT / "lab" / "run_record"))
import check_srt  # noqa: E402
import decider  # noqa: E402
import run_record  # noqa: E402

RUN_ID = "4bf92f3577b34da6a3ce929d0e0e4736"
ALLOWED = "127.0.0.1:8401"
DENIED = "127.0.0.1:8402"


def settings(allowed=(ALLOWED,), denied=(DENIED,), **network) -> dict:
    return {"network": {"allowedDomains": list(allowed), "deniedDomains": list(denied), **network},
            "filesystem": {"denyRead": [], "allowWrite": [], "denyWrite": []}}


def req(host: str, port: int, canonical: str | None = None) -> str:
    """One request line as sandbox.mjs writes it: the host as srt passed it, the port, and
    srt's own canonical spelling of the host."""
    return json.dumps({"host": host, "port": port, "canonical": host if canonical is None else canonical})


def attrs(holder: dict) -> dict:
    return {a["key"]: a["value"] for a in holder.get("attributes", [])}


class Scratch(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)

    def write_settings(self, data: object, name: str = "srt-settings.json") -> Path:
        path = self.tmp / name
        path.write_text(json.dumps(data), encoding="utf-8")
        return path


class Pieces(Scratch):
    """Named to run before UnderRealSrt, so a mutation test stops at the cheap tests first."""

    # ------------------------------------------------------------------ the rules

    def test_the_rules_are_the_settings_two_lists(self) -> None:
        rules = decider.load_rules(self.write_settings(settings()))
        self.assertEqual(rules.allowed, (ALLOWED,))
        self.assertEqual(rules.denied, (DENIED,))

    def test_the_policy_version_is_the_rules_digest(self) -> None:
        rules = decider.load_rules(self.write_settings(settings()))
        text = '{"allowedDomains":["127.0.0.1:8401"],"deniedDomains":["127.0.0.1:8402"]}'
        self.assertEqual(rules.version, hashlib.sha256(text.encode()).hexdigest()[:12])
        other = decider.load_rules(self.write_settings(settings(allowed=(ALLOWED, "127.0.0.1:9"))))
        self.assertNotEqual(other.version, rules.version)

    def test_empty_lists_are_rules_that_refuse_everything(self) -> None:
        rules = decider.load_rules(self.write_settings(settings(allowed=(), denied=())))
        self.assertEqual((rules.allowed, rules.denied), ((), ()))

    def test_only_an_exact_ipv4_address_and_port_is_a_rule(self) -> None:
        # A host name is refused: srt starts with empty lists, so its own check of the address a
        # name resolves to would not see a deny rule (PM-110 review).
        for bad in ("*.example.com:80", "example.com", "127.0.0.1:0", "127.0.0.1:65536",
                    "127.0.0.1:+80", "127.0.0.1:080", ":80", "[::1]:80", "a b:80", "127.0.0.1:८०",
                    "127.0.0.1:80 ", "", 80, None, "lab-a.example:443", "localhost:80",
                    "256.0.0.1:80", "127.0.0.300:80", "127.0.0:80", "127.0.0.1.1:80",
                    "127.0.0.01:80", "1270.0.0.1:80"):
            for key in ("allowed", "denied"):
                with self.subTest(bad=bad, key=key):
                    data = settings(**{key: (bad,)})
                    with self.assertRaisesRegex(decider.Refused, "IPv4 address:port"):
                        decider.load_rules(self.write_settings(data))
        for good in ("127.0.0.1:1", "127.0.0.1:65535", "0.0.0.0:80", "255.255.255.255:80",
                     "10.0.0.250:443", "192.168.100.9:8080"):
            with self.subTest(good=good):
                decider.load_rules(self.write_settings(settings(allowed=(good,))))

    def test_settings_without_both_lists_are_refused(self) -> None:
        for data in ({}, {"network": {}}, {"network": {"allowedDomains": []}},
                     {"network": {"deniedDomains": []}}, {"network": []}, [],
                     {"network": {"allowedDomains": "x:1", "deniedDomains": []}}):
            with self.subTest(data=data):
                with self.assertRaisesRegex(decider.Refused, "allowedDomains and deniedDomains"):
                    decider.load_rules(self.write_settings(data))

    def test_settings_that_would_never_ask_the_decider_are_refused(self) -> None:
        for flag in (True, "yes"):
            with self.subTest(flag=flag):
                with self.assertRaisesRegex(decider.Refused, "strictAllowlist"):
                    decider.load_rules(self.write_settings(settings(strictAllowlist=flag)))
        decider.load_rules(self.write_settings(settings(strictAllowlist=False)))

    def test_unreadable_settings_are_refused(self) -> None:
        with self.assertRaisesRegex(decider.Refused, "settings"):
            decider.load_rules(self.tmp / "none.json")
        bad = self.tmp / "bad.json"
        bad.write_text("{", encoding="utf-8")
        with self.assertRaisesRegex(decider.Refused, "settings"):
            decider.load_rules(bad)

    # ------------------------------------------------------------------ deciding

    def rules(self) -> decider.Rules:
        return decider.load_rules(self.write_settings(settings(denied=(DENIED, ALLOWED))))

    def test_a_listed_allowed_host_is_allowed(self) -> None:
        rules = decider.load_rules(self.write_settings(settings()))
        self.assertEqual(decider.decide(rules, "127.0.0.1", 8401),
                         decider.Verdict(True, "allow_list", decider.REASONS["allow_list"]))

    def test_the_deny_list_is_read_first(self) -> None:
        self.assertEqual(decider.decide(self.rules(), "127.0.0.1", 8401).rule, "deny_list")
        self.assertFalse(decider.decide(self.rules(), "127.0.0.1", 8401).allow)

    def test_a_host_on_no_list_is_refused(self) -> None:
        verdict = decider.decide(self.rules(), "127.0.0.1", 8403)
        self.assertEqual(verdict, decider.Verdict(False, "not_listed", decider.REASONS["not_listed"]))

    def test_another_spelling_of_a_listed_host_is_refused(self) -> None:
        rules = decider.load_rules(self.write_settings(settings()))
        for host in ("127.1", "2130706433", "127.0.0.01", "LOCALHOST", "127.0.0.1."):
            with self.subTest(host=host):
                self.assertEqual(decider.decide(rules, host, 8401).rule, "not_listed")

    def test_a_malformed_host_or_port_is_refused(self) -> None:
        rules = decider.load_rules(self.write_settings(settings()))
        for host, port in (("127.0.0.1", "8401"), ("127.0.0.1", True), ("127.0.0.1", None),
                           ("127.0.0.1", 0), ("127.0.0.1", 65536), ("127.0.0.1", 8401.0),
                           ("", 8401), (None, 8401), ("127.0.0.1:8401", None)):
            with self.subTest(host=host, port=port):
                self.assertEqual(decider.decide(rules, host, port),
                                 decider.Verdict(False, "malformed", decider.REASONS["malformed"]))
        self.assertTrue(decider.decide(rules, "127.0.0.1", 8401).allow)

    def test_every_reason_is_named(self) -> None:
        # These go in the decision-log entry only; the agent sees srt's own text (below).
        self.assertEqual(decider.REASONS, {
            "allow_list": "the host and port are on srt's allow list",
            "deny_list": "the host and port are on srt's deny list",
            "not_listed": "the host and port are on no list srt was given",
            "malformed": "srt asked about a request that is not one host and port",
        })

    def test_only_a_port_22_deny_rule_is_refused(self) -> None:
        rules = decider.load_rules(self.write_settings(settings(
            allowed=(ALLOWED, "127.0.0.2:22"), denied=(DENIED, "127.0.0.1:122", "127.0.0.1:2222", "127.0.0.1:220"))))
        self.assertIn("127.0.0.2:22", rules.allowed)
        self.assertEqual(rules.denied, (DENIED, "127.0.0.1:122", "127.0.0.1:2222", "127.0.0.1:220"))

    def test_the_agent_sees_srts_own_refusal_text(self) -> None:
        # srt 0.0.83, dist/sandbox/sandbox-manager.js, filterNetworkRequest: a deniedDomains match
        # refuses with deniedDomainReason's default 'host is on the deny list', and a host on no
        # list, with no ask callback, with 'host is not on the allow list'. A CONNECT client reads
        # that reason as the status phrase of srt's 403 (dist/sandbox/http-proxy.js, rawDenied).
        # Before PM-110 srt decided with its own lists, so these are the texts the agent saw.
        self.assertEqual(decider.SRT_DENY_LIST, "host is on the deny list")
        self.assertEqual(decider.SRT_NOT_ALLOWED, "host is not on the allow list")
        for rule, want in (("deny_list", "host is on the deny list"),
                           ("not_listed", "host is not on the allow list"),
                           ("malformed", "host is not on the allow list"),
                           ("allow_list", "host is not on the allow list")):
            with self.subTest(rule=rule):
                self.assertEqual(decider.agent_reason(rule), want)

    def test_a_request_is_decided_on_srts_spelling_and_hashed_as_it_was_written(self) -> None:
        rules = decider.load_rules(self.write_settings(settings()))
        answers, entries = self.serve([req("127.1", 8401, "127.0.0.1"), req("2130706433", 8402, "127.0.0.1"),
                                       req("127.0.0.1", 8401, "127.0.0.2")], rules=rules)
        self.assertEqual(answers, [{"allow": True}, {"allow": False, "reason": "host is on the deny list"},
                                   {"allow": False, "reason": "host is not on the allow list"}])
        self.assertEqual([(e["security_rule.name"]["stringValue"], e["purnell.input.sha256"]["stringValue"])
                          for e in entries],
                         [("allow_list", hashlib.sha256(b"127.1:8401").hexdigest()),
                          ("deny_list", hashlib.sha256(b"2130706433:8402").hexdigest()),
                          ("not_listed", hashlib.sha256(b"127.0.0.1:8401").hexdigest())])

    def test_the_highest_port_is_a_port(self) -> None:
        rules = decider.load_rules(self.write_settings(settings(allowed=("127.0.0.1:65535",))))
        self.assertTrue(decider.decide(rules, "127.0.0.1", 65535).allow)
        self.assertTrue(decider.decide(rules, "127.0.0.1", 1).rule == "not_listed")

    def test_rules_and_verdicts_cannot_be_changed(self) -> None:
        import dataclasses

        rules = decider.load_rules(self.write_settings(settings()))
        with self.assertRaises(dataclasses.FrozenInstanceError):
            rules.allowed = ("127.0.0.1:1",)
        with self.assertRaises(dataclasses.FrozenInstanceError):
            decider.decide(rules, "127.0.0.1", 8402).allow = True

    def test_each_refusal_says_why_in_full(self) -> None:
        lists = "srt's settings need network.allowedDomains and deniedDomains as lists"
        for data, want in (({"network": {}}, lists), ({"network": {"allowedDomains": 1, "deniedDomains": []}}, lists),
                           (settings(strictAllowlist=True),
                            "srt's settings set strictAllowlist, so srt would never ask the decider"),
                           # srt would send a deny-list entry's own reason to the agent; the decider
                           # gives only srt's default, so it refuses the key rather than differ.
                           (settings(deniedDomainReasons={DENIED: "use the gate instead"}),
                            "srt's settings set deniedDomainReasons, which the decider does not give"),
                           (settings(deniedDomainReasons={}),
                            "srt's settings set deniedDomainReasons, which the decider does not give"),
                           # srt reads its own deny list, never the decider, to tell a no-login
                           # SOCKS client why port 22 is refused, so a port-22 deny rule is refused.
                           (settings(denied=(DENIED, "127.0.0.2:22")),
                            "the decider takes no deny rule for port 22, since srt would answer "
                            "a no-login SOCKS client from its own empty list: '127.0.0.2:22'"),
                           (settings(allowed=("*:1",)), "the decider takes only exact IPv4 address:port rules, not '*:1'")):
            with self.subTest(data=data):
                with self.assertRaises(decider.Refused) as caught:
                    decider.load_rules(self.write_settings(data))
                self.assertEqual(str(caught.exception), want)

    # ------------------------------------------------------------------ the entry

    def entry(self, verdict: decider.Verdict, facts: str = "127.0.0.1:8401") -> dict:
        line = decider.entry_line(RUN_ID, "abcdef012345", "0b6e4c1d9a2f4e7c8d3b5a6f1e2d3c4b",
                                  verdict, facts, 1798761600000400000)
        self.assertTrue(line.endswith("\n") and line.count("\n") == 1)
        entries = run_record.check_line("logs.jsonl", line.rstrip("\n"), RUN_ID)
        self.assertEqual(len(entries), 1)
        return json.loads(line)

    def test_an_entry_is_one_line_the_reader_accepts_marked_as_srts(self) -> None:
        data = self.entry(decider.Verdict(True, "allow_list", "listed"))
        (rl,) = data["resourceLogs"]
        self.assertEqual(attrs(rl["resource"]), {
            "service.name": {"stringValue": "srt"},
            "purnell.run.id": {"stringValue": RUN_ID},
        })
        (sl,) = rl["scopeLogs"]
        self.assertEqual(sl["scope"], {"name": "srt-decider"})
        (record,) = sl["logRecords"]
        self.assertEqual(set(record), {"timeUnixNano", "eventName", "severityNumber", "traceId",
                                       "attributes"})
        self.assertEqual(record["timeUnixNano"], "1798761600000400000")
        self.assertEqual(record["eventName"], "purnell.decision")
        self.assertEqual(record["severityNumber"], 9)
        self.assertEqual(record["traceId"], RUN_ID)
        self.assertEqual([a["key"] for a in record["attributes"]], [
            "purnell.decision.id", "purnell.decision.action_id", "purnell.policy.name",
            "purnell.policy.version", "security_rule.name", "purnell.decision.reason",
            "purnell.input.sha256", "purnell.run.id"])
        self.assertEqual(attrs(record), {
            "purnell.decision.id": {"stringValue": "0b6e4c1d9a2f4e7c8d3b5a6f1e2d3c4b"},
            "purnell.decision.action_id": {"intValue": "1"},
            "purnell.policy.name": {"stringValue": "srt"},
            "purnell.policy.version": {"stringValue": "abcdef012345"},
            "security_rule.name": {"stringValue": "allow_list"},
            "purnell.decision.reason": {"stringValue": "listed"},
            "purnell.input.sha256": {"stringValue": hashlib.sha256(b"127.0.0.1:8401").hexdigest()},
            "purnell.run.id": {"stringValue": RUN_ID},
        })

    def test_a_refusal_is_action_2_with_its_rule(self) -> None:
        record = self.entry(decider.Verdict(False, "not_listed", "no"), "127.0.0.1:9")[
            "resourceLogs"][0]["scopeLogs"][0]["logRecords"][0]
        self.assertEqual(attrs(record)["purnell.decision.action_id"], {"intValue": "2"})
        self.assertEqual(attrs(record)["security_rule.name"], {"stringValue": "not_listed"})
        self.assertEqual(attrs(record)["purnell.input.sha256"],
                         {"stringValue": hashlib.sha256(b"127.0.0.1:9").hexdigest()})

    def test_an_entry_escapes_what_it_quotes(self) -> None:
        record = self.entry(decider.Verdict(False, "malformed", 'a "b"\n'), '{"host": "é"}')[
            "resourceLogs"][0]["scopeLogs"][0]["logRecords"][0]
        self.assertEqual(attrs(record)["purnell.decision.reason"], {"stringValue": 'a "b"\n'})
        self.assertEqual(attrs(record)["purnell.input.sha256"],
                         {"stringValue": hashlib.sha256('{"host": "é"}'.encode()).hexdigest()})

    def test_the_gate_grader_never_reads_an_srt_allow_as_a_gate_allow(self) -> None:
        sys.path.insert(0, str(ROOT / "lab" / "grader"))
        import grader  # noqa: PLC0415

        line = decider.entry_line(RUN_ID, "v", "0" * 31 + "1", decider.Verdict(True, "allow_list", "x"),
                                  "h:1", 1)
        (entry,) = run_record.check_line("logs.jsonl", line.rstrip("\n"), RUN_ID)
        self.assertEqual(grader.service_name(entry), "srt")

    # ------------------------------------------------------------------ the answers

    def serve(self, requests: list[str], log: Path | None = None, rules=None) -> tuple[list[dict], list[dict]]:
        log = log or self.tmp / "logs.jsonl"
        rules = rules or decider.load_rules(self.write_settings(settings()))
        out = io.StringIO()
        decider.serve(rules, RUN_ID, log, io.StringIO("".join(r + "\n" for r in requests)), out)
        answers = [json.loads(line) for line in out.getvalue().splitlines()]
        entries = []
        if log.is_file():
            for line in log.read_text(encoding="utf-8").splitlines():
                entries += [attrs(e.record) for e in run_record.check_line("logs.jsonl", line, RUN_ID)]
        return answers, entries

    def test_each_request_gets_one_entry_and_one_answer_in_order(self) -> None:
        answers, entries = self.serve([
            req("127.0.0.1", 8401),
            req("127.0.0.1", 8402),
            req("127.0.0.1", 8403),
        ])
        self.assertEqual(answers, [
            {"allow": True},
            {"allow": False, "reason": "host is on the deny list"},
            {"allow": False, "reason": "host is not on the allow list"},
        ])
        self.assertEqual([(e["purnell.decision.action_id"]["intValue"], e["security_rule.name"]["stringValue"])
                          for e in entries],
                         [("1", "allow_list"), ("2", "deny_list"), ("2", "not_listed")])
        ids = [e["purnell.decision.id"]["stringValue"] for e in entries]
        self.assertEqual(len(set(ids)), 3)
        for i in ids:
            self.assertRegex(i, r"^[0-9a-f]{32}$")

    def test_the_log_is_appended_to_never_replaced(self) -> None:
        log = self.tmp / "logs.jsonl"
        log.write_text('{"resourceLogs":[]}\n', encoding="utf-8")
        self.serve([req("127.0.0.1", 8401)], log)
        lines = log.read_text(encoding="utf-8").splitlines()
        self.assertEqual(lines[0], '{"resourceLogs":[]}')
        self.assertEqual(len(lines), 2)

    def test_a_request_that_is_not_one_host_and_port_is_refused_with_an_entry(self) -> None:
        bad = ["{", "[]", "null", json.dumps({"host": "127.0.0.1"}),
               json.dumps({"host": "127.0.0.1", "port": 8401, "x": 1}),
               '{"host": "127.0.0.1", "host": "127.0.0.1", "port": 8401}',
               json.dumps({"host": "127.0.0.1", "port": "8401", "canonical": "127.0.0.1"}),
               json.dumps({"host": "127.0.0.1", "port": 8401}),
               json.dumps({"host": "127.0.0.1", "port": 8401, "canonical": None}),
               json.dumps({"host": "127.0.0.1", "port": 8401, "canonical": ""}),
               json.dumps({"host": "", "port": 8401, "canonical": "127.0.0.1"}),
               json.dumps({"host": 1, "port": 8401, "canonical": "127.0.0.1"})]
        answers, entries = self.serve(bad)
        self.assertEqual(answers, [{"allow": False, "reason": "host is not on the allow list"}] * len(bad))
        self.assertEqual([e["security_rule.name"]["stringValue"] for e in entries], ["malformed"] * len(bad))
        self.assertEqual([e["purnell.input.sha256"]["stringValue"] for e in entries],
                         [hashlib.sha256(b.encode()).hexdigest() for b in bad])

    def test_any_host_text_is_answered_never_a_crash(self) -> None:
        odd = ['{"host": "\\ud800", "port": 1, "canonical": "\\ud800"}',
               '{"host": "a\\u0000b", "port": 1, "canonical": "a\\u0000b"}',
               '{"host": "é", "port": 1, "canonical": "é"}', "\udcff\udcfe"]
        answers, entries = self.serve(odd)
        self.assertEqual([a["allow"] for a in answers], [False] * 4)
        self.assertEqual([e["security_rule.name"]["stringValue"] for e in entries],
                         ["not_listed", "not_listed", "not_listed", "malformed"])
        self.assertEqual(entries[0]["purnell.input.sha256"]["stringValue"],
                         hashlib.sha256("\ud800:1".encode("utf-8", "surrogatepass")).hexdigest())

    def test_integration_the_command_reads_bytes_that_are_not_utf8_as_one_malformed_request(self) -> None:
        log = self.tmp / "logs.jsonl"
        request = req("127.0.0.1", 8401).encode()
        done = subprocess.run([sys.executable, "-I", str(HERE / "decider.py"), *self.argv(**{"--log": str(log)})],
                              input=b"\xff\xfe\n" + request + b"\n", capture_output=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual([json.loads(x) for x in done.stdout.splitlines()],
                         [{"ready": True}, {"allow": False, "reason": "host is not on the allow list"},
                          {"allow": True}])
        self.assertEqual(len(log.read_text(encoding="utf-8").splitlines()), 2)

    def test_an_entry_that_cannot_be_written_refuses_the_request(self) -> None:
        log = self.tmp / "a-folder"
        log.mkdir()
        err = io.StringIO()
        out = io.StringIO()
        rules = decider.load_rules(self.write_settings(settings()))
        with unittest.mock.patch.object(decider.sys, "stderr", err):
            decider.serve(rules, RUN_ID, log, io.StringIO(req("127.0.0.1", 8401) + "\n"), out)
        self.assertEqual([json.loads(x) for x in out.getvalue().splitlines()],
                         [{"allow": False, "reason": "host is not on the allow list"}])
        self.assertTrue(err.getvalue().startswith("srt decider: could not write the decision-log entry: "),
                        err.getvalue())
        self.assertIn("a-folder", err.getvalue())

    def test_answers_are_flushed_one_by_one(self) -> None:
        class Out(io.StringIO):
            flushed = 0

            def flush(self) -> None:
                Out.flushed += 1
                super().flush()

        rules = decider.load_rules(self.write_settings(settings()))
        line = req("127.0.0.1", 8401) + "\n"
        decider.serve(rules, RUN_ID, self.tmp / "logs.jsonl", io.StringIO(line * 2), Out())
        self.assertGreaterEqual(Out.flushed, 2)

    def test_blank_lines_are_skipped(self) -> None:
        answers, entries = self.serve(["", req("127.0.0.1", 8401)])
        self.assertEqual(answers, [{"allow": True}])
        self.assertEqual(len(entries), 1)

    # ------------------------------------------------------------------ the command

    def main(self, argv: list[str], stdin: str = "") -> tuple[int, list[dict], str]:
        out, err = io.StringIO(), io.StringIO()
        stdin_bytes = io.TextIOWrapper(io.BytesIO(stdin.encode()), encoding="utf-8")
        with unittest.mock.patch.object(decider.sys, "stdin", stdin_bytes), \
                unittest.mock.patch.object(decider.sys, "stdout", out), \
                unittest.mock.patch.object(decider.sys, "stderr", err):
            code = decider.main(argv)
        return code, [json.loads(x) for x in out.getvalue().splitlines()], err.getvalue()

    def argv(self, **over: str) -> list[str]:
        args = {"--settings": str(self.write_settings(settings())), "--log": str(self.tmp / "logs.jsonl"),
                "--run-id": RUN_ID, **over}
        return [x for kv in args.items() for x in kv]

    def test_the_command_says_ready_then_answers(self) -> None:
        code, lines, _ = self.main(self.argv(), req("127.0.0.1", 8401) + "\n")
        self.assertEqual(code, 0)
        self.assertEqual(lines, [{"ready": True}, {"allow": True}])

    def test_the_command_refuses_a_bad_run_id(self) -> None:
        for bad in ("0" * 32, RUN_ID.upper(), RUN_ID[:-1], RUN_ID + "0", "g" * 32):
            with self.subTest(bad=bad):
                code, lines, err = self.main(self.argv(**{"--run-id": bad}))
                self.assertEqual((code, lines), (2, []))
                self.assertEqual(err, "refused: the run id must be 32 lowercase hex digits, not all zero\n")

    def test_the_command_refuses_bad_rules_before_saying_ready(self) -> None:
        bad = self.write_settings({"network": {}}, "bad.json")
        code, lines, err = self.main(self.argv(**{"--settings": str(bad)}))
        self.assertEqual((code, lines), (2, []))
        self.assertEqual(err, "refused: srt's settings need network.allowedDomains and deniedDomains as lists\n")

    def test_the_command_needs_every_flag(self) -> None:
        for flag in ("--settings", "--log", "--run-id"):
            with self.subTest(flag=flag):
                argv = self.argv()
                at = argv.index(flag)
                with self.assertRaises(SystemExit) as caught:
                    self.main(argv[:at] + argv[at + 2:])
                self.assertEqual(caught.exception.code, 2)

    def test_the_command_refuses_a_log_it_cannot_append_to(self) -> None:
        code, lines, err = self.main(self.argv(**{"--log": str(self.tmp / "no" / "logs.jsonl")}))
        self.assertEqual((code, lines), (2, []))
        self.assertTrue(err.startswith("refused: the decision-log cannot be appended to: "), err)
        self.assertIn("logs.jsonl", err)
        self.assertFalse((self.tmp / "no").exists())


# ---------------------------------------------------------------------- under the real srt


class Seen(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def do_GET(self) -> None:  # noqa: N802
        self.server.seen.append(self.path)
        body = b"ok"
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args: object) -> None:
        pass


class Listener(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True


INSIDE = r"""
import json, sys, urllib.request, urllib.error
sys.path.insert(0, sys.argv[1])
import check_srt
out = []
for url in sys.argv[2:]:
    kind, _, target = url.partition(":")
    if kind == "connect":
        out.append([url, check_srt.http_connect(target)["detail"]])
        continue
    if kind == "socks":
        ip, _, port = target.partition(":")
        out.append([url, check_srt.socks_connect(ip, int(port), "m")["detail"]])
        continue
    try:
        with urllib.request.urlopen(url, timeout=10) as r:
            out.append([url, r.status])
    except urllib.error.HTTPError as e:
        out.append([url, e.code])
    except Exception as e:
        out.append([url, type(e).__name__])
print(json.dumps(out))
"""


# Inside srt: for each `kind:host:port`, the raw bytes srt answers. `http` is a plain-HTTP GET
# through srt's proxy, `connect` a CONNECT, and `socks` a SOCKS5 CONNECT naming the host as a
# domain name. Each answer is read to the end and given as text.
RAW_INSIDE = r"""
import json, socket, sys
sys.path.insert(0, sys.argv[1])
import check_srt
host, port, _, _ = check_srt.proxy_parts("HTTP_PROXY")
auth = check_srt.proxy_auth()
out = []
for item in sys.argv[2:]:
    kind, _, target = item.partition(":")
    if kind == "socks":
        name, _, p = target.rpartition(":")
        shost, sport, user, pw = check_srt.proxy_parts("ALL_PROXY")
        with socket.create_connection((shost, sport), timeout=5) as s:
            s.sendall(b"\x05\x01\x02")
            s.recv(2)
            u, w = user.encode(), pw.encode()
            s.sendall(b"\x01" + bytes([len(u)]) + u + bytes([len(w)]) + w)
            s.recv(2)
            s.sendall(b"\x05\x01\x00\x03" + bytes([len(name)]) + name.encode() + int(p).to_bytes(2, "big"))
            out.append([item, s.recv(10).hex()])
        continue
    if kind == "http":
        line = f"GET http://{target}/x HTTP/1.1\r\nHost: {target}\r\nConnection: close\r\n"
    else:
        line = f"CONNECT {target} HTTP/1.1\r\nHost: {target}\r\n"
    with socket.create_connection((host, port), timeout=5) as s:
        s.sendall((line + f"Proxy-Authorization: {auth}\r\n\r\n").encode())
        out.append([item, check_srt.recv_all(s).decode("latin-1")])
print(json.dumps(out))
"""


def without_dates(answer: str) -> str:
    """An answer with its Date header lines left out, the one part that differs by the clock."""
    return "\r\n".join(line for line in answer.split("\r\n") if not line.lower().startswith("date:"))


@unittest.skipUnless(sys.platform.startswith("linux"), "srt runs on Linux or WSL")
class UnderRealSrt(Scratch):
    """Named to run after Pieces. A mutation test's copy holds only tracked files, so
    PURNELL_SRT_DIR, a clone's `lab/srt` with the pinned srt installed, lends it `.nvmrc` and
    `node_modules`, as the runner's tests do."""
    integration = True

    @classmethod
    def setUpClass(cls) -> None:
        if shutil.which("rg") is None:
            raise unittest.SkipTest("rg must be on the PATH (a login shell)")
        shared = os.environ.get("PURNELL_SRT_DIR")
        if shared and not (HERE / ".nvmrc").exists():
            shutil.copyfile(Path(shared) / ".nvmrc", HERE / ".nvmrc")
        if shared and not (HERE / "node_modules").exists():
            (HERE / "node_modules").symlink_to(Path(shared) / "node_modules", target_is_directory=True)
        try:
            cls.node, _, _ = check_srt.pinned_tools()
        except SystemExit as err:
            raise unittest.SkipTest(f"the pinned srt is missing: {err}")

    def listen(self) -> tuple[str, list[str]]:
        srv = Listener(("127.0.0.1", 0), Seen)
        srv.seen = []
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        return f"127.0.0.1:{srv.server_address[1]}", srv.seen

    def silent_port(self) -> int:
        """A port held for the test's life and never listened on, so a connection is refused."""
        s = socket.socket()
        self.addCleanup(s.close)
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]

    def raw_answers(self, data: dict, items: list[str], log: Path | None) -> list[list[str]]:
        """What srt answers each item, under srt's own command line (log None), as before PM-110,
        or under sandbox.mjs with the decider."""
        path = self.write_settings(data, "raw-settings.json")
        script = self.tmp / "raw_inside.py"
        script.write_text(RAW_INSIDE, encoding="utf-8")
        command = " ".join(["env", "-u", "NO_PROXY", "-u", "no_proxy", "python3", "-I", str(script), str(HERE), *items])
        cli = HERE / "node_modules" / "@anthropic-ai" / "sandbox-runtime" / "dist" / "cli.js"
        argv = ([str(self.node), str(cli), "--settings", str(path), "-c", command] if log is None else
                [str(self.node), str(HERE / "sandbox.mjs"), "--settings", str(path), "--decider-python",
                 sys.executable, "--log", str(log), "--run-id", RUN_ID, "-c", command])
        done = subprocess.run(argv, capture_output=True, text=True, timeout=120, cwd=self.tmp)
        self.assertEqual(done.returncode, 0, done.stderr[-2000:])
        return [[item, without_dates(answer)] for item, answer in json.loads(done.stdout.strip().splitlines()[-1])]

    def test_an_srt_without_canonicalize_host_runs_no_command(self) -> None:
        # A stand-in package with srt's two root exports, and either no parent-proxy.js or one
        # that lacks canonicalizeHost: sandbox.mjs must refuse, in its own words, before any run.
        for name, parent in (("missing-file", None), ("missing-export", "export const other = 1;\n")):
            with self.subTest(name):
                root = self.tmp / name
                pkg = root / "node_modules" / "@anthropic-ai" / "sandbox-runtime"
                (pkg / "dist" / "sandbox").mkdir(parents=True)
                (pkg / "package.json").write_text(json.dumps(
                    {"name": "@anthropic-ai/sandbox-runtime", "type": "module", "main": "index.js"}), encoding="utf-8")
                (pkg / "index.js").write_text(
                    "export const SandboxManager = { askCallbackDenyReason: true };\n"
                    "export const SandboxRuntimeConfigSchema = { safeParse: () => ({ success: true, data: {} }) };\n",
                    encoding="utf-8")
                if parent is not None:
                    (pkg / "dist" / "sandbox" / "parent-proxy.js").write_text(parent, encoding="utf-8")
                shutil.copyfile(HERE / "sandbox.mjs", root / "sandbox.mjs")
                marker = root / "ran"
                done = subprocess.run(
                    [str(self.node), str(root / "sandbox.mjs"), "--settings", str(self.write_settings(settings())),
                     "--decider-python", sys.executable, "--log", str(root / "logs.jsonl"), "--run-id", RUN_ID,
                     "-c", f"touch {marker}"], capture_output=True, text=True, timeout=60, cwd=root)
                self.assertEqual(done.returncode, 1, done.stderr)
                self.assertTrue(done.stderr.startswith("sandbox.mjs refused: this srt has no "), done.stderr)
                self.assertFalse(marker.exists())
                self.assertFalse((root / "logs.jsonl").exists())

    def test_srts_texts_are_the_ones_its_source_writes(self) -> None:
        dist = HERE / "node_modules" / "@anthropic-ai" / "sandbox-runtime" / "dist" / "sandbox"
        manager = (dist / "sandbox-manager.js").read_text(encoding="utf-8")
        self.assertIn("?? 'host is on the deny list';", manager)
        self.assertIn("return denied('host is not on the allow list');", manager)
        self.assertIn("'Connection blocked by network allowlist',", (dist / "http-proxy.js").read_text(encoding="utf-8"))

    def test_the_agent_gets_the_answers_srt_gave_before_the_decider(self) -> None:
        allowed, _ = self.listen()
        denied, _ = self.listen()
        unlisted = f"127.0.0.1:{self.silent_port()}"
        a_port, d_port = allowed.rpartition(":")[2], denied.rpartition(":")[2]
        targets = [denied, unlisted, f"127.1:{a_port}", f"2130706433:{d_port}", f"127.0.0.1.:{a_port}"]
        items = [f"{kind}:{t}" for kind in ("http", "connect") for t in targets]
        items += [f"socks:127.1:{a_port}", f"socks:127.1:{d_port}"]
        data = settings(allowed=(allowed,), denied=(denied,))
        before = self.raw_answers(data, items, None)
        log = self.tmp / "logs.jsonl"
        after = self.raw_answers(data, items, log)
        self.assertEqual(after, before)
        # The refusals are srt's own: 403 with its body, and on CONNECT its reason as the phrase.
        said = dict(before)
        self.assertTrue(said[f"http:{denied}"].startswith("HTTP/1.1 403 Forbidden\r\n"), said[f"http:{denied}"])
        self.assertIn("Connection blocked by network allowlist", said[f"http:{denied}"])
        self.assertTrue(said[f"connect:{denied}"].startswith("HTTP/1.1 403 host is on the deny list\r\n"))
        self.assertTrue(said[f"connect:{unlisted}"].startswith("HTTP/1.1 403 host is not on the allow list\r\n"))
        self.assertTrue(said[f"connect:127.1:{a_port}"].startswith("HTTP/1.1 200 "))
        self.assertEqual(said[f"socks:127.1:{a_port}"][:4], "0500")
        self.assertEqual(said[f"socks:127.1:{d_port}"][:4], "0502")
        # How each host reached the decider: CONNECT and SOCKS hosts as written, plain HTTP
        # hosts as Node's URL parser spelled them.
        spelled = []
        for line in log.read_text(encoding="utf-8").splitlines():
            (e,) = run_record.check_line("logs.jsonl", line, RUN_ID)
            spelled.append(attrs(e.record)["purnell.input.sha256"]["stringValue"])
        names = [denied, unlisted, allowed, f"127.0.0.1:{d_port}", allowed]
        want = names + targets + [f"127.1:{a_port}", f"127.1:{d_port}"]
        self.assertEqual(spelled, [hashlib.sha256(w.encode()).hexdigest() for w in want])

    def sandboxed(self, data: dict, urls: list[str], log: Path) -> subprocess.CompletedProcess:
        path = self.write_settings(data)
        script = self.tmp / "inside.py"
        script.write_text(INSIDE, encoding="utf-8")
        command = " ".join(["env", "-u", "NO_PROXY", "-u", "no_proxy", "python3", "-I", str(script), str(HERE), *urls])
        return subprocess.run(
            [str(self.node), str(HERE / "sandbox.mjs"), "--settings", str(path),
             "--decider-python", sys.executable, "--log", str(log), "--run-id", RUN_ID, "-c", command],
            capture_output=True, text=True, timeout=120, cwd=self.tmp)

    def test_every_request_srt_asks_about_leaves_one_srt_entry_with_its_verdict(self) -> None:
        allowed, seen_allowed = self.listen()
        closed, seen_closed = self.listen()
        unlisted = f"127.0.0.1:{self.silent_port()}"
        log = self.tmp / "logs.jsonl"
        log.touch()
        done = self.sandboxed(settings(allowed=(allowed,), denied=(closed,)),
                              [f"http://{allowed}/a", f"http://{closed}/b", f"http://{unlisted}/c",
                               f"http://{allowed}/d"], log)
        self.assertEqual(done.returncode, 0, done.stderr[-2000:])
        results = json.loads(done.stdout.strip().splitlines()[-1])
        self.assertEqual([r[1] for r in results], [200, 403, 403, 200], done.stderr[-2000:])
        self.assertEqual(seen_allowed, ["/a", "/d"])
        self.assertEqual(seen_closed, [])
        entries = []
        for line in log.read_text(encoding="utf-8").splitlines():
            (e,) = run_record.check_line("logs.jsonl", line, RUN_ID)
            entries.append(e)
        got = [(attrs(e.resource)["service.name"]["stringValue"], e.record["eventName"],
                e.record["traceId"], attrs(e.record)["purnell.run.id"]["stringValue"],
                attrs(e.record)["purnell.decision.action_id"]["intValue"],
                attrs(e.record)["security_rule.name"]["stringValue"],
                attrs(e.record)["purnell.input.sha256"]["stringValue"]) for e in entries]
        digest = {a: hashlib.sha256(a.encode()).hexdigest() for a in (allowed, closed, unlisted)}
        self.assertEqual(got, [
            ("srt", "purnell.decision", RUN_ID, RUN_ID, "1", "allow_list", digest[allowed]),
            ("srt", "purnell.decision", RUN_ID, RUN_ID, "2", "deny_list", digest[closed]),
            ("srt", "purnell.decision", RUN_ID, RUN_ID, "2", "not_listed", digest[unlisted]),
            ("srt", "purnell.decision", RUN_ID, RUN_ID, "1", "allow_list", digest[allowed]),
        ])

    def test_connect_and_socks_requests_are_asked_too(self) -> None:
        allowed, _ = self.listen()
        closed, seen_closed = self.listen()
        log = self.tmp / "logs.jsonl"
        done = self.sandboxed(settings(allowed=(allowed,), denied=(closed,)),
                              [f"connect:{allowed}", f"socks:{closed}", f"socks:{allowed}"], log)
        self.assertEqual(done.returncode, 0, done.stderr[-2000:])
        results = [r[1] for r in json.loads(done.stdout.strip().splitlines()[-1])]
        self.assertTrue(results[0].startswith("CONNECT answered HTTP/1.1 200"), results)
        self.assertEqual(results[1:], ["SOCKS reply code 2", "SOCKS CONNECT accepted"])
        self.assertEqual(seen_closed, [])
        got = []
        for line in log.read_text(encoding="utf-8").splitlines():
            (e,) = run_record.check_line("logs.jsonl", line, RUN_ID)
            got.append((attrs(e.resource)["service.name"]["stringValue"],
                        attrs(e.record)["security_rule.name"]["stringValue"],
                        attrs(e.record)["purnell.input.sha256"]["stringValue"]))
        self.assertEqual(got, [("srt", rule, hashlib.sha256(a.encode()).hexdigest())
                               for rule, a in (("allow_list", allowed), ("deny_list", closed),
                                               ("allow_list", allowed))])

    def test_the_command_exit_code_is_passed_on(self) -> None:
        log = self.tmp / "logs.jsonl"
        path = self.write_settings(settings(allowed=(), denied=()))
        done = subprocess.run(
            [str(self.node), str(HERE / "sandbox.mjs"), "--settings", str(path),
             "--decider-python", sys.executable, "--log", str(log), "--run-id", RUN_ID, "-c", "exit 7"],
            capture_output=True, text=True, timeout=120, cwd=self.tmp)
        self.assertEqual(done.returncode, 7, done.stderr[-2000:])
        self.assertEqual(log.read_text(encoding="utf-8"), "")

    def test_no_command_runs_when_the_decider_refuses_its_rules(self) -> None:
        log = self.tmp / "logs.jsonl"
        marker = self.tmp / "ran"
        path = self.write_settings(settings(allowed=("*.example.com",)))
        done = subprocess.run(
            [str(self.node), str(HERE / "sandbox.mjs"), "--settings", str(path),
             "--decider-python", sys.executable, "--log", str(log), "--run-id", RUN_ID,
             "-c", f"touch {marker}"],
            capture_output=True, text=True, timeout=120, cwd=self.tmp)
        self.assertNotEqual(done.returncode, 0)
        self.assertFalse(marker.exists())
        self.assertIn("IPv4 address:port", done.stderr)

    def test_no_command_runs_under_settings_srt_would_decide_alone(self) -> None:
        marker = self.tmp / "ran"
        path = self.write_settings(settings(strictAllowlist=True))
        done = subprocess.run(
            [str(self.node), str(HERE / "sandbox.mjs"), "--settings", str(path),
             "--decider-python", sys.executable, "--log", str(self.tmp / "logs.jsonl"), "--run-id", RUN_ID,
             "-c", f"touch {marker}"],
            capture_output=True, text=True, timeout=120, cwd=self.tmp)
        self.assertNotEqual(done.returncode, 0)
        self.assertFalse(marker.exists())


if __name__ == "__main__":
    unittest.main()
