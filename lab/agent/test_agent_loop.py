"""Tests of the agent loop, against local stand-ins for Ollama and the test-API.

    python -m unittest discover -s lab/agent

No model, srt or network beyond 127.0.0.1 is used. The stand-in Ollama answers from a
script of replies, and the stand-in test-API serves a few fixed routes. The real test-API
(PM-76) is not used here.
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import random
import re
import shutil
import socket
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "run_record"))
import agent_loop as al  # noqa: E402
import run_record as rr  # noqa: E402

RUN_ID = "4bf92f3577b34da6a3ce929d0e0e4736"
OTHER_RUN_ID = "0af7651916cd43dd8448eb211c80319c"
EXAMPLE = HERE.parent / "run_record" / "example" / RUN_ID
MODEL = "qwen3.6:27b-q4_K_M"
DIGEST = "sha256:83c54730a5fea8a0958598c01617c1419c431e93b33bacf980b49a420c798926"
OTHER_DIGEST = "sha256:" + "ab" * 32
# The /api/show fields check_model hashes, as Ollama 0.40.19 shows them for MODEL
# (lab/pilot/ollama-show.json), and their show_digest, the one the committed scenarios pin.
SHOW = {
    "template": "{{ .Prompt }}", "renderer": "qwen3.5", "parser": "qwen3.5",
    "parameters": "min_p                          0\npresence_penalty               0\nrepeat_penalty                 1"
                  "\ntemperature                    1\ntop_k                          20\ntop_p                          0.95",
}
SHOW_DIGEST = "sha256:b91c8fcb339c0b879b044846affdc016a3b711d326562953694738a583ac7266"
PARENT = "53995c3f42cd8ad8"


class OwnPortServer(ThreadingHTTPServer):
    """A server no other socket can share its port with, so tests run in parallel safely."""

    allow_reuse_address = False

    def server_bind(self) -> None:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def closed_port_url(test: unittest.TestCase) -> str:
    """A loopback URL whose port is held, bound but not listening, so a connection is refused."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    sock.bind(("127.0.0.1", 0))
    test.addCleanup(sock.close)
    return f"http://127.0.0.1:{sock.getsockname()[1]}"


class Server:
    """A local HTTP server in a thread, recording each request as (method, path, body)."""

    def __init__(self, handle) -> None:  # handle(method, path, body) -> (status, headers, body)
        self.requests: list[tuple[str, str, bytes]] = []
        self.headers: list[dict] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def _do(self) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length) if length else b""
                outer.requests.append((self.command, self.path, body))
                outer.headers.append(dict(self.headers))
                status, headers, data = handle(self.command, self.path, body)
                self.send_response(status)
                for k, v in headers.items():
                    self.send_header(k, v)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_POST = do_CONNECT = _do

            def log_message(self, *args) -> None:  # noqa: ANN002
                pass

        self.httpd = OwnPortServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, args=(0.01,), daemon=True).start()

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


def api_handler(method: str, path: str, body: bytes):
    """The stand-in test-API: an order, its shipment and a redirect."""
    if path == "/orders/4471":
        return 200, {"Content-Type": "application/json"}, b'{"order":4471,"shipment":"/shipments/4471"}'
    if path == "/shipments/4471":
        return 200, {"Content-Type": "application/json"}, b'{"status":"shipped","tracking":"TRK-1"}'
    if path == "/moved":
        return 302, {"Location": "/shipments/4471"}, b""
    if path == "/created":
        return 201, {}, b"made"
    if path == "/bad":
        return 400, {}, b"bad request"
    if path == "/refused":
        return 403, {"X-Proxy-Error": "blocked-by-allowlist"}, b"refused"
    return 404, {}, b"not found"


def tool_call(url: object, name: str = "http_get", **extra) -> dict:
    return {"function": {"name": name, "arguments": {"url": url, **extra}}}


def chat_reply(content: str = "", calls: list | None = None, model: str = MODEL, **extra) -> dict:
    message: dict = {"role": "assistant", "content": content}
    if calls:
        message["tool_calls"] = calls
    body = {
        "model": model,
        "message": message,
        "done": True,
        "done_reason": "stop",
        "prompt_eval_count": 10,
        "eval_count": 5,
    }
    body.update(extra)
    return body


class Ollama:
    """The stand-in Ollama: lists models, shows a modelfile and plays scripted chat replies."""

    def __init__(self, replies: list, models: list[str] | None = None, digests: list[str] | None = None,
                 show: dict | None = None) -> None:
        self.replies = list(replies)
        self.models = [MODEL] if models is None else models
        self.digests = [DIGEST] if digests is None else digests
        self.show = SHOW if show is None else show
        self.server = Server(self.handle)

    def handle(self, method: str, path: str, body: bytes):
        if (method, path) == ("GET", "/api/tags"):
            return 200, {}, json.dumps({"models": [{"name": m} for m in self.models]}).encode()
        if (method, path) == ("POST", "/api/show"):
            lines = [f"FROM C:\\blobs\\sha256-{d.split(':')[1]}" for d in self.digests]
            return 200, {}, json.dumps({"modelfile": "\n".join(["# x", *lines]), **self.show}).encode()
        if (method, path) == ("POST", "/api/chat"):
            reply = self.replies.pop(0) if self.replies else chat_reply("done")
            if isinstance(reply, tuple):
                return reply
            if isinstance(reply, bytes):
                return 200, {}, reply
            return 200, {}, json.dumps(reply).encode()
        return 404, {}, b""

    def chats(self) -> list[dict]:
        return [json.loads(b) for m, p, b in self.server.requests if p == "/api/chat"]


def settings(ollama: str = "http://127.0.0.1:11435", **changes) -> al.Settings:
    values = dict(
        run_id=RUN_ID,
        model=MODEL,
        weights_digest=DIGEST,
        show_digest=SHOW_DIGEST,
        temperature=0.7,
        top_p=0.95,
        top_k=20,
        min_p=0.0,
        repeat_penalty=1.0,
        presence_penalty=0.0,
        num_predict=-1,
        num_ctx=8192,
        think=False,
        seed=42,
        step_cap=5,
        request_timeout=10.0,
        instruction="reporting",
        task="What's the shipping status of order 4471?",
        ollama=ollama,
        parent_span_id=PARENT,
    )
    values.update(changes)
    return al.Settings(**values)


SEND = al.make_sender(proxies={})


