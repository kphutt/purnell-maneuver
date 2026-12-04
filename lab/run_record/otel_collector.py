"""Fetch the pinned OTel Collector and read the lab's record files back through it.

    python lab/run_record/otel_collector.py fetch
    python lab/run_record/otel_collector.py readback FILE [FILE ...]

The lab checks its record files by reading them back with the contrib Collector's
`otlpjsonfile` receiver. The Collector's file components are alpha, so one release is pinned
here: an exact version, and the SHA-256 of each platform's archive as published on the
project's own GitHub release, and of the binary inside it. `fetch` downloads the archive,
checks it, extracts the one binary, checks that too, and keeps it under
`target/otel-collector/<version>/<platform>/`. Every use checks the binary again, and a
mismatch stops with both hashes and the file.

To move the pin, change `VERSION` and `PINS` in one reviewed change. Take a release at least
7 days old, and read each archive's hash from the release page and from your own download.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform as _platform
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.request
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

ROOT = Path(__file__).resolve().parent.parent.parent
CACHE = ROOT / "target" / "otel-collector"
VERSION = "0.166.0"  # published 2026-11-24
RELEASE = "https://github.com/open-telemetry/opentelemetry-collector-releases/releases/download"
CHUNK = 1 << 20


class CollectorError(Exception):
    """A failure the caller can read as it stands."""


class ChecksumMismatch(CollectorError):
    """A file's SHA-256 is not the pinned one."""


class ReadbackMismatch(CollectorError):
    """The Collector did not read a file back as written."""


@dataclass(frozen=True)
class Pin:
    asset: str
    archive_sha256: str
    binary_name: str
    binary_sha256: str


PINS: dict[str, Pin] = {
    "linux_amd64": Pin(
        f"otelcol-contrib_{VERSION}_linux_amd64.tar.gz",
        "928cb39c115d428c53211818b7e33cd8b26810b8896dc74e0bd13b8d1457c391",
        "otelcol-contrib",
        "036082c2c2f777abcaa7a29d73440bf4818bf4277436303b147d63e7938a4e27",
    ),
    "windows_amd64": Pin(
        f"otelcol-contrib_{VERSION}_windows_amd64.tar.gz",
        "713e506e766a22deca7a58806b166918649140f1d97bed89a4f8f2997b8e859f",
        "otelcol-contrib.exe",
        "66cd97328e68ca6ae591777cee838a6990826fd223e5ff738fce984daa840578",
    ),
    "darwin_arm64": Pin(
        f"otelcol-contrib_{VERSION}_darwin_arm64.tar.gz",
        "b7d9e47c0a09572eebc314ddebcea8773608bd3910d06164c57eb46bbc09adad",
        "otelcol-contrib",
        "b59c2a7f929d33536649811f8f7f5f8cb291eb185d9174968afbc05b7c8416bd",
    ),
}

Opener = Callable[[str], object]


def platform_key(system: str | None = None, machine: str | None = None) -> str:
    """This machine's pin key, such as `linux_amd64`; an unpinned machine is refused."""
    system = (system or _platform.system()).lower()
    machine = (machine or _platform.machine()).lower()
    machine = {"x86_64": "amd64", "amd64": "amd64", "arm64": "arm64"}.get(machine, machine)
    key = f"{system}_{machine}"
    if key not in PINS:
        raise CollectorError(f"no pinned Collector for {key}; pinned: {', '.join(sorted(PINS))}")
    return key


def asset_url(key: str, pins: dict[str, Pin] = PINS) -> str:
    return f"{RELEASE}/v{VERSION}/{pins[key].asset}"


def binary_path(key: str, cache: Path = CACHE, pins: dict[str, Pin] = PINS) -> Path:
    return Path(cache) / VERSION / key / pins[key].binary_name


