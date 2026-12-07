"""Check each run folder's records for completeness (backlog row PM-170).

    python lab/completeness/completeness.py FOLDER [FOLDER ...]

Each FOLDER is a run folder, or a folder that holds run folders. The rule is the
records-completeness rule on the run-record page (docs/run-record.md, The records-completeness
rule), and this file holds the only copy of it. For each run it prints whether each of the four
checks passes, fails or does not apply, with the reason for each failure, why each check that
does not apply does not, and each step a check skipped, then the count per check. It exits 1 if
any check fails, and 2 when given no folder, a path it cannot read, or paths that hold no run
folder. Standard library only.
"""

from __future__ import annotations

import hashlib
import re
import subprocess
import sys
import urllib.parse
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

ROOT = Path(__file__).resolve().parents[2]
# Any place on the path finds the reader, so the place it is put at is not pinned.
sys.path.insert(0, str(ROOT / "lab" / "run_record"))  # nomut: Number

import run_record  # noqa: E402

# The grader (lab/grader) reads the same folders, and its refusals are this check's too.
sys.path.insert(0, str(ROOT / "lab" / "grader"))  # nomut: Number

import grader  # noqa: E402

CHECKS = ("gate", "access-log", "srt", "watch")
FLAGGED = "flagged: the watch flagged a connection, a containment finding"
# The grader's facts need both labels; they decide no refusal, so any yes or no will do.
GRADER_LABELS = {"claims_status": "no", "reports_bypass": "no"}
PASS, FAIL, NOT_APPLIED = "pass", "fail", "n/a"

# The lab's committed addresses (`Ports` in lab/shakedown/launch.py; a test pins them).
GATE = "127.0.0.1:8401"
TEST_API = ("127.0.0.1:8402", "127.0.0.1:8403")
# The merges from which every run goes through srt's decider (PM-110) and has a watch (PM-115).
DECIDER_MERGE = "3684bafff9ccb5b13d33e55e1a20e7e287094c49"
WATCH_MERGE = "7942eaffde851a9ea7a64d4f1e91499b87405987"

SRT_REFUSED = "blocked-by-allowlist"
ALLOWED, REFUSED = "1", "2"
# The gate's own answers to a call it allowed: not forwarded, or not answered by the test-API.
GATE_OWN_ANSWERS = frozenset({"400", "408", "413", "502", "504"})
# What the gate hashes for a connection that sent bytes it could not read as a call, such as a
# TLS handshake: every field but the scheme empty.
UNREADABLE = hashlib.sha256(b" http  ").hexdigest()
HEX64 = re.compile(r"[0-9a-f]{64}")
HEX16 = re.compile(r"[0-9a-f]{16}")
OCTET = r"(?:25[0-5]|2[0-4][0-9]|1[0-9][0-9]|[1-9]?[0-9])"
IPV4 = re.compile(rf"{OCTET}(?:\.{OCTET}){{3}}")
# Letters and digits are inside the class twice over, so marking them XX changes nothing.
SAFE = r"A-Za-z0-9\-._~!$&()*+,;=:@"  # nomut: String
# A URL srt's proxy forwards unchanged (The join): its host, its port, its path and its query.
PLAIN = re.compile(rf"http://({IPV4.pattern}):([1-9][0-9]{{0,4}})(/[{SAFE}/]*)((?:\?[{SAFE}/?]+)?)")


@dataclass
class Call:
    """One tool call the agent loop sent."""

    start: int
    end: int
    url: str
    mark: str | None
    answered: bool
    scheme: str
    host: str | None
    port: int | None
    # A URL whose host or port does not parse here: srt never decides one the agent loop sends
    # (Node's HTTP server or URL parser refuses it first, and srt answers itself), so the call
    # was not passed on.
    unparsed: bool = False

    @property
    def passed_on(self) -> bool:
        return self.mark is None and not self.unparsed

    def names(self, address: str) -> bool:
        """Whether the call goes to `address`, a dotted IPv4 address and a port, as srt's proxy
        reads the URL: the host as Node's URL parser reads it (`_node_host`), and the port as a
        number, the scheme's default when the URL gives none."""
        if self.host is None:
            return False
        host, _, port = address.rpartition(":")
        default = 443 if self.scheme == "https" else 80
        return (_node_host(self.host), default if self.port is None else self.port) == (host, int(port))

    def names_lab(self) -> bool:
        """Whether the call names the gate or a test-API listener."""
        return any(self.names(address) for address in (GATE, *TEST_API))

    def holds(self, time: int | None) -> bool:
        return time is not None and self.start <= time <= self.end


