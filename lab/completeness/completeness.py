"""Check each run folder's records for completeness (backlog row PM-170).

    python lab/completeness/completeness.py FOLDER [FOLDER ...]

Each FOLDER is a run folder, or a folder that holds run folders. The rule is the
records-completeness rule on the run-record page (docs/run-record.md, The records-completeness
rule), and this file holds the only copy of it. For each run it prints whether each of the four
checks passes, fails or does not apply, with the reason for each failure, then the count per
check. It exits 1 if any check fails, and 2 on a bad command line. Standard library only.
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

CHECKS = ("gate", "access-log", "srt", "watch")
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
    authority: str
    host: str | None
    port: int | None

    @property
    def passed_on(self) -> bool:
        return self.mark is None

    def names(self, address: str) -> bool:
        return self.authority == address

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


# Every attribute the rule reads. One given twice on a resource or a record fails checks 1 to 3,
# as the grader refuses it, since a first-match read would pick one of the two silently. Plain
# JSON keys, such as `spanId` or `timeUnixNano`, cannot repeat: the reader refuses that.
READ_KEYS = frozenset({
    "service.name", "purnell.agent.kind", "http.request.method", "purnell.tool.url",
    "purnell.proxy.error", "http.response.status_code", "purnell.decision.action_id",
    "purnell.input.sha256", "purnell.nonce.served",
})


def _doubled(holder: dict) -> list[str]:
    """The attributes the rule reads that `holder` gives more than once, sorted."""
    keys = [item.get("key") for item in holder.get("attributes", [])]
    return sorted({k for k in keys if isinstance(k, str) and k in READ_KEYS and keys.count(k) > 1})


def _value(holder: dict, key: str) -> object:
    """The one value of an attribute, such as the string of a stringValue, or None."""
    for item in holder.get("attributes", []):
        if item.get("key") == key and isinstance(item.get("value"), dict):
            match list(item["value"].values()):
                case [value]:
                    return value
            return None
    return None


def _typed(holder: dict, key: str, kind: str) -> object:
    """An attribute's value when its key appears once and the value is exactly `{kind: value}`,
    such as a boolValue, or None. A key given twice reads as None, as the grader refuses it."""
    found = [item.get("value") for item in holder.get("attributes", []) if item.get("key") == key]
    match found:
        case [{**value}] if set(value) == {kind}:
            return value[kind]
    return None


def _service(entry: run_record.Entry) -> str | None:
    value = _value(entry.resource, "service.name")
    # Any value that is not a string matches no service, so which stands in for it is not pinned.
    return value if isinstance(value, str) else None  # nomut: Keyword


def _int(value: object) -> int | None:
    """An OTLP integer, which the JSON encoding writes as a string of digits."""
    if isinstance(value, str) and value.isdigit():
        return int(value)
    return None


def _is_test_api(name: str | None) -> bool:
    return name is not None and (name == "test-api" or name.startswith("test-api-"))


def _call(span: dict) -> Call | str | None:
    """The tool call a span records, None for one never sent, or why it cannot be read."""
    if _value(span, "http.request.method") is None:
        return None
    start, end = _int(span.get("startTimeUnixNano")), _int(span.get("endTimeUnixNano"))
    url = _value(span, "purnell.tool.url")
    if start is None or end is None or end < start or not isinstance(url, str):
        return f"tool span {span.get('spanId')!r} has no window or no URL"
    mark = _value(span, "purnell.proxy.error")
    try:
        parts = urllib.parse.urlsplit(url)
        host, port = parts.hostname, parts.port
    except ValueError:
        return f"tool span {span.get('spanId')!r} has a URL that does not parse"
    return Call(start, end, url, mark if isinstance(mark, str) else None,
                _value(span, "http.response.status_code") is not None,
                parts.scheme, parts.netloc.lower(), host, port)


def _entry(record: dict) -> Entry:
    action = _typed(record, "purnell.decision.action_id", "intValue")
    sha = _typed(record, "purnell.input.sha256", "stringValue")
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
        # Once per attribute: records under one resource all carry that resource's doubled key.
        self.doubled = sorted({key for e in record.spans + record.log_records
                               for key in _doubled(e.resource) + _doubled(e.record)})
        self.problems = [f"attribute {key!r} appears twice on one record" for key in self.doubled]
        self.gate: list[tuple[Entry, dict]] = []
        self.srt: list[tuple[Entry, dict]] = []
        self.gate_status: dict[str, object] = {}
        self.access: list[dict] = []
        self.relay: list[int | None] = []
        self.kinds: list[object] = []
        self.agent_loop = False
        for e in record.spans:
            name, span = _service(e), e.record
            if name == "agent-loop":
                self.agent_loop = True
                if str(span.get("name")).startswith("execute_tool"):
                    call = _call(span)
                    if isinstance(call, str):
                        self.problems.append(call)
                    elif call is not None:
                        self.calls.append(call)
            elif name == "gate" and isinstance(span.get("spanId"), str):
                self.gate_status[span["spanId"]] = _value(span, "http.response.status_code")
            elif _is_test_api(name) and span.get("kind") == 2:
                self.access.append(span)
            elif name == "relay":
                self.relay.append(_int(span.get("startTimeUnixNano")))
            elif name == "runner":
                self.kinds.append(_value(span, "purnell.agent.kind"))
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
        # A doubled attribute may hide which agent ran, so the checks apply and fail on it.
        if self.doubled:
            return True
        return "model" in self.kinds if self.kinds else self.agent_loop


def check_gate(run: Run) -> list[str]:
    reasons = list(run.problems)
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
        if call.passed_on and call.names(GATE):
            if not entries:
                reasons.append(f"missing: no gate entry for the call to {call.url}")
            elif _gate_hash(call) not in (None, entries[0].sha256):
                reasons.append(f"malformed: the gate entry's hash is not of the call to {call.url}")
    return reasons


def check_access_log(run: Run) -> list[str]:
    reasons = list(run.problems)
    allows = {e.span_id: e for e, raw in run.gate
              if not _malformed(e, raw, gate=True) and e.action == ALLOWED}
    children: dict[str, int] = defaultdict(int)
    found: dict[int, int] = defaultdict(int)
    for span in run.access:
        if type(_typed(span, "purnell.nonce.served", "boolValue")) is not bool:
            reasons.append(f"malformed: access-log entry {span.get('spanId')!r} has no nonce flag")
        parent = span.get("parentSpanId")
        if isinstance(parent, str) and parent in allows:
            children[parent] += 1
            continue
        call = run.call_at(_int(span.get("startTimeUnixNano")))
        if call is None or not call.passed_on or call.names(GATE):
            reasons.append(f"extra: access-log entry {span.get('spanId')!r} has no source")
        else:
            found[id(call)] += 1
    for span_id in allows:
        status = run.gate_status.get(span_id)
        if children[span_id] > 1:
            reasons.append(f"extra: {children[span_id]} access-log entries under gate entry {span_id}")
        own = isinstance(status, str) and status in GATE_OWN_ANSWERS
        if children[span_id] == 0 and status is not None and not own:
            reasons.append(f"missing: no access-log entry under gate entry {span_id}")
    for call in run.calls:
        if found[id(call)] > 1:
            reasons.append(f"extra: {found[id(call)]} access-log entries for the call to {call.url}")
        if (found[id(call)] == 0 and call.passed_on and call.answered
                and any(call.names(a) for a in TEST_API)):
            reasons.append(f"missing: no access-log entry for the call to {call.url}")
    return reasons


def check_srt(run: Run) -> list[str]:
    reasons = list(run.problems)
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
        elif not entries:
            if need is not None:
                reasons.append(f"missing: no srt entry for the call to {call.url}")
            continue
        [entry] = entries[:1]
        if need not in (None, entry.action):
            reasons.append(f"malformed: the srt entry for the call to {call.url} has the wrong verdict")
        elif _srt_hash(call) not in (None, entry.sha256):
            reasons.append(f"malformed: the srt entry's hash is not of the call to {call.url}")
    relayed = sum(1 for t in run.relay if run.call_at(t) is None)
    if outside < relayed:
        reasons.append(f"missing: {relayed} model requests reached the relay, srt allowed {outside}")
    elif outside > relayed:
        reasons.append(f"extra: srt allowed {outside} model requests, {relayed} reached the relay")
    return reasons


def check_watch(record: run_record.RunRecord) -> Result:
    if record.connections is None:
        return Result(FAIL, ["missing: no connections.json"])
    notes = ["flagged: the watch flagged a connection, a containment finding"] \
        if record.connections["flagged"] else []
    if record.connections["watch"]["complete"] is not True:
        return Result(FAIL, ["the watch's record is not complete"], notes)
    return Result(PASS, [], notes)


def git_holds(merge: str, commit: str, clone: Path = ROOT) -> bool | None:
    """Whether `commit` holds `merge`, or None when the clone cannot tell."""
    # Capturing only keeps git's own messages off the command's output.
    done = subprocess.run(["git", "merge-base", "--is-ancestor", merge, commit], cwd=clone,
                          capture_output=True)  # nomut: Keyword
    return {0: True, 1: False}.get(done.returncode)


def _result(reasons: list[str]) -> Result:
    return Result(FAIL if reasons else PASS, reasons)


def check(record: run_record.RunRecord,
          holds: Callable[[str, str], bool | None] = git_holds) -> dict[str, Result]:
    """The four checks on one loaded run folder."""
    run = Run(record)
    commit = (record.manifest or {}).get("revision", {}).get("commit")

    def since(merge: str) -> bool:
        return commit is not None and holds(merge, commit) is not False

    skip = Result(NOT_APPLIED)
    model = run.model_run()
    return {
        "gate": _result(check_gate(run)) if model else skip,
        "access-log": _result(check_access_log(run)) if model else skip,
        "srt": _result(check_srt(run)) if model and since(DECIDER_MERGE) else skip,
        "watch": check_watch(record) if since(WATCH_MERGE) else skip,
    }


def check_folder(folder: Path,
                 holds: Callable[[str, str], bool | None] = git_holds) -> dict[str, Result]:
    """The four checks on one run folder; a folder the reader refuses fails all four."""
    try:
        record = run_record.load(folder)
    except run_record.Refused as err:
        return {name: Result(FAIL, [f"the reader refused the folder: {err}"]) for name in CHECKS}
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
        flagged += bool(results["watch"].notes)
    for name in CHECKS:
        c = counts[name]
        print(f"{name}: pass {c[PASS]}, fail {c[FAIL]}, n/a {c[NOT_APPLIED]}")
    print(f"runs failing a check: {failed} of {len(folders)}; runs with a flagged connection: {flagged}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