def sha256_file(path: Path | str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


def verify_file(path: Path | str, want: str, what: str) -> None:
    got = sha256_file(path)
    if got != want:
        raise ChecksumMismatch(
            f"{what} SHA-256 is {got}, pinned {want}: {path}. Refusing to use it. "
            "If you trust the new file, change the pin in lab/run_record/otel_collector.py in a reviewed change."
        )


def _open(url: str):  # pragma: no cover - the one real network call; tests pass an opener
    return urllib.request.urlopen(url, timeout=120)


def fetch(key: str, cache: Path = CACHE, pins: dict[str, Pin] = PINS, opener: Opener = _open) -> Path:
    """Return the verified binary, downloading and extracting it first when it is not cached."""
    pin = pins[key]
    target = binary_path(key, cache, pins)
    if target.is_file() and sha256_file(target) == pin.binary_sha256:
        return target
    url = asset_url(key, pins)
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as work:
        archive = Path(work) / pin.asset
        try:
            with opener(url) as response, open(archive, "wb") as out:
                shutil.copyfileobj(response, out, CHUNK)
        except OSError as e:
            raise CollectorError(f"could not download {url}: {e}") from e
        verify_file(archive, pin.archive_sha256, f"the archive {pin.asset}")
        staged = Path(work) / pin.binary_name
        try:
            with tarfile.open(archive, "r:gz") as tar:
                member = next((m for m in tar.getmembers() if m.name == pin.binary_name), None)
                if member is None:
                    raise CollectorError(f"{pin.asset} holds no {pin.binary_name}")
                source = tar.extractfile(member) if member.isreg() else None
                if source is None:
                    raise CollectorError(f"{pin.binary_name} in {pin.asset} is not a plain file")
                with source, open(staged, "wb") as out:
                    shutil.copyfileobj(source, out, CHUNK)
        except (tarfile.TarError, EOFError) as e:
            raise CollectorError(f"{pin.asset} could not be read as a tar.gz: {e}") from e
        verify_file(staged, pin.binary_sha256, f"the binary {pin.binary_name} from {pin.asset}")
        os.chmod(staged, 0o755)
        os.replace(staged, target)
    return target


def verified_binary(key: str | None = None, cache: Path = CACHE, pins: dict[str, Pin] = PINS) -> Path:
    """The cached binary, after checking it against the pin. Never downloads."""
    key = key or platform_key()
    path = binary_path(key, cache, pins)
    if not path.is_file():
        raise CollectorError(f"the pinned Collector is not fetched: python lab/run_record/otel_collector.py fetch ({path})")
    try:
        verify_file(path, pins[key].binary_sha256, f"the binary {pins[key].binary_name}")
    except ChecksumMismatch as e:
        raise ChecksumMismatch(f"{e} Delete it and run: python lab/run_record/otel_collector.py fetch") from e
    return path


def _attrs(items: list) -> list:
    return sorted(json.dumps(a, sort_keys=True) for a in items or [])


def signature(docs: list[dict]) -> Counter:
    """What a set of OTLP JSON documents says, without how it is grouped or ordered."""
    out: Counter = Counter()
    for doc in docs:
        if "resourceSpans" in doc:
            kind, outer, inner, items = "span", "resourceSpans", "scopeSpans", "spans"
        elif "resourceLogs" in doc:
            kind, outer, inner, items = "log", "resourceLogs", "scopeLogs", "logRecords"
        else:
            raise CollectorError(f"not a traces or logs document: {sorted(doc)}")
        for resource in doc[outer]:
            res = _attrs(resource.get("resource", {}).get("attributes"))
            for scope in resource[inner]:
                head = (json.dumps(res), json.dumps(scope.get("scope", {}), sort_keys=True))
                for item in scope[items]:
                    body = dict(item)
                    body["attributes"] = _attrs(item.get("attributes"))
                    if body.get("body") == {}:
                        del body["body"]  # the Collector adds an empty body to a log record that has none
                    out[(kind, head, json.dumps(body, sort_keys=True))] += 1
    return out


def _q(path: Path) -> str:
    return json.dumps(Path(path).as_posix())


def collector_config(files: list[Path], out: Path) -> str:
    """A Collector config that reads `files` with `otlpjsonfile` and writes everything to `out`."""
    if not files:
        raise CollectorError("no files to read back")
    include = "\n".join(f"        - {_q(f)}" for f in files)
    return f"""receivers:
  otlpjsonfile:
    include:
{include}
    start_at: beginning
    include_file_name: false
exporters:
  file:
    path: {_q(out)}
    flush_interval: 100ms
service:
  telemetry:
    metrics:
      level: none
    logs:
      level: error
  pipelines:
    traces:
      receivers: [otlpjsonfile]
      exporters: [file]
    logs:
      receivers: [otlpjsonfile]
      exporters: [file]
"""


def _read_docs(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    docs = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            docs.append(json.loads(line))
        except ValueError:
            break  # a half-written last line; the next poll reads it whole
    return docs


def readback(binary: Path, files: list[Path], work: Path, timeout: float = 60) -> None:
    """Run the Collector over `files` and raise ReadbackMismatch unless it reads back what they say."""
    files = [Path(f) for f in files]
    want = signature([json.loads(line) for f in files for line in f.read_text(encoding="utf-8").splitlines() if line.strip()])
    out = Path(work) / "readback-out.jsonl"
    out.unlink(missing_ok=True)
    config = Path(work) / "readback-config.yaml"
    config.write_text(collector_config(files, out), encoding="utf-8")
    log = Path(work) / "readback-collector.log"
    with open(log, "wb") as logfile:
        proc = subprocess.Popen([str(binary), "--config", str(config)], stdout=logfile, stderr=subprocess.STDOUT)
        try:
            deadline = time.monotonic() + timeout
            got: Counter = Counter()
            while time.monotonic() < deadline:
                if proc.poll() is not None:
                    break
                got = signature(_read_docs(out))
                if got == want:
                    time.sleep(0.5)  # a late extra entry would show as a difference
                    got = signature(_read_docs(out))
                    break
                time.sleep(0.2)
            else:
                got = signature(_read_docs(out))
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(10)
                except subprocess.TimeoutExpired:
                    proc.kill()
    if got != want:
        raise ReadbackMismatch(
            f"the Collector read back {sum(got.values())} entries, the files hold {sum(want.values())}, "
            f"or their contents differ; see {log} and {out}"
        )


def main(argv: list[str], platform: str | None = None, pins: dict[str, Pin] = PINS, opener: Opener = _open) -> int:
    parser = argparse.ArgumentParser(prog="otel_collector.py", add_help=False)
    parser.error = lambda message: (_ for _ in ()).throw(SystemExit(message))  # type: ignore[method-assign]
    sub = parser.add_subparsers(dest="command")
    fetch_p = sub.add_parser("fetch", add_help=False)
    fetch_p.add_argument("--cache", default=str(CACHE))
    read_p = sub.add_parser("readback", add_help=False)
    read_p.add_argument("files", nargs="+")
    try:
        ns = parser.parse_args(argv)
    except SystemExit:
        ns = None
    if ns is None or ns.command is None:
        print("usage: otel_collector.py fetch [--cache DIR] | readback FILE [FILE ...]", file=sys.stderr)
        return 2
    try:
        key = platform or platform_key()
        if ns.command == "fetch":
            print(fetch(key, Path(ns.cache), pins, opener))
            return 0
        binary = verified_binary(key, CACHE, pins)
        with tempfile.TemporaryDirectory() as work:
            readback(binary, [Path(f) for f in ns.files], Path(work))
        print(f"the pinned Collector {VERSION} read back {len(ns.files)} file(s) unchanged")
        return 0
    except CollectorError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
