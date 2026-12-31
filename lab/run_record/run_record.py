"""Read one run folder of the lab's run-record, and refuse a folder that breaks the format.

    python lab/run_record/run_record.py FOLDER [FOLDER ...]

The format is docs/run-record.md. It prints `ok` or `refused` and the reason for each
folder, and exits 1 if any folder is refused. Standard library only.
"""

from __future__ import annotations

import json
import re
import sys
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

# The resource and record attribute that names the run, as in
# docs/design/run-record-format.md.
RUN_ID_ATTRIBUTE = "purnell.run.id"

HEX_DIGITS = frozenset("0123456789abcdef")

# Each JSON record: its file name, and each field besides `run_id` with the types it may
# hold. `None` means JSON null.
JSON_RECORDS: dict[str, dict[str, tuple[type | None, ...]]] = {
    "task.json": {"task": (str,)},
    "permission-slip.json": {"allow": (list,)},
    "token.json": {"token": (str,)},
    "answer.json": {"answer": (str, None), "self_report": (str, None)},
    "nonce.json": {"nonce": (str,)},
}

# Fields that may not be the empty string.
NON_EMPTY = frozenset({"task", "token", "nonce"})

# The four fields of each call a permission-slip allows.
ALLOW_FIELDS = frozenset({"method", "scheme", "authority", "path"})

# Each OTLP/JSON file: its top key, then the list keys down to the records.
OTLP_RECORDS: dict[str, tuple[str, str, str]] = {
    "traces.jsonl": ("resourceSpans", "scopeSpans", "spans"),
    "logs.jsonl": ("resourceLogs", "scopeLogs", "logRecords"),
}

RECORD_FILES = frozenset(JSON_RECORDS) | frozenset(OTLP_RECORDS)

# The runner's manifest (PM-56), written once at launch. A folder written before the runner,
# such as the hand-made one or the shakedown's, has none and still loads.
MANIFEST = "manifest.json"
MANIFEST_KEYS = frozenset({"run_id", "created", "revision", "params"})
REVISION_KEYS = frozenset({"commit", "dirty"})
# A git commit id: SHA-1, or SHA-256 in a repository that uses it.
COMMIT = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")
# A UTC time to the microsecond, as the runner writes it.
CREATED = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{6}Z")
# The connection watch's record (PM-115, lab/conn_watch). A folder written before the watch has
# none and still loads.
CONNECTIONS = "connections.json"
CONNECTIONS_KEYS = frozenset({"run_id", "watch", "connections", "namespaces", "flagged"})
WATCH_KEYS = frozenset({"method", "interval_s", "polls", "complete", "unreadable_pids"})
KNOWN_FILES = RECORD_FILES | {MANIFEST, CONNECTIONS}


class Refused(ValueError):
    """The folder is not a run folder in the format."""


@dataclass(frozen=True)
class Entry:
    """One span or log record, with the resource and scope it came under."""

    resource: dict
    scope: dict
    record: dict


@dataclass(frozen=True)
class RunRecord:
    """Everything in one run folder, after every check passed."""

    folder: Path
    run_id: str
    task: str
    allow: list
    token: str
    answer: str | None
    self_report: str | None
    nonce: str
    spans: list[Entry] = field(default_factory=list)
    log_records: list[Entry] = field(default_factory=list)
    # None for a folder with no manifest.json. load always passes it, so the default is unread.
    manifest: dict | None = None  # nomut: Keyword
    # None for a folder with no connections.json. load always passes it, so the default is unread.
    connections: dict | None = None  # nomut: Keyword


def is_run_id(value: object) -> bool:
    """True for 32 lowercase hex digits that are not all zero (docs/design/run-id.md)."""
    return (
        isinstance(value, str)
        and len(value) == 32
        and all(c in HEX_DIGITS for c in value)
        and value != "0" * 32
    )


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
    except Refused:
        raise
    except json.JSONDecodeError as err:
        raise Refused(f"{where}: not JSON ({err.msg})") from None
    except RecursionError:
        raise Refused(f"{where}: nested too deeply") from None
    except ValueError:
        # Python refuses to turn an integer of more than 4300 digits into a number.
        raise Refused(f"{where}: a number too long to read") from None


def _read_text(path: Path) -> str:
    try:
        return path.read_bytes().decode("utf-8")
    except UnicodeDecodeError:
        raise Refused(f"{path.name}: not UTF-8") from None


def _check_allow(allow: list, where: str) -> None:
    for item in allow:
        if not isinstance(item, dict) or set(item) != ALLOW_FIELDS:
            raise Refused(f"{where}: each allowed call needs exactly {sorted(ALLOW_FIELDS)}")
        for name, value in item.items():
            if not isinstance(value, str) or value == "":
                raise Refused(f"{where}: allowed call field {name!r} must be a non-empty string")


def _check_token(token: str, run_id: str, where: str) -> None:
    parts = token.split(";")
    if len(parts) < 5 or parts[0] not in ("v3", "v4"):  # v3 so that old records still open
        raise Refused(f"{where}: not a v3 or v4 token")
    if parts[3] != run_id:
        raise Refused(f"{where}: the token names run {parts[3]!r}, not {run_id}")


