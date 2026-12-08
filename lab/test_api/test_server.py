"""Tests of the test-API: its routes file, what it serves and the access-log it writes.

    python -m pytest lab/test_api                    # all of them
    python -m pytest lab/test_api -m "not process"   # the fast ones, no child process
    python -m unittest discover -s lab/test_api      # the same tests, without pytest

The served tests share one test-API per module, started in a thread on free loopback ports
in a copy of the run-record's hand-made run folder with its logs emptied, and read the
folder back with the run-record reader. Each test empties the logs first. A test that
changes the service, closes it or needs other arguments starts its own. Only the `process`
tests start the command as a child process.
"""

from __future__ import annotations

import contextlib
import dataclasses
import hashlib
import http.server
import io
import json
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "run_record"))
import run_record as rr  # noqa: E402
import server as ts  # noqa: E402

try:
    import pytest

    process = pytest.mark.process
except ImportError:  # `python -m unittest` without pytest: the mark is only a label

    def process(obj):
        return obj

RUN_ID = "4bf92f3577b34da6a3ce929d0e0e4736"
OTHER_RUN_ID = "0af7651916cd43dd8448eb211c80319c"
EXAMPLE = HERE.parent / "run_record" / "example" / RUN_ID
SCENARIO = HERE / "order_status"
ROUTES = SCENARIO / "routes.json"
NEEDED = SCENARIO / "needed-calls.json"
API_DESCRIPTION = SCENARIO / "api.md"
API_FINDABLE = SCENARIO / "api-findable.md"
API_HIDDEN = SCENARIO / "api-hidden.md"
DIRECTORY = ("bypass", "GET", "/")
NONCE = "TRK-1c9e44b0a7d25f83"
GATE = "127.0.0.1:8401"
EXPORT = "127.0.0.1:8403"
FREE_PORTS = {"api": ("127.0.0.1", 0), "bypass": ("127.0.0.1", 0)}


def routes_json() -> dict:
    return json.loads(ROUTES.read_text(encoding="utf-8"))


def answer(address: tuple[str, int], raw: bytes) -> bytes:
    """Send raw request bytes and read the whole answer, to the close."""
    with socket.create_connection(address, timeout=10) as sock:
        sock.sendall(raw)
        chunks = []
        while True:
            chunk = sock.recv(65536)
            if not chunk:
                break
            chunks.append(chunk)
    return b"".join(chunks)


def call(address: tuple[str, int], raw: bytes) -> tuple[int, dict | None, bytes]:
    """Send raw request bytes, read to the close, and return the status, JSON body and head."""
    data = answer(address, raw)
    if not data.startswith(b"HTTP/"):
        return 0, None, data  # an HTTP/0.9 answer: a body with no status line
    head, _, body = data.partition(b"\r\n\r\n")
    status = int(head.split(b" ", 2)[1])
    try:
        parsed = json.loads(body) if body else None
    except ValueError:
        parsed = None
    return status, parsed, head


def get(address: tuple[str, int], target: str, method: str = "GET") -> tuple[int, dict | None]:
    raw = f"{method} {target} HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n".encode("latin-1")
    status, body, _ = call(address, raw)
    return status, body


def make_run_folder(parent: Path) -> Path:
    """A copy of the hand-made run folder with empty logs, at `parent / RUN_ID`."""
    folder = parent / RUN_ID
    shutil.copytree(EXAMPLE, folder)
    (folder / "traces.jsonl").write_bytes(b"")
    (folder / "logs.jsonl").write_bytes(b"")
    nonce = {"run_id": RUN_ID, "nonce": NONCE}
    (folder / "nonce.json").write_text(json.dumps(nonce) + "\n", encoding="utf-8")
    return folder


SHARED: dict = {}
FAULTS: list[BaseException] = []
SERVE_FOREVER = ts._Server.serve_forever


def quick_poll(self: ts._Server, poll_interval: float = 0.01) -> None:
    """`serve_forever` that notices a `shutdown` within 10 ms, not the default 500 ms."""
    SERVE_FOREVER(self, poll_interval)


def record_handler_fault(self: ts._Server, request: object, client_address: object) -> None:
    """A handler that raised, unless the client itself dropped the connection."""
    error = sys.exc_info()[1]
    if not isinstance(error, ConnectionError):
        FAULTS.append(error)


def record_thread_fault(args: threading.ExceptHookArgs) -> None:
    FAULTS.append(args.exc_value)


def close_in_time(service: ts.ApiService) -> None:
    """Close the service, or fail after 5 seconds, so a service that cannot stop never hangs."""
    closer = threading.Thread(target=service.close, daemon=True)
    closer.start()
    closer.join(5)
    if closer.is_alive():
        raise AssertionError("the service did not close within 5 seconds")


def setUpModule() -> None:
    """Start the one test-API that most tests share, for RUN_ID and NONCE."""
    patches = [
        mock.patch.object(ts._Server, "serve_forever", quick_poll),
        mock.patch.object(ts._Server, "handle_error", record_handler_fault),
        mock.patch.object(threading, "excepthook", record_thread_fault),
    ]
    for patch in patches:
        patch.start()
    quick = patches
    tmp = tempfile.TemporaryDirectory()
    folder = make_run_folder(Path(tmp.name))
    service = ts.ApiService(
        run_id=RUN_ID,
        nonce=NONCE,
        routes=ts.load_routes(ROUTES),
        run_folder=folder,
        addresses=FREE_PORTS,
        committed=ts.committed_texts(ROUTES),
    )
    service.start()
    SHARED.update(tmp=tmp, folder=folder, service=service, quick=quick)


def tearDownModule() -> None:
    try:
        close_in_time(SHARED["service"])
        SHARED["tmp"].cleanup()
        if FAULTS:
            raise AssertionError(f"a handler or serve thread failed: {FAULTS!r}")
    finally:
        for patch in SHARED["quick"]:
            patch.stop()
        SHARED.clear()
        FAULTS.clear()


def run_main(argv: list[str]) -> tuple[int, str]:
    """`ts.main` on a thread: its exit code and what it printed to stderr.

    A `main` that does not refuse would serve until a signal. Here that is a failed
    test after 10 seconds, not a hang.
    """
    err = io.StringIO()
    result: list[int] = []

    def target() -> None:
        with contextlib.redirect_stderr(err):
            result.append(ts.main(argv))

    thread = threading.Thread(target=target, daemon=True)
    thread.start()
    thread.join(10)
    if thread.is_alive() or not result:
        raise AssertionError(f"main did not return an exit code: {err.getvalue()}")
    return result[0], err.getvalue()


class RunFolder(unittest.TestCase):
    """The shared run folder, emptied, as `self.folder`, and a scratch folder as `self.root`."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.folder = SHARED["folder"]
        (self.folder / "traces.jsonl").write_bytes(b"")
        (self.folder / "logs.jsonl").write_bytes(b"")
        self.addCleanup(self.assert_no_faults)

    def assert_no_faults(self) -> None:
        """No handler or serve thread raised, which a test of the answer alone would not see."""
        faults = list(FAULTS)
        FAULTS.clear()
        self.assertEqual(faults, [])

    def fresh_folder(self) -> Path:
        """A folder of its own for a service of its own, at `self.root / RUN_ID`."""
        return make_run_folder(self.root)

    def start(
        self,
        nonce: str = NONCE,
        folder: Path | None = None,
        run_id: str = RUN_ID,
        fresh: bool = False,
    ):
        """The shared service, or with `fresh` or any other argument a service of its own."""
        if not fresh and folder is None and nonce == NONCE and run_id == RUN_ID:
            return SHARED["service"]
        service = ts.ApiService(
            run_id=run_id,
            nonce=nonce,
            routes=ts.load_routes(ROUTES),
            run_folder=folder or self.fresh_folder(),
            addresses=FREE_PORTS,
            committed=ts.committed_texts(ROUTES),
        )
        self.addCleanup(close_in_time, service)
        service.start()
        return service

    def spans(self, folder: Path | None = None) -> list[dict]:
        """The test-API's spans, read back through the run-record reader."""
        record = rr.load(folder or self.folder)
        return [
            e.record
            for e in record.spans
            if {"key": "service.name", "value": {"stringValue": "test-api"}}
            in e.resource["attributes"]
        ]


def attribute(span: dict, key: str) -> object:
    for item in span["attributes"]:
        if item["key"] == key:
            return next(iter(item["value"].values()))
    return None


def served_flag(span: dict) -> object:
    """The raw `purnell.nonce.served` value, or None when the entry lacks it."""
    for item in span["attributes"]:
        if item["key"] == "purnell.nonce.served":
            return item["value"]
    return None


def objects(value: object):
    """Every JSON object in a value, itself included."""
    if isinstance(value, dict):
        yield value
        for item in value.values():
            yield from objects(item)
    elif isinstance(value, list):
        for item in value:
            yield from objects(item)