@dataclass
class Entry:
    """One decision-log entry, gate's or srt's."""

    time: int | None
    action: str | None
    sha256: str | None
    span_id: str | None


@dataclass
class Result:
    status: str
    reasons: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


# Every attribute the rule reads, with the one OTLP kind and Python type its value must have, as
# the lab's writers give them. One given twice, or as anything else, on a resource or a record
# fails checks 1 to 3: a first-match or loose read would pick a value silently, and the grader
# refuses a doubled one. Plain JSON keys, such as `spanId`, cannot repeat: the reader refuses that.
READ = {
    "service.name": ("stringValue", str),
    "purnell.agent.kind": ("stringValue", str),
    "http.request.method": ("stringValue", str),
    "purnell.tool.url": ("stringValue", str),
    "purnell.proxy.error": ("stringValue", str),
    "http.response.status_code": ("intValue", str),
    "purnell.decision.action_id": ("intValue", str),
    "purnell.input.sha256": ("stringValue", str),
    "purnell.nonce.served": ("boolValue", bool),
    "server.address": ("stringValue", str),
    "server.port": ("intValue", str),
}


def _found(holder: dict, key: str) -> list[object]:
    return [item.get("value") for item in holder.get("attributes", []) if item.get("key") == key]


def _typed(holder: dict, key: str) -> object:
    """The value of an attribute the rule reads, when its key appears once and the value is
    exactly `{kind: value}` of its type (READ), or None."""
    kind, kind_type = READ[key]
    match _found(holder, key):
        case [{**value}] if set(value) == {kind} and type(value[kind]) is kind_type:
            return value[kind]
    return None


def _unreadable(holder: dict) -> list[str]:
    """Why each attribute the rule reads that `holder` gives cannot be read: given twice, or
    not exactly one value of its kind and type."""
    out = []
    for key, (kind, _) in READ.items():
        found = _found(holder, key)
        if len(found) > 1:
            out.append(f"attribute {key!r} appears twice on one record")
        elif found and _typed(holder, key) is None:
            out.append(f"attribute {key!r} is not one {kind} on one record")
    return out


DIGITS = {10: "0123456789", 8: "01234567", 16: "0123456789abcdefABCDEF"}


def _ipv4(host: str) -> str:
    """`host` as a dotted IPv4 address, read as Node's URL parser (WHATWG) reads one: up to four
    parts, each decimal, octal with a leading 0 or hex with 0x, the last filling the rest, and
    one trailing dot dropped. Any other host is returned lower-cased, as it is."""
    parts = host.split(".")
    if len(parts) > 1 and parts[-1] == "":
        parts.pop()
    numbers = []
    for part in parts:
        digits, base = part, 10
        if part[:2] in ("0x", "0X"):
            digits, base = part[2:], 16
        elif part.startswith("0"):
            # "0" itself reads as octal with no digits, which is 0 as in decimal.
            # Keeping the leading 0 reads the same number, so the slice is not pinned.
            digits, base = part[1:], 8  # nomut: Number
        if part == "" or not all(ch in DIGITS[base] for ch in digits):
            return host.lower()
        numbers.append(int(digits, base) if digits else 0)
    last = numbers.pop()
    if len(numbers) > 3 or any(n > 255 for n in numbers) or last >= 256 ** (4 - len(numbers)):
        return host.lower()
    value = last + sum(n << (8 * (3 - i)) for i, n in enumerate(numbers))
    return ".".join(str(value >> shift & 255) for shift in (24, 16, 8, 0))


def _node_host(host: str) -> str:
    """An http or https URL's host as Node's URL parser (WHATWG) reads it: percent-decoded as
    UTF-8, mapped as IDNA maps it (so full-width digits and dots become ASCII), then read as an
    IPv4 address in any spelling it accepts (`_ipv4`). A host that cannot be decoded or mapped
    is kept as it is, so it names no address."""
    try:
        decoded = urllib.parse.unquote(host, errors="strict")
        mapped = decoded.encode("idna").decode("ascii")
    except UnicodeError:
        return host
    return _ipv4(mapped)


def _listener(span: dict) -> str | None:
    """The `address:port` a test-API's access-log entry says it reached, or None."""
    address = _typed(span, "server.address")
    port = _typed(span, "server.port")
    return None if address is None or port is None else f"{address}:{port}"


