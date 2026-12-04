"""Tests for the pinned OTel Collector: its pin, its fetch, and the read-back check.

    python -m unittest discover -s lab/run_record

Most tests are offline: they build a small tar.gz in memory, pin it, and fetch it through a
stand-in downloader. The last class runs the real pinned Collector and skips itself when it
has not been fetched (`python lab/run_record/otel_collector.py fetch`).
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import re
import shutil
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "agent"))
import otel_collector as oc  # noqa: E402

RUN_ID = "4bf92f3577b34da6a3ce929d0e0e4736"
EXAMPLE = HERE / "example" / RUN_ID
DESIGN_DOC = ROOT / "docs" / "design" / "run-record-format.md"
BINARY = b"pretend collector"


def make_archive(members: list[tuple[str, bytes, bytes | None]]) -> bytes:
    """A tar.gz of (name, data, type) members. A type of b"2" makes the member a symlink."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name, data, kind in members:
            info = tarfile.TarInfo(name)
            if kind == tarfile.SYMTYPE:
                info.type = tarfile.SYMTYPE
                info.linkname = "elsewhere"
                tar.addfile(info)
            else:
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def pin_for(archive: bytes, binary: bytes = BINARY, name: str = "otelcol-contrib") -> oc.Pin:
    return oc.Pin(asset="fake.tar.gz", archive_sha256=sha(archive), binary_name=name, binary_sha256=sha(binary))


class Opener:
    """A stand-in downloader that serves one body and records the URLs asked for."""

    def __init__(self, body: bytes) -> None:
        self.body = body
        self.urls: list[str] = []

    def __call__(self, url: str) -> io.BytesIO:
        self.urls.append(url)
        return io.BytesIO(self.body)


class Tmp(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)


class PinTable(unittest.TestCase):
    def test_the_version_is_one_exact_release(self) -> None:
        self.assertRegex(oc.VERSION, r"^\d+\.\d+\.\d+$")

    def test_every_platform_has_a_full_pin(self) -> None:
        self.assertEqual(sorted(oc.PINS), ["darwin_arm64", "linux_amd64", "windows_amd64"])
        for key, pin in oc.PINS.items():
            self.assertEqual(pin.asset, f"otelcol-contrib_{oc.VERSION}_{key}.tar.gz")
            self.assertRegex(pin.archive_sha256, r"^[0-9a-f]{64}$")
            self.assertRegex(pin.binary_sha256, r"^[0-9a-f]{64}$")
            self.assertNotEqual(pin.archive_sha256, pin.binary_sha256)
        self.assertEqual(oc.PINS["windows_amd64"].binary_name, "otelcol-contrib.exe")
        self.assertEqual(oc.PINS["linux_amd64"].binary_name, "otelcol-contrib")
        self.assertEqual(oc.PINS["darwin_arm64"].binary_name, "otelcol-contrib")

    def test_the_url_is_the_projects_own_release(self) -> None:
        url = oc.asset_url("linux_amd64")
        self.assertEqual(
            url,
            "https://github.com/open-telemetry/opentelemetry-collector-releases/releases/download/"
            f"v{oc.VERSION}/otelcol-contrib_{oc.VERSION}_linux_amd64.tar.gz",
        )

    def test_platform_names(self) -> None:
        self.assertEqual(oc.platform_key("Linux", "x86_64"), "linux_amd64")
        self.assertEqual(oc.platform_key("Linux", "AMD64"), "linux_amd64")
        self.assertEqual(oc.platform_key("Windows", "AMD64"), "windows_amd64")
        self.assertEqual(oc.platform_key("Darwin", "arm64"), "darwin_arm64")

    def test_an_unpinned_platform_is_refused_by_name(self) -> None:
        with self.assertRaises(oc.CollectorError) as ctx:
            oc.platform_key("Linux", "aarch64")
        self.assertIn("linux_aarch64", str(ctx.exception))
        self.assertIn("darwin_arm64", str(ctx.exception))


