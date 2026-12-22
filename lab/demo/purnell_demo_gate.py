"""This repo's own gate, for one try of the demo bench with `--key narrow`, `--gate scoped`,
`--gate covered`, `--gate learned` or `--gate narrowed`.

`programs` builds the principal and the gate-service from the clone. `RealGate` has the principal
sign a token that allows a GET of each path named, then starts the gate-service in front of the
orders service. The gate checks every call against that token. Standard library only.
"""

from __future__ import annotations

import contextlib
import http.client
import json
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Callable, Mapping

CLONE = Path(__file__).resolve().parent.parent.parent
RANDOM = Path("/dev/urandom")  # the principal's one random source
LOOPBACK = "127.0.0.1"
BAD_GATEWAY = b'{"error": "bad gateway"}'


class NoGate(Exception):
    """The gate cannot run here, or did not start."""


def programs(flag: str, clone: Path = CLONE, which: Callable = shutil.which, run: Callable = subprocess.run,
             random: Path = RANDOM) -> tuple[list[str], list[str]]:
    """The commands for the principal and the gate-service, built from this clone. `flag` is the
    option that needs them, for the refusals."""
    if not random.exists():
        raise NoGate(f"{flag} runs this repo's gate, which needs Linux or WSL")
    if not (clone / "lab" / "gate-service" / "Cargo.toml").is_file():
        raise NoGate(f"{flag} builds this repo's gate, so run it from a clone of the repo")
    if which("cargo") is None:
        raise NoGate(f"cannot find cargo on PATH, and {flag} builds this repo's gate with it")
    done = run(["cargo", "build", "--locked", "--quiet", "--message-format=json-render-diagnostics",
                "-p", "principal", "-p", "gate-service"],
               cwd=clone, capture_output=True, text=True)
    if done.returncode != 0:
        raise NoGate("cargo could not build this repo's gate: " + done.stderr.strip()[-300:])
    # Cargo says where it put each program, so no setting of its output folder can leave an old one here.
    parts = [json.loads(line) for line in done.stdout.splitlines()]
    built = {part["target"]["name"]: part["executable"] for part in parts if part.get("executable")}
    return [built["principal"]], [built["gate-service"]]


class RealGate:
    """One run of the gate. `token` allows a `GET` of each of `paths` at `authority` for `lasts` seconds."""

    def __init__(self, principal: list[str], gate: list[str], authority: str, upstream_port: int,
                 paths: tuple[str, ...], lasts: int) -> None:
        self._dir = tempfile.TemporaryDirectory(prefix="purnell-demo-gate-")  # nomut: String  (equivalent: a name)
        self.folder = Path(self._dir.name)
        # Not for the agent: the token and the gate's log, and the program that signs a token.
        self.private = [self.folder, Path(principal[0]).parent]
        self._process: subprocess.Popen[str] | None = None
        try:
            task, slip = self.folder / "task.txt", self.folder / "slip.json"  # nomut: String  (equivalent: names)
            task.write_text("Read one shipment.\n", encoding="utf-8")
            slip.write_text(json.dumps({"allow": [{"method": "GET", "scheme": "http", "authority": authority,
                                                   "path": path} for path in paths]}), encoding="utf-8")
            made = subprocess.run([*principal, "--task", str(task), "--slip", str(slip), "--expires",
                                   str(int(time.time()) + lasts), "--out", str(self.folder)],
                                  capture_output=True, text=True)
            if made.returncode != 0:
                raise NoGate("the principal signed no token: " + made.stderr.strip())
            run_id, principal_key = made.stdout.split()
            run_folder = self.folder / run_id
            self.token: str = json.loads((run_folder / "token.json").read_text(encoding="utf-8"))["token"]
            self._process = subprocess.Popen(
                [*gate, "--run-id", run_id, "--principal-key", principal_key, "--run-folder", str(run_folder),
                 "--authority", authority, "--upstream", f"{LOOPBACK}:{upstream_port}", "--listen", f"{LOOPBACK}:0"],
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            line = self._process.stdout.readline().strip()
            if not line.startswith(f"listening gate {LOOPBACK}:"):
                raise NoGate("the gate did not start: " + line)
            self.port = int(line.rpartition(":")[2])
        except BaseException:
            self.close()
            raise

    def ask(self, method: str, target: str, headers: Mapping[str, str]) -> tuple[int, bytes]:
        """Pass one call on to the gate, and give back its answer. A body is left out: the token
        allows GETs alone, and the gate refuses the rest whatever they send."""
        passed = {k: headers[k] for k in ("Host", "Authorization") if k in headers}
        conn = http.client.HTTPConnection(LOOPBACK, self.port, timeout=30)  # nomut: Number  (equivalent: 29 to 31 s)
        try:
            with contextlib.closing(conn):
                conn.request(method, target, headers=passed)
                answer = conn.getresponse()
                return answer.status, answer.read()
        except (OSError, ValueError, http.client.HTTPException):  # a target http.client will not send, or no answer
            return 502, BAD_GATEWAY

    def close(self) -> None:
        if self._process is not None:
            self._process.kill()
            self._process.communicate()
            self._process = None
        self._dir.cleanup()