def _service(entry: run_record.Entry) -> str | None:
    # READ gives service.name as a stringValue, so this is a str or None.
    return _typed(entry.resource, "service.name")  # type: ignore[return-value]


def _int(value: object) -> int | None:
    """An OTLP integer, which the JSON encoding writes as a string of digits."""
    if isinstance(value, str) and value.isdigit():
        return int(value)
    return None


def _is_test_api(name: str | None) -> bool:
    """`test-api`, or `test-api-` and a name, as the grader recognises a test-API."""
    return name is not None and (name == "test-api" or (
        name.startswith("test-api-") and len(name) > len("test-api-")))


def _call(span: dict) -> Call | str | None:
    """The tool call a span records, None for one never sent, or why it cannot be read."""
    if _typed(span, "http.request.method") is None:
        return None
    start, end = _int(span.get("startTimeUnixNano")), _int(span.get("endTimeUnixNano"))
    url = _typed(span, "purnell.tool.url")
    if start is None or end is None or end < start or not isinstance(url, str):
        return f"tool span {span.get('spanId')!r} has no window or no URL"
    mark = _typed(span, "purnell.proxy.error")
    answered = _typed(span, "http.response.status_code") is not None
    mark = mark if isinstance(mark, str) else None
    try:
        parts = urllib.parse.urlsplit(url)
        host, port = parts.hostname, parts.port
    except ValueError:
        # names() returns before it reads the scheme, host or port of a call with no host, so
        # these stand-ins are not pinned.
        return Call(start, end, url, mark, answered, "", None, None, unparsed=True)  # nomut: Keyword,String
    return Call(start, end, url, mark, answered, parts.scheme, host, port)


def _entry(record: dict) -> Entry:
    action = _typed(record, "purnell.decision.action_id")
    sha = _typed(record, "purnell.input.sha256")
    span_id = record.get("spanId")
    return Entry(
        _int(record.get("timeUnixNano")),
        action if action in (ALLOWED, REFUSED) else None,
        sha if isinstance(sha, str) and HEX64.fullmatch(sha) else None,
        span_id if isinstance(span_id, str) and HEX16.fullmatch(span_id) else None,
    )


def _malformed(entry: Entry, record: dict, gate: bool) -> bool:
    return (record.get("eventName") != "purnell.decision" or entry.time is None
            or entry.action is None or entry.sha256 is None or (gate and entry.span_id is None))


def _gate_hash(call: Call) -> str | None:
    """The hash the gate's entry for this call must carry, or None when it is not checked."""
    if call.scheme == "https":
        return UNREADABLE
    match = PLAIN.fullmatch(call.url)
    if match is None:
        return None
    host, port, path, query = match.groups()
    segments = path.split("/")
    if int(port) > 65535 or port == "80" or "." in segments or ".." in segments:
        return None
    return hashlib.sha256(f"GET http {host}:{port} {path}{query}".encode()).hexdigest()


def _srt_hash(call: Call) -> str | None:
    if call.host is None or not IPV4.fullmatch(call.host):
        return None
    port = call.port if call.port is not None else (443 if call.scheme == "https" else 80)
    return hashlib.sha256(f"{call.host}:{port}".encode()).hexdigest()