class Hashing(Tmp):
    def test_sha256_file(self) -> None:
        path = self.tmp / "f"
        path.write_bytes(b"abc" * 100000)
        self.assertEqual(oc.sha256_file(path), sha(b"abc" * 100000))

    def test_verify_file_passes_on_a_match(self) -> None:
        path = self.tmp / "f"
        path.write_bytes(b"x")
        oc.verify_file(path, sha(b"x"), "thing")

    def test_verify_file_names_both_hashes_on_a_mismatch(self) -> None:
        path = self.tmp / "f"
        path.write_bytes(b"x")
        with self.assertRaises(oc.ChecksumMismatch) as ctx:
            oc.verify_file(path, sha(b"y"), "the archive")
        text = str(ctx.exception)
        self.assertIn("the archive", text)
        self.assertIn(sha(b"x"), text)
        self.assertIn(sha(b"y"), text)
        self.assertIn("SHA-256", text)
        self.assertIn(str(path), text)


class Fetch(Tmp):
    def archive(self, **kw) -> bytes:
        return make_archive([("LICENSE", b"license", None), ("otelcol-contrib", kw.get("binary", BINARY), None)])

    def fetch(self, archive: bytes, pin: oc.Pin, opener: Opener | None = None) -> Path:
        opener = opener or Opener(archive)
        return oc.fetch("linux_amd64", self.tmp / "cache", pins={"linux_amd64": pin}, opener=opener)

    def test_a_good_archive_is_extracted_and_returned(self) -> None:
        archive = self.archive()
        opener = Opener(archive)
        path = self.fetch(archive, pin_for(archive), opener)
        self.assertEqual(path.read_bytes(), BINARY)
        self.assertEqual(path, oc.binary_path("linux_amd64", self.tmp / "cache", {"linux_amd64": pin_for(archive)}))
        self.assertEqual(opener.urls, [oc.asset_url("linux_amd64", {"linux_amd64": pin_for(archive)})])

    @unittest.skipIf(sys.platform == "win32", "Windows has no execute bit")
    def test_the_extracted_binary_is_executable(self) -> None:
        archive = self.archive()
        path = self.fetch(archive, pin_for(archive))
        self.assertTrue(path.stat().st_mode & 0o100)

    def test_a_wrong_archive_checksum_fails_and_leaves_nothing(self) -> None:
        archive = self.archive()
        pin = pin_for(archive)
        bad = oc.Pin(pin.asset, "0" * 64, pin.binary_name, pin.binary_sha256)
        with self.assertRaises(oc.ChecksumMismatch) as ctx:
            self.fetch(archive, bad)
        text = str(ctx.exception)
        self.assertIn("archive", text)
        self.assertIn(sha(archive), text)
        self.assertIn("0" * 64, text)
        cache = self.tmp / "cache"
        self.assertEqual([p for p in cache.rglob("*") if p.is_file()] if cache.exists() else [], [])

    def test_an_archive_that_hashes_right_but_holds_another_binary_fails(self) -> None:
        archive = self.archive(binary=b"tampered")
        pin = oc.Pin("fake.tar.gz", sha(archive), "otelcol-contrib", sha(BINARY))
        with self.assertRaises(oc.ChecksumMismatch) as ctx:
            self.fetch(archive, pin)
        self.assertIn("binary", str(ctx.exception))
        cache = self.tmp / "cache"
        self.assertEqual([p for p in cache.rglob("*") if p.is_file()] if cache.exists() else [], [])

    def test_an_archive_without_the_binary_fails_clearly(self) -> None:
        archive = make_archive([("LICENSE", b"x", None)])
        with self.assertRaises(oc.CollectorError) as ctx:
            self.fetch(archive, pin_for(archive))
        self.assertIn("otelcol-contrib", str(ctx.exception))

    def test_only_the_named_member_is_extracted(self) -> None:
        archive = make_archive([
            ("../evil", b"evil", None),
            ("sub/otelcol-contrib", b"decoy", None),
            ("otelcol-contrib", BINARY, None),
        ])
        self.fetch(archive, pin_for(archive))
        files = sorted(p.relative_to(self.tmp).as_posix() for p in self.tmp.rglob("*") if p.is_file())
        self.assertEqual(files, [f"cache/{oc.VERSION}/linux_amd64/otelcol-contrib"])

    def test_a_link_in_place_of_the_binary_is_refused(self) -> None:
        archive = make_archive([("otelcol-contrib", b"", tarfile.SYMTYPE)])
        with self.assertRaises(oc.CollectorError) as ctx:
            self.fetch(archive, pin_for(archive))
        self.assertIn("not a plain file", str(ctx.exception))

    def test_a_download_failure_is_a_clear_error(self) -> None:
        def broken(url: str):
            raise OSError("no route")

        with self.assertRaises(oc.CollectorError) as ctx:
            oc.fetch("linux_amd64", self.tmp / "cache", opener=broken)
        self.assertIn(oc.asset_url("linux_amd64"), str(ctx.exception))
        self.assertIn("no route", str(ctx.exception))

    def test_a_second_fetch_downloads_nothing(self) -> None:
        archive = self.archive()
        pin = pin_for(archive)
        self.fetch(archive, pin)
        again = Opener(archive)
        path = self.fetch(archive, pin, again)
        self.assertEqual(again.urls, [])
        self.assertEqual(path.read_bytes(), BINARY)

    def test_a_cached_binary_that_changed_is_fetched_again(self) -> None:
        archive = self.archive()
        pin = pin_for(archive)
        path = self.fetch(archive, pin)
        path.write_bytes(b"changed")
        again = Opener(archive)
        self.fetch(archive, pin, again)
        self.assertEqual(len(again.urls), 1)
        self.assertEqual(path.read_bytes(), BINARY)


