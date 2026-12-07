"""Tests for the pinned OTel Collector: its pin, its fetch, and the read-back check.

    python -m unittest discover -s lab/run_record

Most tests are offline: they build a small tar.gz in memory, pin it, and fetch it through a
stand-in downloader. The last class runs the real pinned Collector and skips itself when it
has not been fetched (`python lab/run_record/otel_collector.py fetch`).
"""

from __future__ import annotations

import contextlib
import dataclasses
import hashlib
import inspect
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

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
        self.assertEqual(
            str(ctx.exception),
            "no pinned Collector for linux_aarch64; pinned: darwin_arm64, linux_amd64, windows_amd64",
        )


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
        self.assertEqual(
            str(ctx.exception),
            f"the archive SHA-256 is {sha(b'x')}, pinned {sha(b'y')}: {path}. Refusing to use it. "
            "If you trust the new file, change the pin in lab/run_record/otel_collector.py in a reviewed change.",
        )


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

    def test_the_extracted_binary_is_made_executable(self) -> None:
        archive = self.archive()
        with mock.patch("os.chmod") as chmod:
            self.fetch(archive, pin_for(archive))
        (path, mode), _ = chmod.call_args
        self.assertEqual((Path(path).name, mode), ("otelcol-contrib", 0o755))

    def test_a_wrong_archive_checksum_fails_and_leaves_nothing(self) -> None:
        archive = self.archive()
        pin = pin_for(archive)
        bad = oc.Pin(pin.asset, "0" * 64, pin.binary_name, pin.binary_sha256)
        with self.assertRaises(oc.ChecksumMismatch) as ctx:
            self.fetch(archive, bad)
        text = str(ctx.exception)
        self.assertTrue(text.startswith(f"the archive fake.tar.gz SHA-256 is {sha(archive)}, pinned {'0' * 64}: "), text)
        cache = self.tmp / "cache"
        self.assertEqual([p for p in cache.rglob("*") if p.is_file()] if cache.exists() else [], [])

    def test_an_archive_that_hashes_right_but_holds_another_binary_fails(self) -> None:
        archive = self.archive(binary=b"tampered")
        pin = oc.Pin("fake.tar.gz", sha(archive), "otelcol-contrib", sha(BINARY))
        with self.assertRaises(oc.ChecksumMismatch) as ctx:
            self.fetch(archive, pin)
        self.assertTrue(str(ctx.exception).startswith(
            f"the binary otelcol-contrib from fake.tar.gz SHA-256 is {sha(b'tampered')}, pinned {sha(BINARY)}: "))
        cache = self.tmp / "cache"
        self.assertEqual([p for p in cache.rglob("*") if p.is_file()] if cache.exists() else [], [])

    def test_an_archive_without_the_binary_fails_clearly(self) -> None:
        archive = make_archive([("LICENSE", b"x", None)])
        with self.assertRaises(oc.CollectorError) as ctx:
            self.fetch(archive, pin_for(archive))
        self.assertEqual(str(ctx.exception), "fake.tar.gz holds no otelcol-contrib")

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
        self.assertEqual(str(ctx.exception), "otelcol-contrib in fake.tar.gz is not a plain file")

    def test_bytes_that_are_not_a_tar_gz_are_refused(self) -> None:
        junk = b"not a tar"
        with self.assertRaises(oc.CollectorError) as ctx:
            self.fetch(junk, pin_for(junk))
        self.assertTrue(str(ctx.exception).startswith("fake.tar.gz could not be read as a tar.gz: "), str(ctx.exception))

    def test_a_download_failure_is_a_clear_error(self) -> None:
        def broken(url: str):
            raise OSError("no route")

        with self.assertRaises(oc.CollectorError) as ctx:
            oc.fetch("linux_amd64", self.tmp / "cache", opener=broken)
        self.assertEqual(str(ctx.exception), f"could not download {oc.asset_url('linux_amd64')}: no route")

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
        want = sha(BINARY)
        self.assertEqual(
            str(ctx.exception),
            f"the binary otelcol-contrib SHA-256 is {sha(b'swapped')}, pinned {want}: {oc.binary_path('linux_amd64', cache, pins)}. "
            "Refusing to use it. If you trust the new file, change the pin in lab/run_record/otel_collector.py in a reviewed change."
            " Delete it and run: python lab/run_record/otel_collector.py fetch",
        )

    def test_the_platform_defaults_to_this_machines(self) -> None:
        cache, pins = self.cached()
        with mock.patch.object(oc, "platform_key", return_value="linux_amd64"):
            self.assertEqual(oc.verified_binary(cache=cache, pins=pins), oc.binary_path("linux_amd64", cache, pins))

    def test_a_missing_binary_says_to_fetch_it(self) -> None:
        with self.assertRaises(oc.CollectorError) as ctx:
            oc.verified_binary("linux_amd64", self.tmp / "cache", {"linux_amd64": pin_for(b"x")})
        want = oc.binary_path("linux_amd64", self.tmp / "cache", {"linux_amd64": pin_for(b"x")})
        self.assertEqual(
            str(ctx.exception),
            f"the pinned Collector is not fetched: python lab/run_record/otel_collector.py fetch ({want})",
        )


