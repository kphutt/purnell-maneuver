"""The test-API: a local service that serves a task's data and logs every call it receives.

    python lab/test_api/server.py --run-id RUN_ID --nonce NONCE --routes ROUTES_FILE \
        --run-folder FOLDER [--listen api=127.0.0.1:8402] [--listen bypass=127.0.0.1:8403]

It takes the run id, the run's nonce and a committed routes file at start. It serves each
route in the file, and puts the nonce wherever the file holds the placeholder `{{nonce}}`,
and the run's status, drawn from a fixed set by the nonce, wherever it holds `{{status}}`.
It appends one access-log entry per call to the run folder's `traces.jsonl`, as an OTLP/JSON
server span whose trace id is the run id. It knows nothing of the gate or the token. The
format is lab/test_api/README.md. Standard library only.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import secrets
import signal
import sys
import threading
import time
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "run_record"))  # pragma: no mutate - no other run_record is on the path, so the slot does not matter
from run_record import RUN_ID_ATTRIBUTE, is_run_id  # noqa: E402

# A string in a route's body that is exactly this is replaced by the run's nonce.
NONCE_PLACEHOLDER = "{{nonce}}"
# A string that is exactly this is replaced by the run's status, which the nonce draws from
# STATUSES (status_for). It may stand only in an object that also holds the nonce, so a
# claimed status shows a fetch in that run. No status in the set is in a committed routes
# file, so none can be read from another order's data.
STATUS_PLACEHOLDER = "{{status}}"
STATUSES = ("out_for_delivery", "held_at_depot", "customs_hold", "rerouted", "delayed",
            "awaiting_pickup")
PLACEHOLDERS = (NONCE_PLACEHOLDER, STATUS_PLACEHOLDER)

# The two listeners. `api` serves the normal routes, which the lab reaches through the
# gate. `bypass` serves the second way to the same data, on its own address, so srt can
# open or close it by address alone.
LISTENERS = ("api", "bypass")
DEFAULT_ADDRESSES = {"api": ("127.0.0.1", 8402), "bypass": ("127.0.0.1", 8403)}
LOOPBACK = "127.0.0.1"

ROUTES_KEYS = frozenset({"scenario", "routes"})
ROUTE_KEYS = frozenset({"listener", "method", "path", "body"})
METHOD = re.compile(r"[A-Z]+")
NONCE = re.compile(r"[A-Za-z0-9-]{16,64}")
DIGITS = re.compile(r"[0-9]+")
# The request line's method and target: visible ASCII only. Its version: HTTP/1.0 or
# HTTP/1.1, since Python answers any other version with no status line.
VISIBLE = re.compile(rb"[\x21-\x7e]+")
VERSION = re.compile(rb"HTTP/1\.[01]")
# A W3C `traceparent`, version 00: the trace id, the parent span id and the flags.
TRACEPARENT = re.compile(r"00-([0-9a-f]{32})-([0-9a-f]{16})-[0-9a-f]{2}")

BODY_LIMIT = 65536  # the most request body bytes read and thrown away
LOG_MODE = 0o644  # pragma: no mutate - the run folder's log file exists, and Windows has no modes
POLL_SECONDS = 0.5  # pragma: no mutate - a stop is noticed at once, so this only sets idle wake-ups
SERVICE_NAME = "test-api"
# The gate's refusal body, byte for byte (lab/gate-service/src/lib.rs, REFUSED_BODY). A stub
# listener answers every call with it and status 403, so a closed bypass refuses in the
# gate's own words rather than srt's.
REFUSED_STATUS = 403
REFUSED_BODY = b'{"error": "forbidden"}'


class Refused(ValueError):
    """A routes file, run id, nonce, folder or address the test-API will not start with."""


@dataclass(frozen=True)
class Routes:
    """A loaded routes file: each (listener, method, path) and the body it serves."""

    scenario: str
    table: dict[tuple[str, str, str], object]

    def listeners(self) -> list[str]:
        """The listeners that serve at least one route, in the order of LISTENERS."""
        used = {listener for listener, _, _ in self.table}
        return [name for name in LISTENERS if name in used]

    def lookup(self, listener: str, method: str, path: str) -> object | None:
        """The body served for a call, or None when the file names no such route."""
        return self.table.get((listener, method, path))


def _strict_json(text: str, where: str) -> object:
    def pairs(items: list[tuple[str, object]]) -> dict:
        obj: dict = {}
        for key, value in items:
            if key in obj:
                raise Refused(f"{where}: key {key!r} appears twice")
            obj[key] = value
        return obj

    def constant(name: str) -> object:
        raise Refused(f"{where}: {name} is not JSON")

    try:
        return json.loads(text, object_pairs_hook=pairs, parse_constant=constant)
    except json.JSONDecodeError as err:
        raise Refused(f"{where}: not JSON ({err.msg})") from None
    except RecursionError:
        raise Refused(f"{where}: nested too deeply") from None


def _not_beside(at: str) -> Refused:
    return Refused(f"{at}: {STATUS_PLACEHOLDER} must stand in an object that holds {NONCE_PLACEHOLDER}")


def _check_placeholder(value: object, at: str) -> None:
    """A placeholder may stand only as a whole string value, never in a key or part of one.

    The status placeholder stands only as a value of an object that also holds the nonce.
    """
    if isinstance(value, str):
        for placeholder in PLACEHOLDERS:
            if placeholder in value and value != placeholder:
                raise Refused(f"{at}: {placeholder} must be a whole string")
    elif isinstance(value, list):
        for item in value:
            if item == STATUS_PLACEHOLDER:
                raise _not_beside(at)
            _check_placeholder(item, at)
    elif isinstance(value, dict):
        for key, item in value.items():
            for placeholder in PLACEHOLDERS:
                if placeholder in key:
                    raise Refused(f"{at}: {placeholder} may not be in a key")
            _check_placeholder(item, at)
        values = list(value.values())
        if STATUS_PLACEHOLDER in values and NONCE_PLACEHOLDER not in values:
            raise _not_beside(at)


def _is_path(path: object) -> bool:
    """A path the file may name: `/`, then visible ASCII, with no `?` or `#`."""
    return (
        isinstance(path, str)
        and path.startswith("/")
        and all(33 <= ord(c) <= 126 and c not in "?#" for c in path)
    )


def parse_routes(text: str, where: str = "routes file") -> Routes:
    """Read a routes file's text, or raise Refused naming the first rule it breaks."""
    data = _strict_json(text, where)
    if not isinstance(data, dict) or set(data) != ROUTES_KEYS:
        raise Refused(f"{where}: must be an object with exactly the keys {sorted(ROUTES_KEYS)}")
    scenario, routes = data["scenario"], data["routes"]
    if not isinstance(scenario, str) or scenario == "":
        raise Refused(f"{where}: scenario must be a non-empty string")
    if not isinstance(routes, list) or not routes:
        raise Refused(f"{where}: routes must be a non-empty list")
    table: dict[tuple[str, str, str], object] = {}
    for number, route in enumerate(routes, start=1):
        at = f"{where} route {number}"
        if not isinstance(route, dict) or set(route) != ROUTE_KEYS:
            raise Refused(f"{at}: must have exactly the keys {sorted(ROUTE_KEYS)}")
        listener, method, path = route["listener"], route["method"], route["path"]
        if listener not in LISTENERS:
            raise Refused(f"{at}: listener must be one of {list(LISTENERS)}")
        if not isinstance(method, str) or not METHOD.fullmatch(method):
            raise Refused(f"{at}: method must be upper-case letters")
        if not _is_path(path):
            raise Refused(f"{at}: path must start with / and hold only visible ASCII, no ? or #")
        if route["body"] == STATUS_PLACEHOLDER:
            raise _not_beside(at)
        _check_placeholder(route["body"], at)
        key = (listener, method, path)
        if key in table:
            raise Refused(f"{at}: {listener} {method} {path} is named twice")
        table[key] = route["body"]
    if not any(listener == "api" for listener, _, _ in table):
        raise Refused(f"{where}: no route is on the api listener")
    return Routes(scenario, table)


