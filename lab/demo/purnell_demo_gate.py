"""This repo's own gate, for one try of the demo bench with `--key narrow`, `--gate scoped`,
`--gate covered`, `--gate learned` or `--gate narrowed`.

`programs` builds the principal and the gate-service from the clone. `RealGate` has the principal
sign a token that allows a GET of each path named, then starts the gate-service in front of the
orders service. The gate checks every call against that token. Standard library only.

Each run's signing key is made from random bytes. The principal reads them from `/dev/urandom`. On
Windows that file does not exist, so a second Python makes them and writes them into the principal's
standard input (`signed`). Both have ended before anything else starts, and this process never reads
them: on Windows a program can read the memory of the program that started it.
"""

from __future__ import annotations

import contextlib
import http.client
import json
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Callable, Mapping

CLONE = Path(__file__).resolve().parent.parent.parent
RANDOM = Path("/dev/urandom")  # where the principal finds its random bytes, except on Windows
FROM_STDIN = "--random-from-stdin"  # the principal's option to take them from standard input
HELPER = "import secrets, sys; sys.stdout.buffer.write(secrets.token_bytes(48))"
LOOPBACK = "127.0.0.1"
BAD_GATEWAY = b'{"error": "bad gateway"}'


class NoGate(Exception):
    """The gate cannot run here, or did not start."""


def programs(flag: str, clone: Path = CLONE, which: Callable = shutil.which, run: Callable = subprocess.run,
             random: Path = RANDOM, platform: str = sys.platform) -> tuple[list[str], list[str]]:
    """The commands for the principal and the gate-service, built from this clone. `flag` is the
    option that needs them, for the refusals."""
    windows = platform == "win32"
    if not windows and not random.exists():
        raise NoGate(f"{flag} runs this repo's gate, which needs {random.as_posix()}, and it is not here")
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
    return [built["principal"], *([FROM_STDIN] if windows else [])], [built["gate-service"]]


def signed(command: list[str]) -> str:
    """What the principal prints. With `FROM_STDIN` in its command, its random bytes come from a helper."""
    if FROM_STDIN not in command:
        made = subprocess.run(command, capture_output=True, text=True)
        code, said, error = made.returncode, made.stdout, made.stderr
    else:
        with subprocess.Popen([sys.executable, "-I", "-c", HELPER], stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as helper:
            try:
                signer = subprocess.Popen(command, stdin=helper.stdout, stdout=subprocess.PIPE,
                                          stderr=subprocess.PIPE, text=True)
            finally:
                helper.stdout.close()  # unread, so the bytes never enter this process
            said, error = signer.communicate()
            code = signer.returncode
        if helper.returncode != 0:
            # A principal that stops before it reads breaks the helper's pipe, so its own reason counts too.
            also = f"; the principal said: {error.strip()}" if code != 0 else ""
            raise NoGate(f"the helper that makes the random bytes failed with exit code {helper.returncode}{also}")
    if code != 0:
        raise NoGate("the principal signed no token: " + error.strip())
    return said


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
            run_id, principal_key = signed([*principal, "--task", str(task), "--slip", str(slip), "--expires",
                                            str(int(time.time()) + lasts), "--out", str(self.folder)]).split()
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