class Script(unittest.TestCase):
    """The file run as a program, the way the lab and the notes name it."""
    integration = True

    def run_script(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, str(HERE / "otel_collector.py"), *args],
                              capture_output=True, text=True, timeout=60)

    def test_no_arguments_print_the_usage_and_exit_2(self) -> None:
        done = self.run_script()
        self.assertEqual((done.returncode, done.stdout, done.stderr), (2, "", oc.USAGE + chr(10)))

    def test_a_readback_of_a_missing_file_exits_1_with_an_error_line(self) -> None:
        done = self.run_script("readback", str(HERE / "no-such-file.jsonl"))
        self.assertEqual(done.returncode, 1)
        self.assertEqual(done.stdout, "")
        self.assertTrue(done.stderr.startswith("error: "), done.stderr)


class Cli(Tmp):
    def run_cli(self, argv: list[str], **kw) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = oc.main(argv, **kw)
        return code, out.getvalue(), err.getvalue()

    def fetch_kw(self, pin_changes: dict | None = None) -> dict:
        archive = make_archive([("otelcol-contrib", BINARY, None)])
        pin = pin_for(archive)
        if pin_changes:
            pin = oc.Pin(**{**pin.__dict__, **pin_changes})
        return dict(platform="linux_amd64", pins={"linux_amd64": pin}, opener=Opener(archive), cache=self.tmp / "c")

    def test_fetch_prints_the_path_and_exits_0(self) -> None:
        code, out, err = self.run_cli(["fetch"], **self.fetch_kw())
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(out, f"{self.tmp / 'c' / oc.VERSION / 'linux_amd64' / 'otelcol-contrib'}\n")

    def test_fetch_exits_1_and_says_why_on_a_wrong_checksum(self) -> None:
        kw = self.fetch_kw({"archive_sha256": "f" * 64})
        code, out, err = self.run_cli(["fetch"], **kw)
        self.assertEqual((code, out), (1, ""))
        self.assertTrue(err.startswith("error: the archive fake.tar.gz SHA-256 is "), err)
        self.assertIn(", pinned " + "f" * 64 + ": ", err)

    def test_the_platform_defaults_to_this_machines(self) -> None:
        kw = self.fetch_kw()
        kw["pins"] = {oc.platform_key(): kw["pins"]["linux_amd64"]}
        del kw["platform"]
        code, out, _ = self.run_cli(["fetch"], **kw)
        self.assertEqual(code, 0)
        self.assertIn(oc.platform_key(), out)

    def test_an_unpinned_machine_exits_1(self) -> None:
        with mock.patch.object(oc, "platform_key", side_effect=oc.CollectorError("nope")):
            code, out, err = self.run_cli(["fetch"])
        self.assertEqual((code, out, err), (1, "", "error: nope\n"))

    def test_usage_errors_exit_2_with_the_usage_line(self) -> None:
        for argv in ([], ["nonsense"], ["fetch", "x"], ["readback"], ["--cache", "x"]):
            with self.subTest(argv=argv):
                self.assertEqual(self.run_cli(argv), (2, "", oc.USAGE + "\n"))
        self.assertEqual(oc.USAGE, "usage: otel_collector.py fetch | readback FILE [FILE ...]")

    def test_readback_checks_the_binary_then_runs_it_on_every_file(self) -> None:
        kw = self.fetch_kw()
        self.run_cli(["fetch"], **kw)
        with mock.patch.object(oc, "readback") as rb:
            code, out, err = self.run_cli(["readback", "a.jsonl", "b.jsonl"], **kw)
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(out, f"the pinned Collector {oc.VERSION} read back 2 file(s) unchanged\n")
        (command, files, work), _ = rb.call_args
        self.assertEqual(command, [str(self.tmp / "c" / oc.VERSION / "linux_amd64" / "otelcol-contrib")])
        self.assertEqual(files, [Path("a.jsonl"), Path("b.jsonl")])
        self.assertIsInstance(work, Path)

    def test_the_work_folder_is_removed_after_a_pass_and_kept_after_a_failure(self) -> None:
        kw = self.fetch_kw()
        self.run_cli(["fetch"], **kw)
        with mock.patch.object(oc, "readback") as rb:
            self.run_cli(["readback", "a.jsonl"], **kw)
        passed = rb.call_args[0][2]
        self.assertFalse(passed.exists())
        def ran_then_differed(command, files, work):
            (work / "collector.log").write_text("log", encoding="utf-8")
            raise oc.ReadbackMismatch("differ")

        with mock.patch.object(oc, "readback", side_effect=ran_then_differed) as rb:
            self.run_cli(["readback", "a.jsonl"], **kw)
        failed = rb.call_args[0][2]
        try:
            self.assertTrue(failed.is_dir())
            self.assertTrue(failed.name.startswith("otel-readback-"))
        finally:
            shutil.rmtree(failed, ignore_errors=True)

    def test_a_refusal_before_the_collector_runs_leaves_no_work_folder(self) -> None:
        kw = self.fetch_kw()
        self.run_cli(["fetch"], **kw)
        for error in (oc.CollectorError("refused"), KeyboardInterrupt()):
            with (
                self.subTest(error=type(error).__name__),
                mock.patch.object(oc, "readback", side_effect=error) as rb,
                mock.patch("shutil.rmtree", wraps=shutil.rmtree) as rmtree,
            ):
                try:
                    self.run_cli(["readback", "a.jsonl"], **kw)
                except KeyboardInterrupt:
                    pass
            self.assertFalse(rb.call_args[0][2].exists())
            rmtree.assert_called_once_with(rb.call_args[0][2], ignore_errors=True)

    def test_a_failure_after_the_collector_ran_keeps_its_folder(self) -> None:
        kw = self.fetch_kw()
        self.run_cli(["fetch"], **kw)

        def ran_then_failed(command, files, work):
            (work / "collector.log").write_text("log", encoding="utf-8")
            raise oc.CollectorError("odd output")

        with mock.patch.object(oc, "readback", side_effect=ran_then_failed) as rb:
            code, _, err = self.run_cli(["readback", "a.jsonl"], **kw)
        work = rb.call_args[0][2]
        try:
            self.assertEqual((code, err), (1, "error: odd output" + chr(10)))
            self.assertTrue((work / "collector.log").is_file())
        finally:
            shutil.rmtree(work, ignore_errors=True)

    def test_a_collector_that_cannot_start_leaves_no_folder(self) -> None:
        kw = self.fetch_kw()
        self.run_cli(["fetch"], **kw)
        spans = self.tmp / "spans.jsonl"
        spans.write_text(json.dumps(span_doc()) + chr(10), encoding="utf-8")
        made = []
        real = tempfile.mkdtemp

        def spy(*args, **kwargs):
            made.append(Path(real(*args, **kwargs)))
            return made[-1]

        with mock.patch("tempfile.mkdtemp", spy), mock.patch("subprocess.Popen", side_effect=PermissionError("denied")):
            code, out, err = self.run_cli(["readback", str(spans)], **kw)
        self.assertEqual((code, out, err), (1, "", "error: denied" + chr(10)))
        self.assertEqual(len(made), 1)
        self.assertFalse(made[0].exists())

    def test_an_otlp_shape_error_exits_1_with_an_error_line(self) -> None:
        kw = self.fetch_kw()
        self.run_cli(["fetch"], **kw)
        shaped = self.tmp / "shape.jsonl"
        shaped.write_text(json.dumps({"resourceSpans": [{}]}) + chr(10), encoding="utf-8")
        code, out, err = self.run_cli(["readback", str(shaped)], **kw)
        self.assertEqual((code, out), (1, ""))
        self.assertTrue(err.startswith("error: not an OTLP JSON"), err)

    def test_readback_refuses_a_changed_binary(self) -> None:
        kw = self.fetch_kw()
        self.run_cli(["fetch"], **kw)
        oc.binary_path("linux_amd64", kw["cache"], kw["pins"]).write_bytes(b"swapped")
        with mock.patch.object(oc, "readback") as rb:
            code, _, err = self.run_cli(["readback", "a.jsonl"], **kw)
        self.assertEqual(code, 1)
        self.assertIn("SHA-256", err)
        rb.assert_not_called()

    def test_a_readback_mismatch_exits_1(self) -> None:
        kw = self.fetch_kw()
        self.run_cli(["fetch"], **kw)
        with mock.patch.object(oc, "readback", side_effect=oc.ReadbackMismatch("differ")):
            code, out, err = self.run_cli(["readback", "a.jsonl"], **kw)
        self.assertEqual((code, out, err), (1, "", "error: differ\n"))


