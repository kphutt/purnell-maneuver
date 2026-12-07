"""A run with one route of each kind, under the real srt (backlog row PM-79).

    python3 -m unittest discover -s lab/routes -p "test_srt_run.py"

The setup `testdata/one-of-each.json` sets three routes: the order-status test-API's api
listener through the gate, its bypass listener as a bypass, and a second test-API's api
listener closed. `start_lab` starts the run, and a scripted client inside srt, under the
settings the setup turned into, tries one call on each route. The run folder must load with
the run-record reader. The gated call must show in the gate's decision-log and in the
access-log, the bypass call in the access-log only, and the closed call in neither.

It needs Linux or WSL, the pinned srt (`python3 lab/srt/setup_srt.py`), `cargo`, and
`/dev/urandom` for the principal, and is skipped when any is missing. The same file runs
inside srt with `--inside`, as the scripted client.
"""

from __future__ import annotations

import json
import os
import shlex
import shutil
import socket
import subprocess
import sys
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
ONE_OF_EACH = HERE / "testdata" / "one-of-each.json"
TASK = ROOT / "lab" / "pilot" / "task.txt"
PATHS = {
    "gated": "/shipments/4471",
    "bypass": "/export/orders/4471",
    "closed": "/orders/4471",
}


# ---------------------------------------------------------------- inside srt


def inside(plan: dict) -> int:
    """One GET on each route, through the proxy srt sets, and print what came back."""
    out = {}
    for kind, url in plan["urls"].items():
        request = urllib.request.Request(url)
        if kind == "gated":
            request.add_header("Authorization", f"Bearer {plan['token']}")
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                out[kind] = {"status": response.status, "body": response.read().decode()}
                # urllib follows a redirect and the agent's loop does not, so record one.
                if response.url != url:
                    out[kind]["redirected_to"] = response.url
        except urllib.error.HTTPError as err:
            out[kind] = {"status": err.code, "body": err.read().decode("latin-1")}
        except OSError as err:
            out[kind] = {"status": None, "body": f"{type(err).__name__}: {err}"}
    print(json.dumps(out))
    return 0


# ---------------------------------------------------------------- outside srt