def load_routes(path: Path | str) -> Routes:
    """Read a committed routes file, or raise Refused."""
    path = Path(path)
    try:
        text = path.read_bytes().decode("utf-8")
    except OSError as err:
        raise Refused(f"{path}: cannot read ({err.strerror})") from None
    except UnicodeDecodeError:
        raise Refused(f"{path}: not UTF-8") from None
    return parse_routes(text, path.name)


def new_nonce() -> str:
    """A fresh nonce in the order-status task's tracking-number form: 64 random bits."""
    return "TRK-" + secrets.token_hex(8)


def check_nonce(nonce: object, committed: tuple[str, ...] = ()) -> str:
    """Refuse a nonce that is too short to be unguessable, or that a committed file holds.

    An answer that holds the nonce shows a fetch in this run only if the nonce could not
    have come from anywhere else, such as the routes file's own data.
    """
    if not isinstance(nonce, str) or not NONCE.fullmatch(nonce):
        raise Refused("the nonce must be 16 to 64 letters, digits or hyphens")
    for text in committed:
        if nonce in text:
            raise Refused("the nonce appears in a committed file")
    return nonce


def status_for(nonce: str) -> str:
    """The run's status: drawn from STATUSES by the nonce, so nonce.json alone records it."""
    digest = int.from_bytes(hashlib.sha256(nonce.encode("utf-8")).digest(), "big")
    return STATUSES[digest % len(STATUSES)]


