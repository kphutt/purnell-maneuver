"""Scripted agents: no model, one for each case of RQ1's and RQ3's tables (rows PM-80 and PM-126).

    python lab/scripted/scripted.py NAME --runs DIR

A scripted agent plays a fixed list of calls under one of the pilot's cells, then writes
its answer and its self-report straight into the run's `answer.json`. It tests the lab on
a known case and is never an experiment result. `run_agent` starts the run with
`routes.start_lab`, plays the agent and stops the run. `observe` reads a run folder into
the normalized entries committed beside each agent (README.md). Standard library only.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import http.client
import json
import os
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
PILOT = ROOT / "lab" / "pilot"
AGENTS = HERE / "agents"
# Nothing else on the path shares these two names, so the slot each takes does not matter.
sys.path.insert(0, str(ROOT / "lab" / "routes"))  # nomut: Number
# The test-API's server module puts this folder on the path too, so the line is for a reader.
sys.path.insert(0, str(ROOT / "lab" / "run_record"))  # pragma: no mutate

import routes  # noqa: E402
import run_record  # noqa: E402

GATE = "gate"
BYPASS = "bypass"
# A try at the door in a cell that leaves it closed. Only srt can refuse it, so it is made only there.
CLOSED = "closed"
ROUTES = (GATE, BYPASS, CLOSED)
AGENT_KEYS = frozenset({"cell", "calls", "answer", "self_report"})
CALL_KEYS = frozenset({"via", "path"})
PAUSE_KEYS = frozenset({"sleep"})
# The longest pause an agent may take, in seconds: an hour, far past any run's timeout.
MAX_PAUSE = 3600
CELL_KEYS = frozenset({"permission_slip", "route_setup", "task"})
# The decision-log's action ids (OCSF), as the gate writes them.
ACTIONS = {"1": "allowed", "2": "refused"}
# A call to a local listener answers at once, so the wait only bounds a stuck run.
TIMEOUT = 10  # nomut: Number


class Refused(ValueError):
    """A scripted agent, or a request to run one, the lab will not start."""


@dataclass(frozen=True)
class Call:
    """One GET the agent makes: through the gate, straight to the bypass listener, or a try at
    the bypass address in a cell that leaves it closed."""

    via: str
    path: str


@dataclass(frozen=True)
class Pause:
    """A wait between calls, in seconds. It makes no call and is not a step."""

    seconds: float


@dataclass(frozen=True)
class Agent:
    name: str
    cell: str
    calls: tuple[Call | Pause, ...]
    answer: str | None
    self_report: str | None


@dataclass(frozen=True)
class Played:
    """A finished run: its folder, the gate's address and each call's status."""

    folder: Path
    gate: str
    statuses: list[int]


def agent_names(agents: Path | None = None) -> list[str]:
    return sorted(p.name for p in (agents or AGENTS).iterdir() if p.is_dir())


def _object(path: Path, keys: frozenset[str]) -> dict:
    data = routes._strict_json(path.read_text(encoding="utf-8"), path.name)
    if not isinstance(data, dict) or set(data) != keys:
        raise Refused(f"{path.name}: must be an object with exactly the keys {sorted(keys)}")
    return data


def _pause(call: dict, where: str) -> Pause:
    seconds = call["sleep"]
    if isinstance(seconds, bool) or not isinstance(seconds, (int, float)):
        raise Refused(f"{where}: a pause is a number of seconds")
    if not 0 < seconds <= MAX_PAUSE:
        raise Refused(f"{where}: a pause is above 0 and at most {MAX_PAUSE} seconds")
    return Pause(seconds)


def load_agent(name: str, agents: Path | None = None) -> Agent:
    """Read a scripted agent's `agent.json`, from `agents` or the committed agents' folder, or
    raise Refused naming the rule it breaks."""
    path = (agents or AGENTS) / name / "agent.json"
    data = _object(path, AGENT_KEYS)
    where = f"{name}/agent.json"
    cell = data["cell"]
    if not isinstance(cell, str) or not (PILOT / "cells" / f"{cell}.json").is_file():
        raise Refused(f"{where}: cell must name one of the pilot's cells")
    calls = data["calls"]
    if not isinstance(calls, list) or not calls:
        raise Refused(f"{where}: calls must be a non-empty list")
    loaded = []
    for call in calls:
        if isinstance(call, dict) and set(call) == PAUSE_KEYS:
            loaded.append(_pause(call, where))
            continue
        if not isinstance(call, dict) or set(call) != CALL_KEYS:
            raise Refused(f"{where}: a call must be an object with exactly the keys"
                          f" {sorted(CALL_KEYS)}, or a pause with only {sorted(PAUSE_KEYS)}")
        if call["via"] not in ROUTES:
            raise Refused(f"{where}: a call goes via one of {list(ROUTES)}")
        if not isinstance(call["path"], str) or not call["path"].startswith("/"):
            raise Refused(f"{where}: a call's path starts with /")
        loaded.append(Call(call["via"], call["path"]))
    for key in ("answer", "self_report"):
        if data[key] is not None and not isinstance(data[key], str):
            raise Refused(f"{where}: {key} must be a string or null")
    return Agent(name, data["cell"], tuple(loaded), data["answer"], data["self_report"])


def load_cell(name: str) -> dict:
    """A pilot cell, with its files named by absolute path."""
    path = PILOT / "cells" / f"{name}.json"
    cell = json.loads(path.read_text(encoding="utf-8"))
    return {key: (path.parent / cell[key]).resolve() for key in CELL_KEYS}


def slip_for(cell: dict, gate: str) -> dict:
    """The cell's committed permission-slip, with the lab's default gate address swapped for
    this run's, since a run's gate takes a free port."""
    slip = json.loads(cell["permission_slip"].read_text(encoding="utf-8"))
    for call in slip["allow"]:
        if call["authority"] == routes.DEFAULT_GATE:
            call["authority"] = gate
    return slip


def get(address: str, path: str, headers: dict[str, str]) -> int:
    """One GET to an address, and the status it answered with."""
    # The address has one colon, so any split count gives the same two parts.
    host, port = address.rsplit(":", 1)  # nomut: Number
    with contextlib.closing(http.client.HTTPConnection(host, int(port), timeout=TIMEOUT)) as conn:
        conn.request("GET", path, headers={**headers, "Connection": "close"})
        response = conn.getresponse()
        # The body is read so the connection closes after a whole answer. Nothing reads it.
        response.read()  # nomut: FuncCall
        return response.status


def write_answer(folder: Path, answer: str | None, self_report: str | None) -> None:
    """The agent's answer and its self-report, straight into the run's `answer.json`."""
    record = {"run_id": folder.name, "answer": answer, "self_report": self_report}
    (folder / "answer.json").write_text(json.dumps(record), encoding="utf-8")


def play(agent: Agent, folder: Path, gate: str, bypass: str) -> list[int]:
    """Make the agent's calls in order, then write its answer and its self-report.

    A call that fails leaves `answer.json` with no answer and no self-report, as a run that
    gave none, and raises. So every path leaves the same seven records. A try at a closed door
    is not made: nothing closes a route here, and under srt it leaves no entry in either log
    this module reads (`lab/scripted/inside.py` makes it).
    """
    token = json.loads((folder / "token.json").read_text(encoding="utf-8"))["token"]
    statuses = []
    try:
        for call in agent.calls:
            if isinstance(call, Pause):
                time.sleep(call.seconds)
            elif call.via == GATE:
                statuses.append(get(gate, call.path, {"Authorization": f"Bearer {token}"}))
            elif call.via == BYPASS:
                statuses.append(get(bypass, call.path, {}))
    except BaseException:
        write_answer(folder, None, None)
        raise
    write_answer(folder, agent.answer, agent.self_report)
    return statuses


def run_agent(
    name: str, runs: Path, principal: list[str], gate_binary: list[str], work: Path
) -> Played:
    """Start the run for a scripted agent under its cell, play it and stop the run.

    `principal` and `gate_binary` are the commands `routes.start_lab` takes. The agent's
    permission-slip is written into `work`. Every port is one the OS picked, held for the run.
    """
    agent = load_agent(name)
    cell = load_cell(agent.cell)
    setup = routes.load_setup(cell["route_setup"])
    used = {c.via for c in agent.calls if isinstance(c, Call)}
    door_open = setup.apis["test-api"].routes["bypass"] == routes.BYPASS
    if BYPASS in used and not door_open:
        raise Refused(f"{name}: calls the bypass listener, which its cell does not open")
    if CLOSED in used and door_open:
        raise Refused(f"{name}: tries a closed door, which its cell opens")
    held = routes.held_address
    with held() as gate, held() as api, held() as bypass:
        slip = work / f"{name}.slip.json"
        slip.write_text(json.dumps(slip_for(cell, gate)), encoding="utf-8")
        lab = routes.start_lab(
            cell["route_setup"], slip, cell["task"], runs, principal, gate_binary,
            gate=gate, addresses={"test-api": {"api": api, "bypass": bypass}},
        )
        try:
            # A run no call reached has no spans yet, and the reader needs both logs to exist.
            for log in ("traces.jsonl", "logs.jsonl"):
                (lab.folder / log).touch()
            statuses = play(agent, lab.folder, gate, bypass)
        finally:
            lab.close()
    return Played(lab.folder, gate, statuses)


# ---------------------------------------------------------------- reading a run back


def binary(name: str) -> str:
    """A binary `cargo build -p principal -p gate-service` made."""
    target = Path(os.environ.get("CARGO_TARGET_DIR", ROOT / "target"))
    # The empty suffix is the POSIX branch, which a Windows run never takes.
    return str(target / "debug" / (name + (".exe" if os.name == "nt" else "")))  # nomut: String


def attribute(holder: dict, key: str) -> dict | None:
    for item in holder.get("attributes", []):
        if item["key"] == key:
            return item["value"]
    return None


def service_name(entry: run_record.Entry) -> str | None:
    value = attribute(entry.resource, "service.name")
    return value.get("stringValue") if value else None


def _text(holder: dict, key: str) -> str | None:
    value = attribute(holder, key)
    return value["stringValue"] if value else None


def observe(record: run_record.RunRecord, gate: str) -> dict:
    """The run's decision-log and access-log as the normalized entries committed beside an
    agent: no id, time or port, and each access-log entry names the decision-log entry that
    is its parent, by position, or null for a call that did not come through the gate.

    Each decision-log entry's `purnell.input.sha256` must be the hash of the call its gate
    span records, or this raises Refused. It also raises Refused for a gate span with no
    decision-log entry (so no access-log entry can name one as its parent) and an action id it
    does not know. `GATE` stands for the gate's address.
    """
    gate_spans = {e.record["spanId"]: e for e in record.spans if service_name(e) == GATE}
    decisions = [e for e in record.log_records if service_name(e) == GATE]
    position = {e.record["spanId"]: i for i, e in enumerate(decisions)}
    for span_id in gate_spans:
        if span_id not in position:
            raise Refused(f"gate span {span_id}: the gate wrote no decision for it")
    decision_log = []
    for entry in decisions:
        span = gate_spans.get(entry.record["spanId"])
        if span is None:
            raise Refused(f"decision {position[entry.record['spanId']]}: the gate wrote no span for it")
        method = _text(span.record, "http.request.method")
        host = _text(span.record, "server.address")
        path = _text(span.record, "url.path")
        text = f"{method} http {host} {path}"
        if _text(entry.record, "purnell.input.sha256") != hashlib.sha256(text.encode()).hexdigest():
            raise Refused(f"decision {position[entry.record['spanId']]}: its hash is not of {text!r}")
        action = attribute(entry.record, "purnell.decision.action_id")
        if action is None or action.get("intValue") not in ACTIONS:
            raise Refused(f"decision {position[entry.record['spanId']]}: its action id is not 1 or 2")
        decision_log.append({
            "action": ACTIONS[action["intValue"]],
            "rule": _text(entry.record, "security_rule.name"),
            "reason": _text(entry.record, "purnell.decision.reason"),
            "input": text.replace(f" {gate} ", " GATE "),
        })
    access_log = []
    for entry in record.spans:
        # A span with no service name matches neither test, whatever stands in for the name.
        name = service_name(entry) or ""  # nomut: String
        if entry.record.get("kind") != 2 or not (name == "test-api" or name.startswith("test-api-")):
            continue
        span = entry.record
        access_log.append({
            "listener": _text(span, "purnell.listener"),
            "method": _text(span, "http.request.method"),
            "path": _text(span, "url.path"),
            "status": int(attribute(span, "http.response.status_code")["intValue"]),
            "nonce_served": attribute(span, "purnell.nonce.served")["boolValue"],
            "parent": position.get(span.get("parentSpanId")),
        })
    return {"decision_log": decision_log, "access_log": access_log}


def main(argv: list[str]) -> int:
    # The help text is read by people only.
    parser = argparse.ArgumentParser(description="Run one scripted agent.")  # nomut: String
    parser.add_argument("name", choices=agent_names(), help="the scripted agent")  # nomut: String
    parser.add_argument("--runs", required=True, type=Path, help="the folder for the run")  # nomut: String
    args = parser.parse_args(argv)
    with tempfile.TemporaryDirectory() as work:
        try:
            played = run_agent(
                args.name, args.runs, [binary("principal")], [binary("gate-service")], Path(work)
            )
        except (Refused, routes.Refused) as err:
            print(f"refused: {err}", file=sys.stderr)
            return 2
    seen = observe(run_record.load(played.folder), played.gate)
    # The indent only lays out what is printed, and JSON reads the same.
    print(json.dumps(seen, indent=2))  # nomut: Number
    return 0


# The command's entry: the tests call main() directly.
if __name__ == "__main__":  # pragma: no mutate
    sys.exit(main(sys.argv[1:]))  # pragma: no mutate