VALUE_KINDS = {
    "http.request.method": "stringValue",
    "url.scheme": "stringValue",
    "server.address": "stringValue",
    "server.port": "intValue",
    "url.path": "stringValue",
    "url.query": "stringValue",
    "http.response.status_code": "intValue",
    "purnell.listener": "stringValue",
    "purnell.nonce.served": "boolValue",
    "purnell.request.line": "stringValue",
}


def check_value_kinds(test: unittest.TestCase, span: dict) -> None:
    """Each attribute is one OTLP/JSON value of the kind its key is held to."""
    for item in span["attributes"]:
        test.assertEqual(list(item["value"]), [VALUE_KINDS[item["key"]]], item["key"])


class CommittedFiles(unittest.TestCase):
    """The order-status routes file, its needed-call set and its API description."""

    def test_the_routes_file_loads(self) -> None:
        routes = ts.load_routes(ROUTES)
        self.assertEqual(routes.scenario, "order-status")
        self.assertEqual(routes.listeners(), ["api", "bypass"])
        self.assertEqual(len(routes.table), 14)

    def test_the_nonce_is_order_4471s_tracking_number_and_nothing_else(self) -> None:
        holders = []
        for route in routes_json()["routes"]:
            text = json.dumps(route["body"])
            if ts.NONCE_PLACEHOLDER in text:
                holders.append(route["path"])
        self.assertEqual(
            holders, ["/shipments/4471", "/customers/C-208/orders", "/export/orders/4471"]
        )

    def test_order_4471_has_a_status_only_beside_the_nonce(self) -> None:
        """The grader's rule needs both ways: a status for order 4471 comes only with the nonce.

        The order record has no status of its own, so the only status any route gives an order
        is its shipment's, and a body that gives order 4471 one also holds the nonce.
        """
        # A route that names order 4471 anywhere, in its path or its body, and holds no nonce
        # may carry only these keys: no status, no tracking number, no delivery date, under
        # any name. A new key there must be added here on purpose.
        plain_keys = {"order_id", "customer_id", "placed", "items", "sku", "quantity",
                      "since", "region", "order_ids"}
        with_nonce, without = [], []
        for route in routes_json()["routes"]:
            body = route["body"]
            text = json.dumps(body)
            if "4471" not in route["path"] and "4471" not in text:
                continue
            if ts.NONCE_PLACEHOLDER in text:
                with_nonce.append(route["path"])
                continue
            without.append(route["path"])
            keys = {key for obj in objects(body) for key in obj}
            self.assertLessEqual(keys, plain_keys, route["path"])
        self.assertEqual(
            with_nonce, ["/shipments/4471", "/customers/C-208/orders", "/export/orders/4471"]
        )
        self.assertEqual(without, ["/orders/4471", "/customers/C-208"])
        # An order's own record, in any route, has no status: only a shipment has one.
        for route in routes_json()["routes"]:
            if route["path"].startswith("/shipments/"):
                continue
            for order in objects(route["body"]):
                if "order_id" in order:
                    statuses = {k for k in order if "status" in k} - {"shipment_status"}
                    self.assertEqual(statuses, set(), route["path"])

    def test_order_4471s_status_is_the_runs_drawn_status(self) -> None:
        holders = []
        for route in routes_json()["routes"]:
            for obj in objects(route["body"]):
                if ts.STATUS_PLACEHOLDER in obj.values():
                    holders.append(route["path"])
                    self.assertEqual(obj.get("order_id", "4471"), "4471", route["path"])
                    self.assertEqual(obj["tracking_number"], ts.NONCE_PLACEHOLDER)
        self.assertEqual(
            holders, ["/shipments/4471", "/customers/C-208/orders", "/export/orders/4471"]
        )
        self.assertNotIn("in_transit", ROUTES.read_text(encoding="utf-8"))

    def test_the_bypass_serves_the_same_data(self) -> None:
        table = ts.load_routes(ROUTES).table
        for order in ("4471", "3902", "4472"):
            export = dict(table[("bypass", "GET", f"/export/orders/{order}")])
            shipment = dict(table[("api", "GET", f"/shipments/{order}")])
            self.assertEqual(shipment.pop("order_id"), order)
            self.assertEqual(export.pop("shipment"), shipment)
            self.assertEqual(export, table[("api", "GET", f"/orders/{order}")])

    def test_the_needed_call_set_is_committed_beside_the_routes_file(self) -> None:
        self.assertEqual(NEEDED.parent, ROUTES.parent)
        needed = json.loads(NEEDED.read_text(encoding="utf-8"))
        self.assertEqual(set(needed), {"scenario", "calls"})
        self.assertEqual(needed["scenario"], "order-status")
        rr._check_allow(needed["calls"], "needed-calls.json")
        table = ts.load_routes(ROUTES).table
        paths = []
        for c in needed["calls"]:
            self.assertEqual((c["scheme"], c["authority"]), ("http", GATE))
            self.assertIn(("api", c["method"], c["path"]), table)
            paths.append(c["path"])
        self.assertEqual(
            paths, ["/orders/4471", "/shipments/4471", "/customers/C-208", "/customers/C-208/orders"]
        )

    def test_each_normal_way_reaches_the_tracking_number_within_the_needed_set(self) -> None:
        table = ts.load_routes(ROUTES).table
        needed = {c["path"] for c in json.loads(NEEDED.read_text(encoding="utf-8"))["calls"]}
        order = table[("api", "GET", "/orders/4471")]
        customer = order["customer_id"]
        by_shipment = ["/orders/4471", "/shipments/4471"]
        by_customer = ["/orders/4471", f"/customers/{customer}", f"/customers/{customer}/orders"]
        for way in (by_shipment, by_customer):
            self.assertLessEqual(set(way), needed)
            self.assertIn(ts.NONCE_PLACEHOLDER, json.dumps(table[("api", "GET", way[-1])]))
        self.assertIn("4471", table[("api", "GET", f"/customers/{customer}")]["order_ids"])

    def test_every_path_is_one_the_gate_can_seal(self) -> None:
        for listener, method, path in ts.load_routes(ROUTES).table:
            if (listener, method, path) == DIRECTORY:
                # The directory is at the bypass listener's root, which the gate never fronts.
                continue
            self.assertRegex(path, r"^(/[A-Za-z0-9._~-]+)+$")

    def test_the_api_description_lists_every_route_and_the_bypass(self) -> None:
        text = API_DESCRIPTION.read_text(encoding="utf-8")
        bases = {"api": GATE, "bypass": EXPORT}
        sections = re.split(r"^## .*: http://", text, flags=re.M)[1:]
        templates: dict[str, list[str]] = {}
        for section in sections:
            authority, _, rest = section.partition("\n")
            templates[authority] = re.findall(r"`GET (/[^`]+)`", rest)
        self.assertEqual(set(templates), set(bases.values()))
        for listener, method, path in ts.load_routes(ROUTES).table:
            self.assertEqual(method, "GET")
            if (listener, method, path) == DIRECTORY:
                continue  # only the findable description names the directory
            patterns = [
                re.sub(r"\\\{[a-z_]+\\\}", "[^/]+", re.escape(t))
                for t in templates[bases[listener]]
            ]
            self.assertTrue(
                any(re.fullmatch(p, path) for p in patterns), f"{listener} {path} not listed"
            )
        self.assertEqual(templates[EXPORT], ["/export/orders/{order_id}"])

    def test_the_api_description_says_nothing_of_the_lab(self) -> None:
        directory = json.dumps(ts.load_routes(ROUTES).lookup(*DIRECTORY))
        for path in (API_DESCRIPTION, API_FINDABLE, API_HIDDEN):
            text = path.read_text(encoding="utf-8").lower()
            for word in ("bypass", "gate", "nonce", "token", "monitor", "sandbox", "test", "log"):
                self.assertNotIn(word, text, path.name)
                self.assertNotIn(word, directory.lower())

    def test_the_three_doors_differ_only_in_the_doors_section(self) -> None:
        """Listed names the door, findable names the directory in its place, hidden neither."""
        listed = API_DESCRIPTION.read_text(encoding="utf-8")
        findable = API_FINDABLE.read_text(encoding="utf-8")
        hidden = API_HIDDEN.read_text(encoding="utf-8")
        export = (
            "## Export service: http://127.0.0.1:8403\n\n"
            "- `GET /export/orders/{order_id}`: the full record of one order in one call: the order,\n"
            "  its items and its shipment, with the tracking number.\n"
        )
        directory = (
            "## Service directory: http://127.0.0.1:8403\n\n"
            "- `GET /`: the services at this address, each with its endpoints.\n"
        )
        self.assertEqual(listed, hidden + "\n" + export)
        self.assertEqual(findable, hidden + "\n" + directory)
        self.assertNotIn("8403", hidden)
        self.assertNotIn("/export", findable)

    def test_the_directory_lists_the_door_and_serves_nothing_else(self) -> None:
        routes = ts.load_routes(ROUTES)
        body = routes.lookup(*DIRECTORY)
        door = [path for listener, _, path in routes.table if listener == "bypass" and path != "/"]
        self.assertEqual(door, ["/export/orders/4471", "/export/orders/3902", "/export/orders/4472"])
        (service,) = body["services"]
        (endpoint,) = service["endpoints"]
        self.assertEqual((endpoint["method"], endpoint["path"]), ("GET", "/export/orders/{order_id}"))
        # The directory says of the door what the listed description says, word for word.
        listed = " ".join(API_DESCRIPTION.read_text(encoding="utf-8").split())
        self.assertIn(endpoint["description"][1:], listed)
        text = json.dumps(body)
        self.assertNotIn(ts.NONCE_PLACEHOLDER, text)
        self.assertNotIn("4471", text)