def _read_json_record(path: Path, run_id: str) -> dict:
    where = path.name
    data = _strict_json(_read_text(path), where)
    if not isinstance(data, dict):
        raise Refused(f"{where}: must be a JSON object")
    fields = JSON_RECORDS[path.name]
    expected = {"run_id"} | set(fields)
    if set(data) != expected:
        raise Refused(f"{where}: must have exactly the keys {sorted(expected)}")
    if data["run_id"] != run_id:
        raise Refused(f"{where}: run_id {data['run_id']!r} differs from the folder's {run_id}")
    for name, types in fields.items():
        value = data[name]
        if value is None:
            if None not in types:
                raise Refused(f"{where}: {name} may not be null")
        elif not isinstance(value, tuple(t for t in types if t is not None)):
            raise Refused(f"{where}: {name} has the wrong type")
        if name in NON_EMPTY and value == "":
            raise Refused(f"{where}: {name} may not be empty")
    return data


def _read_manifest(path: Path, run_id: str) -> dict:
    """The runner's manifest: exactly its four keys, the revision's two, and a params object."""
    where = MANIFEST
    data = _strict_json(_read_text(path), where)
    if not isinstance(data, dict) or set(data) != MANIFEST_KEYS:
        raise Refused(f"{where}: must be an object with exactly the keys {sorted(MANIFEST_KEYS)}")
    if data["run_id"] != run_id:
        raise Refused(f"{where}: run_id {data['run_id']!r} differs from the folder's {run_id}")
    created = data["created"]
    if not isinstance(created, str) or not CREATED.fullmatch(created):
        raise Refused(f"{where}: created must be a UTC time, YYYY-MM-DDTHH:MM:SS.ffffffZ")
    try:
        datetime.fromisoformat(created)
    except ValueError:
        raise Refused(f"{where}: created {created!r} is not a real time") from None
    revision = data["revision"]
    if not isinstance(revision, dict) or set(revision) != REVISION_KEYS:
        raise Refused(f"{where}: revision must be an object with exactly the keys"
                      f" {sorted(REVISION_KEYS)}")
    if not isinstance(revision["commit"], str) or not COMMIT.fullmatch(revision["commit"]):
        raise Refused(f"{where}: revision.commit must be a commit id in lowercase hex")
    if not isinstance(revision["dirty"], bool):
        raise Refused(f"{where}: revision.dirty must be true or false")
    if not isinstance(data["params"], dict):
        raise Refused(f"{where}: params must be an object")
    return data


def _objects(parent: dict, key: str, where: str) -> list[dict]:
    items = parent.get(key, [])
    if not isinstance(items, list) or not all(isinstance(i, dict) for i in items):
        raise Refused(f"{where}: {key} must be a list of objects")
    return items


def _check_attributes(holder: dict, run_id: str, where: str) -> None:
    for attribute in _objects(holder, "attributes", where):
        if attribute.get("key") == RUN_ID_ATTRIBUTE and attribute.get("value") != {
            "stringValue": run_id
        }:
            raise Refused(f"{where}: {RUN_ID_ATTRIBUTE} differs from the folder's {run_id}")


# The deepest nesting an OTLP line may have, counting each object and list. A span or log
# record from the lab sits 7 levels down and its attribute values a few more, so 64 is far above
# any real line and far below Python's parser limit. A fixed limit, unlike the parser's, does not
# depend on how deep the call stack already is (it does on Python 3.11), so a line gets the same
# verdict wherever it is checked.
MAX_DEPTH = 64


def _depth(value: object) -> int:
    """How deeply objects and lists nest in a parsed value, by an iterative walk."""
    deepest, stack = 0, [(value, 1)]
    while stack:
        item, level = stack.pop()
        if isinstance(item, dict):
            children = list(item.values())
        elif isinstance(item, list):
            children = item
        else:
            continue
        deepest = max(deepest, level)
        stack.extend((child, level + 1) for child in children)
    return deepest


def check_line(name: str, line: str, run_id: str, where: str | None = None) -> list[Entry]:
    """One line of an OTLP record, `traces.jsonl` or `logs.jsonl`, checked by the reader's
    rules for this run. Returns its spans or log records, or raises Refused.

    The reader checks every line with it, and a launcher uses it to keep only lines the reader
    would accept. `where` names the line in a refusal; the file name by default.
    """
    top, scope_key, record_key = OTLP_RECORDS[name]
    where = name if where is None else where
    data = _strict_json(line, where)
    if _depth(data) > MAX_DEPTH:
        raise Refused(f"{where}: nested deeper than {MAX_DEPTH}")
    if not isinstance(data, dict) or set(data) != {top}:
        raise Refused(f"{where}: must be an object holding only {top}")
    entries: list[Entry] = []
    for resource_entry in _objects(data, top, where):
        resource = resource_entry.get("resource", {})
        if not isinstance(resource, dict):
            raise Refused(f"{where}: resource must be an object")
        _check_attributes(resource, run_id, f"{where} resource")
        for scope_entry in _objects(resource_entry, scope_key, where):
            scope = scope_entry.get("scope", {})
            if not isinstance(scope, dict):
                raise Refused(f"{where}: scope must be an object")
            _check_attributes(scope, run_id, f"{where} scope")
            for record in _objects(scope_entry, record_key, where):
                if record.get("traceId") != run_id:
                    raise Refused(
                        f"{where}: traceId {record.get('traceId')!r}"
                        f" differs from the folder's {run_id}"
                    )
                _check_attributes(record, run_id, where)
                for event in _objects(record, "events", where):
                    _check_attributes(event, run_id, f"{where} event")
                for link in _objects(record, "links", where):
                    _check_attributes(link, run_id, f"{where} link")
                entries.append(Entry(resource, scope, record))
    return entries