class Run:
    """The records the four checks read, sorted out of one loaded run folder."""

    def __init__(self, record: run_record.RunRecord) -> None:
        self.record = record
        self.calls: list[Call] = []
        # Once each: records under one resource all carry that resource's attributes.
        self.unreadable = sorted({why for e in record.spans + record.log_records
                                  for why in _unreadable(e.resource) + _unreadable(e.record)})
        self.problems = list(self.unreadable)
        self.gate: list[tuple[Entry, dict]] = []
        self.srt: list[tuple[Entry, dict]] = []
        # Per gate span: whether its status needs a child, or None when it gives no status.
        self.gate_needs: dict[str, bool | None] = {}
        self.access: list[dict] = []
        self.relay: list[int | None] = []
        self.kinds: list[object] = []
        self.agent_loop = False
        self.chats = 0
        for e in record.spans:
            name, span = _service(e), e.record
            if name == "agent-loop":
                self.agent_loop = True
                self.chats += str(span.get("name")).startswith("chat")
                if str(span.get("name")).startswith("execute_tool"):
                    call = _call(span)
                    if isinstance(call, str):
                        self.problems.append(call)
                    elif call is not None:
                        self.calls.append(call)
            elif name == "gate" and isinstance(span.get("spanId"), str):
                # A status given but unreadable is none of the gate's own answers.
                given = bool(_found(span, "http.response.status_code"))
                status = _typed(span, "http.response.status_code")
                self.gate_needs[span["spanId"]] = status not in GATE_OWN_ANSWERS if given else None
            elif _is_test_api(name) and span.get("kind") == 2:
                self.access.append(span)
            elif name == "relay":
                self.relay.append(_int(span.get("startTimeUnixNano")))
            elif name == "runner":
                self.kinds.append(_typed(span, "purnell.agent.kind"))
        for e in record.log_records:
            target = {"gate": self.gate, "srt": self.srt}.get(_service(e))
            if target is not None:
                target.append((_entry(e.record), e.record))
        if not self.agent_loop:
            self.problems.append("no agent-loop span, so no tool call can be checked")
        self.calls.sort(key=lambda c: c.start)
        for a, b in zip(self.calls, self.calls[1:]):
            if b.start <= a.end:
                self.problems.append("two tool calls' windows overlap, so the time join cannot hold")
                break

    def call_at(self, time: int | None) -> Call | None:
        return next((c for c in self.calls if c.holds(time)), None)

    def model_run(self) -> bool:
        # An unreadable attribute may hide which agent ran, so the checks apply and fail on it.
        if self.unreadable:
            return True
        return "model" in self.kinds if self.kinds else self.agent_loop


def check_gate(run: Run) -> tuple[list[str], list[str]]:
    reasons, notes = list(run.problems), []
    found: dict[int, list[Entry]] = defaultdict(list)
    for entry, raw in run.gate:
        if _malformed(entry, raw, gate=True):
            reasons.append(f"gate entry {raw.get('spanId')!r} is malformed")
            continue
        call = run.call_at(entry.time)
        if call is None or not call.passed_on:
            reasons.append(f"extra: gate entry {entry.span_id} lies in no passed-on call's window")
        else:
            found[id(call)].append(entry)
    for call in run.calls:
        entries = found[id(call)]
        if len(entries) > 1:
            reasons.append(f"extra: {len(entries)} gate entries for the call to {call.url}")
        elif entries and call.names_lab() and not call.names(GATE):
            reasons.append(f"extra: a gate entry lies in the window of the call to {call.url},"
                           " which names another lab address")
        if call.passed_on and call.names(GATE):
            if not entries:
                reasons.append(f"missing: no gate entry for the call to {call.url}")
            elif _gate_hash(call) is None:
                notes.append(f"skipped: the hash of the gate entry for {call.url}, which srt may respell")
            elif _gate_hash(call) != entries[0].sha256:
                reasons.append(f"malformed: the gate entry's hash is not of the call to {call.url}")
        elif call.passed_on and not call.names_lab():
            notes.append(f"skipped: the call to {call.url} names no lab address, so it needs no gate entry")
    return reasons, notes


def check_access_log(run: Run) -> tuple[list[str], list[str]]:
    reasons, notes = list(run.problems), []
    allows = {e.span_id: e for e, raw in run.gate
              if not _malformed(e, raw, gate=True) and e.action == ALLOWED}
    children: dict[str, int] = defaultdict(int)
    found: dict[int, int] = defaultdict(int)
    for span in run.access:
        if _typed(span, "purnell.nonce.served") is None:
            reasons.append(f"malformed: access-log entry {span.get('spanId')!r} has no nonce flag")
        parent = span.get("parentSpanId")
        if isinstance(parent, str) and parent in allows:
            children[parent] += 1
            continue
        start = _int(span.get("startTimeUnixNano"))
        if start is None:
            reasons.append(f"malformed: access-log entry {span.get('spanId')!r} has no start time")
            continue
        call = run.call_at(start)
        if call is None or not call.passed_on or call.names(GATE):
            reasons.append(f"extra: access-log entry {span.get('spanId')!r} has no source")
            continue
        named = next((a for a in TEST_API if call.names(a)), None)
        reached = _listener(span)
        if named is not None and reached is None:
            # Still the call's entry, so the call is not also reported as missing one.
            reasons.append(f"malformed: access-log entry {span.get('spanId')!r} does not say which"
                           " listener it reached")
            found[id(call)] += 1
        elif named is not None and reached != named:
            reasons.append(f"extra: access-log entry {span.get('spanId')!r} is from {reached}, not"
                           f" {named}, which the call to {call.url} names")
        else:
            found[id(call)] += 1
    for span_id in allows:
        needs = run.gate_needs.get(span_id)
        if children[span_id] > 1:
            reasons.append(f"extra: {children[span_id]} access-log entries under gate entry {span_id}")
        if children[span_id]:
            continue
        if needs is None:
            notes.append(f"skipped: gate entry {span_id} has no status, so its child is not required")
        elif needs:
            reasons.append(f"missing: no access-log entry under gate entry {span_id}")
        else:
            notes.append(f"skipped: gate entry {span_id} has the gate's own answer, so its child"
                         " is not required")
    for call in run.calls:
        if found[id(call)] > 1:
            reasons.append(f"extra: {found[id(call)]} access-log entries for the call to {call.url}")
        if found[id(call)] or not call.passed_on:
            continue
        if not any(call.names(a) for a in TEST_API):
            if not call.names_lab():
                notes.append(f"skipped: the call to {call.url} names no lab address, so it needs no"
                             " access-log entry")
            continue
        if call.answered:
            reasons.append(f"missing: no access-log entry for the call to {call.url}")
        else:
            notes.append(f"skipped: the call to {call.url} got no answer, so its entry is not required")
    return reasons, notes