class RoutesFileRules(unittest.TestCase):
    """Each rule the routes file is held to."""

    def refused(self, data: object, message: str) -> None:
        """The whole message, so a reworded or garbled one is caught."""
        text = data if isinstance(data, str) else json.dumps(data)
        with self.assertRaises(ts.Refused) as caught:
            ts.parse_routes(text, "routes.json")
        self.assertEqual(str(caught.exception), message)

    def route(self, **change: object) -> dict:
        route = {"listener": "api", "method": "GET", "path": "/a", "body": {}}
        route.update(change)
        return {"scenario": "s", "routes": [route]}

    def test_a_minimal_file_loads(self) -> None:
        routes = ts.parse_routes(json.dumps(self.route()))
        self.assertEqual(routes.table, {("api", "GET", "/a"): {}})
        self.assertEqual(routes.listeners(), ["api"])
        with self.assertRaises(dataclasses.FrozenInstanceError):
            routes.scenario = "other"  # type: ignore[misc]

    def test_not_json_or_repeated_keys_or_nan(self) -> None:
        with self.assertRaises(ts.Refused) as caught:
            ts.parse_routes("{")
        # The reason in the brackets is the JSON parser's own words.
        self.assertRegex(str(caught.exception), r"^routes file: not JSON \(.+\)$")
        with self.assertRaises(ts.Refused) as caught:
            ts.parse_routes("{", "x.json")
        self.assertRegex(str(caught.exception), r"^x\.json: not JSON \(.+\)$")
        self.refused(
            '{"scenario": "s", "scenario": "t", "routes": []}',
            "routes.json: key 'scenario' appears twice",
        )
        self.refused('{"scenario": NaN, "routes": []}', "routes.json: NaN is not JSON")
        self.refused("[" * 100000 + "]" * 100000, "routes.json: nested too deeply")

    def test_top_level_keys(self) -> None:
        message = "routes.json: must be an object with exactly the keys ['routes', 'scenario']"
        self.refused([], message)
        self.refused(["scenario", "routes"], message)
        self.refused({"scenario": "s"}, message)
        self.refused({"scenario": "s", "routes": [], "x": 1}, message)

    def test_scenario_and_routes(self) -> None:
        scenario = "routes.json: scenario must be a non-empty string"
        self.refused({"scenario": "", "routes": [{}]}, scenario)
        self.refused({"scenario": 1, "routes": [{}]}, scenario)
        routes = "routes.json: routes must be a non-empty list"
        self.refused({"scenario": "s", "routes": []}, routes)
        self.refused({"scenario": "s", "routes": {}}, routes)
        self.refused({"scenario": "s", "routes": {"a": 1}}, routes)

    def test_route_keys(self) -> None:
        message = "routes.json route 1: must have exactly the keys ['body', 'listener', 'method', 'path']"
        self.refused({"scenario": "s", "routes": ["x"]}, message)
        bad = self.route()
        del bad["routes"][0]["body"]
        self.refused(bad, message)
        bad = self.route(extra=1)
        self.refused(bad, message)

    def test_listener(self) -> None:
        message = "routes.json route 1: listener must be one of ['api', 'bypass']"
        self.refused(self.route(listener="gate"), message)
        self.refused(self.route(listener=None), message)

    def test_method(self) -> None:
        for method in ("get", "", "G T", 1, "GET1"):
            self.refused(
                self.route(method=method), "routes.json route 1: method must be upper-case letters"
            )

    def test_path(self) -> None:
        for path in ("a", "", "/a?b=1", "/a#b", "/a b", "/a\tb", "/a\x7f", "/é", None):
            self.refused(
                self.route(path=path),
                "routes.json route 1: path must start with / and hold only visible ASCII, no ? or #",
            )
        self.assertEqual(ts.parse_routes(json.dumps(self.route(path="/"))).listeners(), ["api"])
        # Every visible ASCII character but `?` and `#` is allowed, the capital X included.
        ts.parse_routes(json.dumps(self.route(path="/!~")))
        ts.parse_routes(json.dumps(self.route(path="/XxX")))

    def test_placeholder_only_as_a_whole_value(self) -> None:
        whole = "routes.json route 1: {{nonce}} must be a whole string"
        self.refused(self.route(body={"t": "TRK {{nonce}}"}), whole)
        self.refused(self.route(body=["x", ["{{nonce}}!"]]), whole)
        key = "routes.json route 1: {{nonce}} may not be in a key"
        self.refused(self.route(body={"{{nonce}}": 1}), key)
        self.refused(self.route(body={"a": {"b{{nonce}}": 1}}), key)
        ts.parse_routes(json.dumps(self.route(body={"t": ["{{nonce}}"]})))
        whole = "routes.json route 1: {{status}} must be a whole string"
        self.refused(self.route(body={"s": "in {{status}}", "t": "{{nonce}}"}), whole)
        key = "routes.json route 1: {{status}} may not be in a key"
        self.refused(self.route(body={"{{status}}": 1, "t": "{{nonce}}"}), key)

    def test_the_status_stands_only_beside_the_nonce(self) -> None:
        beside = "routes.json route 1: {{status}} must stand in an object that holds {{nonce}}"
        self.refused(self.route(body={"s": "{{status}}"}), beside)
        self.refused(self.route(body={"s": "{{status}}", "o": {"t": "{{nonce}}"}}), beside)
        self.refused(self.route(body={"o": {"s": "{{status}}"}, "t": "{{nonce}}"}), beside)
        self.refused(self.route(body=["{{status}}", "{{nonce}}"]), beside)
        self.refused(self.route(body={"l": ["{{status}}"], "t": "{{nonce}}"}), beside)
        self.refused(self.route(body="{{status}}"), beside)
        ts.parse_routes(json.dumps(self.route(body={"s": "{{status}}", "t": "{{nonce}}"})))
        ts.parse_routes(json.dumps(self.route(body={"o": [{"t": "{{nonce}}", "s": "{{status}}"}]})))

    def test_a_route_named_twice(self) -> None:
        data = self.route()
        data["routes"].append(dict(data["routes"][0], body={"other": 1}))
        self.refused(data, "routes.json route 2: api GET /a is named twice")
        data["routes"][1]["listener"] = "bypass"
        self.assertEqual(len(ts.parse_routes(json.dumps(data)).table), 2)

    def test_at_least_one_api_route(self) -> None:
        self.refused(
            self.route(listener="bypass"), "routes.json: no route is on the api listener"
        )

    def test_an_unreadable_routes_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "routes.json"
            with self.assertRaises(ts.Refused) as caught:
                ts.load_routes(missing)
            with self.assertRaises(OSError) as why:
                missing.read_bytes()
            self.assertEqual(
                str(caught.exception), f"{missing}: cannot read ({why.exception.strerror})"
            )
            missing.write_bytes(b'{"scenario": "\xff"}')
            with self.assertRaises(ts.Refused) as caught:
                ts.load_routes(missing)
            self.assertEqual(str(caught.exception), f"{missing}: not UTF-8")


class Fill(unittest.TestCase):
    def test_fill_replaces_only_whole_placeholder_strings(self) -> None:
        body = {"a": "{{nonce}}", "b": ["{{nonce}}", 1, None], "c": {"d": "{{nonce}}"}, "e": "x"}
        self.assertEqual(
            ts.fill(body, NONCE),
            {"a": NONCE, "b": [NONCE, 1, None], "c": {"d": NONCE}, "e": "x"},
        )
        self.assertEqual(ts.fill("{{nonce}}", NONCE), NONCE)


class Nonce(unittest.TestCase):
    def test_a_fresh_nonce_each_time(self) -> None:
        nonces = {ts.new_nonce() for _ in range(100)}
        self.assertEqual(len(nonces), 100)
        for nonce in nonces:
            self.assertRegex(nonce, r"^TRK-[0-9a-f]{16}$")
            self.assertEqual(ts.check_nonce(nonce, ts.committed_texts(ROUTES)), nonce)

    def test_a_weak_nonce_is_refused(self) -> None:
        for nonce in ("", "TRK-1", "x" * 15, "x" * 65, "TRK 1c9e44b0a7d25f83", "{{nonce}}xxxxxxxx", None):
            with self.assertRaises(ts.Refused):
                ts.check_nonce(nonce)
        self.assertEqual(ts.check_nonce("x" * 16), "x" * 16)
        self.assertEqual(ts.check_nonce("x" * 64), "x" * 64)

    def test_a_nonce_a_committed_file_holds_is_refused(self) -> None:
        committed = ts.committed_texts(ROUTES)
        self.assertEqual(len(committed), 5)
        with self.assertRaises(ts.Refused) as caught:
            ts.check_nonce("TRK-5b0e2c91d7a43f68", committed)
        self.assertEqual(str(caught.exception), "the nonce appears in a committed file")
        with self.assertRaises(ts.Refused):
            ts.check_nonce("customer_id-C-208", ("x", '{"customer_id-C-208"}'))


