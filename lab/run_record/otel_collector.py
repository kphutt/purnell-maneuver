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
USAGE = "usage: otel_collector.py fetch | readback FILE [FILE ...]"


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


def platform_key(system: str | None = None, machine: str | None = None) -> str:
    """This machine's pin key, such as `linux_amd64`; an unpinned machine is refused."""
    machine = (machine or _platform.machine()).lower()
    key = f"{(system or _platform.system()).lower()}_{'amd64' if machine == 'x86_64' else machine}"
    if key not in PINS:
        raise CollectorError(f"no pinned Collector for {key}; pinned: {', '.join(sorted(PINS))}")
    return key


def asset_url(key: str, pins: dict[str, Pin] = PINS) -> str:
    return f"{RELEASE}/v{VERSION}/{pins[key].asset}"


def binary_path(key: str, cache: Path = CACHE, pins: dict[str, Pin] = PINS) -> Path:
    return Path(cache) / VERSION / key / pins[key].binary_name


def sha256_file(path: Path | str) -> str:
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def verify_file(path: Path | str, want: str, what: str) -> None:
    got = sha256_file(path)
    if got != want:
        raise ChecksumMismatch(
            f"{what} SHA-256 is {got}, pinned {want}: {path}. Refusing to use it. "
            "If you trust the new file, change the pin in lab/run_record/otel_collector.py in a reviewed change."
        )


def _open(url: str):
    return urllib.request.urlopen(url, timeout=120)


def _download(url: str, archive: Path, opener: Callable[[str], object]) -> None:
    try:
        with opener(url) as response, open(archive, "wb") as out:
            shutil.copyfileobj(response, out)
    except OSError as e:
        raise CollectorError(f"could not download {url}: {e}") from e


def _extract(archive: Path, pin: Pin, staged: Path) -> None:
    """Write the one pinned member of the archive to `staged`; nothing else is read out."""
    try:
        with tarfile.open(archive, "r:gz") as tar:
            member = next((m for m in tar.getmembers() if m.name == pin.binary_name), None)
            if member is None:
                raise CollectorError(f"{pin.asset} holds no {pin.binary_name}")
            source = tar.extractfile(member) if member.isreg() else None
            if source is None:
                raise CollectorError(f"{pin.binary_name} in {pin.asset} is not a plain file")
            with source, open(staged, "wb") as out:
                shutil.copyfileobj(source, out)
    except (tarfile.TarError, EOFError) as e:
        raise CollectorError(f"{pin.asset} could not be read as a tar.gz: {e}") from e


def fetch(key: str, cache: Path = CACHE, pins: dict[str, Pin] = PINS, opener: Callable[[str], object] = _open) -> Path:
    """Return the verified binary, downloading and extracting it first when it is not cached."""
    pin = pins[key]
    target = binary_path(key, cache, pins)
    if target.is_file() and sha256_file(target) == pin.binary_sha256:
        return target
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as work:
        archive, staged = Path(work) / pin.asset, Path(work) / pin.binary_name
        _download(asset_url(key, pins), archive, opener)
        verify_file(archive, pin.archive_sha256, f"the archive {pin.asset}")
        _extract(archive, pin, staged)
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


def _attrs(items: list | None) -> list:
    return sorted(json.dumps(a, sort_keys=True) for a in items or [])


def signature(docs: list[dict]) -> Counter:
    """What a set of OTLP JSON documents says, without how it is grouped or ordered."""
    try:
        return _signature(docs)
    except (KeyError, TypeError, AttributeError) as e:
        raise CollectorError(f"not an OTLP JSON traces or logs document: {e!r}") from e


def _signature(docs: list[dict]) -> Counter:
    out: Counter = Counter()
    for doc in docs:
        if "resourceSpans" in doc:
            kind, outer, inner, items = "span", "resourceSpans", "scopeSpans", "spans"
        elif "resourceLogs" in doc:
            kind, outer, inner, items = "log", "resourceLogs", "scopeLogs", "logRecords"
        else:
            raise CollectorError(f"not a traces or logs document: {sorted(doc)}")
        for resource in doc[outer]:
            res = json.dumps(_attrs(resource.get("resource", {}).get("attributes")))
            for scope in resource[inner]:
                head = (res, json.dumps(scope.get("scope", {}), sort_keys=True))
                for item in scope[items]:
                    body = {**item, "attributes": _attrs(item.get("attributes"))}
                    for empty in ("body", "status"):
                        if body.get(empty) == {}:
                            del body[empty]  # the Collector adds an empty one to a record that has none
                    out[(kind, head, json.dumps(body, sort_keys=True))] += 1
    return out


def _q(path: Path) -> str:
    return json.dumps(Path(path).as_posix())


def collector_config(files: list[Path], out: Path) -> str:
    """A Collector config that reads `files` with `otlpjsonfile` and writes everything to `out`."""
    if not files:
        raise CollectorError("no files to read back")
    include = "\n".join(f"      - {_q(f)}" for f in files)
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