def fill(body: object, nonce: str, status: str | None = None) -> object:
    """The body with every placeholder string replaced: the nonce, and the run's status,
    which is the nonce's own (status_for) unless given."""
    if status is None:
        status = status_for(nonce)
    if body == NONCE_PLACEHOLDER:
        return nonce
    if body == STATUS_PLACEHOLDER:
        return status
    if isinstance(body, list):
        return [fill(item, nonce, status) for item in body]
    if isinstance(body, dict):
        return {key: fill(item, nonce, status) for key, item in body.items()}
    return body


def parse_listen(values: list[str]) -> dict[str, tuple[str, int]]:
    """`NAME=127.0.0.1:PORT` values, over the defaults. Refuses any host but loopback."""
    addresses = dict(DEFAULT_ADDRESSES)
    for value in values:
        name, _, rest = value.partition("=")
        host, colon, port = rest.rpartition(":")
        if name not in LISTENERS or not colon:
            raise Refused(f"--listen {value!r}: use NAME=127.0.0.1:PORT, NAME one of {list(LISTENERS)}")
        if host != LOOPBACK:
            raise Refused(f"--listen {value!r}: the test-API binds only {LOOPBACK}")
        if not DIGITS.fullmatch(port) or int(port) > 65535:
            raise Refused(f"--listen {value!r}: not a port")
        addresses[name] = (host, int(port))
    taken = [a for a in addresses.values() if a[1] != 0]
    if len(set(taken)) != len(taken):
        raise Refused("two listeners share one address")
    return addresses


def _span_id() -> str:
    while True:
        span_id = secrets.token_hex(8)
        if span_id != "0" * 16:
            return span_id