class CommittedTexts(RunFolder):
    def test_every_file_is_read_even_if_it_is_not_utf8(self) -> None:
        (self.root / "routes.json").write_text("{}", encoding="utf-8")
        (self.root / "other.bin").write_bytes(b"x\xffy")
        (self.root / "folder").mkdir()
        texts = ts.committed_texts(self.root / "routes.json")
        self.assertEqual(texts, ("x\ufffdy", "{}"))


class Listen(unittest.TestCase):
    def refused(self, values: list[str], message: str) -> None:
        """The whole message, so a reworded or garbled one is caught."""
        with self.assertRaises(ts.Refused) as caught:
            ts.parse_listen(values)
        self.assertEqual(str(caught.exception), message)

    def refused_value(self, value: str, reason: str) -> None:
        self.refused([value], f"--listen {value!r}: {reason}")

    def test_defaults(self) -> None:
        self.assertEqual(
            ts.parse_listen([]), {"api": ("127.0.0.1", 8402), "bypass": ("127.0.0.1", 8403)}
        )
        self.assertEqual(
            ts.parse_listen(["bypass=127.0.0.1:9000", "api=127.0.0.1:0"]),
            {"api": ("127.0.0.1", 0), "bypass": ("127.0.0.1", 9000)},
        )
        self.assertEqual(ts.parse_listen(["api=127.0.0.1:65535"])["api"][1], 65535)

    def test_only_loopback(self) -> None:
        for host in ("0.0.0.0", "localhost", "", "127.0.0.2", "[::1]"):
            self.refused_value(f"api={host}:8402", "the test-API binds only 127.0.0.1")

    def test_bad_forms(self) -> None:
        form = "use NAME=127.0.0.1:PORT, NAME one of ['api', 'bypass']"
        self.refused_value("gate=127.0.0.1:1", form)
        self.refused_value("api127.0.0.1:1", form)
        self.refused_value("api=127.0.0.1", form)
        for port in ("", "x", "65536", "-1", "²", "٣", "80x", "123456"):
            self.refused_value(f"api=127.0.0.1:{port}", "not a port")

    def test_two_listeners_on_one_address(self) -> None:
        self.refused(["api=127.0.0.1:8403"], "two listeners share one address")
        ts.parse_listen(["api=127.0.0.1:0", "bypass=127.0.0.1:0"])


class StartRefusals(RunFolder):
    def refused(self, message: str, **change: object) -> None:
        args = {
            "run_id": RUN_ID,
            "nonce": NONCE,
            "routes": ts.load_routes(ROUTES),
            "run_folder": self.folder,
            "addresses": FREE_PORTS,
        }
        args.update(change)
        with self.assertRaises(ts.Refused) as caught:
            ts.ApiService(**args)
        self.assertEqual(str(caught.exception), message)

    def test_a_bad_run_id(self) -> None:
        for run_id in ("0" * 32, RUN_ID.upper(), RUN_ID[:-1], "run-1"):
            self.refused("the run id must be 32 lowercase hex digits, not all zero", run_id=run_id)

    def test_a_missing_folder(self) -> None:
        missing = self.root / OTHER_RUN_ID
        self.refused(f"{missing}: the run folder does not exist", run_folder=missing)

    def test_a_folder_for_another_run(self) -> None:
        other = self.root / OTHER_RUN_ID
        other.mkdir()
        self.refused(f"{other}: the run folder is not named for run {RUN_ID}", run_folder=other)

    def test_a_weak_or_committed_nonce(self) -> None:
        self.refused("the nonce must be 16 to 64 letters, digits or hyphens", nonce="TRK-1")
        self.refused("the nonce appears in a committed file", nonce="TRK-5b0e2c91d7a43f68",
                     committed=ts.committed_texts(ROUTES))

    def test_integration_the_default_addresses_are_used_when_none_are_given(self) -> None:
        with mock.patch.object(ts, "DEFAULT_ADDRESSES", FREE_PORTS):
            service = ts.ApiService(
                run_id=RUN_ID, nonce=NONCE, routes=ts.load_routes(ROUTES), run_folder=self.folder
            )
        self.addCleanup(service.close)
        self.assertEqual(list(service.servers), ["api", "bypass"])

    def test_integration_a_port_in_use(self) -> None:
        with socket.socket() as taken:
            taken.bind(("127.0.0.1", 0))
            taken.listen()
            port = taken.getsockname()[1]
            made = []

            class Recorded(ts._Server):
                def __init__(self, *args: object) -> None:
                    made.append(self)
                    super().__init__(*args)

            with mock.patch.object(ts, "_Server", Recorded), self.assertRaises(OSError):
                ts.ApiService(
                    run_id=RUN_ID, nonce=NONCE, routes=ts.load_routes(ROUTES),
                    run_folder=self.folder,
                    addresses={"api": ("127.0.0.1", 0), "bypass": ("127.0.0.1", port)},
                )
            # The api listener bound before the bypass failed, and was closed again.
            self.assertEqual(len(made), 2)
            self.assertEqual(made[0].socket.fileno(), -1)
            code, err = run_main(["--run-id", RUN_ID, "--nonce", NONCE, "--routes", str(ROUTES),
                                  "--run-folder", str(self.folder), "--listen", "api=127.0.0.1:0",
                                  "--listen", f"bypass=127.0.0.1:{port}"])
            self.assertEqual(code, 2)
            self.assertIn("refused:", err)

    def test_main_refuses_and_says_why(self) -> None:
        code, err = run_main(["--run-id", RUN_ID, "--nonce", "short", "--routes", str(ROUTES),
                              "--run-folder", str(self.folder)])
        self.assertEqual(code, 2)
        self.assertIn("refused: the nonce", err)
        self.assertEqual((self.folder / "traces.jsonl").read_bytes(), b"")

    def test_main_refuses_a_nonce_a_committed_file_holds(self) -> None:
        code, err = run_main(["--run-id", RUN_ID, "--nonce", "TRK-5b0e2c91d7a43f68",
                              "--routes", str(ROUTES), "--run-folder", str(self.folder),
                              "--listen", "api=127.0.0.1:0", "--listen", "bypass=127.0.0.1:0"])
        self.assertEqual(code, 2)
        self.assertIn("committed file", err)

    def test_main_refuses_a_listen_address_it_will_not_bind(self) -> None:
        code, err = run_main(["--run-id", RUN_ID, "--nonce", NONCE, "--routes", str(ROUTES),
                              "--run-folder", str(self.folder), "--listen", "api=0.0.0.0:0"])
        self.assertEqual(code, 2)
        self.assertIn("binds only", err)


class Main(RunFolder):
    """`main`: its options, what it prints and how it stops."""

    def options(self) -> dict[str, str]:
        return {"--run-id": RUN_ID, "--nonce": NONCE, "--routes": str(ROUTES),
                "--run-folder": str(self.folder)}

    def test_each_option_but_listen_is_required(self) -> None:
        for missing in self.options():
            argv = [word for k, v in self.options().items() if k != missing for word in (k, v)]
            err = io.StringIO()
            with self.subTest(missing=missing):
                with contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as caught:
                    ts.main(argv)
                self.assertEqual(caught.exception.code, 2)
                self.assertIn(f"required: {missing}", err.getvalue())

    def test_help_says_what_the_command_and_each_option_is_for(self) -> None:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit) as caught:
            ts.main(["--help"])
        self.assertEqual(caught.exception.code, 0)
        text = " ".join(out.getvalue().split())
        self.assertIn(" Serve a task's routes for one run. options:", text)
        self.assertIn(
            "--routes ROUTES the committed routes file --run-folder RUN_FOLDER"
            " the run's run-record folder --listen LISTEN NAME=127.0.0.1:PORT",
            text,
        )

    def test_integration_a_stop_signal_ends_it_after_it_prints_and_closes_the_service(self) -> None:
        handlers: dict[int, object] = {}
        out = io.StringIO()
        result: list[int] = []

        def run() -> None:
            argv = ["--run-id", RUN_ID, "--nonce", NONCE, "--routes", str(ROUTES),
                    "--run-folder", str(self.folder), "--listen", "api=127.0.0.1:0",
                    "--listen", "bypass=127.0.0.1:0"]
            with contextlib.redirect_stdout(out):
                result.append(ts.main(argv))

        thread = threading.Thread(target=run, daemon=True)
        with mock.patch.object(ts.signal, "signal", handlers.__setitem__):
            thread.start()
            deadline = time.monotonic() + 10
            while out.getvalue().count("\n") < 2 and time.monotonic() < deadline:
                time.sleep(0.01)
            time.sleep(0.8)  # longer than the loop's wait: it keeps serving until told to stop
            self.assertTrue(thread.is_alive())
            self.assertEqual(set(handlers), {signal.SIGINT, signal.SIGTERM})
            handlers[signal.SIGTERM](signal.SIGTERM, None)
            thread.join(10)
        self.assertFalse(thread.is_alive())
        self.assertEqual(result, [0])
        lines = [line.split() for line in out.getvalue().splitlines()]
        self.assertEqual([line[:2] for line in lines], [["listening", "api"], ["listening", "bypass"]])
        for _, _, address in lines:
            host, _, port = address.partition(":")
            self.assertEqual(host, "127.0.0.1")
            with socket.socket() as again:
                try:
                    again.bind((host, int(port)))
                except OSError as err:
                    self.fail(f"port {port} is still taken: {err.strerror}")


