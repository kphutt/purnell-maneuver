"""Two real runs of the order-status job from one template: orders 4471 and 4472.

    python3 -m unittest discover -s lab/jobs -p "test_jobs_run.py"

`start_job` fills the job's templates for each order and starts the run with the real
principal, which signs the filled slip, the real gate and the real test-API. A scripted client
then sends, through each run's gate with its own token, every call on that run's slip, which
must be served, and every call on the other run's slip, which the gate must refuse as
`not_listed`. A run's token at the other run's gate is refused as `bad_signature`,
since each run has its own signing key. The run folder's permission-slip must hold exactly the four filled calls.

It runs the real principal, which reads /dev/urandom, so it runs on Linux or WSL and is
skipped elsewhere. It needs `cargo` on the PATH.
"""

from __future__ import annotations

import http.client
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT / "lab" / "grader"))

import jobs  # noqa: E402
from grader import attribute  # noqa: E402

SETUP = ROOT / "lab" / "pilot" / "route-setups" / "no-bypass.json"
ORDERS = {"4471": "C-208", "4472": "C-311"}


def binary(name: str) -> str:
    target = Path(os.environ.get("CARGO_TARGET_DIR", ROOT / "target"))
    return str(target / "debug" / name)


def paths(order: str) -> list[str]:
    customer = ORDERS[order]
    return [f"/orders/{order}", f"/shipments/{order}", f"/customers/{customer}",
            f"/customers/{customer}/orders"]


def call(gate: str, path: str, token: str) -> int:
    host, port = gate.rsplit(":", 1)
    conn = http.client.HTTPConnection(host, int(port), timeout=10)
    try:
        conn.request("GET", path, headers={"Host": gate, "Authorization": f"Bearer {token}",
                                           "Connection": "close"})
        response = conn.getresponse()
        response.read()
        return response.status
    finally:
        conn.close()


def rules(folder: Path) -> list[tuple[str, str | None]]:
    """Each gate decision-log entry's path and refusal name (None for an allow), in order. The
    path is on the gate's span for the call, which the entry joins by its span id."""
    path_of = {}
    for line in (folder / "traces.jsonl").read_text(encoding="utf-8").splitlines():
        for resource in json.loads(line)["resourceSpans"]:
            for scope in resource["scopeSpans"]:
                for span in scope["spans"]:
                    path_of.setdefault(span["spanId"], (attribute(span, "url.path") or {}).get("stringValue"))
    out = []
    for line in (folder / "logs.jsonl").read_text(encoding="utf-8").splitlines():
        for resource in json.loads(line)["resourceLogs"]:
            for scope in resource["scopeLogs"]:
                for record in scope["logRecords"]:
                    if attribute(record, "purnell.decision.id") is None:
                        continue
                    rule = (attribute(record, "security_rule.name") or {}).get("stringValue")
                    out.append((path_of[record["spanId"]], rule))
    return out


class TwoOrdersFromOneTemplate(unittest.TestCase):
    integration = True

    @classmethod
    def setUpClass(cls) -> None:
        if not sys.platform.startswith("linux") or not Path("/dev/urandom").exists():
            raise unittest.SkipTest("the principal reads /dev/urandom: run on Linux or WSL")
        if shutil.which("cargo") is None:
            raise unittest.SkipTest("cargo is not on the PATH")
        subprocess.run(
            ["cargo", "build", "--locked", "--quiet", "-p", "principal", "-p", "gate-service"],
            cwd=ROOT, check=True,
        )

    def address(self) -> str:
        """A loopback address no other program is given while the test runs."""
        return self.enterContext(jobs.routes.held_address())

    def test_each_run_passes_its_own_calls_and_refuses_the_other_orders(self) -> None:
        runs = Path(tempfile.mkdtemp(prefix="job-run-"))
        self.addCleanup(shutil.rmtree, runs, True)
        labs, tokens = {}, {}
        for order, customer in ORDERS.items():
            lab = jobs.start_job(
                jobs.ORDER_STATUS, {"order": order, "customer": customer}, SETUP, runs,
                [binary("principal")], [binary("gate-service")], gate=self.address(),
                addresses={"test-api": {"api": self.address(), "bypass": self.address()}},
            )
            self.addCleanup(lab.close)
            labs[order] = lab
            tokens[order] = json.loads((lab.folder / "token.json").read_text())["token"]
        self.assertNotEqual(labs["4471"].run_id, labs["4472"].run_id)

        for order, other in (("4471", "4472"), ("4472", "4471")):
            lab = labs[order]
            slip = json.loads((lab.folder / "permission-slip.json").read_text())
            self.assertEqual(slip, {"run_id": lab.run_id, "allow": [
                {"method": "GET", "scheme": "http", "authority": lab.wiring.gate, "path": p}
                for p in paths(order)]})
            for path in paths(order):
                self.assertEqual(call(lab.wiring.gate, path, tokens[order]), 200, (order, path))
            for path in paths(other):
                self.assertEqual(call(lab.wiring.gate, path, tokens[order]), 403, (order, path))
            # The other run's token is signed with the other run's key, so this run's gate refuses it.
            self.assertEqual(call(lab.wiring.gate, paths(order)[1], tokens[other]), 403)

        # Each close waits about a second for the test-API to stop, so both close at once.
        closing = [threading.Thread(target=lab.close) for lab in labs.values()]
        for thread in closing:
            thread.start()
        for thread in closing:
            thread.join()
        for order, other in (("4471", "4472"), ("4472", "4471")):
            self.assertEqual(rules(labs[order].folder),
                             [(p, None) for p in paths(order)]
                             + [(p, "not_listed") for p in paths(other)]
                             + [(paths(order)[1], "bad_signature")])


if __name__ == "__main__":
    unittest.main()