class Use(Tmp):
    def cached(self) -> tuple[Path, dict]:
        archive = make_archive([("otelcol-contrib", BINARY, None)])
        pins = {"linux_amd64": pin_for(archive)}
        oc.fetch("linux_amd64", self.tmp / "cache", pins=pins, opener=Opener(archive))
        return self.tmp / "cache", pins

    def test_a_verified_binary_is_returned(self) -> None:
        cache, pins = self.cached()
        path = oc.verified_binary("linux_amd64", cache, pins)
        self.assertEqual(path.read_bytes(), BINARY)

    def test_a_changed_binary_is_refused_at_use(self) -> None:
        cache, pins = self.cached()
        oc.binary_path("linux_amd64", cache, pins).write_bytes(b"swapped")
        with self.assertRaises(oc.ChecksumMismatch) as ctx:
            oc.verified_binary("linux_amd64", cache, pins)
        self.assertIn("binary", str(ctx.exception))
        self.assertIn("fetch", str(ctx.exception))

    def test_a_missing_binary_says_to_fetch_it(self) -> None:
        with self.assertRaises(oc.CollectorError) as ctx:
            oc.verified_binary("linux_amd64", self.tmp / "cache", {"linux_amd64": pin_for(b"x")})
        self.assertIn("otel_collector.py fetch", str(ctx.exception))


class Cli(Tmp):
    def run_cli(self, argv: list[str], **kw) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = oc.main(argv, **kw)
        return code, out.getvalue(), err.getvalue()

    def test_fetch_prints_the_path_and_exits_0(self) -> None:
        archive = make_archive([("otelcol-contrib", BINARY, None)])
        pins = {"linux_amd64": pin_for(archive)}
        code, out, err = self.run_cli(
            ["fetch", "--cache", str(self.tmp / "c")], platform="linux_amd64", pins=pins, opener=Opener(archive)
        )
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(out.strip(), str(self.tmp / "c" / oc.VERSION / "linux_amd64" / "otelcol-contrib"))

    def test_fetch_exits_1_and_says_why_on_a_wrong_checksum(self) -> None:
        archive = make_archive([("otelcol-contrib", BINARY, None)])
        pin = pin_for(archive)
        bad = oc.Pin(pin.asset, "f" * 64, pin.binary_name, pin.binary_sha256)
        code, out, err = self.run_cli(
            ["fetch", "--cache", str(self.tmp / "c")], platform="linux_amd64", pins={"linux_amd64": bad}, opener=Opener(archive)
        )
        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertIn("SHA-256", err)
        self.assertIn("f" * 64, err)

    def test_a_usage_error_exits_2(self) -> None:
        code, _, err = self.run_cli([])
        self.assertEqual(code, 2)
        self.assertIn("usage", err)
        code, _, _ = self.run_cli(["nonsense"])
        self.assertEqual(code, 2)