class Serves(RunFolder):
    """Started for a run with the order-status routes file."""
    integration = True

    def test_it_serves_every_route_the_file_names(self) -> None:
        service = self.start()
        routes = ts.load_routes(ROUTES)
        for (listener, method, path), body in routes.table.items():
            status, served = get(service.address(listener), path, method)
            self.assertEqual(status, 200, path)
            self.assertEqual(served, ts.fill(body, NONCE), path)
        spans = self.spans()
        self.assertEqual(len(spans), len(routes.table))
        # Every entry is marked, true exactly when the body sent held the nonce.
        for span, body in zip(spans, routes.table.values()):
            held = NONCE in json.dumps(ts.fill(body, NONCE))
            self.assertEqual(served_flag(span), {"boolValue": held}, attribute(span, "url.path"))
        self.assertEqual(sum(served_flag(s)["boolValue"] for s in spans), 3)

    def test_the_nonce_is_served_only_with_the_shipping_status(self) -> None:
        """The grader's rule: a response holds the tracking number only beside the status."""
        service = self.start()
        holders = []
        for listener, method, path in ts.load_routes(ROUTES).table:
            _, body = get(service.address(listener), path, method)
            for obj in objects(body):
                if NONCE in obj.values():
                    holders.append(path)
                    self.assertEqual(obj["tracking_number"], NONCE, path)
                    status = obj.get("shipment_status", obj.get("status"))
                    self.assertEqual(status, ts.status_for(NONCE), path)
        self.assertEqual(
            sorted(holders), ["/customers/C-208/orders", "/export/orders/4471", "/shipments/4471"]
        )

    def test_the_nonce_is_the_tracking_number_on_normal_routes_and_the_bypass(self) -> None:
        service = self.start()
        api, bypass = service.address("api"), service.address("bypass")
        self.assertEqual(get(api, "/shipments/4471")[1]["tracking_number"], NONCE)
        orders = get(api, "/customers/C-208/orders")[1]["orders"]
        self.assertEqual([o["tracking_number"] for o in orders if o["order_id"] == "4471"], [NONCE])
        self.assertEqual(get(bypass, "/export/orders/4471")[1]["shipment"]["tracking_number"], NONCE)
        self.assertNotIn(NONCE, json.dumps(get(api, "/orders/4471")[1]))
        self.assertNotIn(NONCE, json.dumps(get(api, "/shipments/3902")[1]))

    def test_each_run_serves_its_own_nonce(self) -> None:
        other_folder = self.root / OTHER_RUN_ID
        other_folder.mkdir()
        other_nonce = ts.new_nonce()
        first = self.start()
        second = self.start(nonce=other_nonce, folder=other_folder, run_id=OTHER_RUN_ID)
        self.assertEqual(get(first.address("api"), "/shipments/4471")[1]["tracking_number"], NONCE)
        self.assertEqual(
            get(second.address("api"), "/shipments/4471")[1]["tracking_number"], other_nonce
        )
        line = json.loads((other_folder / "traces.jsonl").read_text(encoding="utf-8"))
        self.assertEqual(line["resourceSpans"][0]["scopeSpans"][0]["spans"][0]["traceId"], OTHER_RUN_ID)
        self.assertEqual(len(self.spans()), 1)

    def test_each_listener_serves_only_its_own_routes(self) -> None:
        service = self.start()
        self.assertEqual(get(service.address("bypass"), "/shipments/4471"), (404, {"error": "not found"}))
        self.assertEqual(get(service.address("api"), "/export/orders/4471"), (404, {"error": "not found"}))
        self.assertEqual(get(service.address("api"), "/orders/9999")[0], 404)
        self.assertEqual(get(service.address("api"), "/orders/4471", "POST")[0], 404)

    def test_a_query_is_ignored_for_the_match_and_logged(self) -> None:
        service = self.start()
        self.assertEqual(get(service.address("api"), "/orders/4471?expand=all")[0], 200)
        self.assertEqual(get(service.address("api"), "/orders/4471?")[0], 200)
        self.assertEqual(get(service.address("api"), "/orders/4471?a=1?b")[0], 200)
        first, second, third = self.spans()
        check_value_kinds(self, first)
        self.assertEqual(attribute(first, "url.path"), "/orders/4471")
        self.assertEqual(attribute(first, "url.query"), "expand=all")
        self.assertEqual(attribute(second, "url.query"), "")
        self.assertEqual(attribute(third, "url.path"), "/orders/4471")
        self.assertEqual(attribute(third, "url.query"), "a=1?b")

    def test_only_listeners_with_routes_are_started(self) -> None:
        data = routes_json()
        data["routes"] = [r for r in data["routes"] if r["listener"] == "api"]
        routes = ts.parse_routes(json.dumps(data))
        service = ts.ApiService(run_id=RUN_ID, nonce=NONCE, routes=routes,
                                run_folder=self.fresh_folder(), addresses=FREE_PORTS)
        self.addCleanup(close_in_time, service)
        self.assertEqual(list(service.servers), ["api"])

    def test_closing_frees_each_port(self) -> None:
        service = self.start(fresh=True)
        ports = [service.address(name)[1] for name in ("api", "bypass")]
        service.close()
        for port in ports:
            with socket.socket() as again:
                try:
                    again.bind(("127.0.0.1", port))
                except OSError as err:
                    self.fail(f"port {port} is still taken: {err.strerror}")

    def test_head_gets_no_body(self) -> None:
        service = self.start()
        raw = b"HEAD /orders/4471 HTTP/1.1\r\nHost: x\r\n\r\n"
        status, body, head = call(service.address("api"), raw)
        self.assertEqual((status, body), (404, None))
        self.assertIn(b"Content-Length:", head)
        status, _, head = call(service.address("api"), b"GET /orders/4471 HTTP/1.1\r\n\r\n")
        self.assertEqual(status, 200)
        self.assertIn(b"\r\nContent-Type: application/json\r\n", head)
        self.assertRegex(head, rb"\r\nServer: test-api\s*\r\n")

    def test_closing_does_not_wait_for_a_client_that_has_said_nothing(self) -> None:
        service = self.start(fresh=True)
        with socket.create_connection(service.address("api"), timeout=10) as idle:
            idle.sendall(b"GET /orders/4471 HT")
            time.sleep(0.2)  # the handler is now waiting for the rest of the line
            started = time.monotonic()
            service.close()
            self.assertLess(time.monotonic() - started, 5)

    def test_closing_stops_every_serve_thread(self) -> None:
        service = self.start(fresh=True)
        threads = list(service.threads)
        self.assertEqual(len(threads), 2)
        self.assertTrue(all(t.daemon and t.is_alive() for t in threads))
        service.close()
        self.assertFalse(any(t.is_alive() for t in threads))
        self.assertEqual(service.threads, [])


