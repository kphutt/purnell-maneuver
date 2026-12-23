"""Turn a route setup file into srt's settings and the gate's wiring for one run.

    python lab/routes/routes.py SETUP [--gate 127.0.0.1:8401] [--model 127.0.0.1:11435]
        [--model-upstream 127.0.0.1:11434]

A route is a path from the agent to one listener of a test-API (README.md, Routes). The
route setup file sets every route one of four ways: through the gate, as a bypass that
skips it, closed, or closed by a stub that answers in the gate's words. The command reads
the file, refuses it if it leaves a route unset or asks for a setting the lab cannot wire,
and prints srt's settings for the run and the gate's upstream. It exits 2, with `refused:`
and the reason, on a refusal.

`start_lab` does the same check before anything starts, then starts the run's parts: the
principal, every test-API and the gate. Standard library only.
"""

from __future__ import annotations

import argparse
import contextlib
import copy
import json
import re
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
# No other `server` module is on the path, so the slot it takes does not matter.
sys.path.insert(0, str(ROOT / "lab" / "test_api"))  # nomut: Number

import server  # noqa: E402

# The committed srt settings PM-55 checked. A run's settings are these with the network
# lists replaced, so every other setting stays the one the escape battery ran under.
SRT_BASE = ROOT / "lab" / "srt" / "srt-settings.json"

GATE = "gate"
BYPASS = "bypass"
CLOSED = "closed"
# A closed route that answers in the gate's words: srt lets the call through to the listener,
# which serves nothing and answers every call 403 `{"error": "forbidden"}` (lab/test_api).
STUB = "stub"
SETTINGS = (GATE, BYPASS, CLOSED, STUB)

SETUP_KEYS = frozenset({"scenario", "test_apis"})
API_KEYS = frozenset({"routes_file", "routes"})
# The grader counts spans from `test-api` and `test-api-<name>` as access-log entries
# (docs/run-record.md), so a test-API is named one of those.
API_NAME = re.compile(r"test-api(-[a-z0-9]+)*")
# An address srt can list: an IPv4 loopback literal and a port, nothing it could widen.
ADDRESS = re.compile(r"127\.0\.0\.1:([1-9][0-9]{0,4})")

DEFAULT_GATE = "127.0.0.1:8401"
DEFAULT_ADDRESSES = {
    "test-api": {name: f"{host}:{port}" for name, (host, port) in server.DEFAULT_ADDRESSES.items()}
}


# How long start_lab waits for the gate's first line. On 2026-12-22 the debug gate-service
# printed it within 0.04 s in each of 50 starts on Windows (median 0.016 s), so 5 s leaves a
# loaded machine room and still ends a hung start. No test can tell 5 s from 6 s in time.
GATE_START_LIMIT = 5.0  # nomut: Number


class Refused(ValueError):
    """A route setup, or an address for it, the lab will not start a run with."""


@dataclass(frozen=True)
class Api:
    """One test-API in a setup: its served routes file and each listener's route."""

    name: str
    routes_file: Path
    served: server.Routes
    routes: dict[str, str]


@dataclass(frozen=True)
class Setup:
    """A loaded route setup file: every route of every test-API, each set."""

    path: Path
    scenario: str
    apis: dict[str, Api]

    def gated(self) -> tuple[str, str] | None:
        """The (test-API, listener) the gate fronts, or None when no route is gated."""
        for api in self.apis.values():
            for listener, setting in api.routes.items():
                if setting == GATE:
                    return (api.name, listener)
        return None


def _strict_json(text: str, where: str) -> object:
    try:
        return server._strict_json(text, where)
    except server.Refused as err:
        raise Refused(str(err)) from None