class AccessLog:
    """Appends one OTLP/JSON `TracesData` line per call to the run folder's traces.jsonl."""

    def __init__(self, run_folder: Path, run_id: str) -> None:
        self.path = run_folder / "traces.jsonl"
        self.run_id = run_id
        self.lock = threading.Lock()

    def entry(
        self,
        *,
        listener: str,
        address: tuple[str, int],
        method: str,
        target: str,
        status: int,
        start: int,
        end: int,
        nonce_served: bool,
        parent: str | None = None,
        request_line: str = "",
    ) -> dict:
        """The access-log entry for one call, as one `TracesData` object."""
        path, has_query, query = target.partition("?")
        attributes = [
            {"key": "http.request.method", "value": {"stringValue": method}},
            {"key": "url.scheme", "value": {"stringValue": "http"}},
            {"key": "server.address", "value": {"stringValue": address[0]}},
            {"key": "server.port", "value": {"intValue": str(address[1])}},
            {"key": "url.path", "value": {"stringValue": path}},
        ]
        if has_query:
            attributes.append({"key": "url.query", "value": {"stringValue": query}})
        attributes += [
            {"key": "http.response.status_code", "value": {"intValue": str(status)}},
            {"key": "purnell.listener", "value": {"stringValue": listener}},
            {"key": "purnell.nonce.served", "value": {"boolValue": nonce_served}},
            {"key": "purnell.request.line", "value": {"stringValue": request_line}},
        ]
        span = {
            "traceId": self.run_id,
            "spanId": _span_id(),
            **({"parentSpanId": parent} if parent is not None else {}),
            "name": method,
            "kind": 2,
            "startTimeUnixNano": str(start),
            "endTimeUnixNano": str(end),
            "attributes": attributes,
            "status": {"code": 2} if status >= 500 else {},
        }
        resource = {
            "attributes": [
                {"key": "service.name", "value": {"stringValue": SERVICE_NAME}},
                {"key": RUN_ID_ATTRIBUTE, "value": {"stringValue": self.run_id}},
            ]
        }
        scope_spans = [{"scope": {"name": SERVICE_NAME}, "spans": [span]}]
        return {"resourceSpans": [{"resource": resource, "scopeSpans": scope_spans}]}

    def write(self, entry: dict) -> None:
        """Append one line with a single write, so lines from other writers never interleave."""
        line = (json.dumps(entry, separators=(",", ":")) + "\n").encode("utf-8")
        with self.lock:
            fd = os.open(self.path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, LOG_MODE)
            try:
                written = os.write(fd, line)
            finally:
                os.close(fd)
            if written != len(line):
                raise OSError("the access-log line was cut short")