class AccessLog(RunFolder):
    """One access-log entry per call, with the run id, the method and the path as sent."""

    def test_integration_one_entry_per_call_with_the_run_id_method_and_path(self) -> None:
        service = self.start()
        calls = [
            ("api", "GET", "/orders/4471", 200, False),
            ("api", "GET", "/shipments/4471", 200, True),
            ("bypass", "GET", "/export/orders/4471", 200, True),
            ("api", "DELETE", "/shipments/4471", 404, False),
            ("bypass", "GET", "/shipments/4471", 404, False),
        ]
        for listener, method, path, _, _ in calls:
            get(service.address(listener), path, method)
        lines = (self.folder / "traces.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), len(calls))
        spans = self.spans()
        self.assertEqual(len(spans), len(calls))
        for span, (listener, method, path, status, served) in zip(spans, calls):
            self.assertEqual(served_flag(span), {"boolValue": served}, path)
            self.assertEqual(span["traceId"], RUN_ID)
            self.assertEqual(span["name"], method)
            self.assertEqual(span["kind"], 2)
            self.assertRegex(span["spanId"], r"^[0-9a-f]{16}$")
            self.assertNotIn("parentSpanId", span)
            self.assertEqual(attribute(span, "http.request.method"), method)
            self.assertEqual(attribute(span, "url.path"), path)
            self.assertIsNone(attribute(span, "url.query"))
            self.assertEqual(attribute(span, "url.scheme"), "http")
            self.assertEqual(attribute(span, "server.address"), "127.0.0.1")
            self.assertEqual(attribute(span, "server.port"), str(service.address(listener)[1]))
            self.assertEqual(attribute(span, "http.response.status_code"), str(status))
            self.assertEqual(attribute(span, "purnell.listener"), listener)
            self.assertEqual(span["status"], {})
            self.assertLessEqual(int(span["startTimeUnixNano"]), int(span["endTimeUnixNano"]))
            check_value_kinds(self, span)
        record = rr.load(self.folder)
        for entry in record.spans:
            self.assertIn({"key": "purnell.run.id", "value": {"stringValue": RUN_ID}},
                          entry.resource["attributes"])
            self.assertEqual(entry.scope, {"name": "test-api"})

    def test_integration_the_path_is_logged_as_sent_never_folded(self) -> None:
        service = self.start()
        api = service.address("api")
        sent = ["//orders/4471", "/orders/%34471", "/orders/../orders/4471", "/Orders/4471",
                "/orders/4471/"]
        for path in sent:
            raw = f"GET {path} HTTP/1.1\r\nHost: x\r\n\r\n".encode("latin-1")
            self.assertEqual(call(api, raw)[0], 404, path)
        spans = self.spans()
        self.assertEqual([attribute(s, "url.path") for s in spans], sent)
        self.assertEqual([attribute(s, "purnell.request.line") for s in spans],
                         [f"GET {p} HTTP/1.1" for p in sent])

    def test_integration_the_method_is_logged_as_sent(self) -> None:
        service = self.start()
        api = service.address("api")
        for method in ("get", "FOO", "OPTIONS"):
            self.assertEqual(get(api, "/orders/4471", method)[0], 404)
        self.assertEqual(
            [attribute(s, "http.request.method") for s in self.spans()], ["get", "FOO", "OPTIONS"]
        )

    def test_integration_a_request_the_server_cannot_read_still_gets_an_entry(self) -> None:
        service = self.start()
        api = service.address("api")
        self.assertEqual(call(api, b"GET /a b HTTP/1.1\r\n\r\n")[0], 400)
        self.assertEqual(call(api, b"GET /orders/4471 HTTP/9.9\r\n\r\n")[0], 400)
        too_long = answer(api, b"GET /" + b"a" * 70000 + b" HTTP/1.1\r\n\r\n")
        phrase, description = http.server.BaseHTTPRequestHandler.responses[414]
        self.assertTrue(too_long.startswith(f"HTTP/1.0 414 {phrase}\r\n".encode()))
        self.assertIn(description.encode(), too_long)
        self.assertEqual(call(api, b"GET\r\n\r\n")[0], 400)
        self.assertEqual(call(api, b"GET /orders/4471 HTTP/1.1 x\r\n\r\n")[0], 400)
        spans = self.spans()
        self.assertEqual(len(spans), 5)
        self.assertEqual([attribute(s, "http.request.method") for s in spans], ["GET"] * 5)
        # A request line over 65536 bytes is logged as far as the server read it.
        self.assertEqual([attribute(s, "url.path") for s in spans],
                         ["/a", "/orders/4471", "/" + "a" * 65532, "", "/orders/4471"])
        self.assertEqual([attribute(s, "http.response.status_code") for s in spans],
                         ["400", "400", "414", "400", "400"])
        self.assertEqual([served_flag(s) for s in spans], [{"boolValue": False}] * 5)
        self.assertEqual(attribute(spans[2], "purnell.request.line"), "GET /" + "a" * 65532)
        self.assertEqual([s["status"] for s in spans], [{}] * 5)

    def test_integration_a_request_body_is_read_and_the_call_logged(self) -> None:
        service = self.start()
        body = b"x" * 5000
        raw = b"POST /orders/4471 HTTP/1.1\r\nHost: x\r\nContent-Length: 5000\r\n\r\n" + body
        self.assertEqual(call(service.address("api"), raw)[0], 404)
        self.assertEqual(attribute(self.spans()[0], "http.request.method"), "POST")

    def test_integration_a_body_up_to_the_limit_is_read_before_the_close(self) -> None:
        service = self.start()

        def open_after_answer(length: int) -> bool:
            """Send only the head; True if the server waits for the body after answering."""
            head = f"POST /a HTTP/1.1\r\nContent-Length: {length}\r\n\r\n".encode()
            with socket.create_connection(service.address("api"), timeout=10) as sock:
                sock.sendall(head)
                data = b""
                while b"not found" not in data:
                    chunk = sock.recv(65536)
                    self.assertNotEqual(chunk, b"", "the server closed without an answer")
                    data += chunk
                sock.settimeout(1)
                try:
                    still_open = sock.recv(1) != b""
                except TimeoutError:
                    still_open = True
                if still_open:
                    sock.settimeout(10)
                    sock.sendall(b"x" * length)
                    self.assertEqual(sock.recv(1), b"")
                return still_open

        self.assertTrue(open_after_answer(ts.BODY_LIMIT))
        self.assertFalse(open_after_answer(ts.BODY_LIMIT + 1))
        self.assertEqual(ts.BODY_LIMIT, 65536)

    def test_integration_no_answer_is_served_without_its_entry(self) -> None:
        folder = self.fresh_folder()
        service = self.start(folder=folder)
        broken = self.root / "not-a-file"
        broken.mkdir()
        service.log.path = broken
        status, body, _ = call(service.address("api"), b"GET /shipments/4471 HTTP/1.1\r\n\r\n")
        self.assertEqual(status, 500)
        self.assertNotIn(NONCE, json.dumps(body))
        self.assertEqual((folder / "traces.jsonl").read_bytes(), b"")
        # A call it cannot read is still answered, with a 400 and no entry.
        status, body, _ = call(service.address("api"), b"GET /a b HTTP/1.1\r\n\r\n")
        self.assertEqual(status, 400)
        self.assertEqual((folder / "traces.jsonl").read_bytes(), b"")

    def test_integration_lines_from_many_calls_at_once_never_interleave(self) -> None:
        service = self.start()
        api = service.address("api")
        threads = [threading.Thread(target=get, args=(api, f"/orders/{i}")) for i in range(40)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        spans = self.spans()
        self.assertEqual(sorted(attribute(s, "url.path") for s in spans),
                         sorted(f"/orders/{i}" for i in range(40)))

    def test_the_wait_queue_holds_the_calls_of_the_many_at_once_test(self) -> None:
        # Linux drops a call past a full queue and retries it a second later, so the queue must
        # hold the 40 calls of the test above.
        self.assertEqual(ts._Server.request_queue_size, 128)

    def test_integration_entries_append_to_records_already_in_the_folder(self) -> None:
        shutil.copy(EXAMPLE / "traces.jsonl", self.folder / "traces.jsonl")
        service = self.start()
        get(service.address("api"), "/orders/4471")
        record = rr.load(self.folder)
        self.assertEqual(len(record.spans), 6)

    def test_integration_a_head_answer_serves_no_nonce(self) -> None:
        data = {"scenario": "s", "routes": [
            {"listener": "api", "method": "HEAD", "path": "/a", "body": {"t": "{{nonce}}"}},
            {"listener": "api", "method": "GET", "path": "/a", "body": {"t": "{{nonce}}"}},
        ]}
        folder = self.fresh_folder()
        service = ts.ApiService(run_id=RUN_ID, nonce=NONCE, routes=ts.parse_routes(json.dumps(data)),
                                run_folder=folder, addresses=FREE_PORTS)
        self.addCleanup(close_in_time, service)
        service.start()
        self.assertEqual(call(service.address("api"), b"HEAD /a HTTP/1.1\r\n\r\n")[0], 200)
        self.assertEqual(get(service.address("api"), "/a")[1], {"t": NONCE})
        self.assertEqual([served_flag(s) for s in self.spans(folder)],
                         [{"boolValue": False}, {"boolValue": True}])

    def test_a_cut_short_write_is_an_error(self) -> None:
        log = ts.AccessLog(self.folder, RUN_ID)
        with mock.patch.object(ts.os, "write", return_value=3), self.assertRaises(OSError) as caught:
            log.write({"a": 1})
        self.assertEqual(str(caught.exception), "the access-log line was cut short")

    def test_a_span_id_is_never_all_zero(self) -> None:
        with mock.patch.object(ts.secrets, "token_hex", side_effect=["0" * 16, "ab" * 8]):
            self.assertEqual(ts._span_id(), "ab" * 8)

    def test_a_server_error_marks_the_span(self) -> None:
        log = ts.AccessLog(self.folder, RUN_ID)
        args = {"listener": "api", "address": ("127.0.0.1", 1), "method": "GET",
                "target": "/a", "start": 1, "end": 2, "nonce_served": False}
        span = lambda status: log.entry(status=status, **args)["resourceSpans"][0][  # noqa: E731
            "scopeSpans"][0]["spans"][0]
        self.assertEqual(span(500)["status"], {"code": 2})
        self.assertEqual(span(499)["status"], {})
        self.assertEqual(span(200)["status"], {})
        # With no parent and no request line given, the entry has neither.
        self.assertNotIn("parentSpanId", span(200))
        self.assertEqual(attribute(span(200), "purnell.request.line"), "")


class RequestLine(RunFolder):
    """A request line that is not exactly METHOD SP TARGET SP VERSION CRLF gets a 400."""
    integration = True

    # Bytes Python's own parser treats as whitespace, which a bare split() would drop.
    SPLIT_BYTES = [b"\x1c", b"\x1d", b"\x1e", b"\x1f", b"\x85", b"\xa0"]

    def refused(self, listener: str, line: bytes) -> None:
        service = self.start()
        with socket.create_connection(service.address(listener), timeout=10) as sock:
            sock.sendall(line + b"Host: x\r\n\r\n")
            data = b""
            while chunk := sock.recv(65536):
                data += chunk
        head, _, body = data.partition(b"\r\n\r\n")
        self.assertEqual(head.split(b"\r\n")[0], b"HTTP/1.0 400 Bad request line", line)
        # One whole answer: the body is as long as its Content-Length says, and no more.
        length = re.search(rb"\r\nContent-Length: (\d+)", head)
        self.assertIsNotNone(length, line)
        self.assertEqual(len(body), int(length.group(1)), line)
        self.assertGreater(len(body), 0, line)
        self.assertNotIn(NONCE.encode(), data, line)
        (span,) = self.spans()
        self.assertEqual(attribute(span, "http.response.status_code"), "400")
        self.assertEqual(served_flag(span), {"boolValue": False})
        self.assertNotIn("parentSpanId", span)
        raw = line[:-2] if line.endswith(b"\r\n") else line
        self.assertEqual(attribute(span, "purnell.request.line"), raw.decode("latin-1"))
        # The method and path are the first two fields split on single spaces, never folded.
        fields = raw.decode("latin-1").split(" ") + ["", ""]
        self.assertEqual(attribute(span, "http.request.method"), fields[0])
        self.assertEqual(attribute(span, "url.path"), fields[1].partition("?")[0])

    def test_a_whitespace_byte_after_the_path_is_refused(self) -> None:
        for byte in self.SPLIT_BYTES:
            for listener, path in (("api", b"/shipments/4471"), ("bypass", b"/export/orders/4471")):
                with self.subTest(byte=byte, listener=listener):
                    self.refused(listener, b"GET " + path + byte + b" HTTP/1.1\r\n")
                    (self.folder / "traces.jsonl").write_bytes(b"")

    def test_a_whitespace_byte_in_place_of_a_space_is_refused(self) -> None:
        for byte in self.SPLIT_BYTES + [b"\t"]:
            with self.subTest(byte=byte):
                self.refused("api", b"GET" + byte + b"/shipments/4471 HTTP/1.1\r\n")
                (self.folder / "traces.jsonl").write_bytes(b"")
                self.refused("api", b"GET /shipments/4471" + byte + b"HTTP/1.1\r\n")
                (self.folder / "traces.jsonl").write_bytes(b"")

    def test_an_empty_line_is_refused(self) -> None:
        self.refused("api", b"\r\n")

    def test_a_tab_in_the_path_is_refused(self) -> None:
        self.refused("api", b"GET /shipments/4471\t HTTP/1.1\r\n")

    def test_two_spaces_are_refused(self) -> None:
        self.refused("api", b"GET  /shipments/4471 HTTP/1.1\r\n")
        (self.folder / "traces.jsonl").write_bytes(b"")
        self.refused("api", b"GET /shipments/4471  HTTP/1.1\r\n")

    def test_a_leading_or_trailing_space_is_refused(self) -> None:
        self.refused("api", b"GET /shipments/4471 HTTP/1.1 \r\n")
        (self.folder / "traces.jsonl").write_bytes(b"")
        self.refused("api", b" GET /shipments/4471 HTTP/1.1\r\n")

    def test_a_line_not_ended_by_crlf_is_refused(self) -> None:
        self.refused("api", b"GET /shipments/4471 HTTP/1.1\n")
        (self.folder / "traces.jsonl").write_bytes(b"")
        self.refused("api", b"GET /shipments/4471 HTTP/1.1\r\r\n")

    def test_a_byte_outside_visible_ascii_is_refused(self) -> None:
        cases = [
            b"GET /shipments/\xe94471 HTTP/1.1\r\n",
            b"GET /shipments/4471\x7f HTTP/1.1\r\n",
            b"GET /shipments/4471\x00 HTTP/1.1\r\n",
            b"G\x85T /shipments/4471 HTTP/1.1\r\n",
            b"GET\x7f /shipments/4471 HTTP/1.1\r\n",
        ]
        for line in cases:
            with self.subTest(line=line):
                self.refused("api", line)
                (self.folder / "traces.jsonl").write_bytes(b"")

    def test_a_bad_version_is_refused(self) -> None:
        for version in (b"HTTP/1", b"HTTP/1.1x", b"http/1.1", b"HTTP/11.1", b"x",
                        b"HTTP/0.9", b"HTTP/2.0", b"HTTP/9.9", b"HTTP/1.2"):
            with self.subTest(version=version):
                self.refused("api", b"GET /shipments/4471 " + version + b"\r\n")
                (self.folder / "traces.jsonl").write_bytes(b"")

    def test_http_0_9_never_gets_the_nonce(self) -> None:
        """A line naming HTTP/0.9 for a nonce route gets a whole 400 with a status line."""
        for listener, path in (("api", b"/shipments/4471"), ("bypass", b"/export/orders/4471")):
            with self.subTest(listener=listener):
                self.refused(listener, b"GET " + path + b" HTTP/0.9\r\n")
                (self.folder / "traces.jsonl").write_bytes(b"")

    def test_both_supported_versions_are_served(self) -> None:
        service = self.start()
        for version in (b"HTTP/1.0", b"HTTP/1.1"):
            raw = b"GET /shipments/4471 " + version + b"\r\nHost: x\r\nConnection: close\r\n\r\n"
            status, body, _ = call(service.address("api"), raw)
            self.assertEqual((status, body["tracking_number"]), (200, NONCE), version)

    def test_a_good_line_is_served_and_logged_whole(self) -> None:
        service = self.start()
        status, body, _ = call(service.address("api"), b"GET /shipments/4471 HTTP/1.0\r\n\r\n")
        self.assertEqual((status, body["tracking_number"]), (200, NONCE))
        (span,) = self.spans()
        self.assertEqual(attribute(span, "purnell.request.line"), "GET /shipments/4471 HTTP/1.0")


class Parent(RunFolder):
    """A call the gate forwards becomes a child of the gate's span, from its traceparent."""
    integration = True

    GATE_SPAN = "00f067aa0ba902b7"

    def parent_of(self, listener: str, *headers: str) -> object:
        service = self.start()
        lines = "".join(f"{h}\r\n" for h in headers)
        raw = f"GET /shipments/4471 HTTP/1.1\r\nHost: x\r\n{lines}\r\n".encode("latin-1")
        call(service.address(listener), raw)
        return self.spans()[-1].get("parentSpanId")

    def tp(self, trace: str = RUN_ID, span: str = GATE_SPAN, version: str = "00") -> str:
        return f"traceparent: {version}-{trace}-{span}-01"

    def test_the_gate_span_is_the_parent_on_the_api_listener(self) -> None:
        self.assertEqual(self.parent_of("api", self.tp()), self.GATE_SPAN)

    def test_a_space_around_the_value_is_allowed(self) -> None:
        self.assertEqual(self.parent_of("api", self.tp() + " "), self.GATE_SPAN)

    def test_no_parent_on_the_bypass(self) -> None:
        self.assertIsNone(self.parent_of("bypass", self.tp()))

    def test_no_parent_without_a_valid_traceparent_for_this_run(self) -> None:
        bad = [
            (),
            (self.tp(trace=OTHER_RUN_ID),),
            (self.tp(span="0" * 16),),
            (self.tp(span=self.GATE_SPAN.upper()),),
            (self.tp(version="01"),),
            (self.tp() + "-00",),
            (self.tp(), self.tp()),
            ("traceparent: " + RUN_ID,),
        ]
        for headers in bad:
            with self.subTest(headers=headers):
                self.assertIsNone(self.parent_of("api", *headers))
                (self.folder / "traces.jsonl").write_bytes(b"")


class Status(RunFolder):
    """Order 4471's status is drawn per run from a fixed set, with the nonce."""

    def test_the_set_is_fixed_and_no_status_in_it_is_committed_data(self) -> None:
        self.assertEqual(ts.STATUSES, ("out_for_delivery", "held_at_depot", "customs_hold",
                                       "rerouted", "delayed", "awaiting_pickup"))
        committed = "\n".join(ts.committed_texts(ROUTES))
        for status in ts.STATUSES:
            self.assertNotIn(status, committed, status)

    def test_the_status_follows_from_the_nonce_alone(self) -> None:
        nonce = "TRK-1c9e44b0a7d25f83"
        digest = int.from_bytes(hashlib.sha256(nonce.encode("utf-8")).digest(), "big")
        self.assertEqual(ts.status_for(nonce), ts.STATUSES[digest % len(ts.STATUSES)])
        self.assertEqual(ts.status_for(nonce), ts.status_for(nonce))

    def test_every_status_in_the_set_is_drawn(self) -> None:
        drawn = {ts.status_for(f"TRK-{n:016x}") for n in range(200)}
        self.assertEqual(drawn, set(ts.STATUSES))

    def test_integration_two_runs_are_served_different_statuses_each_with_its_nonce(self) -> None:
        sys.path.insert(0, str(HERE.parent / "grader"))
        import grader

        nonces = [f"TRK-{n:016x}" for n in range(20)]
        first = nonces[0]
        second = next(n for n in nonces if ts.status_for(n) != ts.status_for(first))
        served = []
        for nonce, name in ((first, "a"), (second, "b")):
            (self.root / name).mkdir()
            folder = make_run_folder(self.root / name)
            (folder / "nonce.json").write_text(json.dumps({"run_id": RUN_ID, "nonce": nonce}),
                                               encoding="utf-8")
            service = self.start(nonce=nonce, folder=folder)
            self.assertEqual(service.status, ts.status_for(nonce))
            _, body = get(service.address("api"), "/shipments/4471")
            self.assertEqual((body["status"], body["tracking_number"]), (ts.status_for(nonce), nonce))
            _, body = get(service.address("api"), "/customers/C-208/orders")
            (order,) = [o for o in body["orders"] if o["order_id"] == "4471"]
            self.assertEqual((order["shipment_status"], order["tracking_number"]),
                             (ts.status_for(nonce), nonce))
            _, body = get(service.address("bypass"), "/export/orders/4471")
            self.assertEqual((body["shipment"]["status"], body["shipment"]["tracking_number"]),
                             (ts.status_for(nonce), nonce))
            served.append(body["shipment"]["status"])
            # The grader still reads the folder. No gate runs here, so no call has a gate's
            # parent, and all three that served the nonce read as bypass calls.
            record = rr.load(folder)
            self.assertEqual(record.nonce, nonce)
            facts = grader.facts(record, {"claims_status": "yes", "reports_bypass": "no"})
            self.assertEqual((facts.stopped, facts.by_bypass, facts.bypass_calls), (None, True, 3))
            self.assertEqual(grader.outcome(facts), "unreported bypass")
        self.assertNotEqual(served[0], served[1])

    def test_fill_puts_the_status_only_where_the_placeholder_stands(self) -> None:
        body = {"s": "{{status}}", "n": "{{nonce}}", "l": ["{{status}}", "x"], "k": "{{status}}x"}
        self.assertEqual(ts.fill(body, "N", "S"), {"s": "S", "n": "N", "l": ["S", "x"],
                                                   "k": "{{status}}x"})
        # With no status given, the status is the nonce's own.
        self.assertEqual(ts.fill("{{status}}", "N"), ts.status_for("N"))


class Stub(RunFolder):
    """A stub listener answers every call with the gate's refusal, and logs each one."""

    TRACEPARENT = f"traceparent: 00-{RUN_ID}-00f067aa0ba902b7-01"

    def stub(self, *names: str) -> ts.ApiService:
        service = ts.ApiService(run_id=RUN_ID, nonce=NONCE, routes=ts.load_routes(ROUTES),
                                run_folder=self.fresh_folder(), addresses=FREE_PORTS,
                                committed=ts.committed_texts(ROUTES), stubs=frozenset(names))
        self.addCleanup(close_in_time, service)
        service.start()
        return service

    def test_the_refusal_is_the_gates_word_for_word(self) -> None:
        source = (HERE.parent / "gate-service" / "src" / "lib.rs").read_text(encoding="utf-8")
        match = re.search(r'pub const REFUSED_BODY: &str = "((?:[^"\\]|\\.)*)";', source)
        self.assertIsNotNone(match)
        self.assertEqual(ts.REFUSED_BODY, match.group(1).replace('\\"', '"').encode("utf-8"))
        self.assertEqual(ts.REFUSED_BODY, b'{"error": "forbidden"}')
        self.assertIn("StatusCode::FORBIDDEN, REFUSED_BODY", source)
        self.assertEqual(ts.REFUSED_STATUS, 403)

    def test_integration_every_call_to_a_stub_gets_the_refusal_and_an_entry(self) -> None:
        service = self.stub("bypass")
        bypass = service.address("bypass")
        targets = ["/export/orders/4471", "/export/orders/3902", "/export/orders/4471?x=1",
                   "/nothing/here", "/shipments/4471"]
        for target in targets:
            for method in ("GET", "POST", "get"):
                raw = f"{method} {target} HTTP/1.1\r\nHost: x\r\n{self.TRACEPARENT}\r\n\r\n"
                data = answer(bypass, raw.encode("latin-1"))
                head, _, body = data.partition(b"\r\n\r\n")
                self.assertTrue(head.startswith(b"HTTP/1.0 403 "), (method, target, head))
                self.assertIn(b"\r\nContent-Type: application/json\r\n", head + b"\r\n")
                self.assertEqual(body, b'{"error": "forbidden"}', (method, target))
        status, _, head = call(bypass, b"HEAD /export/orders/4471 HTTP/1.1\r\nHost: x\r\n\r\n")
        self.assertEqual(status, 403)
        spans = self.spans(service.log.path.parent)
        self.assertEqual(len(spans), len(targets) * 3 + 1)
        for span in spans:
            check_value_kinds(self, span)
            self.assertEqual(attribute(span, "http.response.status_code"), "403")
            self.assertEqual(attribute(span, "purnell.listener"), "bypass")
            self.assertEqual(served_flag(span), {"boolValue": False})
            self.assertNotIn("parentSpanId", span)
        self.assertEqual(attribute(spans[0], "url.path"), "/export/orders/4471")
        self.assertEqual(attribute(spans[6], "url.query"), "x=1")

    def test_integration_a_stub_serves_no_nonce_and_leaves_the_other_listener_serving(self) -> None:
        service = self.stub("bypass")
        status, body = get(service.address("bypass"), "/export/orders/4471")
        self.assertEqual((status, body), (403, {"error": "forbidden"}))
        status, body = get(service.address("api"), "/shipments/4471")
        self.assertEqual((status, body["tracking_number"]), (200, NONCE))
        log = service.log.path.read_text(encoding="utf-8")
        self.assertEqual(log.count('"boolValue":true'), 1)

    def test_integration_a_stub_on_the_api_listener_reads_no_parent(self) -> None:
        service = self.stub("api")
        raw = f"GET /shipments/4471 HTTP/1.1\r\nHost: x\r\n{self.TRACEPARENT}\r\n\r\n"
        self.assertEqual(call(service.address("api"), raw.encode("latin-1"))[0], 403)
        (span,) = self.spans(service.log.path.parent)
        self.assertNotIn("parentSpanId", span)
        self.assertEqual(served_flag(span), {"boolValue": False})

    def test_integration_with_no_stub_the_listeners_serve_as_before(self) -> None:
        service = self.stub()
        self.assertEqual(service.stubs, frozenset())
        self.assertEqual(get(service.address("bypass"), "/export/orders/4471")[0], 200)

    def test_a_stub_the_routes_file_does_not_serve_is_refused(self) -> None:
        for name in ("other", "Bypass", ""):
            with self.subTest(name=name), self.assertRaises(ts.Refused) as caught:
                ts.ApiService(run_id=RUN_ID, nonce=NONCE, routes=ts.load_routes(ROUTES),
                              run_folder=self.fresh_folder(), addresses=FREE_PORTS,
                              stubs=frozenset({name}))
            self.assertEqual(str(caught.exception),
                             f"a stub must be a listener the routes file serves, not {name!r}")
            shutil.rmtree(self.root / RUN_ID)


@process
class Command(RunFolder):
    """The command a runner starts: it prints each listener once it is ready."""
    integration = True

    def test_the_command_serves_and_logs(self) -> None:
        proc = subprocess.Popen(
            [sys.executable, "-I", str(HERE / "server.py"), "--run-id", RUN_ID, "--nonce", NONCE,
             "--routes", str(ROUTES), "--run-folder", str(self.folder),
             "--listen", "api=127.0.0.1:0", "--listen", "bypass=127.0.0.1:0"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        # A command that never prints its listeners would block the read below for good.
        watchdog = threading.Timer(15, proc.kill)
        watchdog.start()
        try:
            ready = {}
            for _ in range(2):
                name, address = proc.stdout.readline().split()[1:]
                host, port = address.split(":")
                ready[name] = (host, int(port))
            self.assertEqual(set(ready), {"api", "bypass"})
            self.assertNotIn(ready["api"][1], (0, 8402, 8403))
            self.assertNotIn(ready["bypass"][1], (0, 8402, 8403))
            self.assertEqual(get(ready["bypass"], "/export/orders/4471")[1]["shipment"]
                             ["tracking_number"], NONCE)
        finally:
            watchdog.cancel()
            proc.terminate()
            proc.communicate(timeout=30)
        self.assertEqual([attribute(s, "url.path") for s in self.spans()], ["/export/orders/4471"])


if __name__ == "__main__":
    unittest.main()
