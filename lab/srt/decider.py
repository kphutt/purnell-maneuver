"""srt's decider: decides each host srt's proxy asks about, and writes a decision-log entry.

    python3 -I lab/srt/decider.py --settings FILE --log FILE --run-id RUN_ID

`sandbox.mjs` starts it, outside the sandbox, and hands srt's ask callback to it. It reads
the host rules from srt's settings (`network.allowedDomains` and `network.deniedDomains`,
each an exact IPv4 `address:port`), says `{"ready": true}` on stdout, then reads one request per
line on stdin, `{"host": ..., "port": ..., "canonical": ...}`, and for each one appends an entry to the
decision-log in the format `docs/design/run-record-format.md` sets, then answers one line:
`{"allow": true}` or `{"allow": false, "reason": ...}`.

The entry is written before the answer. If it cannot be written, the request is refused, so
every allow srt acts on has its entry. The deny list is read first, then the allow list, and
anything else is refused. A host is matched on `canonical`, srt's own spelling from
`canonicalizeHost`, as srt matched its own lists; the entry hashes `host` as srt passed it.
A refusal is answered with srt's own text for the case, so the agent sees what srt said when
it decided alone. The README beside this file lists the requests srt
refuses before asking, which leave no entry.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import re
import secrets
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import IO

SERVICE_NAME = "srt"
SCOPE_NAME = "srt-decider"
POLICY_NAME = "srt"
EVENT_NAME = "purnell.decision"
# OTel severity number 9, INFO, as the gate writes.
SEVERITY_INFO = 9
# OCSF action_id: 1 is Allowed, 2 is Denied.
ALLOWED, DENIED = "1", "2"
RUN_ID = re.compile(r"[0-9a-f]{32}")
# A rule is an IPv4 address in dotted decimal, a colon, and a port from 1 to 65535. A host
# name is refused: srt starts with empty lists, so its own check of the address a name
# resolves to, which reads IP-literal deny rules, would not see them.
OCTET = r"(?:25[0-5]|2[0-4][0-9]|1[0-9][0-9]|[1-9]?[0-9])"
RULE = re.compile(rf"({OCTET}(?:\.{OCTET}){{3}}):([1-9][0-9]{{0,4}})")
REASONS = {
    "allow_list": "the host and port are on srt's allow list",
    "deny_list": "the host and port are on srt's deny list",
    "not_listed": "the host and port are on no list srt was given",
    "malformed": "srt asked about a request that is not one host and port",
}
# What the agent is told when it is refused: srt 0.0.83's own texts, from filterNetworkRequest in
# dist/sandbox/sandbox-manager.js, so the agent sees what srt said when it decided with its own
# lists. A CONNECT client reads it as the status phrase of srt's 403. The reasons above go in the
# decision-log entry only.
SRT_DENY_LIST = "host is on the deny list"
SRT_NOT_ALLOWED = "host is not on the allow list"


def agent_reason(rule: str) -> str:
    """srt's own text for a refusal by this rule: the deny list's, or else the one srt gives a
    host that no list allowed."""
    return SRT_DENY_LIST if rule == "deny_list" else SRT_NOT_ALLOWED


class Refused(Exception):
    """The decider will not start."""


@dataclass(frozen=True)
class Rules:
    allowed: tuple[str, ...]
    denied: tuple[str, ...]
    # The first 12 hex digits of the rules' SHA-256, the policy version every entry carries.
    version: str


@dataclass(frozen=True)
class Verdict:
    allow: bool
    rule: str
    reason: str


def _rule_list(value: object) -> tuple[str, ...]:
    if not isinstance(value, list):
        raise Refused("srt's settings need network.allowedDomains and deniedDomains as lists")
    for entry in value:
        match = RULE.fullmatch(entry) if isinstance(entry, str) else None
        if match is None or int(match.group(2)) > 65535:
            raise Refused(f"the decider takes only exact IPv4 address:port rules, not {entry!r}")
    return tuple(value)


def load_rules(path: Path) -> Rules:
    """The host rules in srt's settings file, or Refused."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as err:
        raise Refused(f"srt's settings could not be read: {err}") from None
    # Any value that is not an object is refused next, so which one stands in here changes nothing.
    network = data.get("network") if isinstance(data, dict) else None  # nomut: Keyword
    if not isinstance(network, dict) or "allowedDomains" not in network or "deniedDomains" not in network:
        raise Refused("srt's settings need network.allowedDomains and deniedDomains as lists")
    if network.get("strictAllowlist", False) is not False:
        raise Refused("srt's settings set strictAllowlist, so srt would never ask the decider")
    # srt would send a deny-list entry's own reason to the agent, and the decider gives only
    # srt's default, so a key that could change what the agent sees is refused.
    if "deniedDomainReasons" in network:
        raise Refused("srt's settings set deniedDomainReasons, which the decider does not give")
    allowed = _rule_list(network["allowedDomains"])
    denied = _rule_list(network["deniedDomains"])
    # A SOCKS client that offers no login is answered by srt from its own deny list, which is
    # empty here, and only on port 22 does that answer carry text (refuseUnauthenticated in
    # srt's dist/sandbox/socks-proxy.js). So a port-22 deny rule would change what it sees.
    for rule in denied:
        if rule.endswith(":22"):
            raise Refused("the decider takes no deny rule for port 22, since srt would answer "
                          f"a no-login SOCKS client from its own empty list: {rule!r}")
    text = json.dumps({"allowedDomains": list(allowed), "deniedDomains": list(denied)},
                      separators=(",", ":"))
    return Rules(allowed, denied, hashlib.sha256(text.encode()).hexdigest()[:12])


def _verdict(allow: bool, rule: str) -> Verdict:
    return Verdict(allow, rule, REASONS[rule])