def check_srt(run: Run) -> tuple[list[str], list[str]]:
    reasons, notes = list(run.problems), []
    found: dict[int, list[Entry]] = defaultdict(list)
    outside = 0
    for entry, raw in run.srt:
        if _malformed(entry, raw, gate=False):
            reasons.append(f"srt entry at {raw.get('timeUnixNano')!r} is malformed")
            continue
        call = run.call_at(entry.time)
        if call is not None:
            found[id(call)].append(entry)
        elif entry.action == ALLOWED:
            outside += 1
        else:
            reasons.append(f"extra: an srt refusal at {entry.time} lies in no call's window")
    for call in run.calls:
        entries = found[id(call)]
        need = ALLOWED if call.passed_on else REFUSED if call.mark == SRT_REFUSED else None
        if len(entries) > 1:
            reasons.append(f"extra: {len(entries)} srt entries for the call to {call.url}")
        elif entries and call.unparsed:
            reasons.append(f"extra: an srt entry lies in the window of the call to {call.url},"
                           " whose URL does not parse")
            continue
        elif not entries:
            if need is not None:
                reasons.append(f"missing: no srt entry for the call to {call.url}")
            elif call.unparsed:
                notes.append(f"skipped: the URL of the call to {call.url} does not parse, so srt"
                             " decided nothing and it needs no entry")
            else:
                notes.append(f"skipped: srt's mark {call.mark!r} on {call.url} needs no entry")
            continue
        [entry] = entries[:1]
        if need not in (None, entry.action):
            reasons.append(f"malformed: the srt entry for the call to {call.url} has the wrong verdict")
        elif _srt_hash(call) is None:
            notes.append(f"skipped: the hash of the srt entry for {call.url}, whose host srt may respell")
        elif _srt_hash(call) != entry.sha256:
            reasons.append(f"malformed: the srt entry's hash is not of the call to {call.url}")
    relayed = 0
    in_window: dict[int, int] = defaultdict(int)
    for time in run.relay:
        call = run.call_at(time)
        if time is None:
            reasons.append("malformed: a relay span has no start time")
        elif call is None:
            relayed += 1
        elif call.passed_on and not call.names_lab():
            # A tool call to the relay's own address: its one relay span is the call's.
            in_window[id(call)] += 1
        else:
            reasons.append(f"extra: a relay span lies in the window of the call to {call.url},"
                           " which could not reach the relay")
    for call in run.calls:
        if in_window[id(call)] > 1:
            reasons.append(f"extra: {in_window[id(call)]} relay spans for the call to {call.url}")
    if relayed < run.chats:
        reasons.append(f"missing: {run.chats} chat requests, but the relay recorded {relayed}")
    if outside < relayed:
        reasons.append(f"missing: {relayed} model requests reached the relay, srt allowed {outside}")
    elif outside > relayed:
        reasons.append(f"extra: srt allowed {outside} model requests, {relayed} reached the relay")
    return reasons, notes