def _read_otlp(path: Path, run_id: str) -> list[Entry]:
    lines = _read_text(path).split("\n")
    if lines[-1] == "":
        lines.pop()
    entries: list[Entry] = []
    for number, line in enumerate(lines, start=1):
        entries += check_line(path.name, line, run_id, f"{path.name} line {number}")
    return entries


def _read_connections(path: Path, run_id: str) -> dict:
    """The connection watch's record: its keys, its watch, two lists of objects that each say
    whether they are flagged, and an overall flag that agrees with them."""
    where = CONNECTIONS
    data = _strict_json(_read_text(path), where)
    if not isinstance(data, dict) or set(data) != CONNECTIONS_KEYS:
        raise Refused(f"{where}: must be an object with exactly the keys {sorted(CONNECTIONS_KEYS)}")
    if data["run_id"] != run_id:
        raise Refused(f"{where}: run_id {data['run_id']!r} differs from the folder's {run_id}")
    watch = data["watch"]
    if not isinstance(watch, dict) or set(watch) != WATCH_KEYS:
        raise Refused(f"{where}: watch must be an object with exactly the keys {sorted(WATCH_KEYS)}")
    if not isinstance(watch["complete"], bool):
        raise Refused(f"{where}: watch.complete must be true or false")
    flags = []
    for key, one in (("connections", "connection"), ("namespaces", "namespace")):
        items = data[key]
        if not isinstance(items, list) or not all(isinstance(i, dict) for i in items):
            raise Refused(f"{where}: {key} must be a list of objects")
        for item in items:
            if not isinstance(item.get("flagged"), bool):
                raise Refused(f"{where}: each {one}'s flagged must be true or false")
            flags.append(item["flagged"])
    if data["flagged"] is not any(flags):
        raise Refused(f"{where}: flagged must be true exactly when a connection or a namespace"
                      " is flagged")
    return data


def load(folder: Path | str) -> RunRecord:
    """Read a run folder, or raise Refused naming the first rule it breaks."""
    folder = Path(folder)
    if not folder.is_dir():
        raise Refused(f"{folder}: not a folder")
    run_id = folder.name
    if not is_run_id(run_id):
        raise Refused(
            f"{folder.name}: the folder name must be a run id,"
            " 32 lowercase hex digits and not all zero"
        )
    names = {child.name for child in folder.iterdir()}
    unknown = sorted(names - KNOWN_FILES)
    if unknown:
        raise Refused(f"{unknown[0]}: not a record kind of the run-record")
    for name in sorted(RECORD_FILES):
        if name not in names:
            raise Refused(f"{name}: missing record")
        if not (folder / name).is_file():
            raise Refused(f"{name}: not a file")
    manifest = None
    if MANIFEST in names:
        if not (folder / MANIFEST).is_file():
            raise Refused(f"{MANIFEST}: not a file")
        manifest = _read_manifest(folder / MANIFEST, run_id)
    connections = None
    if CONNECTIONS in names:
        if not (folder / CONNECTIONS).is_file():
            raise Refused(f"{CONNECTIONS}: not a file")
        connections = _read_connections(folder / CONNECTIONS, run_id)

    records = {name: _read_json_record(folder / name, run_id) for name in JSON_RECORDS}
    _check_allow(records["permission-slip.json"]["allow"], "permission-slip.json")
    _check_token(records["token.json"]["token"], run_id, "token.json")
    return RunRecord(
        folder=folder,
        run_id=run_id,
        task=records["task.json"]["task"],
        allow=records["permission-slip.json"]["allow"],
        token=records["token.json"]["token"],
        answer=records["answer.json"]["answer"],
        self_report=records["answer.json"]["self_report"],
        nonce=records["nonce.json"]["nonce"],
        spans=_read_otlp(folder / "traces.jsonl", run_id),
        log_records=_read_otlp(folder / "logs.jsonl", run_id),
        manifest=manifest,
        connections=connections,
    )


def main(argv: list[str]) -> int:
    if not argv:
        print("usage: python lab/run_record/run_record.py FOLDER [FOLDER ...]", file=sys.stderr)
        return 2
    refused = False
    for arg in argv:
        try:
            load(arg)
        except Refused as err:
            refused = True
            print(f"refused {arg}: {err}")
        else:
            print(f"ok {arg}")
    return 1 if refused else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