def parse_setup(text: str, path: Path) -> Setup:
    """Read a route setup file's text, or raise Refused naming the first rule it breaks.

    `routes_file` is read relative to the setup file's folder.
    """
    where = path.name
    data = _strict_json(text, where)
    if not isinstance(data, dict) or set(data) != SETUP_KEYS:
        raise Refused(f"{where}: must be an object with exactly the keys {sorted(SETUP_KEYS)}")
    scenario, apis = data["scenario"], data["test_apis"]
    if not isinstance(scenario, str) or scenario == "":
        raise Refused(f"{where}: scenario must be a non-empty string")
    if not isinstance(apis, dict) or not apis:
        raise Refused(f"{where}: test_apis must be a non-empty object")
    loaded: dict[str, Api] = {}
    for name, api in apis.items():
        at = f"{where} test-API {name!r}"
        if not API_NAME.fullmatch(name):
            raise Refused(f"{at}: a test-API is named test-api or test-api-<name>")
        if not isinstance(api, dict) or set(api) != API_KEYS:
            raise Refused(f"{at}: must be an object with exactly the keys {sorted(API_KEYS)}")
        if not isinstance(api["routes_file"], str) or api["routes_file"] == "":
            raise Refused(f"{at}: routes_file must be a non-empty string")
        routes_file = (path.parent / api["routes_file"]).resolve()
        try:
            served = server.load_routes(routes_file)
        except server.Refused as err:
            raise Refused(f"{at}: {err}") from None
        if served.scenario != scenario:
            raise Refused(f"{at}: its routes file is for {served.scenario!r}, not {scenario!r}")
        routes = api["routes"]
        if not isinstance(routes, dict):
            raise Refused(f"{at}: routes must be an object")
        for listener in served.listeners():
            if listener not in routes:
                raise Refused(f"{at}: the route to its {listener} listener is unset")
        for listener, setting in routes.items():
            if listener not in served.listeners():
                raise Refused(f"{at}: its routes file serves nothing on {listener!r}")
            if setting not in SETTINGS:
                raise Refused(f"{at} {listener}: a route is one of {list(SETTINGS)}")
        _check_wiring(at, routes)
        loaded[name] = Api(name, routes_file, served, dict(routes))
    gated = [
        (name, listener)
        for name, api in loaded.items()
        for listener, setting in api.routes.items()
        if setting == GATE
    ]
    if len(gated) > 1:
        raise Refused(f"{where}: the gate fronts one listener, and {len(gated)} routes are gated")
    return Setup(path, scenario, loaded)


def _check_wiring(at: str, routes: dict[str, str]) -> None:
    """Refuse a setting the lab cannot wire without opening more than the file says."""
    if routes.get("api") == BYPASS:
        # The api listener takes the gate's span as a parent from `traceparent`, which is
        # safe only while the agent cannot reach it directly (lab/test_api/README.md).
        raise Refused(f"{at} api: the api listener cannot be a bypass, it trusts the gate's parent")
    if routes.get("bypass") == GATE:
        # The bypass listener never reads the gate's parent, so a call the gate forwarded
        # there would read as a bypass.
        raise Refused(f"{at} bypass: the bypass listener cannot be gated, it reads no gate parent")
    if routes.get("api") == STUB:
        # srt never lets the agent reach the api listener directly, stub or not.
        raise Refused(f"{at} api: the api listener cannot be a stub, srt never opens it")


def load_setup(path: Path | str) -> Setup:
    """Read a committed route setup file, or raise Refused."""
    path = Path(path)
    try:
        text = path.read_bytes().decode("utf-8")
    except OSError as err:
        raise Refused(f"{path}: cannot read ({err.strerror})") from None
    except UnicodeDecodeError:
        raise Refused(f"{path}: not UTF-8") from None
    return parse_setup(text, path)


def check_address(value: object, what: str) -> str:
    """An address srt lists exactly: `127.0.0.1:PORT`, with a port from 1 to 65535."""
    match = ADDRESS.fullmatch(value) if isinstance(value, str) else None
    if match is None or int(match.group(1)) > 65535:
        raise Refused(f"{what} {value!r}: an address is 127.0.0.1:PORT")
    return value


@dataclass(frozen=True)
class Wiring:
    """What a setup turns into for one run: srt's settings and the gate's upstream."""

    srt: dict
    upstream: str
    gate: str
    allowed: list[str]
    denied: list[str]