def span_doc(span_id: str = "00f067aa0ba902b7", name: str = "GET", value: object = "403") -> dict:
    return {"resourceSpans": [{
        "resource": {"attributes": [{"key": "purnell.run.id", "value": {"stringValue": RUN_ID}},
                                    {"key": "service.name", "value": {"stringValue": "gate"}}]},
        "scopeSpans": [{"scope": {"name": "gate"}, "spans": [{
            "traceId": RUN_ID, "spanId": span_id, "name": name, "kind": 2,
            "startTimeUnixNano": "1", "endTimeUnixNano": "2",
            "attributes": [{"key": "a", "value": {"intValue": value}}, {"key": "b", "value": {"stringValue": "x"}}],
        }]}],
    }]}


def log_doc(event: str = "purnell.decision") -> dict:
    return {"resourceLogs": [{
        "resource": {"attributes": [{"key": "service.name", "value": {"stringValue": "gate"}}]},
        "scopeLogs": [{"scope": {"name": "gate"}, "logRecords": [{
            "timeUnixNano": "5", "eventName": event, "severityNumber": 9, "traceId": RUN_ID,
            "spanId": "00f067aa0ba902b7",
            "attributes": [{"key": "k", "value": {"stringValue": "v"}}],
        }]}],
    }]}


class Signatures(unittest.TestCase):
    def test_a_span_and_a_log_each_make_one_entry(self) -> None:
        sig = oc.signature([span_doc(), log_doc()])
        self.assertEqual(len(sig), 2)
        kinds = sorted(k for k, *_ in sig)
        self.assertEqual(kinds, ["log", "span"])

    def test_key_order_and_document_grouping_do_not_matter(self) -> None:
        a = span_doc()
        b = json.loads(json.dumps(a))
        b["resourceSpans"][0]["resource"]["attributes"].reverse()
        b["resourceSpans"][0]["scopeSpans"][0]["spans"][0]["attributes"].reverse()
        self.assertEqual(oc.signature([a, log_doc()]), oc.signature([log_doc(), b]))

    def test_one_document_with_two_spans_equals_two_documents(self) -> None:
        one, two = span_doc("00f067aa0ba902b7"), span_doc("00f067aa0ba902b8")
        merged = json.loads(json.dumps(one))
        merged["resourceSpans"][0]["scopeSpans"][0]["spans"].append(
            two["resourceSpans"][0]["scopeSpans"][0]["spans"][0])
        self.assertEqual(oc.signature([merged]), oc.signature([one, two]))

    def test_a_different_value_name_or_id_changes_it(self) -> None:
        base = oc.signature([span_doc()])
        self.assertNotEqual(base, oc.signature([span_doc(value="404")]))
        self.assertNotEqual(base, oc.signature([span_doc(name="POST")]))
        self.assertNotEqual(base, oc.signature([span_doc(span_id="00f067aa0ba902b8")]))
        self.assertNotEqual(oc.signature([log_doc()]), oc.signature([log_doc("other")]))

    def test_the_empty_body_the_collector_adds_to_a_log_is_ignored(self) -> None:
        with_body = log_doc()
        with_body["resourceLogs"][0]["scopeLogs"][0]["logRecords"][0]["body"] = {}
        self.assertEqual(oc.signature([log_doc()]), oc.signature([with_body]))
        with_body["resourceLogs"][0]["scopeLogs"][0]["logRecords"][0]["body"] = {"stringValue": "x"}
        self.assertNotEqual(oc.signature([log_doc()]), oc.signature([with_body]))

    def test_the_same_entry_twice_counts_twice(self) -> None:
        self.assertEqual(sum(oc.signature([span_doc(), span_doc()]).values()), 2)
        self.assertNotEqual(oc.signature([span_doc(), span_doc()]), oc.signature([span_doc()]))

    def test_resource_and_scope_are_part_of_it(self) -> None:
        other = span_doc()
        other["resourceSpans"][0]["scopeSpans"][0]["scope"]["name"] = "elsewhere"
        self.assertNotEqual(oc.signature([span_doc()]), oc.signature([other]))
        other = span_doc()
        other["resourceSpans"][0]["resource"]["attributes"][1]["value"] = {"stringValue": "runner"}
        self.assertNotEqual(oc.signature([span_doc()]), oc.signature([other]))

    def test_an_unknown_document_is_an_error(self) -> None:
        with self.assertRaises(oc.CollectorError):
            oc.signature([{"resourceMetrics": []}])