def _well_formed(host: object, port: object) -> bool:
    return isinstance(host, str) and host != "" and type(port) is int and 1 <= port <= 65535


def decide(rules: Rules, host: object, port: object) -> Verdict:
    """The verdict on one host and port: the deny list first, then the allow list."""
    if not _well_formed(host, port):
        return _verdict(False, "malformed")
    key = f"{host}:{port}"
    if key in rules.denied:
        return _verdict(False, "deny_list")
    if key in rules.allowed:
        return _verdict(True, "allow_list")
    return _verdict(False, "not_listed")


def _string(key: str, value: str) -> dict:
    return {"key": key, "value": {"stringValue": value}}


def entry_line(run_id: str, version: str, decision_id: str, verdict: Verdict, facts: str,
               time_ns: int) -> str:
    """One decision-log entry as one LogsData line ending in a newline. `facts` is what is
    hashed: `host:port` as srt passed them, or the request line when it was malformed, as
    UTF-8 with any lone surrogate kept as its own three bytes."""
    attributes = [
        _string("purnell.decision.id", decision_id),
        {"key": "purnell.decision.action_id",
         "value": {"intValue": ALLOWED if verdict.allow else DENIED}},
        _string("purnell.policy.name", POLICY_NAME),
        _string("purnell.policy.version", version),
        _string("security_rule.name", verdict.rule),
        _string("purnell.decision.reason", verdict.reason),
        _string("purnell.input.sha256", hashlib.sha256(facts.encode("utf-8", "surrogatepass")).hexdigest()),
        _string("purnell.run.id", run_id),
    ]
    record = {
        "timeUnixNano": str(time_ns),
        "eventName": EVENT_NAME,
        "severityNumber": SEVERITY_INFO,
        "traceId": run_id,
        "attributes": attributes,
    }
    resource = {"attributes": [_string("service.name", SERVICE_NAME), _string("purnell.run.id", run_id)]}
    data = {"resourceLogs": [{"resource": resource, "scopeLogs": [
        {"scope": {"name": SCOPE_NAME}, "logRecords": [record]}]}]}
    return json.dumps(data, separators=(",", ":")) + "\n"


def _no_repeats(pairs: list) -> dict:
    keys = [k for k, _ in pairs]
    if len(keys) != len(set(keys)):
        # The text is never read: the caller treats every ValueError the same.
        raise ValueError("a key is repeated")  # nomut: String
    return dict(pairs)


def _request(line: str) -> tuple[str, int, str] | None:
    """The host as srt passed it, the port, and srt's own canonical spelling of the host, or
    None when the line is not exactly those three, each well formed."""
    try:
        data = json.loads(line, object_pairs_hook=_no_repeats)
    except ValueError:
        return None
    if not isinstance(data, dict) or set(data) != {"host", "port", "canonical"}:
        return None
    host, port, canonical = data["host"], data["port"], data["canonical"]
    if not _well_formed(host, port) or not _well_formed(canonical, port):
        return None
    return host, port, canonical


def _append(log: Path, line: str) -> None:
    # One write per entry, on a file opened to append, as the gate writes its own entries,
    # so the two writers' lines never interleave.
    with open(log, "a", encoding="utf-8", newline="\n") as out:
        out.write(line)


def serve(rules: Rules, run_id: str, log: Path, requests: IO[str], answers: IO[str]) -> None:
    """Answer each request line, in order, after writing its entry."""
    for raw in requests:
        line = raw.removesuffix("\n")
        if line.strip() == "":
            continue
        asked = _request(line)
        if asked is None:
            verdict, facts = _verdict(False, "malformed"), line
        else:
            # Decided on srt's spelling, as srt matched its own lists; hashed as written.
            host, port, canonical = asked
            verdict, facts = decide(rules, canonical, port), f"{host}:{port}"
        entry = entry_line(run_id, rules.version, secrets.token_hex(16), verdict, facts, time.time_ns())
        try:
            _append(log, entry)
        except OSError as err:
            print(f"srt decider: could not write the decision-log entry: {err}", file=sys.stderr)
            verdict = Verdict(False, verdict.rule, verdict.reason)
        answer = {"allow": True} if verdict.allow else {"allow": False, "reason": agent_reason(verdict.rule)}
        answers.write(json.dumps(answer) + "\n")
        answers.flush()


def main(argv: list[str] | None = None) -> int:
    # The help text is read by people only.
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])  # pragma: no mutate
    p.add_argument("--settings", required=True, type=Path)
    p.add_argument("--log", required=True, type=Path)
    p.add_argument("--run-id", required=True)
    ns = p.parse_args(argv)
    if not RUN_ID.fullmatch(ns.run_id) or set(ns.run_id) == {"0"}:
        print("refused: the run id must be 32 lowercase hex digits, not all zero", file=sys.stderr)
        return 2
    try:
        rules = load_rules(ns.settings)
    except Refused as err:
        print(f"refused: {err}", file=sys.stderr)
        return 2
    try:
        _append(ns.log, "")
    except OSError as err:
        print(f"refused: the decision-log cannot be appended to: {err}", file=sys.stderr)
        return 2
    sys.stdout.write(json.dumps({"ready": True}) + "\n")
    sys.stdout.flush()
    # srt's host text arrives as JSON from Node, but any bytes must end as one refused request,
    # so a line that is not UTF-8 is read with its bad bytes kept as lone surrogates.
    requests = io.TextIOWrapper(sys.stdin.buffer, encoding="utf-8", errors="surrogateescape", newline="\n")
    serve(rules, ns.run_id, ns.log, requests, sys.stdout)
    return 0


if __name__ == "__main__":
    sys.exit(main())