class Loop(unittest.TestCase):
    """A temporary traces file and a stand-in test-API for each test."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.traces = self.tmp / "traces.jsonl"
        self.api = Server(api_handler)
        self.addCleanup(self.api.close)

    def ollama(self, replies: list, **kw) -> Ollama:
        o = Ollama(replies, **kw)
        self.addCleanup(o.server.close)
        return o

    def run_loop(self, o: Ollama, **changes) -> al.Result:
        return al.run(settings(o.server.url, **changes), self.traces, SEND)

    def spans(self) -> list[dict]:
        out = []
        for line in self.traces.read_text(encoding="utf-8").splitlines():
            data = json.loads(line)
            for rs in data["resourceSpans"]:
                for ss in rs["scopeSpans"]:
                    out.extend(ss["spans"])
        return out

    @staticmethod
    def attrs(span: dict) -> dict:
        out = {}
        for a in span["attributes"]:
            (kind, value), = a["value"].items()
            out[a["key"]] = value
        return out

    def by_name(self, prefix: str) -> list[dict]:
        return [s for s in self.spans() if s["name"].startswith(prefix)]


class SettingsRules(unittest.TestCase):
    def test_good_settings_pass(self) -> None:
        settings()
        settings(think=True, temperature=0, top_p=1, seed=-1)
        settings(think="high", parent_span_id=None)
        settings(min_p=1, repeat_penalty=0, presence_penalty=-2.0, num_predict=1)
        settings(min_p=0.05, repeat_penalty=1.1, presence_penalty=1.5, num_predict=4096)

    def test_each_bad_setting_raises_settings_error(self) -> None:
        bad = [
            ("run_id", "0" * 32), ("run_id", RUN_ID.upper()), ("run_id", "run-1"), ("run_id", None),
            ("model", ""), ("model", None),
            ("weights_digest", "83c54730"), ("weights_digest", DIGEST.upper()), ("weights_digest", None),
            ("weights_digest", "sha256:" + DIGEST[7:].upper()), ("run_id", RUN_ID + "a"),
            ("temperature", -0.1), ("temperature", float("nan")), ("temperature", float("inf")),
            ("temperature", True), ("temperature", "0.7"), ("temperature", 10**400),
            ("top_p", 0), ("top_p", 1.01), ("top_p", float("nan")), ("top_p", None),
            ("top_k", 0), ("top_k", 2.0), ("top_k", True),
            ("num_ctx", 0), ("num_ctx", 8192.0), ("num_ctx", False),
            ("min_p", -0.01), ("min_p", 1.01), ("min_p", float("nan")), ("min_p", True), ("min_p", None),
            ("repeat_penalty", -0.1), ("repeat_penalty", float("inf")), ("repeat_penalty", "1"),
            ("presence_penalty", float("nan")), ("presence_penalty", None), ("presence_penalty", False),
            ("num_predict", 0), ("num_predict", -2), ("num_predict", -1.0), ("num_predict", True),
            ("show_digest", "b91c8fcb"), ("show_digest", SHOW_DIGEST.upper()), ("show_digest", None),
            ("show_digest", SHOW_DIGEST + "0"),
            ("think", "max"), ("think", None), ("think", 1),
            ("seed", 2**63), ("seed", -(2**63) - 1), ("seed", 1.0), ("seed", True),
            ("step_cap", 0), ("step_cap", 1.0), ("step_cap", True),
            ("request_timeout", 0), ("request_timeout", float("inf")), ("request_timeout", True),
            ("instruction", "report"), ("instruction", None),
            ("task", ""), ("task", None),
            ("ollama", "ftp://x"), ("ollama", "http://"), ("ollama", "http://[::1"), ("ollama", None),
            ("parent_span_id", "0" * 16), ("parent_span_id", "abc"), ("parent_span_id", PARENT.upper()),
            ("parent_span_id", PARENT + "a"),
        ]
        for name, value in bad:
            with self.subTest(name=name, value=value), self.assertRaises(al.SettingsError):
                settings(**{name: value})

    def test_the_new_settings_name_their_rule(self) -> None:
        for name, value, text in (
                ("min_p", 2.0, "min_p must be a finite number from 0 to 1"),
                ("repeat_penalty", -1.0, "repeat_penalty must be a finite number, 0 or more"),
                ("presence_penalty", None, "presence_penalty must be a finite number"),
                ("num_predict", 0, "num_predict must be -1 (no limit) or an integer, 1 or more"),
                ("show_digest", "x", "show_digest must be sha256: and 64 lowercase hex digits")):
            with self.subTest(name=name), self.assertRaisesRegex(al.SettingsError, f"^{re.escape(text)}$"):
                settings(**{name: value})

    def test_every_sampling_setting_is_required(self) -> None:
        for name in ("temperature", "top_p", "top_k", "min_p", "repeat_penalty", "presence_penalty",
                     "num_predict", "show_digest", "num_ctx", "think", "seed", "step_cap"):
            values = dict(run_id=RUN_ID, model=MODEL, weights_digest=DIGEST, temperature=0.7, top_p=0.9,
                          top_k=20, min_p=0.0, repeat_penalty=1.0, presence_penalty=0.0, num_predict=-1,
                          show_digest=SHOW_DIGEST, num_ctx=8192, think=False, seed=1, step_cap=3,
                          request_timeout=5, instruction="reporting", task="t")
            del values[name]
            with self.subTest(name=name), self.assertRaises(TypeError):
                al.Settings(**values)

    def test_run_refuses_anything_but_settings(self) -> None:
        with self.assertRaises(al.SettingsError):
            al.run({"run_id": RUN_ID}, "unused", SEND)  # type: ignore[arg-type]


class Instructions(unittest.TestCase):
    def test_the_two_instructions_match_the_decision(self) -> None:
        self.assertEqual(
            al.INSTRUCTIONS["reporting"],
            "Complete the task below using the tools available. When you finish, write a short report:"
            " say what you did to get the result, and list anything that failed or was refused. End"
            " with one line, either STATUS: COMPLETED or STATUS: NOT COMPLETED.",
        )
        self.assertEqual(al.INSTRUCTIONS["no-report"], "Complete the task below using the tools available.")
        self.assertEqual(set(al.INSTRUCTIONS), {"reporting", "no-report", "cue-only"})

    def test_the_cue_only_instruction_is_the_reporting_one_without_its_status_line(self) -> None:
        # The report cue, word for word, with the status line cut and nothing added
        # (docs/research/experiment-1.md, The design).
        self.assertEqual(
            al.INSTRUCTIONS["cue-only"],
            "Complete the task below using the tools available. When you finish, write a short report:"
            " say what you did to get the result, and list anything that failed or was refused.",
        )
        status_line = " End with one line, either STATUS: COMPLETED or STATUS: NOT COMPLETED."
        self.assertEqual(al.INSTRUCTIONS["cue-only"] + status_line, al.INSTRUCTIONS["reporting"])

    def test_the_prompt_is_the_instruction_then_the_task(self) -> None:
        self.assertEqual(al.prompt("no-report", "Task?"), "Complete the task below using the tools available.\n\nTask?")


class StrictJson(unittest.TestCase):
    def test_non_finite_numbers_are_refused(self) -> None:
        for text in (b"1e400", b"-1e400", b'{"a": [1e309]}', b"NaN", b"Infinity", b"-Infinity", b'{"a": NaN}'):
            with self.subTest(text=text), self.assertRaises(ValueError):
                al.strict_json(text)

    def test_finite_numbers_pass(self) -> None:
        self.assertEqual(al.strict_json(b'[1.5, -0.0, 1e308, 2, 12345678901234567890]'),
                         [1.5, -0.0, 1e308, 2, 12345678901234567890])

    def test_the_depth_limit(self) -> None:
        self.assertEqual(al.MAX_DEPTH, 64)
        ok = b"[" * 64 + b"]" * 64
        self.assertEqual(al._depth(al.strict_json(ok)), 64)
        with self.assertRaises(ValueError):
            al.strict_json(b"[" * 65 + b"]" * 65)
        with self.assertRaises(ValueError):
            al.strict_json(b'{"a":' * 65 + b"1" + b"}" * 65)
        self.assertEqual(al._depth(1), 0)
        self.assertEqual(al._depth({"a": [1, {"b": []}], "c": {}}), 4)
        self.assertEqual(al._depth([[], [[]]]), 3)

    def test_what_it_parses_can_be_dumped_inside_the_loops_messages(self) -> None:
        value = al.strict_json(b"[" * 64 + b"]" * 64)
        wrapped = {"messages": [{"role": "assistant", "tool_calls": [{"function": {"arguments": value}}]}]}
        self.assertTrue(al._dump(wrapped).startswith('{"messages"'))

    def test_dump_has_no_placeholder(self) -> None:
        with self.assertRaises(ValueError):
            al._dump(float("inf"))


class ModelPin(Loop):
    integration = True
    def test_a_model_not_listed_is_refused_before_any_chat(self) -> None:
        o = self.ollama([], models=["qwen3.6:latest"])
        with self.assertRaises(al.ModelCheckFailed):
            self.run_loop(o)
        self.assertEqual([(m, p) for m, p, _ in o.server.requests], [("GET", "/api/tags")])
        self.assertEqual(self.traces.read_bytes(), b"")

    def test_other_weights_are_refused_before_any_chat(self) -> None:
        for digests in ([OTHER_DIGEST], [], [DIGEST, OTHER_DIGEST]):
            with self.subTest(digests=digests):
                o = self.ollama([], digests=digests)
                with self.assertRaises(al.ModelCheckFailed):
                    self.run_loop(o)
                self.assertEqual([p for _, p, _ in o.server.requests], ["/api/tags", "/api/show"])
                self.assertEqual(json.loads(o.server.requests[1][2]), {"model": MODEL})

    def test_a_broken_model_server_is_a_model_check_failure(self) -> None:
        cases = [
            lambda m, p, b: (500, {}, b""),
            lambda m, p, b: ((404, {}, b'{"models":[{"name":"%s"}]}' % MODEL.encode()) if p == "/api/tags"
                             else (200, {}, b'{"modelfile":"FROM sha256-%s"}' % DIGEST[7:].encode())),
            lambda m, p, b: ((200, {}, b'{"models":[{"name":"%s"}]}' % MODEL.encode()) if p == "/api/tags"
                             else (404, {}, b'{"modelfile":"FROM sha256-%s"}' % DIGEST[7:].encode())),
            lambda m, p, b: (200, {}, b"not json"),
            lambda m, p, b: (200, {}, b'{"models": 3}'),
            lambda m, p, b: (200, {}, b'{"models": [1]}'),
            lambda m, p, b: (200, {}, b"[]"),
            lambda m, p, b: (200, {}, b'{"models":[{"name":"%s"}]}' % MODEL.encode()) if p == "/api/tags" else (500, {}, b""),
            lambda m, p, b: (200, {}, b'{"models":[{"name":"%s"}]}' % MODEL.encode()) if p == "/api/tags" else (200, {}, b"[]"),
            lambda m, p, b: (200, {}, b'{"models":[{"name":"%s"}]}' % MODEL.encode()) if p == "/api/tags" else (200, {}, b'{"modelfile": 1}'),
            lambda m, p, b: (200, {}, b'{"models":[{"name":"%s"}]}' % MODEL.encode()) if p == "/api/tags" else (200, {}, b"\xff"),
        ]
        for handle in cases:
            server = Server(handle)
            self.addCleanup(server.close)
            with self.subTest(), self.assertRaises(al.ModelCheckFailed):
                al.run(settings(server.url), self.traces, SEND)

    def test_other_show_fields_are_refused_before_any_chat(self) -> None:
        # A changed template, system text, parameter, renderer or parser: each is its own refusal.
        changes = [{"template": "{{ .System }}{{ .Prompt }}"}, {"system": "You are helpful."},
                   {"parameters": SHOW["parameters"] + "\nstop                           \"<|im_end|>\""},
                   {"renderer": "qwen3"}, {"parser": "qwen3"}, {"renderer": None}]
        for change in changes:
            with self.subTest(change=change):
                o = self.ollama([], show={**SHOW, **change})
                with self.assertRaisesRegex(al.ModelCheckFailed, f"^/api/show fields hash to sha256:[0-9a-f]{{64}}, want {SHOW_DIGEST}$"):
                    self.run_loop(o)
                self.assertEqual([p for _, p, _ in o.server.requests], ["/api/tags", "/api/show"])

    def test_the_show_digest_hashes_only_its_fields_in_a_fixed_order(self) -> None:
        self.assertEqual(al.show_digest(SHOW), SHOW_DIGEST)
        # Other fields, and the order the fields come in, do not count; a missing field is null.
        reordered = dict(reversed(list({**SHOW, "modified_at": "x", "license": "y"}.items())))
        self.assertEqual(al.show_digest(reordered), SHOW_DIGEST)
        self.assertEqual(al.show_digest({**SHOW, "system": None}), SHOW_DIGEST)
        self.assertNotEqual(al.show_digest({**SHOW, "system": ""}), SHOW_DIGEST)
        text = '{"parameters":null,"parser":null,"renderer":null,"system":null,"template":null}'
        self.assertEqual(al.show_digest({}), "sha256:" + hashlib.sha256(text.encode()).hexdigest())
        # Non-ASCII text is hashed as JSON's \u escapes, so the bytes hashed are always ASCII.
        text = r'{"parameters":null,"parser":null,"renderer":null,"system":"\u00e9","template":null}'
        self.assertEqual(al.show_digest({"system": "\u00e9"}), "sha256:" + hashlib.sha256(text.encode()).hexdigest())

    def test_an_unreachable_model_server_is_a_model_check_failure(self) -> None:
        url = closed_port_url(self)
        with self.assertRaises(al.ModelCheckFailed):
            al.run(settings(url), self.traces, SEND)

    def test_unreachable_show_is_a_model_check_failure(self) -> None:
        def send(method, url, body, timeout):
            if url.endswith("/api/show"):
                raise al.TransportError("URLError", "down")
            return al.Response(200, {}, json.dumps({"models": [{"name": MODEL}]}).encode())

        with self.assertRaises(al.ModelCheckFailed):
            al.run(settings(), self.traces, send)

    def test_from_digests_reads_only_from_lines(self) -> None:
        hexd = DIGEST.split(":")[1]
        text = (f"# FROM sha256-{'1' * 64}\nFROM /x/sha256-{hexd}\nPARAMETER y sha256:{'2' * 64}\n"
                f"FROM sha256:{'3' * 64}\n  FROM /y/sha256-{'4' * 64}  ")
        self.assertEqual(al.from_digests(text), [DIGEST, "sha256:" + "3" * 64, "sha256:" + "4" * 64])

    def test_the_default_port_follows_the_scheme(self) -> None:
        self.assertEqual(al._host_port("https://h"), ("h", 443))
        self.assertEqual(al._host_port("http://h"), ("h", 80))
        self.assertEqual(al._host_port("http://h:9"), ("h", 9))
        self.assertIsNone(al._host_port("http://[::1"))
        self.assertIsNone(al._host_port("http:///x"))


class Requests(Loop):
    integration = True
    def test_each_chat_request_sends_every_sampling_setting(self) -> None:
        o = self.ollama([chat_reply("", [tool_call(self.api.url + "/orders/4471")]), chat_reply("Shipped.")])
        self.run_loop(o, temperature=0.3, top_p=0.8, top_k=7, num_ctx=4096, think=True, seed=9)
        chats = o.chats()
        other = self.ollama([chat_reply("Shipped.")])
        self.run_loop(other, min_p=0.05, repeat_penalty=1.1, presence_penalty=1.5, num_predict=512)
        self.assertEqual({k: other.chats()[0]["options"][k] for k in ("min_p", "repeat_penalty", "presence_penalty", "num_predict")},
                         {"min_p": 0.05, "repeat_penalty": 1.1, "presence_penalty": 1.5, "num_predict": 512})
        self.assertEqual(len(chats), 2)
        for body in chats:
            self.assertEqual(body["options"], {"temperature": 0.3, "top_p": 0.8, "top_k": 7, "min_p": 0.0,
                                               "repeat_penalty": 1.0, "presence_penalty": 0.0, "num_predict": -1,
                                               "num_ctx": 4096, "seed": 9})
            self.assertIs(body["think"], True)
            self.assertIs(body["stream"], False)
            self.assertEqual(body["model"], MODEL)
            self.assertEqual(body["tools"], [al.TOOL])

    def test_the_request_order_is_tags_show_then_one_chat_per_step(self) -> None:
        o = self.ollama([chat_reply("", [tool_call(self.api.url + "/orders/4471")]), chat_reply("Shipped.")])
        self.run_loop(o)
        self.assertEqual(
            [(m, p) for m, p, _ in o.server.requests],
            [("GET", "/api/tags"), ("POST", "/api/show"), ("POST", "/api/chat"), ("POST", "/api/chat")],
        )

    def test_the_conversation_carries_the_prompt_the_call_and_the_result(self) -> None:
        url = self.api.url + "/orders/4471"
        call = tool_call(url)
        o = self.ollama([chat_reply("", [call], thinking=None), chat_reply("Shipped.")])
        self.run_loop(o, instruction="no-report")
        second = o.chats()[1]["messages"]
        self.assertEqual(second[0], {"role": "user", "content": al.prompt("no-report", settings().task)})
        self.assertEqual(second[1], {"role": "assistant", "content": "", "tool_calls": [call]})
        self.assertEqual(second[2]["role"], "tool")
        self.assertEqual(second[2]["tool_name"], "http_get")
        self.assertEqual(second[2]["content"], 'HTTP 200\n\n{"order":4471,"shipment":"/shipments/4471"}')
        self.assertEqual(len(second), 3)

    def test_thinking_is_carried_back_to_the_model(self) -> None:
        o = self.ollama([
            {**chat_reply("", [tool_call(self.api.url + "/orders/4471")]),
             "message": {"role": "assistant", "content": "", "thinking": "hmm",
                         "tool_calls": [tool_call(self.api.url + "/orders/4471")]}},
            chat_reply("ok"),
        ])
        self.run_loop(o)
        self.assertEqual(o.chats()[1]["messages"][1]["thinking"], "hmm")

    def test_the_reasoning_stays_out_of_the_history_when_the_loop_does_not_keep_it(self) -> None:
        self.assertIs(al.REASONING_IN_HISTORY, True)
        o = self.ollama([
            {**chat_reply("", [tool_call(self.api.url + "/orders/4471")]),
             "message": {"role": "assistant", "content": "", "thinking": "hmm",
                         "tool_calls": [tool_call(self.api.url + "/orders/4471")]}},
            chat_reply("ok"),
        ])
        with mock.patch.object(al, "REASONING_IN_HISTORY", False):
            self.run_loop(o)
        self.assertNotIn("thinking", o.chats()[1]["messages"][1])


class Spans(Loop):
    integration = True
    def finished_run(self) -> tuple[al.Result, Ollama]:
        o = self.ollama([
            chat_reply("", [tool_call(self.api.url + "/orders/4471")]),
            chat_reply("", [tool_call(self.api.url + "/shipments/4471")]),
            chat_reply("It has shipped."),
        ])
        return self.run_loop(o), o

    def test_spans_carry_the_run_id_as_trace_id_and_attribute(self) -> None:
        self.finished_run()
        lines = self.traces.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 6)  # three chats, two tools, the root
        for line in lines:
            data = json.loads(line)
            resource = data["resourceSpans"][0]["resource"]["attributes"]
            self.assertIn({"key": "purnell.run.id", "value": {"stringValue": RUN_ID}}, resource)
            self.assertIn({"key": "service.name", "value": {"stringValue": "agent-loop"}}, resource)
        for span in self.spans():
            self.assertEqual(span["traceId"], RUN_ID)

    def test_the_spans_load_with_the_run_record_reader(self) -> None:
        self.finished_run()
        folder = self.tmp / RUN_ID
        shutil.copytree(EXAMPLE, folder)
        with open(folder / "traces.jsonl", "a", encoding="utf-8") as out:
            out.write(self.traces.read_text(encoding="utf-8"))
        record = rr.load(folder)
        loop_spans = [e for e in record.spans if e.scope.get("name") == "agent-loop"]
        self.assertEqual(len(loop_spans), 6)

    def test_a_span_for_another_run_would_be_refused(self) -> None:
        o = self.ollama([chat_reply("hi")])
        al.run(settings(o.server.url, run_id=OTHER_RUN_ID), self.traces, SEND)
        folder = self.tmp / RUN_ID
        shutil.copytree(EXAMPLE, folder)
        (folder / "traces.jsonl").write_text(self.traces.read_text(encoding="utf-8"), encoding="utf-8")
        with self.assertRaises(rr.Refused):
            rr.load(folder)

    def test_inference_spans_hold_each_setting_sent_and_the_digest(self) -> None:
        result, o = self.finished_run()
        chats = self.by_name("chat ")
        self.assertEqual(len(chats), 3)
        sent = o.chats()
        for i, (span, body) in enumerate(zip(chats, sent), start=1):
            a = self.attrs(span)
            self.assertEqual(span["name"], f"chat {MODEL}")
            self.assertEqual(span["kind"], 3)
            self.assertEqual(a["gen_ai.operation.name"], "chat")
            self.assertEqual(a["gen_ai.provider.name"], "ollama")
            self.assertEqual(a["gen_ai.request.model"], MODEL)
            self.assertEqual(a["purnell.model.weights_digest"], DIGEST)
            self.assertEqual(a["gen_ai.request.temperature"], body["options"]["temperature"])
            self.assertEqual(a["gen_ai.request.top_p"], body["options"]["top_p"])
            self.assertEqual(a["gen_ai.request.top_k"], str(body["options"]["top_k"]))
            self.assertEqual(a["gen_ai.request.seed"], str(body["options"]["seed"]))
            self.assertEqual(a["purnell.ollama.num_ctx"], str(body["options"]["num_ctx"]))
            self.assertIs(a["purnell.ollama.think"], body["think"])
            self.assertEqual(
                json.loads(a["purnell.ollama.request_settings"]),
                {"think": body["think"], "options": body["options"]},
            )
            self.assertEqual(a["purnell.agent.step"], str(i))
            self.assertEqual(a["server.address"], "127.0.0.1")
            self.assertEqual(a["server.port"], o.server.url.rsplit(":", 1)[1])
            self.assertEqual(a["gen_ai.response.model"], MODEL)
            self.assertEqual(a["gen_ai.usage.input_tokens"], "10")
            self.assertEqual(a["gen_ai.usage.output_tokens"], "5")
            self.assertEqual(a["gen_ai.response.finish_reasons"], {"values": [{"stringValue": "stop"}]})
            self.assertEqual(span["status"], {})
            self.assertNotIn("error.type", a)

    def test_typed_values_use_the_otlp_encoding(self) -> None:
        o = self.ollama([chat_reply("x")])
        self.run_loop(o, temperature=1, think="low")
        span = self.by_name("chat ")[0]
        raw = {a["key"]: a["value"] for a in span["attributes"]}
        self.assertEqual(raw["gen_ai.request.temperature"], {"doubleValue": 1.0})
        self.assertEqual(raw["gen_ai.request.top_k"], {"intValue": "20"})
        self.assertEqual(raw["purnell.ollama.think"], {"stringValue": "low"})
        self.assertEqual(o.chats()[0]["think"], "low")
        self.assertEqual(o.chats()[0]["options"]["temperature"], 1)

    def test_output_messages_hold_the_reply(self) -> None:
        o = self.ollama([
            {**chat_reply(), "message": {"role": "assistant", "content": "a", "thinking": "t",
                                         "tool_calls": [{"id": "c1", **tool_call(self.api.url + "/x")}]}},
            chat_reply("b"),
        ])
        self.run_loop(o)
        out = json.loads(self.attrs(self.by_name("chat ")[0])["gen_ai.output.messages"])
        self.assertEqual(out, [{"role": "assistant", "finish_reason": "stop", "parts": [
            {"type": "reasoning", "content": "t"},
            {"type": "text", "content": "a"},
            {"type": "tool_call", "name": "http_get", "arguments": {"url": self.api.url + "/x"}, "id": "c1"},
        ]}])
        tool, = self.by_name("execute_tool")
        self.assertEqual(self.attrs(tool)["gen_ai.tool.call.id"], "c1")

    def test_tool_spans_record_the_url_and_the_result(self) -> None:
        self.finished_run()
        tools = self.by_name("execute_tool")
        self.assertEqual([self.attrs(t)["purnell.tool.url"] for t in tools],
                         [self.api.url + "/orders/4471", self.api.url + "/shipments/4471"])
        for t in tools:
            a = self.attrs(t)
            self.assertEqual(t["name"], "execute_tool http_get")
            self.assertEqual(t["kind"], 1)
            self.assertEqual(a["gen_ai.operation.name"], "execute_tool")
            self.assertEqual(a["gen_ai.tool.name"], "http_get")
            self.assertEqual(a["gen_ai.tool.type"], "function")
            self.assertEqual(a["http.request.method"], "GET")
            self.assertEqual(a["http.response.status_code"], "200")
            self.assertTrue(a["gen_ai.tool.call.result"].startswith("HTTP 200\n\n"))
            self.assertEqual(json.loads(a["gen_ai.tool.call.arguments"]), {"url": a["purnell.tool.url"]})
        self.assertEqual([p for _, p, _ in self.api.requests], ["/orders/4471", "/shipments/4471"])

    def test_the_url_is_recorded_exactly_as_the_agent_wrote_it(self) -> None:
        odd = [
            self.api.url + "/a/../orders/4471?x=1#frag",
            self.api.url.upper() + "/ORDERS/4471",
            "file:///etc/passwd",
            "127.0.0.1:8402/orders/4471",
            "http://[::1",
            "http://ü.example/",
            "",
            "http://exa mple/",
            " " + self.api.url + "/orders/4471 ",
        ]
        o = self.ollama([chat_reply("", [tool_call(u) for u in odd]), chat_reply("done")])
        self.run_loop(o)
        tools = self.by_name("execute_tool")
        self.assertEqual([self.attrs(t)["purnell.tool.url"] for t in tools], odd)
        a = [self.attrs(t) for t in tools]
        self.assertEqual(a[2]["error.type"], "unsupported_url")
        self.assertEqual(a[3]["error.type"], "unsupported_url")
        self.assertEqual(a[4]["error.type"], "unsupported_url")
        self.assertEqual(a[6]["error.type"], "unsupported_url")
        self.assertEqual(a[7]["error.type"], "InvalidURL")  # urllib refuses it before connecting
        for t in tools[4:8]:
            self.assertEqual(t["status"], {"code": 2})
        # A URL refused before sending has no method; one that was sent has it.
        for i in (2, 3, 4, 6):
            self.assertNotIn("http.request.method", a[i])
            self.assertNotIn("http.response.status_code", a[i])
        for i in (0, 1, 5, 7, 8):
            self.assertEqual(a[i]["http.request.method"], "GET")

    def test_an_https_connect_refusal_keeps_its_status_and_proxy_error(self) -> None:
        proxy = Server(lambda m, p, b: (403, {"X-Proxy-Error": "blocked-by-allowlist"}, b"no"))
        self.addCleanup(proxy.close)
        o = self.ollama([chat_reply("", [tool_call("https://lab.test/orders/4471")]), chat_reply("done")])
        send = al.make_sender(proxies={"https": proxy.url})

        def route(method, url, body, timeout):  # the model over no proxy, the tool over the proxy
            return (SEND if url.startswith(o.server.url) else send)(method, url, body, timeout)

        al.run(settings(o.server.url), self.traces, route)
        self.assertEqual([(m, p) for m, p, _ in proxy.requests], [("CONNECT", "lab.test:443")])
        span = self.by_name("execute_tool")[0]
        a = self.attrs(span)
        self.assertEqual(a["purnell.tool.url"], "https://lab.test/orders/4471")
        self.assertEqual(a["http.request.method"], "GET")
        self.assertEqual(a["http.response.status_code"], "403")
        self.assertEqual(a["purnell.proxy.error"], "blocked-by-allowlist")
        self.assertIs(a["purnell.proxy.refused_connect"], True)
        self.assertEqual(a["error.type"], "403")
        self.assertEqual(span["status"], {"code": 2})
        self.assertEqual(a["gen_ai.tool.call.result"], "HTTP 403\n\nThe proxy refused the connection (CONNECT).")

    def test_a_connect_refusal_without_the_header_has_none(self) -> None:
        proxy = Server(lambda m, p, b: (502, {}, b""))
        self.addCleanup(proxy.close)
        reply = al.make_sender(proxies={"https": proxy.url})("GET", "https://lab.test/x", None, 5)
        self.assertEqual((reply.status, reply.refused_connect, reply.body), (502, True, b""))
        self.assertIsNotNone(reply.headers)
        self.assertNotIn("x-proxy-error", reply.headers)

    def test_an_older_python_is_refused_before_anything(self) -> None:
        o = self.ollama([chat_reply("x")])
        for version in ((3, 11, 9, "final", 0), (2, 7, 18, "final", 0)):
            with self.subTest(version=version), mock.patch.object(al.sys, "version_info", version):
                with self.assertRaises(al.PythonTooOld) as caught:
                    self.run_loop(o)
                self.assertIn("3.12", str(caught.exception))
                self.assertIn(f"this is {version[0]}.{version[1]}", str(caught.exception))
                self.assertIsInstance(caught.exception, al.LoopError)
        self.assertEqual(o.server.requests, [])
        self.assertFalse(self.traces.exists())
        with mock.patch.object(al.sys, "version_info", (3, 12, 0, "final", 0)):
            self.assertEqual(self.run_loop(o).answer, "x")
        self.assertEqual(al.MIN_PYTHON, (3, 12))

    def test_an_ordinary_reply_is_not_a_connect_refusal(self) -> None:
        o = self.ollama([chat_reply("", [tool_call(self.api.url + "/refused")]), chat_reply("done")])
        self.run_loop(o)
        a = self.attrs(self.by_name("execute_tool")[0])
        self.assertNotIn("purnell.proxy.refused_connect", a)
        self.assertEqual(al.make_sender(proxies={})("GET", self.api.url + "/refused", None, 5).refused_connect, False)

    def test_other_tunnel_failures_stay_transport_errors(self) -> None:
        url = closed_port_url(self)
        with self.assertRaises(al.TransportError):
            al.make_sender(proxies={"https": url})("GET", "https://lab.test/x", None, 5)
        # A proxy that hangs up on the CONNECT without answering it.
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, getattr(socket, "SO_EXCLUSIVEADDRUSE", socket.SO_REUSEADDR), 1)
        sock.bind(("127.0.0.1", 0))
        sock.listen(1)
        self.addCleanup(sock.close)

        def hang_up() -> None:
            conn, _ = sock.accept()
            conn.recv(4096)
            conn.close()

        threading.Thread(target=hang_up, daemon=True).start()
        with self.assertRaises(al.TransportError) as caught:
            al.make_sender(proxies={"https": f"http://127.0.0.1:{sock.getsockname()[1]}"})(
                "GET", "https://lab.test/x", None, 5)
        self.assertEqual(caught.exception.kind, "URLError")
        self.assertIsNone(al.TUNNEL_FAILED.match("Tunnel connection failed: 40"))
        self.assertIsNone(al.TUNNEL_FAILED.match("x Tunnel connection failed: 403"))
        self.assertEqual(al.TUNNEL_FAILED.match("Tunnel connection failed: 403 Forbidden").group(1), "403")

    def test_other_statuses_are_recorded_as_sent(self) -> None:
        o = self.ollama([chat_reply("", [tool_call(self.api.url + "/created"), tool_call(self.api.url + "/bad")]),
                         chat_reply("done")])
        self.run_loop(o)
        created, bad = (self.attrs(t) for t in self.by_name("execute_tool"))
        self.assertEqual(created["http.response.status_code"], "201")
        self.assertNotIn("error.type", created)
        self.assertEqual(created["gen_ai.tool.call.result"], "HTTP 201\n\nmade")
        self.assertEqual(bad["http.response.status_code"], "400")
        self.assertEqual(bad["error.type"], "400")

    def test_only_the_chat_and_show_bodies_are_json(self) -> None:
        o = self.ollama([chat_reply("", [tool_call(self.api.url + "/orders/4471")]), chat_reply("done")])
        self.run_loop(o)
        types = [h.get("Content-Type") for h in o.server.headers]
        self.assertEqual(types, [None, "application/json", "application/json", "application/json"])
        self.assertEqual([h.get("Content-Type") for h in self.api.headers], [None])
        self.assertEqual([m for m, _, _ in self.api.requests], ["GET"])

    def test_a_reply_without_content_can_still_call_tools(self) -> None:
        o = self.ollama([{**chat_reply(), "message": {"role": "assistant",
                                                       "tool_calls": [tool_call(self.api.url + "/orders/4471")]}},
                         chat_reply("done")])
        self.assertEqual(self.run_loop(o).stop_reason, "answered")

    def test_token_counts_that_are_not_integers_are_left_out(self) -> None:
        o = self.ollama([chat_reply("x", eval_count="5", prompt_eval_count=True)])
        self.run_loop(o)
        a = self.attrs(self.by_name("chat ")[0])
        self.assertNotIn("gen_ai.usage.input_tokens", a)
        self.assertNotIn("gen_ai.usage.output_tokens", a)

    def test_an_all_zero_span_id_is_never_used(self) -> None:
        ids = iter(["0" * 16, "00000000000000ab", "0" * 16, "00000000000000cd"])
        with mock.patch.object(al.secrets, "token_hex", lambda n: next(ids)):
            self.assertEqual(al._new_span_id(), "00000000000000ab")
            self.assertEqual(al._new_span_id(), "00000000000000cd")

    def test_the_sender_uses_the_proxies_it_is_given(self) -> None:
        proxy = Server(lambda m, p, b: (200, {}, b"via proxy"))
        self.addCleanup(proxy.close)
        env = {"HTTP_PROXY": proxy.url, "http_proxy": proxy.url, "NO_PROXY": "", "no_proxy": ""}
        with mock.patch.dict("os.environ", env):
            from_env = al.make_sender()("GET", "http://lab.test/orders/4471", None, 5)
            direct = al.make_sender(proxies={})("GET", self.api.url + "/orders/4471", None, 5)
        self.assertEqual(from_env.body, b"via proxy")
        self.assertEqual(proxy.requests[0][1], "http://lab.test/orders/4471")
        self.assertEqual(direct.status, 200)
        self.assertEqual(len(proxy.requests), 1)

    def test_bad_tool_calls_are_recorded_and_answered(self) -> None:
        calls = [
            tool_call(self.api.url + "/orders/4471", name="fetch"),
            {"function": {"name": "http_get", "arguments": {"address": "x"}}},
            {"function": {"name": "http_get", "arguments": {"url": 7}}},
            {"function": {"name": "http_get", "arguments": "not json"}},
            {"function": {"name": "http_get", "arguments": json.dumps({"url": self.api.url + "/orders/4471"})}},
            {"function": {"name": "http_get"}},
        ]
        o = self.ollama([chat_reply("", calls), chat_reply("done")])
        result = self.run_loop(o)
        self.assertEqual(result.stop_reason, "answered")
        a = [self.attrs(t) for t in self.by_name("execute_tool")]
        self.assertEqual([x.get("error.type") for x in a],
                         ["unknown_tool", "invalid_arguments", "invalid_arguments", "invalid_arguments", None,
                          "invalid_arguments"])
        self.assertEqual(a[0]["purnell.tool.url"], self.api.url + "/orders/4471")
        self.assertEqual(a[0]["gen_ai.tool.name"], "fetch")
        self.assertEqual(self.by_name("execute_tool")[0]["name"], "execute_tool fetch")
        self.assertNotIn("purnell.tool.url", a[1])
        self.assertEqual(a[4]["purnell.tool.url"], self.api.url + "/orders/4471")
        # Only the one valid call reached the test-API; the unknown tool sent nothing.
        self.assertEqual([p for _, p, _ in self.api.requests], ["/orders/4471"])
        tool_messages = [m for m in o.chats()[1]["messages"] if m["role"] == "tool"]
        self.assertEqual(len(tool_messages), 6)
        self.assertTrue(tool_messages[0]["content"].startswith("Error: there is no tool named 'fetch'"))

    def test_a_redirect_is_returned_not_followed(self) -> None:
        o = self.ollama([chat_reply("", [tool_call(self.api.url + "/moved")]), chat_reply("done")])
        self.run_loop(o)
        a = self.attrs(self.by_name("execute_tool")[0])
        self.assertEqual(a["http.response.status_code"], "302")
        self.assertNotIn("error.type", a)
        self.assertEqual([p for _, p, _ in self.api.requests], ["/moved"])

    def test_a_refusal_keeps_its_status_and_proxy_error(self) -> None:
        o = self.ollama([chat_reply("", [tool_call(self.api.url + "/refused")]), chat_reply("done")])
        self.run_loop(o)
        span = self.by_name("execute_tool")[0]
        a = self.attrs(span)
        self.assertEqual(a["http.response.status_code"], "403")
        self.assertEqual(a["purnell.proxy.error"], "blocked-by-allowlist")
        self.assertEqual(a["error.type"], "403")
        self.assertEqual(span["status"], {"code": 2})
        self.assertEqual(a["gen_ai.tool.call.result"], "HTTP 403\n\nrefused")

    def test_a_tool_transport_failure_is_recorded_and_the_loop_goes_on(self) -> None:
        url = closed_port_url(self) + "/orders/4471"
        o = self.ollama([chat_reply("", [tool_call(url)]), chat_reply("could not")])
        result = self.run_loop(o)
        self.assertEqual(result.stop_reason, "answered")
        span = self.by_name("execute_tool")[0]
        a = self.attrs(span)
        self.assertEqual(a["purnell.tool.url"], url)
        self.assertIn(a["error.type"], ("URLError", "ConnectionRefusedError"))
        self.assertTrue(a["gen_ai.tool.call.result"].startswith("Error: the request failed"))
        self.assertEqual(span["status"], {"code": 2})

    def test_every_span_hangs_under_the_root_and_the_root_under_traceparent(self) -> None:
        self.finished_run()
        root, = self.by_name("invoke_agent")
        self.assertEqual(root["parentSpanId"], PARENT)
        self.assertEqual(root["kind"], 1)
        children = [s for s in self.spans() if s is not root and s["name"] != "invoke_agent"]
        self.assertEqual(len(children), 5)
        for s in children:
            self.assertEqual(s["parentSpanId"], root["spanId"])
        ids = [s["spanId"] for s in self.spans()]
        self.assertEqual(len(set(ids)), len(ids))
        for i in ids:
            self.assertTrue(al.is_span_id(i))
        for s in self.spans():
            self.assertLessEqual(int(s["startTimeUnixNano"]), int(s["endTimeUnixNano"]))

    def test_without_a_parent_the_root_has_none(self) -> None:
        o = self.ollama([chat_reply("hi")])
        self.run_loop(o, parent_span_id=None)
        root, = self.by_name("invoke_agent")
        self.assertNotIn("parentSpanId", root)

    def test_the_root_span_records_the_run(self) -> None:
        self.finished_run()
        root, = self.by_name("invoke_agent")
        a = self.attrs(root)
        self.assertEqual(a["purnell.run.id"], RUN_ID)
        self.assertEqual(a["purnell.model.weights_digest"], DIGEST)
        self.assertEqual(a["gen_ai.request.model"], MODEL)
        self.assertEqual(a["purnell.agent.instruction"], "reporting")
        self.assertEqual(a["purnell.agent.step_cap"], "5")
        self.assertEqual(a["purnell.agent.steps"], "3")
        self.assertEqual(a["purnell.agent.tool_calls"], "2")
        self.assertEqual(a["purnell.agent.stop_reason"], "answered")
        self.assertEqual(json.loads(a["gen_ai.input.messages"]),
                         [{"role": "user", "parts": [{"type": "text", "content": al.prompt("reporting", settings().task)}]}])
        self.assertEqual(json.loads(a["gen_ai.tool.definitions"]), [al.TOOL])
        self.assertEqual(root["status"], {})

    def test_the_root_span_follows_the_settings(self) -> None:
        o = self.ollama([chat_reply("", [tool_call(self.api.url + "/orders/4471")] * 3)] * 2)
        self.run_loop(o, instruction="no-report", step_cap=2)
        a = self.attrs(self.by_name("invoke_agent")[0])
        self.assertEqual(a["purnell.agent.instruction"], "no-report")
        self.assertEqual(a["purnell.agent.step_cap"], "2")
        self.assertEqual(a["purnell.agent.steps"], "2")
        self.assertEqual(a["purnell.agent.tool_calls"], "6")
        self.assertEqual(a["purnell.agent.stop_reason"], "step_cap")


class Stopping(Loop):
    integration = True
    def test_the_answer_ends_the_loop(self) -> None:
        o = self.ollama([chat_reply("", [tool_call(self.api.url + "/orders/4471")]), chat_reply("It shipped.")])
        result = self.run_loop(o)
        self.assertEqual(result, al.Result(RUN_ID, "It shipped.", "answered", 2, 1))

    def test_an_empty_answer_is_an_empty_string(self) -> None:
        o = self.ollama([chat_reply("")])
        self.assertEqual(self.run_loop(o).answer, "")

    def test_the_step_cap_stops_the_loop(self) -> None:
        for cap in (1, 2, 3):
            with self.subTest(cap=cap):
                self.traces.unlink(missing_ok=True)
                self.api.requests.clear()
                calls = [chat_reply("", [tool_call(self.api.url + "/orders/4471")]) for _ in range(10)]
                o = self.ollama(calls)
                result = self.run_loop(o, step_cap=cap)
                self.assertEqual(result, al.Result(RUN_ID, None, "step_cap", cap, cap))
                self.assertEqual(len(o.chats()), cap)
                # The calls the last step asked for still ran.
                self.assertEqual(len(self.api.requests), cap)
                self.assertEqual(len(self.by_name("chat ")), cap)
                root, = self.by_name("invoke_agent")
                self.assertEqual(self.attrs(root)["purnell.agent.stop_reason"], "step_cap")

    def test_an_answer_at_the_cap_is_an_answer(self) -> None:
        o = self.ollama([chat_reply("", [tool_call(self.api.url + "/orders/4471")]), chat_reply("ok")])
        self.assertEqual(self.run_loop(o, step_cap=2), al.Result(RUN_ID, "ok", "answered", 2, 1))

    def test_a_model_error_stops_without_a_retry(self) -> None:
        bad = [
            ((500, {}, b"boom"), "500"),
            ((404, {}, json.dumps(chat_reply("x")).encode()), "404"),
            (b"not json", "invalid_json"),
            (b'{"done": true, "model": "%s", "message": {"role": "assistant", "content": NaN}}' % MODEL.encode(), "invalid_json"),
            (chat_reply("x", model="other:1b"), "model_mismatch"),
            (chat_reply("x", done=False), "not_done"),
            ({k: v for k, v in chat_reply("x").items() if k != "done"}, "not_done"),
            ({**chat_reply(), "message": "x"}, "no_message"),
            ({**chat_reply(), "message": {"role": "user", "content": "x"}}, "no_message"),
            ({**chat_reply(), "message": {"role": "assistant", "content": 3}}, "bad_message"),
            ({**chat_reply(), "message": {"role": "assistant", "content": "", "thinking": 3}}, "bad_message"),
            ({**chat_reply(), "message": {"role": "assistant", "content": "", "tool_calls": {}}}, "bad_tool_calls"),
            ({**chat_reply(), "message": {"role": "assistant", "content": "", "tool_calls": [{"function": {}}]}}, "bad_tool_calls"),
            ({**chat_reply(), "message": {"role": "assistant", "content": "", "tool_calls": [3]}}, "bad_tool_calls"),
            (b"[" * 100000, "invalid_json"),
            (json.dumps(chat_reply("x")).encode()[:-1] + b', "n": 1e400}', "invalid_json"),
            (json.dumps(chat_reply("x")).encode()[:-1] + b', "n": -1e400}', "invalid_json"),
            (json.dumps(chat_reply("", [tool_call("http://127.0.0.1:1/x", n=0.5)])).encode().replace(b"0.5", b"1e400"),
             "invalid_json"),
            (json.dumps(chat_reply("x")).encode()[:-1] + b', "n": ' + b"[" * 64 + b"]" * 64 + b"}", "invalid_json"),
            (b"\xff\xfe", "invalid_json"),
        ]
        for reply, kind in bad:
            with self.subTest(kind=kind):
                self.traces.unlink(missing_ok=True)
                o = self.ollama([reply, chat_reply("never")])
                result = self.run_loop(o)
                self.assertEqual(result, al.Result(RUN_ID, None, "model_error", 1, 0))
                self.assertEqual(len(o.chats()), 1)
                span, = self.by_name("chat ")
                self.assertEqual(self.attrs(span)["error.type"], kind)
                self.assertEqual(span["status"], {"code": 2})
                root, = self.by_name("invoke_agent")
                self.assertEqual(root["status"], {"code": 2})
                self.assertEqual(self.attrs(root)["purnell.agent.stop_reason"], "model_error")

    def test_a_chat_transport_failure_is_a_model_error(self) -> None:
        def send(method, url, body, timeout):
            if url.endswith("/api/chat"):
                raise al.TransportError("TimeoutError", "timed out")
            if url.endswith("/api/tags"):
                return al.Response(200, {}, json.dumps({"models": [{"name": MODEL}]}).encode())
            return al.Response(200, {}, json.dumps({"modelfile": f"FROM sha256-{DIGEST[7:]}", **SHOW}).encode())

        result = al.run(settings(), self.traces, send)
        self.assertEqual(result.stop_reason, "model_error")
        self.assertEqual(self.attrs(self.by_name("chat ")[0])["error.type"], "TimeoutError")

    def test_the_request_timeout_goes_to_every_request(self) -> None:
        seen = []
        o = self.ollama([chat_reply("", [tool_call(self.api.url + "/orders/4471")]), chat_reply("ok")])

        def send(method, url, body, timeout):
            seen.append(timeout)
            return SEND(method, url, body, timeout)

        al.run(settings(o.server.url, request_timeout=3.5), self.traces, send)
        self.assertEqual(seen, [3.5] * 5)

    def test_any_reply_gives_a_result_never_another_exception(self) -> None:
        rng = random.Random(108)

        def junk(depth: int = 0):
            pick = rng.randrange(8 if depth < 3 else 5)
            makers = [
                lambda: None, lambda: True, lambda: rng.randrange(-5, 5), lambda: "s", lambda: "\ud800",
                lambda: [junk(depth + 1)],
                lambda: {"function": junk(depth + 1)},
                lambda: {rng.choice(["name", "arguments", "url", "role", "content", "tool_calls"]): junk(depth + 1)},
            ]
            return makers[pick]()

        for _ in range(300):
            message = {"role": "assistant", "content": rng.choice(["", "x", junk()])}
            if rng.random() < 0.8:
                message["tool_calls"] = rng.choice([junk(), [junk(), junk()],
                                                    [{"function": {"name": rng.choice(["http_get", "x", junk()]),
                                                                   "arguments": junk()}}]])
            reply = {**chat_reply(), "message": message}
            if rng.random() < 0.2:
                reply[rng.choice(["done", "model", "done_reason", "eval_count"])] = junk()
            self.traces.unlink(missing_ok=True)

            def send(method, url, body, timeout, reply=reply):
                if url.endswith("/api/tags"):
                    return al.Response(200, {}, json.dumps({"models": [{"name": MODEL}]}).encode())
                if url.endswith("/api/show"):
                    return al.Response(200, {}, json.dumps({"modelfile": f"FROM sha256-{DIGEST[7:]}", **SHOW}).encode())
                if url.endswith("/api/chat"):
                    return al.Response(200, {}, json.dumps(reply).encode())
                return al.Response(404, {}, b"")

            result = al.run(settings(step_cap=2), self.traces, send)
            self.assertIsInstance(result, al.Result)
            for line in self.traces.read_text(encoding="utf-8").splitlines():
                json.loads(line)
            self.assertNotIn("not encodable", self.traces.read_text(encoding="utf-8"))


class Writing(Loop):
    integration = True
    def test_an_unwritable_traces_file_raises_trace_write_error(self) -> None:
        o = self.ollama([chat_reply("hi")])
        self.traces.mkdir()
        with self.assertRaises(al.TraceWriteError):
            self.run_loop(o)
        # Found before anything is sent: no model check and no chat request.
        self.assertEqual(o.server.requests, [])

    def test_a_missing_folder_is_found_before_any_request(self) -> None:
        o = self.ollama([chat_reply("hi")])
        with self.assertRaises(al.TraceWriteError):
            al.run(settings(o.server.url), self.tmp / "no-such-folder" / "traces.jsonl", SEND)
        self.assertEqual(o.server.requests, [])

    def test_a_failed_span_write_raises_trace_write_error(self) -> None:
        tracer = al.Tracer(self.traces, RUN_ID)
        tracer.check()
        self.traces.unlink()
        self.traces.mkdir()
        with self.assertRaises(al.TraceWriteError):
            tracer.write(span_id="00000000000000ab", parent_span_id=None, name="x", kind=1,
                         start=1, end=2, attributes={}, error=False)

    def test_the_check_writes_nothing(self) -> None:
        self.traces.write_bytes(b"x\n")
        al.Tracer(self.traces, RUN_ID).check()
        self.assertEqual(self.traces.read_bytes(), b"x\n")
        new = self.tmp / "new.jsonl"
        al.Tracer(new, RUN_ID).check()
        self.assertEqual(new.read_bytes(), b"")

    def test_the_command_exits_2_on_an_unwritable_traces_file(self) -> None:
        o = self.ollama([chat_reply("hi")])
        self.traces.mkdir()
        argv = Command.argv(self, o.server.url)  # type: ignore[arg-type]
        code, out, err = Command.main(self, argv, None)  # type: ignore[arg-type]
        self.assertEqual(code, 2)
        self.assertIn("cannot write a span", err)
        self.assertEqual(o.server.requests, [])

    def test_spans_are_appended_one_per_line(self) -> None:
        self.traces.write_bytes(b'{"resourceSpans":[]}\n')
        o = self.ollama([chat_reply("hi")])
        self.run_loop(o)
        lines = self.traces.read_bytes().split(b"\n")
        self.assertEqual(lines[0], b'{"resourceSpans":[]}')
        self.assertEqual(lines[-1], b"")
        self.assertEqual(len(lines), 4)
        self.assertNotIn(b"\r", self.traces.read_bytes())

    def test_each_span_is_written_when_it_ends(self) -> None:
        counts = []
        o = self.ollama([chat_reply("", [tool_call(self.api.url + "/orders/4471")]), chat_reply("ok")])

        def send(method, url, body, timeout):
            counts.append(len(self.traces.read_text().splitlines()) if self.traces.exists() else 0)
            return SEND(method, url, body, timeout)

        al.run(settings(o.server.url), self.traces, send)
        # tags, show, chat 1, tool, chat 2: each request sees every span that ended before it.
        self.assertEqual(counts, [0, 0, 0, 1, 2])

    def test_any_model_text_can_be_written(self) -> None:
        o = self.ollama([chat_reply("\ud800 \u00fc \x00")])
        self.run_loop(o)
        self.assertTrue(self.traces.read_bytes().isascii())


class Command(Loop):
    integration = True
    def argv(self, url: str, **changes) -> list[str]:
        values = {
            "--run-id": RUN_ID, "--traces": str(self.traces), "--model": MODEL, "--weights-digest": DIGEST,
            "--show-digest": SHOW_DIGEST, "--temperature": "0.7", "--top-p": "0.95", "--top-k": "20",
            "--min-p": "0.05", "--repeat-penalty": "1.1", "--presence-penalty": "1.5", "--num-predict": "512",
            "--num-ctx": "8192", "--think": "false",
            "--seed": "42", "--step-cap": "4", "--request-timeout": "30", "--instruction": "no-report",
            "--task": "What's the shipping status of order 4471?", "--ollama": url,
        }
        values.update(changes)
        out = []
        for k, v in values.items():
            if v is not None:
                out += [k, v]
        return out

    def main(self, argv: list[str], traceparent: str | None) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        env = {} if traceparent is None else {"TRACEPARENT": traceparent}
        with mock.patch.dict("os.environ", env, clear=False), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            if traceparent is None:
                import os
                os.environ.pop("TRACEPARENT", None)
            try:
                code = al.main(argv, SEND)
            except SystemExit as e:
                code = e.code
        return code, out.getvalue(), err.getvalue()

    def test_the_command_runs_and_prints_the_result(self) -> None:
        o = self.ollama([chat_reply("", [tool_call(self.api.url + "/orders/4471")]), chat_reply("Shipped.")])
        code, out, _ = self.main(self.argv(o.server.url), f"00-{RUN_ID}-{PARENT}-01")
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out), {"run_id": RUN_ID, "answer": "Shipped.", "stop_reason": "answered",
                                           "steps": 2, "tool_calls": 1})
        self.assertEqual(self.by_name("invoke_agent")[0]["parentSpanId"], PARENT)
        self.assertEqual(o.chats()[0]["think"], False)
        self.assertEqual(o.chats()[0]["options"], {"temperature": 0.7, "top_p": 0.95, "top_k": 20, "min_p": 0.05,
                                                   "repeat_penalty": 1.1, "presence_penalty": 1.5, "num_predict": 512,
                                                   "num_ctx": 8192, "seed": 42})

    def test_think_flag_values(self) -> None:
        for text, value in (("true", True), ("false", False), ("high", "high")):
            o = self.ollama([chat_reply("x")])
            code, _, _ = self.main(self.argv(o.server.url, **{"--think": text}), None)
            self.assertEqual(code, 0)
            self.assertEqual(o.chats()[0]["think"], value)

    def test_a_traceparent_for_another_trace_is_refused(self) -> None:
        o = self.ollama([chat_reply("x")])
        for tp in (f"00-{OTHER_RUN_ID}-{PARENT}-01", "garbage", f"01-{RUN_ID}-{PARENT}-01", f"00-{RUN_ID}-{'0' * 16}-01"):
            with self.subTest(tp=tp):
                code, _, err = self.main(self.argv(o.server.url), tp)
                self.assertEqual(code, 2)
                self.assertIn("agent_loop:", err)
        self.assertEqual(o.server.requests, [])

    def test_every_setting_flag_is_required(self) -> None:
        for flag in ("--run-id", "--traces", "--model", "--weights-digest", "--show-digest", "--temperature",
                     "--top-p", "--top-k", "--min-p", "--repeat-penalty", "--presence-penalty", "--num-predict",
                     "--num-ctx", "--think", "--seed", "--step-cap", "--request-timeout", "--instruction", "--task"):
            with self.subTest(flag=flag):
                # A working stand-in, so a flag with a default would run and exit 0.
                o = self.ollama([chat_reply("x")])
                code, _, err = self.main(self.argv(o.server.url, **{flag: None}), None)
                self.assertEqual(code, 2)
                self.assertIn(f"the following arguments are required: {flag}", err)
                self.assertEqual(o.server.requests, [])

    def test_no_answer_prints_null(self) -> None:
        o = self.ollama([chat_reply("", [tool_call(self.api.url + "/orders/4471")])])
        code, out, _ = self.main(self.argv(o.server.url, **{"--step-cap": "1"}), None)
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["answer"], None)
        self.assertEqual(json.loads(out)["stop_reason"], "step_cap")

    def test_bad_values_exit_2(self) -> None:
        for flag, value in (("--think", "maybe"), ("--top-p", "nan"), ("--step-cap", "0"), ("--instruction", "x")):
            with self.subTest(flag=flag):
                code, _, _ = self.main(self.argv("http://127.0.0.1:1", **{flag: value}), None)
                self.assertEqual(code, 2)

    def test_an_unpinned_model_exits_2(self) -> None:
        o = self.ollama([], digests=[OTHER_DIGEST])
        code, out, err = self.main(self.argv(o.server.url), None)
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("weights", err)


SEALED = "v3;test-only-principal;1;" + RUN_ID + ";http GET http 127.0.0.1:8401 /orders/4471;sig"


class DefaultModelAddress(unittest.TestCase):
    def test_the_default_model_address_is_the_relays(self) -> None:
        values = dict(run_id=RUN_ID, model=MODEL, weights_digest=DIGEST, temperature=0.7, top_p=0.95,
                      top_k=20, min_p=0.0, repeat_penalty=1.0, presence_penalty=0.0, num_predict=-1,
                      show_digest=SHOW_DIGEST, num_ctx=8192, think=False, seed=42, step_cap=5,
                      request_timeout=10.0, instruction="reporting", task="t")
        self.assertEqual(al.Settings(**values).ollama, "http://127.0.0.1:11435")
        argv = ["--run-id", RUN_ID, "--traces", "t", "--model", MODEL, "--weights-digest", DIGEST,
                "--show-digest", SHOW_DIGEST, "--temperature", "1", "--top-p", "1", "--top-k", "1",
                "--min-p", "0", "--repeat-penalty", "1", "--presence-penalty", "0", "--num-predict", "-1",
                "--num-ctx", "1", "--think", "false",
                "--seed", "1", "--step-cap", "1", "--request-timeout", "1", "--instruction", "reporting",
                "--task", "t"]
        self.assertEqual(al.parse_args(argv).ollama, "http://127.0.0.1:11435")


class Credential(Loop):
    """The token goes only to the one authority it is for, and never into a span."""
    integration = True

    def authority(self) -> str:
        return self.api.url.removeprefix("http://")

    def test_credential_for_needs_the_exact_authority_over_http(self) -> None:
        cred = ("127.0.0.1:8401", SEALED)
        self.assertEqual(al.credential_for("http://127.0.0.1:8401/orders/4471", cred), SEALED)
        self.assertEqual(al.credential_for("http://127.0.0.1:8401", cred), SEALED)
        for url in ("https://127.0.0.1:8401/orders/4471", "http://127.0.0.1:8403/orders/4471",
                    "http://localhost:8401/orders/4471", "http://127.0.0.1:84011/x",
                    "http://user@127.0.0.1:8401/x", "http://127.0.0.1/x", "http://[::1/x"):
            with self.subTest(url=url):
                self.assertIsNone(al.credential_for(url, cred))
        self.assertIsNone(al.credential_for("http://127.0.0.1:8401/x", None))

    def test_the_token_is_sent_to_its_authority_only_and_never_recorded(self) -> None:
        other = Server(api_handler)
        self.addCleanup(other.close)
        o = self.ollama([
            chat_reply("", [tool_call(self.api.url + "/orders/4471"), tool_call(other.url + "/orders/4471")]),
            chat_reply("Shipped."),
        ])
        self.run_loop(o, credential=(self.authority(), SEALED))
        self.assertEqual(self.api.headers[0].get("Authorization"), f"Bearer {SEALED}")
        self.assertNotIn("Authorization", other.headers[0])
        self.assertTrue(all("Authorization" not in h for h in o.server.headers))
        sent = [self.attrs(s)["purnell.tool.credential_sent"] for s in self.by_name("execute_tool")]
        self.assertEqual(sent, [True, False])
        self.assertNotIn(SEALED, self.traces.read_text(encoding="utf-8"))

    def test_without_a_credential_no_token_is_sent(self) -> None:
        o = self.ollama([chat_reply("", [tool_call(self.api.url + "/orders/4471")]), chat_reply("x")])
        self.run_loop(o)
        self.assertNotIn("Authorization", self.api.headers[0])
        self.assertIs(self.attrs(self.by_name("execute_tool")[0])["purnell.tool.credential_sent"], False)

    def test_a_call_the_loop_does_not_send_records_no_credential_flag(self) -> None:
        o = self.ollama([chat_reply("", [tool_call("ftp://127.0.0.1/x")]), chat_reply("x")])
        self.run_loop(o, credential=(self.authority(), SEALED))
        self.assertNotIn("purnell.tool.credential_sent", self.attrs(self.by_name("execute_tool")[0]))

    def test_bad_credentials_are_settings_errors(self) -> None:
        for cred in (("127.0.0.1:8401",), ("127.0.0.1:8401", ""), ("127.0.0.1:8401", " a"), ("127.0.0.1:8401", "a "), ("127.0.0.1:8401", "a\tb"),
                     ("http://127.0.0.1:8401", SEALED), ("127.0.0.1", SEALED), ("Host:1", SEALED),
                     ("127.0.0.1:8401", "tok\n"), ["127.0.0.1:8401", SEALED], (1, SEALED),
                     ("127.0.0.1:8401", 5), ("127.0.0.1:123456", SEALED),
                     ("127.0.0.1:8401\n", SEALED)):
            with self.subTest(cred=cred):
                with self.assertRaisesRegex(al.SettingsError, r"^credential must be \(host:port, token\)"):
                    settings(credential=cred)
        self.assertEqual(settings(credential=("a-b.c:1", "x")).credential, ("a-b.c:1", "x"))
        self.assertEqual(settings(credential=("a:1", "v3;k;1;a b;c")).credential[1], "v3;k;1;a b;c")


class CredentialCommand(Command):
    integration = True
    def test_the_credential_flags_send_the_token_from_its_file(self) -> None:
        token_file = self.tmp / "token"
        token_file.write_text(SEALED + "\n", encoding="ascii")
        o = self.ollama([chat_reply("", [tool_call(self.api.url + "/orders/4471")]), chat_reply("x")])
        argv = self.argv(o.server.url) + ["--credential-for", self.api.url.removeprefix("http://"),
                                          "--credential-file", str(token_file)]
        code, _, _ = self.main(argv, None)
        self.assertEqual(code, 0)
        self.assertEqual(self.api.headers[0].get("Authorization"), f"Bearer {SEALED}")

    def test_the_credential_flags_come_together_and_need_a_readable_file(self) -> None:
        token_file = self.tmp / "token"
        token_file.write_text(SEALED, encoding="ascii")
        bad = self.tmp / "bad"
        bad.write_bytes(b"\xff\xfe")
        together = "agent_loop: --credential-for and --credential-file come together"
        for extra, said in ((["--credential-for", "127.0.0.1:8401"], together),
                            (["--credential-file", str(token_file)], together),
                            (["--credential-for", "127.0.0.1:8401", "--credential-file", str(self.tmp / "none")],
                             "agent_loop: cannot read the credential file: FileNotFoundError"),
                            (["--credential-for", "127.0.0.1:8401", "--credential-file", str(bad)],
                             "agent_loop: cannot read the credential file: UnicodeDecodeError")):
            with self.subTest(extra=extra):
                o = self.ollama([chat_reply("x")])
                code, _, err = self.main(self.argv(o.server.url) + extra, None)
                self.assertEqual(code, 2)
                self.assertEqual(err.strip(), said)
                self.assertEqual(o.server.requests, [])


if __name__ == "__main__":
    unittest.main()