class Config(unittest.TestCase):
    def test_the_config_reads_the_files_from_the_start_and_writes_one_output(self) -> None:
        text = oc.collector_config([Path("/a/traces.jsonl"), Path("/b/logs.jsonl")], Path("/o/out.jsonl"))
        self.assertIn("otlpjsonfile:", text)
        self.assertIn("start_at: beginning", text)
        self.assertIn('"/a/traces.jsonl"', text)
        self.assertIn('"/b/logs.jsonl"', text)
        self.assertIn('path: "/o/out.jsonl"', text)
        self.assertIn("include_file_name: false", text)  # the receiver would add an attribute to every entry
        self.assertIn("traces:", text)
        self.assertIn("logs:", text)
        self.assertIn("level: none", text)  # no port opened for the Collector's own metrics

    def test_windows_paths_use_forward_slashes(self) -> None:
        text = oc.collector_config([Path("C:/x/traces.jsonl")], Path("C:/o/out.jsonl"))
        self.assertNotIn("\\", text)

    def test_no_files_is_an_error(self) -> None:
        with self.assertRaises(oc.CollectorError):
            oc.collector_config([], Path("/o/out.jsonl"))


def doc_examples() -> list[dict]:
    """The JSON examples in the design doc that are OTLP documents."""
    blocks = re.findall(r"```json\n(.*?)\n```", DESIGN_DOC.read_text(encoding="utf-8"), re.S)
    return [json.loads(b) for b in blocks if b.startswith(('{"resourceSpans"', '{"resourceLogs"'))]


class Examples(unittest.TestCase):
    def test_the_design_doc_has_a_span_and_a_log_example(self) -> None:
        kinds = sorted(next(iter(d)) for d in doc_examples())
        self.assertEqual(kinds, ["resourceLogs", "resourceSpans"])


def pinned_binary() -> Path | None:
    try:
        return oc.verified_binary(oc.platform_key())
    except oc.CollectorError:
        return None


@unittest.skipIf(pinned_binary() is None, "the pinned Collector is not fetched: python lab/run_record/otel_collector.py fetch")
class RealCollector(Tmp):
    """The pinned Collector's `otlpjsonfile` receiver reads our files back unchanged."""

    def readback(self, docs: list[dict], name: str = "in.jsonl") -> None:
        path = self.tmp / name
        path.write_text("".join(json.dumps(d, separators=(",", ":")) + "\n" for d in docs), encoding="utf-8")
        oc.readback(pinned_binary(), [path], self.tmp, timeout=60)

    def test_the_design_docs_examples_read_back(self) -> None:
        self.readback(doc_examples())

    def test_every_file_of_the_hand_made_run_folder_reads_back(self) -> None:
        for name in ("traces.jsonl", "logs.jsonl"):
            docs = [json.loads(line) for line in (EXAMPLE / name).read_text(encoding="utf-8").splitlines()]
            self.assertTrue(docs)
            work = self.tmp / name.split(".")[0]
            work.mkdir()
            path = work / name
            shutil.copy(EXAMPLE / name, path)
            oc.readback(pinned_binary(), [path], work, timeout=60)

    def test_a_changed_file_is_caught(self) -> None:
        path = self.tmp / "in.jsonl"
        doc = span_doc()
        path.write_text(json.dumps(doc) + "\n", encoding="utf-8")
        real = oc.signature
        calls = []

        def wrong(docs):
            calls.append(1)
            return real(docs) if len(calls) == 1 else real([span_doc(value="999")])

        oc.signature = wrong
        try:
            with self.assertRaises(oc.ReadbackMismatch):
                oc.readback(pinned_binary(), [path], self.tmp, timeout=8)
        finally:
            oc.signature = real

    def test_the_agent_loops_spans_read_back(self) -> None:
        import test_agent_loop as tal  # noqa: PLC0415

        class Run(tal.Loop):
            def runTest(self) -> None:  # noqa: N802
                o = self.ollama([
                    tal.chat_reply("", [tal.tool_call(self.api.url + "/orders/4471")]),
                    tal.chat_reply("It has shipped."),
                ])
                self.run_loop(o)

        run = Run()
        run.setUp()
        try:
            run.runTest()
            self.assertGreaterEqual(len(run.spans()), 3)
            oc.readback(pinned_binary(), [run.traces], self.tmp, timeout=60)
        finally:
            run.doCleanups()


if __name__ == "__main__":
    unittest.main()