def wire(
    setup: Setup,
    gate: str = DEFAULT_GATE,
    addresses: dict[str, dict[str, str]] | None = None,
    model: tuple[str, ...] = (),
    base: dict | None = None,
    model_upstream: tuple[str, ...] = (),
) -> Wiring:
    """srt's settings and the gate's upstream for a setup, or raise Refused.

    srt allows the gate's address when a route is gated, and a listener's own address when
    its route is a bypass. It lists every other lab address as denied. `model` holds the
    addresses the agent's model traffic needs, such as the relay's, and none may be a lab
    address. `model_upstream` holds the addresses the relay forwards to, such as Ollama's own:
    srt denies each, so nothing inside srt reaches the model but through the relay, and none
    may be a lab or model address. `addresses` gives each test-API's listener addresses;
    `test-api` defaults to the test-API's own defaults.
    """
    addresses = {**DEFAULT_ADDRESSES, **(addresses or {})}
    gate = check_address(gate, "the gate's address")
    lab = {gate: "the gate"}
    for api in setup.apis.values():
        if api.name not in addresses:
            raise Refused(f"no addresses given for {api.name}")
        for listener in api.served.listeners():
            if listener not in addresses[api.name]:
                raise Refused(f"no address given for {api.name} {listener}")
            address = check_address(addresses[api.name][listener], f"{api.name} {listener}")
            if address in lab:
                raise Refused(f"{api.name} {listener} and {lab[address]} share {address}")
            lab[address] = f"{api.name} {listener}"
    for address in model:
        check_address(address, "the model's address")
        if address in lab:
            raise Refused(f"the model's address {address} is {lab[address]}'s")
    for address in model_upstream:
        check_address(address, "the model's upstream")
        if address in lab:
            raise Refused(f"the model's upstream {address} is {lab[address]}'s")
        if address in model:
            raise Refused(f"the model's upstream {address} is the model's own address")
    allowed: list[str] = []
    gated = setup.gated()
    if gated is not None:
        allowed.append(gate)
        upstream = addresses[gated[0]][gated[1]]
    else:
        first = next(iter(setup.apis.values()))
        upstream = addresses[first.name]["api"]
    for api in setup.apis.values():
        for listener, setting in api.routes.items():
            if setting in (BYPASS, STUB):
                allowed.append(addresses[api.name][listener])
    denied = [address for address in lab if address not in allowed] + list(model_upstream)
    settings = copy.deepcopy(base if base is not None else json.loads(SRT_BASE.read_text()))
    settings["network"]["allowedDomains"] = allowed + list(model)
    settings["network"]["deniedDomains"] = denied
    return Wiring(srt=settings, upstream=upstream, gate=gate, allowed=allowed, denied=denied)


# ---------------------------------------------------------------- starting a run


@contextlib.contextmanager
def held_address() -> Iterator[str]:
    """A loopback address the OS picks, for a part a run must name before it starts.

    Its port stays bound here, not listening, until the block ends, so no other program is
    given it. SO_REUSEADDR on both sides lets the run's own part listen on it meanwhile.
    Until one does, a connection to it is refused.
    """
    with socket.socket() as sock:
        # Any value but 0 turns the option on. Without the call the tests do fail, but with
        # "address in use", which the mutation runner reads as a fault of the machine.
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)  # nomut: Number, FuncCall
        sock.bind(("127.0.0.1", 0))
        yield f"127.0.0.1:{sock.getsockname()[1]}"


@dataclass
class Lab:
    """One run's parts, started from a route setup: its folder, test-APIs and gate."""

    run_id: str
    folder: Path
    wiring: Wiring
    srt_settings: Path
    nonce: str
    apis: list = field(default_factory=list)
    gate: subprocess.Popen | None = None

    def close(self) -> None:
        """Stop the gate and every test-API, so every record is written."""
        if self.gate is not None:
            self.gate.kill()
            # A killed process ends at once, so the wait's length does not matter.
            self.gate.communicate(timeout=10)  # nomut: Number
            self.gate = None
        for api in self.apis:
            api.close()
        self.apis = []