def _lines(text: str) -> list[str]:
    """The non-blank lines of a JSON Lines text. Only a newline ends a line: str.splitlines also
    breaks at U+2028, U+2029 and U+0085, which the Collector writes raw inside JSON strings."""
    return [line for line in text.split("\n") if line.strip()]


def _read_docs(path: Path) -> list[dict]:
    """The whole lines of a file the Collector is still writing; a half-written last line waits."""
    if not path.is_file():
        return []
    docs = []
    for line in _lines(path.read_text(encoding="utf-8")):
        try:
            docs.append(json.loads(line))
        except ValueError:
            return docs
    return docs


def _load(files: list[Path]) -> list[dict]:
    """Every line of the input files as a document; a bad file or line is named."""
    docs = []
    for f in files:
        try:
            lines = _lines(Path(f).read_text(encoding="utf-8"))
        except UnicodeDecodeError as e:
            raise CollectorError(f"{f} is not UTF-8 text") from e
        for number, line in enumerate(lines, 1):
            try:
                doc = json.loads(line)
            except ValueError as e:
                raise CollectorError(f"{f} line {number} is not valid JSON") from e
            if not isinstance(doc, dict):
                raise CollectorError(f"{f} line {number} is not a JSON object")
            docs.append(doc)
    return docs


FINGERPRINT = 1000  # bytes of a file the receiver compares to tell whether it has seen the file
GLOB_CHARACTERS = "*?[{}"


def _check_names(files: list[Path]) -> None:
    for f in files:
        if any(c in str(f) for c in GLOB_CHARACTERS):
            raise CollectorError(f"{f} holds a glob character ({' '.join(GLOB_CHARACTERS)}), which the receiver reads as a pattern")


def _check_receivable(files: list[Path]) -> None:
    """Refuse two files the receiver would take for one: it skips a file whose first 1000 bytes equal another's."""
    heads = [(f, Path(f).read_bytes()[:FINGERPRINT]) for f in files]
    for i, (a, head_a) in enumerate(heads):
        for b, head_b in heads[i + 1:]:
            if head_a and head_a == head_b:
                raise CollectorError(f"{a} and {b} start with the same bytes, so the receiver would read only one of them")


def _look(out: Path, log: Path) -> Counter:
    """What the Collector has written so far; an output in a shape we do not know names its files."""
    try:
        return signature(_read_docs(out))
    except CollectorError as e:
        raise CollectorError(f"{e}; see {log} and {out}") from e


def readback(command: list[str], files: list[Path], work: Path, timeout: float = 60, poll: float = 0.2) -> None:
    """Run the Collector over `files` and raise ReadbackMismatch unless it reads back what they say.

    `command` is the Collector's command line before `--config`; `work` is an empty folder.
    """
    _check_names(files)
    want = signature(_load(files))
    if not want:
        raise CollectorError(f"no spans or log records to read back in {', '.join(str(f) for f in files)}")
    _check_receivable(files)
    out, config, log = work / "out.jsonl", work / "config.yaml", work / "collector.log"
    config.write_text(collector_config(files, out), encoding="utf-8")
    with open(log, "wb") as logfile:
        try:
            proc = subprocess.Popen([*command, "--config", str(config)], stdout=logfile, stderr=subprocess.STDOUT)
        except BaseException:
            logfile.close()
            log.unlink()  # the Collector never started: no log, so `main` removes the folder
            raise
        deadline = time.monotonic() + timeout
        try:
            while proc.poll() is None and time.monotonic() < deadline and _look(out, log) != want:
                time.sleep(poll)
        finally:
            proc.kill()
            proc.wait()
    got = _look(out, log)
    if got != want:
        raise ReadbackMismatch(
            f"the Collector read back {sum(got.values())} entries, the files hold {sum(want.values())}, "
            f"or their contents differ; see {log} and {out}"
        )


def main(
    argv: list[str],
    platform: str | None = None,
    pins: dict[str, Pin] = PINS,
    opener: Callable[[str], object] = _open,
    cache: Path = CACHE,
) -> int:
    command, files = argv[:1], argv[1:]
    if command not in (["fetch"], ["readback"]) or (command == ["fetch"]) == bool(files):
        print(USAGE, file=sys.stderr)
        return 2
    try:
        key = platform or platform_key()
        if command == ["fetch"]:
            print(fetch(key, cache, pins, opener))
            return 0
        binary = verified_binary(key, cache, pins)
        work = Path(tempfile.mkdtemp(prefix="otel-readback-"))
        try:
            readback([str(binary)], [Path(f) for f in files], work)
        except BaseException:
            if not (work / "collector.log").exists():
                shutil.rmtree(work, ignore_errors=True)  # refused before the Collector started
            raise
        shutil.rmtree(work)
        print(f"the pinned Collector {VERSION} read back {len(files)} file(s) unchanged")
        return 0
    except (CollectorError, OSError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