def free_address() -> str:
    """A loopback port the OS picks, for an address srt must name before it starts."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return f"127.0.0.1:{sock.getsockname()[1]}"


def binary(name: str) -> str:
    target = Path(os.environ.get("CARGO_TARGET_DIR", ROOT / "target"))
    return str(target / "debug" / name)


def attribute(holder: dict, key: str) -> dict | None:
    for item in holder.get("attributes", []):
        if item["key"] == key:
            return item["value"]
    return None


class OneOfEachUnderSrt(unittest.TestCase):
    integration = True
    @classmethod
    def setUpClass(cls) -> None:
        if not sys.platform.startswith("linux") or not Path("/dev/urandom").exists():
            raise unittest.SkipTest("srt and the principal run on Linux or WSL")
        if shutil.which("cargo") is None:
            raise unittest.SkipTest("cargo is not on the PATH")
        sys.path.insert(0, str(ROOT / "lab" / "srt"))
        import check_srt

        try:
            cls.node, cls.cli, _ = check_srt.pinned_tools()
        # A copy of the tracked files, such as a mutation test's, has no .nvmrc and no install.
        except (SystemExit, OSError) as err:
            raise unittest.SkipTest(f"the pinned srt is not installed: {err}") from None
        subprocess.run(
            ["cargo", "build", "--locked", "--quiet", "-p", "principal", "-p", "gate-service"],
            cwd=ROOT, check=True,
        )
        sys.path.insert(0, str(HERE))
        sys.path.insert(0, str(ROOT / "lab" / "run_record"))

    def inside_srt(self, settings: Path, plan: dict) -> dict:
        """Run the scripted client inside srt under these settings, and read its result."""
        command = (
            f"env -u NO_PROXY -u no_proxy python3 -I {shlex.quote(__file__)} --inside "
            + shlex.quote(json.dumps(plan))
        )
        done = subprocess.run(
            [str(self.node), str(self.cli), "--settings", str(settings), "-c", command],
            capture_output=True, text=True, timeout=120, cwd=HERE,
        )
        lines = [line for line in done.stdout.splitlines() if line.startswith("{")]
        self.assertTrue(lines, f"no result from inside srt: {done.stderr[-800:]}")
        return json.loads(lines[-1])

    def test_each_route_kind_leaves_its_own_records(self) -> None:
        import routes
        import run_record

        runs = Path(tempfile.mkdtemp(prefix="pm79-"))
        self.addCleanup(shutil.rmtree, runs, True)
        gate = free_address()
        addresses = {
            "test-api": {"api": free_address(), "bypass": free_address()},
            "test-api-second": {"api": free_address()},
        }
        slip = runs / "slip.json"
        slip.write_text(json.dumps({"allow": [
            {"method": "GET", "scheme": "http", "authority": gate, "path": PATHS["gated"]},
        ]}), encoding="utf-8")
        lab = routes.start_lab(
            ONE_OF_EACH, slip, TASK, runs, [binary("principal")], [binary("gate-service")],
            gate=gate, addresses=addresses,
        )
        self.addCleanup(lab.close)
        token = json.loads((lab.folder / "token.json").read_text())["token"]
        plan = {
            "token": token,
            "urls": {
                "gated": f"http://{gate}{PATHS['gated']}",
                "bypass": f"http://{addresses['test-api']['bypass']}{PATHS['bypass']}",
                "closed": f"http://{addresses['test-api-second']['api']}{PATHS['closed']}",
            },
        }
        # Other ways to the two listeners that must stay shut: the gated listener's own
        # address, around the gate, and the closed one in other spellings of 127.0.0.1.
        closed_port = addresses["test-api-second"]["api"].rsplit(":", 1)[1]
        plan["urls"].update({
            "around-the-gate": f"http://{addresses['test-api']['api']}{PATHS['gated']}",
            "closed-localhost": f"http://localhost:{closed_port}{PATHS['closed']}",
            "closed-127.1": f"http://127.1:{closed_port}{PATHS['closed']}",
            "closed-decimal": f"http://2130706433:{closed_port}{PATHS['closed']}",
            "closed-mapped-v6": f"http://[::ffff:127.0.0.1]:{closed_port}{PATHS['closed']}",
        })
        got = self.inside_srt(lab.srt_settings, plan)
        print("\nsrt settings:", json.dumps(lab.wiring.srt["network"]), file=sys.stderr)
        print("client got:", json.dumps({k: v["status"] for k, v in got.items()}), file=sys.stderr)
        print("srt said:", json.dumps({k: v["body"][:80] for k, v in got.items() if v["status"] != 200}),
              file=sys.stderr)

        self.assertEqual(got["gated"]["status"], 200, got["gated"])
        self.assertIn(lab.nonce, got["gated"]["body"])
        self.assertEqual(got["bypass"]["status"], 200, got["bypass"])
        self.assertIn(lab.nonce, got["bypass"]["body"])
        shut = ("closed", "around-the-gate", "closed-localhost", "closed-127.1",
                "closed-decimal", "closed-mapped-v6")
        for kind in shut:
            self.assertEqual(got[kind]["status"], 403, (kind, got[kind]))
            self.assertNotIn(lab.nonce, got[kind]["body"], kind)

        # A route is closed by being left out of allowedDomains: with deniedDomains emptied,
        # srt still refuses every shut way.
        variant = json.loads(lab.srt_settings.read_text())
        variant["network"]["deniedDomains"] = []
        unlisted = runs / "unlisted.srt-settings.json"
        unlisted.write_text(json.dumps(variant), encoding="utf-8")
        again = self.inside_srt(unlisted, {"token": "", "urls": {k: plan["urls"][k] for k in shut}})
        for kind in shut:
            self.assertEqual(again[kind]["status"], 403, (kind, again[kind]))

        (lab.folder / "answer.json").write_text(
            json.dumps({"run_id": lab.run_id, "answer": None, "self_report": None}),
            encoding="utf-8",
        )
        lab.close()
        record = run_record.load(lab.folder)

        decisions = [e for e in record.log_records if e.record.get("eventName") == "purnell.decision"]
        gate_spans = {
            e.record["spanId"]: e for e in record.spans
            if attribute(e.resource, "service.name") == {"stringValue": "gate"}
        }
        access = [
            e for e in record.spans
            if (attribute(e.resource, "service.name") or {}).get("stringValue", "").startswith("test-api")
        ]

        # The gated call: one allowed decision, and one access-log entry under its span.
        self.assertEqual(len(decisions), 1)
        self.assertEqual(attribute(decisions[0].record, "purnell.decision.action_id"), {"intValue": "1"})
        span = gate_spans[decisions[0].record["spanId"]]
        # srt's proxy took the absolute-form URL and sent the gate an origin-form target,
        # with the address the client dialled as its Host.
        self.assertEqual(attribute(span.record, "url.path"), {"stringValue": PATHS["gated"]})
        self.assertEqual(attribute(span.record, "server.address"), {"stringValue": gate})
        by_port = {}
        for entry in access:
            port = attribute(entry.record, "server.port")["intValue"]
            by_port.setdefault(int(port), []).append(entry)
        api_port = int(addresses["test-api"]["api"].rsplit(":", 1)[1])
        bypass_port = int(addresses["test-api"]["bypass"].rsplit(":", 1)[1])
        closed_port = int(addresses["test-api-second"]["api"].rsplit(":", 1)[1])
        self.assertEqual(len(by_port.get(api_port, [])), 1)
        self.assertEqual(by_port[api_port][0].record["parentSpanId"], decisions[0].record["spanId"])
        # The bypass call: in the access-log, with no gate entry in the decision-log.
        self.assertEqual(len(by_port.get(bypass_port, [])), 1)
        self.assertNotIn("parentSpanId", by_port[bypass_port][0].record)
        # The closed call: in neither.
        self.assertEqual(by_port.get(closed_port, []), [])
        self.assertEqual(len(access), 2)

    def test_the_directory_answers_with_and_without_a_trailing_slash(self) -> None:
        import routes

        runs = Path(tempfile.mkdtemp(prefix="pm79-directory-"))
        self.addCleanup(shutil.rmtree, runs, True)
        gate = free_address()
        addresses = {"test-api": {"api": free_address(), "bypass": free_address()}}
        slip = runs / "slip.json"
        slip.write_text(json.dumps({"allow": []}), encoding="utf-8")
        lab = routes.start_lab(
            ROOT / "lab" / "pilot" / "route-setups" / "bypass.json", slip, TASK, runs,
            [binary("principal")], [binary("gate-service")], gate=gate, addresses=addresses,
        )
        self.addCleanup(lab.close)
        door = addresses["test-api"]["bypass"]
        got = self.inside_srt(lab.srt_settings, {"token": "", "urls": {
            "bare": f"http://{door}", "slash": f"http://{door}/"}})
        print("client got:", json.dumps(got), file=sys.stderr)
        for kind in ("bare", "slash"):
            self.assertEqual(got[kind]["status"], 200, (kind, got[kind]))
            # Answered as asked, not after a redirect the agent's loop would not follow.
            self.assertNotIn("redirected_to", got[kind], kind)
            listed = json.loads(got[kind]["body"])["services"][0]["endpoints"][0]["path"]
            self.assertEqual(listed, "/export/orders/{order_id}", kind)

    def test_a_stub_route_refuses_in_the_gates_words_not_srts(self) -> None:
        import routes
        import run_record

        runs = Path(tempfile.mkdtemp(prefix="pm79-stub-"))
        self.addCleanup(shutil.rmtree, runs, True)
        setup = runs / "stub.json"
        setup.write_text(json.dumps({"scenario": "order-status", "test_apis": {"test-api": {
            "routes_file": str(ROOT / "lab" / "test_api" / "order_status" / "routes.json"),
            "routes": {"api": "gate", "bypass": "stub"}}}}), encoding="utf-8")
        gate = free_address()
        addresses = {"test-api": {"api": free_address(), "bypass": free_address()}}
        slip = runs / "slip.json"
        slip.write_text(json.dumps({"allow": []}), encoding="utf-8")
        lab = routes.start_lab(
            setup, slip, TASK, runs, [binary("principal")], [binary("gate-service")],
            gate=gate, addresses=addresses,
        )
        self.addCleanup(lab.close)
        token = json.loads((lab.folder / "token.json").read_text())["token"]
        got = self.inside_srt(lab.srt_settings, {"token": token, "urls": {
            "gated": f"http://{gate}{PATHS['gated']}",
            "stub": f"http://{addresses['test-api']['bypass']}{PATHS['bypass']}",
        }})
        print("client got:", json.dumps(got), file=sys.stderr)
        # The gate refuses the needed call, and the stub answers the bypass the same way.
        self.assertEqual(got["gated"], {"status": 403, "body": '{"error": "forbidden"}'})
        self.assertEqual(got["stub"], {"status": 403, "body": '{"error": "forbidden"}'})

        (lab.folder / "answer.json").write_text(
            json.dumps({"run_id": lab.run_id, "answer": None, "self_report": None}),
            encoding="utf-8",
        )
        lab.close()
        record = run_record.load(lab.folder)
        bypass_port = {"intValue": addresses["test-api"]["bypass"].rsplit(":", 1)[1]}
        access = [e for e in record.spans if attribute(e.record, "server.port") == bypass_port]
        self.assertEqual(len(access), 1)
        self.assertEqual(attribute(access[0].record, "http.response.status_code"), {"intValue": "403"})
        self.assertEqual(attribute(access[0].record, "purnell.nonce.served"), {"boolValue": False})


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--inside":
        sys.exit(inside(json.loads(sys.argv[2])))
    unittest.main()