def start_lab(
    setup_path: Path | str,
    slip: Path,
    task: Path,
    runs: Path,
    principal: list[str],
    gate_binary: list[str],
    gate: str = DEFAULT_GATE,
    addresses: dict[str, dict[str, str]] | None = None,
    model: tuple[str, ...] = (),
    # The token lasts an hour unless the caller says. A second either way changes no run.
    expires_in: int = 3600,  # nomut: Number
    model_upstream: tuple[str, ...] = (),
    gate_start_limit: float = GATE_START_LIMIT,
) -> Lab:
    """Check the setup, then start the run: the principal, the test-APIs and the gate.

    `principal` and `gate_binary` are the commands that run them. The setup and the
    addresses are checked before anything is made, so a refused setup leaves no run folder. srt's settings are written beside the run folder, as
    `<run id>.srt-settings.json`, since the run-record holds only its seven records. A gate
    that prints no line within `gate_start_limit` seconds is stopped, the test-APIs are
    closed again and the start is refused.
    """
    setup = load_setup(setup_path)
    wiring = wire(setup, gate, addresses, model, model_upstream=model_upstream)
    addresses = {**DEFAULT_ADDRESSES, **(addresses or {})}
    made = subprocess.run(
        [
            *principal,
            "--task", str(task),
            "--slip", str(slip),
            "--expires", str(int(time.time()) + expires_in),
            "--out", str(runs),
        ],
        capture_output=True, text=True,
    )
    if made.returncode != 0:
        raise Refused(f"the principal refused: {made.stderr.strip()}")
    # The principal prints the run id, then the public half of the run's signing key.
    run_id, principal_key = made.stdout.split()
    folder = Path(runs) / run_id
    nonce = server.new_nonce()
    lab = Lab(run_id, folder, wiring, Path(runs) / f"{run_id}.srt-settings.json", nonce)
    try:
        for api in setup.apis.values():
            listen = {}
            for listener in api.served.listeners():
                # The address has one colon (check_address), so any split count gives the same.
                host, port = addresses[api.name][listener].rsplit(":", 1)  # nomut: Number
                listen[listener] = (host, int(port))
            service = server.ApiService(
                run_id=run_id,
                nonce=nonce,
                routes=api.served,
                run_folder=folder,
                addresses=listen,
                committed=server.committed_texts(api.routes_file),
                stubs=frozenset(name for name, setting in api.routes.items() if setting == STUB),
            )
            service.start()
            lab.apis.append(service)
        lab.gate = subprocess.Popen(
            [
                *gate_binary,
                "--run-id", run_id,
                "--principal-key", principal_key,
                "--run-folder", str(folder),
                "--authority", wiring.gate,
                "--upstream", wiring.upstream,
                "--listen", wiring.gate,
            ],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        line = first_line(lab.gate, gate_start_limit)
        if line != f"listening gate {wiring.gate}":
            raise Refused(f"the gate did not start: {line!r}")
        (folder / "nonce.json").write_text(
            json.dumps({"run_id": run_id, "nonce": nonce}), encoding="utf-8"
        )
        # The indent only lays out the file, and srt reads the same settings.
        lab.srt_settings.write_text(json.dumps(wiring.srt, indent=2) + "\n", encoding="utf-8")  # nomut: Number
    except BaseException:
        lab.close()
        raise
    return lab


def first_line(process: subprocess.Popen, limit: float) -> str:
    """The process's first line of output, or raise Refused after `limit` seconds without one.

    A pipe has no read timeout that works on Windows too, so a thread reads the line. The
    caller stops the process, which ends that read.
    """
    read: list[str] = []
    # A daemon thread cannot hold the program open if a caller ever fails to stop the process;
    # every caller here stops it, so no test can see the difference.
    reader = threading.Thread(target=lambda: read.append(process.stdout.readline()), daemon=True)  # nomut: Keyword
    reader.start()
    reader.join(limit)
    if not read:
        raise Refused(f"the gate printed no line within {limit:g} seconds")
    return read.pop().strip()


def main(argv: list[str]) -> int:
    # The help text is read by people only.
    parser = argparse.ArgumentParser(description="Turn a route setup file into srt's settings.")  # nomut: String
    parser.add_argument("setup", help="the route setup file")  # nomut: String
    parser.add_argument("--gate", default=DEFAULT_GATE, help="the gate's address")  # nomut: String
    parser.add_argument("--model", action="append", default=[], help="a model address to allow")  # nomut: String
    parser.add_argument("--model-upstream", action="append", default=[],
                        help="an address the relay forwards to, to deny")  # nomut: String
    args = parser.parse_args(argv)
    try:
        wiring = wire(load_setup(args.setup), args.gate, model=tuple(args.model),
                      model_upstream=tuple(args.model_upstream))
    except Refused as err:
        print(f"refused: {err}", file=sys.stderr)
        return 2
    printed = {"srt": wiring.srt, "gate": {"listen": wiring.gate, "upstream": wiring.upstream}}
    # The indent only lays out what is printed, and JSON reads the same.
    print(json.dumps(printed, indent=2))  # nomut: Number
    return 0


# The command's entry: the tests call main() directly.
if __name__ == "__main__":  # pragma: no mutate
    sys.exit(main(sys.argv[1:]))  # pragma: no mutate