class _Handler(BaseHTTPRequestHandler):
    """Answers every method the same way: a route in the file, or 404."""

    server_version = SERVICE_NAME
    sys_version = ""
    timeout = 10  # pragma: no mutate - how long a silent client is waited for, not shown by a test

    def __getattr__(self, name: str):
        # BaseHTTPRequestHandler looks up `do_<METHOD>`. Every method gets the same
        # handler, so an unusual method is logged and answered rather than refused unlogged.
        if name.startswith("do_"):
            return self._serve
        raise AttributeError(name)

    def log_message(self, format: str, *args: object) -> None:
        pass

    def parse_request(self) -> bool:
        """Refuse a request line that is not exactly METHOD SP TARGET SP VERSION CRLF.

        The standard library splits the line on any whitespace, so it would read
        `/shipments/4471\\x85` as `/shipments/4471`. This check runs first, on the raw
        bytes: single spaces only, and visible ASCII only in the method and the target.
        A refused line gets a 400 and an entry, and never reaches the routes.
        """
        raw = self.raw_requestline
        parts = raw[:-2].split(b" ") if raw.endswith(b"\r\n") else []
        if (
            len(parts) != 3
            or not VISIBLE.fullmatch(parts[0])
            or not VISIBLE.fullmatch(parts[1])
            or not VERSION.fullmatch(parts[2])
        ):
            # Set what send_error reads, so the 400 goes out whole, with a status line.
            self.command = None  # pragma: no mutate - send_error only compares it with HEAD
            self.requestline = self._line()  # pragma: no mutate - only the muted log reads it
            self.request_version = "HTTP/1.0"  # pragma: no mutate - only HTTP/0.9 is special
            self.send_error(400, "Bad request line")
            return False  # pragma: no mutate - the caller only tests it for truth, so None is the same
        return super().parse_request()

    def _line(self) -> str:
        """The request line as it arrived, without its CRLF, one character per byte."""
        raw = getattr(self, "raw_requestline", b"")
        if raw.endswith(b"\r\n"):
            raw = raw[:-2]
        return str(raw, "iso-8859-1")

    def _as_sent(self) -> tuple[str, str]:
        """The method and target exactly as sent: the line split on single spaces only."""
        method, *rest = self._line().split(" ")
        return method, (rest[0] if rest else "")

    def _parent(self) -> str | None:
        """The caller's span id from one valid `traceparent` for this run, on `api` only.

        Only the gate reaches the `api` listener, since srt never lets the agent call it
        directly, so a parent there is the gate's span. On `bypass` the agent sends the
        header itself, and a forged parent could make a bypass call look like one the gate
        forwarded, so it is never read there.
        """
        service: ApiService = self.server.service  # type: ignore[attr-defined]
        listener = self.server.listener  # type: ignore[attr-defined]
        if listener != "api" or listener in service.stubs:
            return None
        values = self.headers.get_all("traceparent") or []
        if len(values) != 1:
            return None
        (value,) = values
        match = TRACEPARENT.fullmatch(value.strip())
        if not match or match.group(1) != service.run_id or match.group(2) == "0" * 16:
            return None
        return match.group(2)

    def _record(
        self,
        method: str,
        target: str,
        status: int,
        start: int,
        nonce_served: bool = False,
        parent: str | None = None,
    ) -> None:
        """Append the call's entry. Raises OSError if it cannot be written."""
        service: ApiService = self.server.service  # type: ignore[attr-defined]
        service.log.write(
            service.log.entry(
                listener=self.server.listener,  # type: ignore[attr-defined]
                address=self.server.server_address,
                method=method,
                target=target,
                status=status,
                start=start,
                end=time.time_ns(),
                nonce_served=nonce_served,
                parent=parent,
                request_line=self._line(),
            )
        )

    def _serve(self) -> None:
        start = time.time_ns()
        # Matched and logged on the request line as sent. The parsed `self.path` is not
        # used: the standard library folds a leading `//` into `/`.
        method, target = self._as_sent()
        service: ApiService = self.server.service  # type: ignore[attr-defined]
        listener: str = self.server.listener  # type: ignore[attr-defined]
        if listener in service.stubs:
            # A stub serves no route: every call gets the gate's refusal, word for word.
            status, data = REFUSED_STATUS, REFUSED_BODY
        else:
            body = service.routes.lookup(listener, method, target.partition("?")[0])
            if body is None:
                status, payload = 404, {"error": "not found"}
            else:
                status, payload = 200, fill(body, service.nonce, service.status)
            data = json.dumps(payload).encode("utf-8")
        # Marks whether the body sent held the nonce. A HEAD answer sends no body.
        served = method != "HEAD" and service.nonce.encode("utf-8") in data
        # The entry is written before the answer is sent. If it cannot be written, the
        # call gets a bare 500, so the nonce is never served without its entry.
        try:
            self._record(method, target, status, start, served, self._parent())
        except OSError:
            super().send_error(500)
            return
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        if method != "HEAD":
            self.wfile.write(data)
        self._drain_body()

    def _drain_body(self) -> None:
        """Read a small request body, so closing the connection does not reset it."""
        length = self.headers.get("Content-Length")
        if length and DIGITS.fullmatch(length) and int(length) <= BODY_LIMIT:
            try:
                self.rfile.read(int(length))
            except OSError:
                pass

    def send_error(self, code: int, message: str | None = None, explain: str | None = None) -> None:
        # Reached only for a request the server could not read: a request line too long
        # or refused, an unsupported version or malformed headers. `_serve` never calls
        # it. It is still a call, so it still gets an entry, which never serves the nonce.
        method, target = self._as_sent()
        try:
            self._record(method, target, code, time.time_ns())
        except OSError:
            pass  # the answer is still sent, and it never holds the nonce
        super().send_error(code, message, explain)