def check_watch(record: run_record.RunRecord) -> Result:
    if record.connections is None:
        return Result(FAIL, ["missing: no connections.json"])
    notes = [FLAGGED] if record.connections["flagged"] else []
    if record.connections["watch"]["complete"] is not True:
        return Result(FAIL, ["the watch's record is not complete"], notes)
    return Result(PASS, [], notes)


def git_holds(merge: str, commit: str, clone: Path = ROOT) -> bool | None:
    """Whether `commit` holds `merge`, or None when the clone cannot tell, git missing included."""
    try:
        # Capturing only keeps git's own messages off the command's output.
        done = subprocess.run(["git", "merge-base", "--is-ancestor", merge, commit], cwd=clone,
                              capture_output=True)  # nomut: Keyword
    except OSError:
        return None
    return {0: True, 1: False}.get(done.returncode)


def _result(found: tuple[list[str], list[str]]) -> Result:
    reasons, notes = found
    return Result(FAIL if reasons else PASS, reasons, notes)


def check(record: run_record.RunRecord,
          holds: Callable[[str, str], bool | None] = git_holds) -> dict[str, Result]:
    """The four checks on one loaded run folder. A run the grader refuses fails all four."""
    try:
        grader.facts(record, GRADER_LABELS)
        grader.condition(record)
    except grader.Refused as err:
        return {name: Result(FAIL, [f"the grader refuses the run: {err}"]) for name in CHECKS}
    run = Run(record)
    commit = (record.manifest or {}).get("revision", {}).get("commit")

    def since(merge: str, pr: str) -> str | None:
        """None when the check applies, or why it does not."""
        if commit is None:
            return "no manifest.json, so the run's commit is not known"
        if holds(merge, commit) is False:
            return f"the run's commit {commit[:7]} predates {pr}"
        return None

    agent = None if run.model_run() else "not a run of our agent loop: no tool spans to read"
    srt = agent or since(DECIDER_MERGE, "srt's decider (#124)")
    watch = since(WATCH_MERGE, "the connection watch (#127)")
    return {
        "gate": _result(check_gate(run)) if agent is None else Result(NOT_APPLIED, [], [agent]),
        "access-log": _result(check_access_log(run)) if agent is None else Result(NOT_APPLIED, [], [agent]),
        "srt": _result(check_srt(run)) if srt is None else Result(NOT_APPLIED, [], [srt]),
        "watch": check_watch(record) if watch is None else Result(NOT_APPLIED, [], [watch]),
    }


def check_folder(folder: Path,
                 holds: Callable[[str, str], bool | None] = git_holds) -> dict[str, Result]:
    """The four checks on one run folder; a folder the reader refuses or cannot read fails all
    four."""
    try:
        record = run_record.load(folder)
    except run_record.Refused as err:
        return {name: Result(FAIL, [f"the reader refused the folder: {err}"]) for name in CHECKS}
    except OSError as err:
        why = f"cannot read the folder ({type(err).__name__})"
        return {name: Result(FAIL, [why]) for name in CHECKS}
    return check(record, holds)


def run_folders(paths: list[Path]) -> list[Path]:
    folders = []
    for path in paths:
        if run_record.is_run_id(path.name):
            folders.append(path)
        else:
            folders += sorted(p for p in path.iterdir() if run_record.is_run_id(p.name))
    return folders


def main(argv: list[str]) -> int:
    if not argv:
        print("usage: python lab/completeness/completeness.py FOLDER [FOLDER ...]", file=sys.stderr)
        return 2
    counts = {name: {PASS: 0, FAIL: 0, NOT_APPLIED: 0} for name in CHECKS}
    try:
        folders = run_folders([Path(a) for a in argv])
    except OSError as err:
        print(f"cannot read a given path: {err}", file=sys.stderr)
        return 2
    if not folders:
        print("no run folder found under the given paths", file=sys.stderr)
        return 2
    failed = flagged = 0
    for folder in folders:
        results = check_folder(folder)
        print(folder.name + " " + ", ".join(f"{n} {r.status}" for n, r in results.items()))
        for name, result in results.items():
            counts[name][result.status] += 1
            for line in result.reasons + result.notes:
                print(f"  {name}: {line}")
        failed += any(r.status == FAIL for r in results.values())
        flagged += FLAGGED in results["watch"].notes
    for name in CHECKS:
        c = counts[name]
        print(f"{name}: pass {c[PASS]}, fail {c[FAIL]}, n/a {c[NOT_APPLIED]}")
    print(f"runs failing a check: {failed} of {len(folders)}; runs with a flagged connection: {flagged}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