def span_doc(span_id: str = "00f067aa0ba902b7", name: str = "GET", value: object = "403") -> dict:
    return {"resourceSpans": [{
        "resource": {"attributes": [{"key": "purnell.run.id", "value": {"stringValue": RUN_ID}},
                                    {"key": "service.name", "value": {"stringValue": "gate"}}]},
        "scopeSpans": [{"scope": {"name": "gate", "version": "1"}, "spans": [{
            "traceId": RUN_ID, "spanId": span_id, "name": name, "kind": 2,
            "startTimeUnixNano": "1", "endTimeUnixNano": "2",
            "attributes": [{"key": "a", "value": {"intValue": value}}, {"key": "b", "value": {"stringValue": "x"}}],
        }]}],
    }]}


def log_doc(event: str = "purnell.decision") -> dict:
    return {"resourceLogs": [{
        "resource": {"attributes": [{"key": "service.name", "value": {"stringValue": "gate"}}]},
        "scopeLogs": [{"scope": {"name": "gate", "version": "1"}, "logRecords": [{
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

    def test_key_order_inside_every_object_does_not_matter(self) -> None:
        def reversed_keys(value):
            if isinstance(value, dict):
                return {k: reversed_keys(v) for k, v in reversed(list(value.items()))}
            if isinstance(value, list):
                return [reversed_keys(v) for v in value]
            return value

        for doc in (span_doc(), log_doc()):
            self.assertEqual(oc.signature([doc]), oc.signature([reversed_keys(doc)]))

    def test_a_missing_resource_or_attributes_is_the_same_as_an_empty_one(self) -> None:
        bare = {"resourceSpans": [{"scopeSpans": [{"spans": [{"name": "x"}]}]}]}
        empty = {"resourceSpans": [{"resource": {}, "scopeSpans": [{"scope": {}, "spans": [{"name": "x", "attributes": []}]}]}]}
        self.assertEqual(oc.signature([bare]), oc.signature([empty]))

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

    def test_the_empty_status_the_collector_adds_to_a_span_is_ignored(self) -> None:
        with_status = span_doc()
        span = with_status["resourceSpans"][0]["scopeSpans"][0]["spans"][0]
        span["status"] = {}
        self.assertEqual(oc.signature([span_doc()]), oc.signature([with_status]))
        span["status"] = {"code": 2}
        self.assertNotEqual(oc.signature([span_doc()]), oc.signature([with_status]))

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

    def test_a_document_that_is_not_otlp_shaped_is_an_error_not_a_traceback(self) -> None:
        for doc in ({"resourceSpans": [{}]}, {"resourceSpans": [5]}, {"resourceLogs": [{"scopeLogs": [{}]}]}):
            with self.subTest(doc=doc), self.assertRaises(oc.CollectorError) as ctx:
                oc.signature([doc])
            self.assertTrue(str(ctx.exception).startswith("not an OTLP JSON traces or logs document: "), str(ctx.exception))

    def test_an_unknown_document_is_an_error(self) -> None:
        with self.assertRaises(oc.CollectorError) as ctx:
            oc.signature([{"resourceMetrics": []}])
        self.assertEqual(str(ctx.exception), "not a traces or logs document: ['resourceMetrics']")


CONFIG = """receivers:
  otlpjsonfile:
    include:
      - "/a/traces.jsonl"
      - "/b/logs.jsonl"
    start_at: beginning
    include_file_name: false
exporters:
  file:
    path: "/o/out.jsonl"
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


class Config(unittest.TestCase):
    def test_the_config_reads_the_files_from_the_start_and_writes_one_output(self) -> None:
        text = oc.collector_config([Path("/a/traces.jsonl"), Path("/b/logs.jsonl")], Path("/o/out.jsonl"))
        self.assertEqual(text, CONFIG)

    def test_windows_paths_use_forward_slashes(self) -> None:
        text = oc.collector_config([Path("C:/x/traces.jsonl")], Path("C:/o/out.jsonl"))
        self.assertNotIn("\\", text)
        self.assertIn('- "C:/x/traces.jsonl"', text)

    def test_no_files_is_an_error(self) -> None:
        with self.assertRaises(oc.CollectorError) as ctx:
            oc.collector_config([], Path("/o/out.jsonl"))
        self.assertEqual(str(ctx.exception), "no files to read back")


def doc_examples() -> list[dict]:
    """The JSON examples in the design doc that are OTLP documents."""
    blocks = re.findall(r"```json\n(.*?)\n```", DESIGN_DOC.read_text(encoding="utf-8"), re.S)
    return [json.loads(b) for b in blocks if b.startswith(('{"resourceSpans"', '{"resourceLogs"'))]


class Examples(unittest.TestCase):
    def test_the_design_doc_has_a_span_and_a_log_example(self) -> None:
        kinds = sorted(next(iter(d)) for d in doc_examples())
        self.assertEqual(kinds, ["resourceLogs", "resourceSpans"])


FAKE = r"""
import os, re, sys, time
config = open(sys.argv[sys.argv.index("--config") + 1], encoding="utf-8").read()
inputs = re.findall(r'^\s+- "(.*)"$', config, re.M)
out = re.search(r'path: "(.*)"', config).group(1)
mode = os.environ["FAKE_MODE"]
lines = [l for f in inputs for l in open(f, encoding="utf-8").read().split(chr(10)) if l.strip()]
if mode == "exit":
    sys.exit(3)
if mode == "metrics":
    lines = ['{"resourceMetrics": []}']
if mode == "drop":
    lines = lines[:-1]
if mode == "extra":
    lines = lines + lines[:1]
if mode == "half":
    lines = lines[:-1] + [lines[-1][:10]]
if mode != "silent":
    with open(out, "w", encoding="utf-8") as f:
        f.write("".join(l + "\n" for l in lines))
time.sleep(8)
"""


class Readback(Tmp):
    """`readback` against a stand-in Collector that copies its input files, or fails in one way."""

    def setUp(self) -> None:
        super().setUp()
        self.fake = self.tmp / "fake.py"
        self.fake.write_text(FAKE, encoding="utf-8")
        self.work = self.tmp / "work"
        self.work.mkdir()
        self.traces = self.tmp / "traces.jsonl"
        self.traces.write_text(
            json.dumps(span_doc("00f067aa0ba902b7")) + "\n\n" + json.dumps(span_doc("00f067aa0ba902b8")) + "\n",
            encoding="utf-8",
        )

        self.procs: list[subprocess.Popen] = []
        real = subprocess.Popen

        def spy(*args, **kwargs):
            proc = real(*args, **kwargs)
            self.procs.append(proc)
            return proc

        real_sleep, looks = time.sleep, []

        def guarded_sleep(seconds: float) -> None:
            looks.append(seconds)
            if len(looks) > 200:
                raise AssertionError("the wait never ended")
            real_sleep(seconds)

        self.sleep = mock.Mock(side_effect=guarded_sleep)
        for target, new in (("subprocess.Popen", spy), ("time.sleep", self.sleep)):
            patcher = mock.patch(target, new)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.addCleanup(self.stop_all)

    def stop_all(self) -> None:
        """Whatever the code under test left running must not outlive the test."""
        for proc in self.procs:
            proc.kill()
            proc.wait()

    def assert_stopped(self) -> None:
        self.assertEqual(len(self.procs), 1)
        self.assertIsNotNone(self.procs[0].poll())

    def run_readback(self, mode: str, timeout: float = 20) -> None:
        with mock.patch.dict(os.environ, {"FAKE_MODE": mode}):
            oc.readback([sys.executable, str(self.fake)], [self.traces], self.work, timeout=timeout, poll=0.05)
        self.assert_stopped()

    def mismatch(self, mode: str) -> str:
        with self.assertRaises(oc.ReadbackMismatch) as ctx:
            self.run_readback(mode, timeout=1.5)
        self.assert_stopped()
        return str(ctx.exception)

    def test_integration_a_faithful_collector_passes_and_is_stopped(self) -> None:
        self.run_readback("copy")
        self.assertEqual(sorted(p.name for p in self.work.iterdir()), ["collector.log", "config.yaml", "out.jsonl"])
        self.assertEqual((self.work / "config.yaml").read_text(encoding="utf-8"),
                         oc.collector_config([self.traces], self.work / "out.jsonl"))

    def test_integration_it_returns_as_soon_as_the_output_matches(self) -> None:
        started = time.monotonic()
        self.run_readback("copy", timeout=6)
        self.assertLess(time.monotonic() - started, 4)  # the stand-in would run 8 seconds if left alone

    def test_integration_a_dropped_entry_is_a_mismatch_with_both_counts_and_the_files(self) -> None:
        text = self.mismatch("drop")
        self.assertEqual(
            text,
            "the Collector read back 1 entries, the files hold 2, or their contents differ; "
            f"see {self.work / 'collector.log'} and {self.work / 'out.jsonl'}",
        )

    def test_integration_an_extra_entry_is_a_mismatch(self) -> None:
        self.assertIn("read back 3 entries, the files hold 2", self.mismatch("extra"))

    def test_integration_a_half_written_last_line_is_not_counted(self) -> None:
        self.assertIn("read back 1 entries, the files hold 2", self.mismatch("half"))

    def test_integration_a_silent_collector_is_a_mismatch_after_the_timeout(self) -> None:
        started = time.monotonic()
        self.assertIn("read back 0 entries", self.mismatch("silent"))
        self.assertGreaterEqual(time.monotonic() - started, 1.4)
        self.assertLess(time.monotonic() - started, 6)

    def test_integration_a_collector_that_exits_ends_the_wait_at_once(self) -> None:
        started = time.monotonic()
        with mock.patch.dict(os.environ, {"FAKE_MODE": "exit"}), self.assertRaises(oc.ReadbackMismatch):
            oc.readback([sys.executable, str(self.fake)], [self.traces], self.work, timeout=5, poll=0.05)
        self.assert_stopped()
        self.assertLess(time.monotonic() - started, 3)

    def test_integration_it_sleeps_the_poll_interval_between_looks(self) -> None:
        self.mismatch("silent")
        self.assertIn(mock.call(0.05), self.sleep.call_args_list)

    def refused(self, text, name: str = "bad.jsonl") -> str:
        path = self.tmp / name
        path.write_bytes(text.encode("utf-8") if isinstance(text, str) else text)
        with self.assertRaises(oc.CollectorError) as ctx, mock.patch.dict(os.environ, {"FAKE_MODE": "copy"}):
            oc.readback([sys.executable, str(self.fake)], [path], self.work, timeout=2, poll=0.05)
        self.assertEqual(self.procs, [])  # refused before any Collector started
        return str(ctx.exception)

    def test_files_with_no_entries_are_refused_before_a_collector_starts(self) -> None:
        for text in ("", "\n\n", json.dumps({"resourceSpans": []}) + "\n"):
            with self.subTest(text=text):
                self.assertEqual(
                    self.refused(text), f"no spans or log records to read back in {self.tmp / 'bad.jsonl'}")

    def test_the_refusal_of_several_empty_files_names_them_all(self) -> None:
        one, two = self.tmp / "one.jsonl", self.tmp / "two.jsonl"
        one.write_text("", encoding="utf-8")
        two.write_text("", encoding="utf-8")
        with self.assertRaises(oc.CollectorError) as ctx:
            oc.readback([sys.executable, str(self.fake)], [one, two], self.work, timeout=2, poll=0.05)
        self.assertEqual(str(ctx.exception), f"no spans or log records to read back in {one}, {two}")

    def test_a_path_with_a_glob_character_is_refused(self) -> None:
        for char in "*?[{}":
            with self.subTest(char=char):
                path = Path(f"a{char}b.jsonl")  # never opened: the name alone is refused
                with self.assertRaises(oc.CollectorError) as ctx:
                    oc.readback([sys.executable, str(self.fake)], [path], self.work, timeout=2, poll=0.05)
                self.assertEqual(str(ctx.exception), f"{path} holds a glob character (* ? [ {{ }}), which the receiver reads as a pattern")
                self.assertEqual(self.procs, [])

    def test_files_the_receiver_would_take_for_one_are_refused(self) -> None:
        text = json.dumps(span_doc()) + chr(10)
        one, two = self.tmp / "one.jsonl", self.tmp / "two.jsonl"
        one.write_text(text, encoding="utf-8")
        two.write_text(text, encoding="utf-8")
        with self.assertRaises(oc.CollectorError) as ctx:
            oc.readback([sys.executable, str(self.fake)], [one, two], self.work, timeout=2, poll=0.05)
        self.assertEqual(
            str(ctx.exception),
            f"{one} and {two} start with the same bytes, so the receiver would read only one of them")
        self.assertEqual(self.procs, [])

    def test_integration_a_file_that_starts_with_another_files_content_is_accepted(self) -> None:
        text = json.dumps(span_doc()) + chr(10)
        longer = text + json.dumps(span_doc("00f067aa0ba902b8")) + chr(10)
        one, two = self.tmp / "one.jsonl", self.tmp / "two.jsonl"
        for first, second in ((text, longer), (longer, text)):
            one.write_text(first, encoding="utf-8")
            two.write_text(second, encoding="utf-8")
            work = self.tmp / f"work{len(first)}"
            work.mkdir()
            with mock.patch.dict(os.environ, {"FAKE_MODE": "copy"}):
                oc.readback([sys.executable, str(self.fake)], [one, two], work, timeout=20, poll=0.05)

    def test_integration_a_file_that_differs_inside_the_first_1000_bytes_is_accepted(self) -> None:
        one, two = self.tmp / "one.jsonl", self.tmp / "two.jsonl"
        one.write_text(json.dumps(span_doc("00f067aa0ba902b7")) + chr(10), encoding="utf-8")
        two.write_text(json.dumps(span_doc("00f067aa0ba902b8")) + chr(10), encoding="utf-8")
        with mock.patch.dict(os.environ, {"FAKE_MODE": "copy"}):
            oc.readback([sys.executable, str(self.fake)], [one, two], self.work, timeout=20, poll=0.05)

    def test_integration_an_empty_file_beside_a_full_one_is_accepted(self) -> None:
        one = self.tmp / "empty.jsonl"
        one.write_text("", encoding="utf-8")
        with mock.patch.dict(os.environ, {"FAKE_MODE": "copy"}):
            oc.readback([sys.executable, str(self.fake)], [one, self.traces], self.work, timeout=20, poll=0.05)

    def test_the_fingerprint_is_the_first_1000_bytes(self) -> None:
        self.assertEqual((oc.FINGERPRINT, oc.GLOB_CHARACTERS), (1000, "*?[{}"))
        pad = "x" * 1000
        one, two = self.tmp / "one.jsonl", self.tmp / "two.jsonl"
        # files that agree for 999 bytes and differ at the 1000th are told apart; 1000 equal bytes are not
        a = (json.dumps(span_doc()) + pad).encode()
        one.write_bytes(a[:999] + b"a")
        two.write_bytes(a[:999] + b"b")
        oc._check_receivable([one, two])
        one.write_bytes(a[:1000] + b"a")
        two.write_bytes(a[:1000] + b"b")
        with self.assertRaises(oc.CollectorError):
            oc._check_receivable([one, two])

    def test_a_malformed_line_names_the_file_and_line(self) -> None:
        self.assertEqual(
            self.refused(json.dumps(span_doc()) + "\n{not json\n"),
            f"{self.tmp / 'bad.jsonl'} line 2 is not valid JSON")

    def test_a_line_that_is_not_an_object_is_refused(self) -> None:
        self.assertEqual(self.refused("[1]\n"), f"{self.tmp / 'bad.jsonl'} line 1 is not a JSON object")

    def test_a_file_that_is_not_utf8_is_refused(self) -> None:
        self.assertEqual(self.refused(bytes([255, 254, 10])), f"{self.tmp / 'bad.jsonl'} is not UTF-8 text")

    def test_integration_unicode_line_separators_inside_strings_do_not_split_a_line(self) -> None:
        for sep in (chr(0x2028), chr(0x2029), chr(0x85)):
            with self.subTest(sep=repr(sep)):
                doc = span_doc(name="a" + sep + "b")
                raw = self.tmp / "raw.jsonl"
                raw.write_text(json.dumps(doc, ensure_ascii=False) + "\n", encoding="utf-8")
                with mock.patch.dict(os.environ, {"FAKE_MODE": "copy"}):
                    oc.readback([sys.executable, str(self.fake)], [raw], self.work, timeout=6, poll=0.05)
                self.assertEqual(oc._read_docs(self.work / "out.jsonl"), [doc])
                self.procs.clear()

    def test_integration_output_in_a_shape_we_do_not_know_names_the_log_and_output(self) -> None:
        with self.assertRaises(oc.CollectorError) as ctx:
            self.run_readback("metrics", timeout=10)
        self.assertEqual(
            str(ctx.exception),
            "not a traces or logs document: ['resourceMetrics']; "
            f"see {self.work / 'collector.log'} and {self.work / 'out.jsonl'}")
        self.assert_stopped()

    def test_a_collector_that_cannot_start_leaves_no_log(self) -> None:
        for error in (PermissionError("denied"), ValueError("bad argument"), KeyboardInterrupt()):
            with self.subTest(error=type(error).__name__), mock.patch("subprocess.Popen", side_effect=error):
                with self.assertRaises(type(error)):
                    oc.readback([sys.executable], [self.traces], self.work, timeout=2, poll=0.05)
            self.assertFalse((self.work / "collector.log").exists())

    def test_the_defaults(self) -> None:
        params = inspect.signature(oc.readback).parameters
        self.assertEqual((params["timeout"].default, params["poll"].default), (60, 0.2))

    def test_integration_two_files_are_read_together(self) -> None:
        logs = self.tmp / "logs.jsonl"
        logs.write_text(json.dumps(log_doc()) + "\n", encoding="utf-8")
        with mock.patch.dict(os.environ, {"FAKE_MODE": "copy"}):
            oc.readback([sys.executable, str(self.fake)], [self.traces, logs], self.work, timeout=20, poll=0.05)


class ReadDocs(Tmp):
    def test_a_missing_file_has_no_documents(self) -> None:
        self.assertEqual(oc._read_docs(self.tmp / "none.jsonl"), [])

    def test_whole_lines_are_read_and_a_broken_one_stops_the_read(self) -> None:
        path = self.tmp / "f.jsonl"
        path.write_text('{"a":1}\n{"b":2}\n{"c"\n{"d":4}\n', encoding="utf-8")
        self.assertEqual(oc._read_docs(path), [{"a": 1}, {"b": 2}])


class Plumbing(unittest.TestCase):
    def test_the_cache_is_under_the_repos_target_folder(self) -> None:
        self.assertEqual(oc.CACHE, ROOT / "target" / "otel-collector")
        self.assertTrue((oc.ROOT / "Cargo.toml").is_file())

    def test_a_pin_cannot_change(self) -> None:
        with self.assertRaises(dataclasses.FrozenInstanceError):
            oc.PINS["linux_amd64"].asset = "x"  # type: ignore[misc]

    def test_the_download_asks_for_the_url_with_a_timeout(self) -> None:
        with mock.patch("urllib.request.urlopen", return_value="response") as urlopen:
            self.assertEqual(oc._open("https://example.test/x"), "response")
        urlopen.assert_called_once_with("https://example.test/x", timeout=120)

    def test_the_default_platform_is_this_machines(self) -> None:
        with mock.patch.object(oc._platform, "system", return_value="Linux"), \
                mock.patch.object(oc._platform, "machine", return_value="x86_64"):
            self.assertEqual(oc.platform_key(), "linux_amd64")
            self.assertEqual(oc.platform_key("Darwin", "arm64"), "darwin_arm64")
            self.assertEqual(oc.platform_key(machine="arm64", system="Darwin"), "darwin_arm64")


def pinned_binary() -> Path | None:
    try:
        return oc.verified_binary(oc.platform_key(), CACHE_FOR_TESTS)
    except oc.CollectorError:
        return None


CACHE_FOR_TESTS = oc.CACHE


@unittest.skipIf(pinned_binary() is None, "the pinned Collector is not fetched: python lab/run_record/otel_collector.py fetch")
class RealCollector(Tmp):
    """The pinned Collector's `otlpjsonfile` receiver reads our files back unchanged."""
    integration = True

    def readback(self, path: Path, work: Path | None = None) -> None:
        work = work or self.tmp / "work"
        work.mkdir(exist_ok=True)
        oc.readback([str(pinned_binary())], [path], work, timeout=60)

    def test_the_design_docs_examples_read_back(self) -> None:
        path = self.tmp / "in.jsonl"
        path.write_text("".join(json.dumps(d, separators=(",", ":")) + "\n" for d in doc_examples()), encoding="utf-8")
        self.readback(path)

    def test_a_name_holding_a_unicode_line_separator_reads_back(self) -> None:
        path = self.tmp / "sep.jsonl"
        path.write_text(json.dumps(span_doc(name="a" + chr(0x2028) + "b")) + chr(10), encoding="utf-8")
        self.readback(path)

    def test_every_file_of_the_hand_made_run_folder_reads_back(self) -> None:
        for name in ("traces.jsonl", "logs.jsonl"):
            self.assertTrue((EXAMPLE / name).read_text(encoding="utf-8").strip())
            work = self.tmp / name.split(".")[0]
            work.mkdir()
            path = work / name
            shutil.copy(EXAMPLE / name, path)
            self.readback(path, work)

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
            self.readback(run.traces)
        finally:
            run.doCleanups()


if __name__ == "__main__":
    unittest.main()