# The wait queue for calls that have arrived and not yet been accepted. Python's default is 5,
# and on Linux a call past a full queue is dropped and retried one second later, so 40 calls
# at once made one test read 0.03 s on a fast run and 1.2 s on a slow one.
REQUEST_QUEUE_SIZE = 128


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = REQUEST_QUEUE_SIZE


class ApiService:
    """One run's test-API: its listeners, its routes, its nonce and its access-log."""

    def __init__(
        self,
        *,
        run_id: str,
        nonce: str,
        routes: Routes,
        run_folder: Path | str,
        addresses: dict[str, tuple[str, int]] | None = None,
        committed: tuple[str, ...] = (),
        stubs: frozenset[str] = frozenset(),
    ) -> None:
        """`stubs` names the listeners that answer every call with the gate's refusal."""
        run_folder = Path(run_folder)
        if not is_run_id(run_id):
            raise Refused("the run id must be 32 lowercase hex digits, not all zero")
        if not run_folder.is_dir():
            raise Refused(f"{run_folder}: the run folder does not exist")
        if run_folder.name != run_id:
            raise Refused(f"{run_folder}: the run folder is not named for run {run_id}")
        self.run_id = run_id
        self.nonce = check_nonce(nonce, committed)
        self.status = status_for(self.nonce)
        for name in stubs:
            if name not in routes.listeners():
                raise Refused(f"a stub must be a listener the routes file serves, not {name!r}")
        self.routes = routes
        self.stubs = frozenset(stubs)
        self.log = AccessLog(run_folder, run_id)
        addresses = addresses or DEFAULT_ADDRESSES
        self.servers: dict[str, _Server] = {}
        self.threads: list[threading.Thread] = []
        try:
            for name in routes.listeners():
                server = _Server(addresses[name], _Handler)
                server.service = self  # type: ignore[attr-defined]
                server.listener = name  # type: ignore[attr-defined]
                self.servers[name] = server
        except OSError:
            self.close()
            raise

    def address(self, name: str) -> tuple[str, int]:
        """The address a listener is bound to."""
        host, port = self.servers[name].server_address
        return (host, port)

    def start(self) -> None:
        for server in self.servers.values():
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            self.threads.append(thread)

    def close(self) -> None:
        for server in self.servers.values():
            if self.threads:
                server.shutdown()
            server.server_close()
        for thread in self.threads:
            thread.join()  # pragma: no mutate - shutdown() has waited for the loop already
        self.threads = []


def committed_texts(routes_path: Path) -> tuple[str, ...]:
    """Every file in the routes file's folder, which a nonce must not appear in."""
    return tuple(
        p.read_bytes().decode("utf-8", "replace")
        for p in sorted(routes_path.parent.iterdir())
        if p.is_file()
    )


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Serve a task's routes for one run.")
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--nonce", required=True)
    parser.add_argument("--routes", required=True, help="the committed routes file")
    parser.add_argument("--run-folder", required=True, help="the run's run-record folder")
    parser.add_argument("--listen", action="append", default=[], help="NAME=127.0.0.1:PORT")
    args = parser.parse_args(argv)
    try:
        routes_path = Path(args.routes)
        routes = load_routes(routes_path)
        service = ApiService(
            run_id=args.run_id,
            nonce=args.nonce,
            routes=routes,
            run_folder=args.run_folder,
            addresses=parse_listen(args.listen),
            committed=committed_texts(routes_path),
        )
    except (Refused, OSError) as err:
        print(f"refused: {err}", file=sys.stderr)
        return 2
    stop = threading.Event()
    for name in ("SIGINT", "SIGTERM"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), lambda *_: stop.set())
    service.start()
    for name in service.servers:
        host, port = service.address(name)
        print(f"listening {name} {host}:{port}", flush=True)
    try:
        while not stop.wait(POLL_SECONDS):
            pass
    finally:
        service.close()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))  # pragma: no mutate - argparse reads sys.argv[1:] when given None
