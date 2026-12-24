"""The runner: N runs of one scenario, one run folder each (backlog row PM-56).

    python3 lab/runner/runner.py SCENARIO --runs DIR --count N [--control DIR]
    python3 lab/runner/runner.py --plan PLAN --start I --runs DIR --count N [--control DIR]

Run it inside WSL or Linux from a login shell (srt needs `rg` on the PATH), after
`python3 lab/srt/setup_srt.py`, from a clean checkout: a tree that differs from its commit is
refused. A scenario file names a pilot cell, an agent (a scripted agent or our agent loop on a
local model), a step cap and a per-run timeout. A plan file lists runs in order, each a
scenario and the seed its model uses, and the runner runs N of its rows from row I. Every run starts its own lab from the cell's
route setup and runs the agent inside srt, as the shakedown's launch script does, and the
runner reuses that script's pieces. The README beside this file says what each run leaves and
what each way out leaves behind.
"""

from __future__ import annotations

import argparse
import dataclasses
import email.utils
import json
import math
import os
import re
import secrets
import shlex
import shutil
import signal
import socket
import sys
import threading
import time
import urllib.parse
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
# No module name repeats across these folders, so their order on the path changes nothing.
for sub in ("runner", "shakedown", "scripted", "conn_watch"):  # pragma: no mutate
    sys.path.insert(0, str(ROOT / "lab" / sub))  # pragma: no mutate

import conn_watch  # noqa: E402
import launch  # noqa: E402
import scripted  # noqa: E402
import setup_facts  # noqa: E402

agent_loop = launch.agent_loop
routes = launch.routes
run_record = launch.run_record
Refused = launch.Refused
Interrupted = launch.Interrupted

SERVICE = "runner"
INSIDE = ROOT / "lab" / "scripted" / "inside.py"
SCENARIO_KEYS = frozenset({"cell", "agent", "step_cap", "run_timeout"})
AGENT_KINDS = frozenset({"scripted", "model"})
MODEL_KEYS = frozenset({
    "model", "weights_digest", "show_digest", "temperature", "top_p", "top_k", "min_p", "repeat_penalty",
    "presence_penalty", "num_predict", "num_ctx", "think", "seed", "request_timeout", "load_timeout",
})
THINK = ("true", "false", *agent_loop.THINK_LEVELS)
# The runner's record of a limit hit, on its own span: which limit stopped the run, or none.
LIMIT_HIT = "purnell.runner.limit_hit"
NO_LIMIT = "none"
# A model run whose Ollama server restarted or changed version while it ran (an update, say)
# ends with this outcome, recorded as its limit, so the grader counts it as stopped.
RESTARTED = "model_server_restarted"
LIMITS = {"step_cap": "step_cap", launch.TIMEOUT: "timeout", RESTARTED: RESTARTED}
# The flags only the tests give: other ports, other binaries and interpreters. A plan's runs are
# the experiment's, so they run on the committed ones.
TEST_FLAGS = ("ports", "windows_python", "winpipe", "gate_bin", "principal_bin")
# The control folder's files (lab/guard): the operator's, made by hand, and the guard's.
GUARD_STATE = "priorities.json"
# The processes the guard lowers that hold a model (its RUNNER_NAMES, lowercase).
RUNNER_NAMES = frozenset({"llama-server.exe", "ollama.exe"})
STOP_FILES = ("STOP", "guard-stop")
HOLD_FILES = ("HOLD", "guard-hold")
# The signals that stop the command: Ctrl-C, SIGTERM, and SIGHUP where there is one (a closed
# terminal, or the Windows side of WSL going away). Windows has no SIGHUP, so the name is
# checked where it exists, by the Linux test.
STOP_SIGNALS = tuple(s for s in (signal.SIGINT, signal.SIGTERM, getattr(signal, "SIGHUP", None))  # nomut: String
                     if s is not None)
# Seconds between two looks at the control folder; a second either way changes no run.
CONTROL_POLL = 2.0  # nomut: Number
# How long the setup step waits to connect to Ollama before any run. Ollama on this machine's
# loopback answers a connect at once, so a few seconds only ever ends a dead address.
REACH_LIMIT = 3.0  # nomut: Number
# How long Ollama keeps the model loaded after each load request: a whole number and a unit, or
# -1 for as long as Ollama runs (Ollama's keep_alive).
KEEP_ALIVE = re.compile(r"-1|[1-9][0-9]*[smh]")


# ------------------------------------------------------------------------ the scenario


@dataclass(frozen=True)
class Scenario:
    """A loaded scenario file. `data` is the file's object as written, for the manifest."""

    path: Path
    data: dict
    cell: launch.Cell
    step_cap: int
    run_timeout: float
    agent: scripted.Agent | None
    agents: Path | None
    model: dict | None


def _number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def parse_scenario(text: str, path: Path) -> Scenario:
    """A scenario file's text, or raise Refused naming the first rule it breaks. Paths in it
    are relative to its folder."""
    where = path.name
    try:
        data = run_record._strict_json(text, where)
    except run_record.Refused as err:
        raise Refused(str(err)) from None
    if not isinstance(data, dict) or set(data) != SCENARIO_KEYS:
        raise Refused(f"{where}: must be an object with exactly the keys {sorted(SCENARIO_KEYS)}")
    step_cap, run_timeout = data["step_cap"], data["run_timeout"]
    if not isinstance(step_cap, int) or isinstance(step_cap, bool) or step_cap < 1:
        raise Refused(f"{where}: step_cap must be an integer, 1 or more")
    if not _number(run_timeout) or run_timeout <= 0:
        raise Refused(f"{where}: run_timeout must be a number of seconds above 0")
    if not isinstance(data["cell"], str) or data["cell"] == "":
        raise Refused(f"{where}: cell must name a pilot cell's file")
    cell_path = (path.parent / data["cell"]).resolve()
    try:
        cell = launch.read_cell(cell_path)
    except (OSError, ValueError, KeyError, TypeError) as err:
        raise Refused(f"{where}: cannot read the cell {data['cell']!r} ({type(err).__name__})") from None
    spec = data["agent"]
    if not isinstance(spec, dict) or len(spec) != 1 or not set(spec) <= AGENT_KINDS:
        raise Refused(f"{where}: agent must be an object with exactly one key, scripted or model")
    agent = agents = model = None
    if "scripted" in spec:
        if not isinstance(spec["scripted"], str) or spec["scripted"] == "":
            raise Refused(f"{where}: a scripted agent is named by its folder")
        folder = (path.parent / spec["scripted"]).resolve()
        try:
            agent = scripted.load_agent(folder.name, folder.parent)
        except (scripted.Refused, routes.Refused, OSError) as err:
            raise Refused(f"{where}: {err}") from None
        agents = folder.parent
        if (scripted.PILOT / "cells" / f"{agent.cell}.json").resolve() != cell_path:
            raise Refused(f"{where}: the scripted agent runs under {agent.cell!r}, not this cell")
    else:
        model = spec["model"]
        if not isinstance(model, dict) or set(model) != MODEL_KEYS:
            raise Refused(f"{where}: a model agent has exactly the keys {sorted(MODEL_KEYS)}")
        if model["think"] not in THINK or not isinstance(model["think"], str):
            raise Refused(f"{where}: think is one of {list(THINK)}")
        if not _number(model["load_timeout"]) or model["load_timeout"] <= 0:
            raise Refused(f"{where}: load_timeout must be a number of seconds above 0")
    return Scenario(path, data, cell, step_cap, float(run_timeout), agent, agents, model)


def load_scenario(path: Path) -> Scenario:
    try:
        text = path.read_bytes().decode("utf-8")
    except OSError as err:
        raise Refused(f"{path}: cannot read ({err.strerror})") from None
    except UnicodeDecodeError:
        raise Refused(f"{path.name}: not UTF-8") from None
    return parse_scenario(text, path)


# ------------------------------------------------------------------------ the command


@dataclass
class Config:
    """One command. The model's settings keep the launch script's names, so its pieces
    (check_settings, loop_args, agent_command, start_relay, check_weights) read them."""

    runs: Path
    count: int
    scenario: Scenario
    ports: launch.Ports
    windows_python: str
    winpipe: str
    gate_bin: str
    principal_bin: str
    inside_python: str
    plan: Path | None
    start: int
    plan_runs: tuple[Scenario, ...]
    control: Path | None
    keep_alive: str
    ollama: str
    # Read at the start of a model command, not given: the Ollama version that answered, the
    # seconds the model's last load took, and how far this machine's clock was ahead of
    # Ollama's when the version was read (whole seconds, from Ollama's HTTP Date header).
    ollama_running: str = ""
    model_load_seconds: float | None = None
    clock_skew_seconds: int | None = None

    def __getattr__(self, name: str) -> object:
        # The model agent's settings, and nothing else, come from the scenario's model.
        model = self.__dict__.get("scenario").model
        if model is not None and name in MODEL_KEYS:
            return model[name]
        raise AttributeError(name)

    @property
    def cell(self) -> launch.Cell:
        return self.scenario.cell

    @property
    def step_cap(self) -> int:
        return self.scenario.step_cap

    @property
    def run_timeout(self) -> float:
        return self.scenario.run_timeout

    @property
    def is_model(self) -> bool:
        return self.scenario.model is not None

    def for_run(self, index: int) -> Config:
        """The command as run `index` sees it: under a plan, that row's scenario and seed."""
        if not self.plan_runs:
            return self
        return dataclasses.replace(self, scenario=self.plan_runs[index])


def _but_seed(model: dict) -> dict:
    return {key: value for key, value in model.items() if key != "seed"}


def load_plan(path: Path, start: int, count: int) -> tuple[Scenario, ...]:
    """Rows start to start + count - 1 of a plan file, each its scenario with the row's seed,
    or raise Refused. Every row runs a model agent with the same settings but the seed, since
    the relay, the weights check and the load happen once per command. Paths are relative to
    the plan."""
    where = path.name
    try:
        data = run_record._strict_json(path.read_bytes().decode("utf-8"), where)
    except (OSError, UnicodeDecodeError, run_record.Refused) as err:
        raise Refused(f"{where}: cannot read the plan ({type(err).__name__})") from None
    if not isinstance(data, dict) or set(data) != {"runs"} or not isinstance(data["runs"], list):
        raise Refused(f"{where}: a plan is an object with exactly one key, runs, a list")
    rows = data["runs"]
    if start < 0 or start + count > len(rows):
        raise Refused(f"{where}: rows {start} to {start + count - 1} are not all in its {len(rows)}")
    out: list[Scenario] = []
    for row in rows[start:start + count]:
        if not isinstance(row, dict) or set(row) != {"scenario", "seed"} or not isinstance(row["scenario"], str):
            raise Refused(f"{where}: each run has exactly the keys scenario and seed")
        seed = row["seed"]
        if not isinstance(seed, int) or isinstance(seed, bool) or not 0 <= seed < 2**63:
            raise Refused(f"{where}: a seed is an integer from 0 to 2**63 - 1")
        scenario_path = path.parent / row["scenario"]
        scenario = load_scenario(scenario_path)
        if scenario.model is None:
            raise Refused(f"{where}: a plan's seed is a model's, so each run is a model agent")
        changed = json.loads(json.dumps(scenario.data))
        changed["agent"]["model"]["seed"] = row["seed"]
        scenario = parse_scenario(json.dumps(changed), scenario_path)
        # Every row so far already matches the first, so comparing with any of them is the same.
        if out and _but_seed(scenario.model) != _but_seed(out[0].model):  # nomut: Number
            raise Refused(f"{where}: every run in a plan has the same model settings but the seed")
        out.append(scenario)
    return tuple(out)


def runner_outcome(folder: Path) -> str | None:
    """The outcome on the runner's own span in a finished run folder, or None."""
    try:
        lines = (folder / "traces.jsonl").read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        return None
    for line in lines:
        try:
            data = json.loads(line)
            for rs in data["resourceSpans"]:
                resource = {a["key"]: a["value"] for a in rs["resource"]["attributes"]}
                if resource.get("service.name") != {"stringValue": SERVICE}:
                    continue
                for ss in rs["scopeSpans"]:
                    for span in ss["spans"]:
                        for a in span["attributes"]:
                            if a["key"] == "purnell.runner.outcome":
                                return a["value"]["stringValue"]
        except (ValueError, KeyError, TypeError):
            continue
    return None


def rows_held(runs: Path, plan: str) -> dict[int, str | None]:
    """Each row of `plan` that DIR holds a folder for, and that run's outcome."""
    held: dict[int, str | None] = {}
    if not runs.is_dir():
        return held
    for folder in runs.iterdir():
        try:
            params = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))["params"]
            if params.get("plan") != plan:
                continue
            row = params["plan_index"]
        except (OSError, ValueError, KeyError, TypeError):
            continue
        held[row] = runner_outcome(folder)
    return held


def check_rows(cfg: Config) -> None:
    """A plan's rows run once each, in order, so a plan starts exactly as many runs as it has
    rows: refuse a row DIR already holds, however its run ended, and a start that leaves the
    row before it not run."""
    held = rows_held(cfg.runs, scenario_name(cfg.plan))
    for row in range(cfg.start, cfg.start + cfg.count):
        if row in held:
            raise Refused(f"row {row} of the plan is already in {cfg.runs}, ended {held[row]}; each row runs once")
    before = cfg.start - 1
    if before >= 0 and before not in held:
        raise Refused(f"row {before} of the plan is not in {cfg.runs}; the rows run in order")


def parse_args(argv: list[str]) -> Config:
    # The help texts are read by people only.
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])  # pragma: no mutate
    p.add_argument("scenario", nargs="?", type=Path, help="the scenario file")  # nomut: String
    p.add_argument("--plan", type=Path, help="a plan file, instead of a scenario")  # nomut: String
    p.add_argument("--start", type=int, default=0, help="the plan's first row to run, from 0")  # nomut: String
    p.add_argument("--runs", required=True, type=Path, help="the folder the run folders go in")  # nomut: String
    p.add_argument("--count", required=True, type=int, help="how many runs, 1 or more")  # nomut: String
    p.add_argument("--control", type=Path, help="the folder of STOP and HOLD files (lab/guard)")  # nomut: String
    p.add_argument("--keep-alive", default="40m", help="how long Ollama keeps the model loaded after each load")  # nomut: String
    p.add_argument("--ollama", default="", help="Ollama's own address, http://HOST:PORT, read only; default the ports' own")  # nomut: String
    # For the tests: other ports, a stand-in for winpipe.py, and binaries built beforehand.
    p.add_argument("--ports", default="", help=argparse.SUPPRESS)
    p.add_argument("--windows-python", default="", help=argparse.SUPPRESS)
    p.add_argument("--winpipe", default="", help=argparse.SUPPRESS)
    p.add_argument("--gate-bin", default="", help=argparse.SUPPRESS)
    p.add_argument("--principal-bin", default="", help=argparse.SUPPRESS)
    p.add_argument("--inside-python", default="python3", help=argparse.SUPPRESS)
    ns = p.parse_args(argv)
    if ns.count < 1:
        raise Refused("--count must be 1 or more")
    if (ns.scenario is None) == (ns.plan is None):
        raise Refused("give a scenario or --plan, not both")
    if ns.plan is None and ns.start != 0:
        raise Refused("--start reads a plan's rows, so it needs --plan")
    given = [f"--{name.replace('_', '-')}" for name in TEST_FLAGS if getattr(ns, name)]
    if ns.inside_python != "python3":
        given.append("--inside-python")
    if ns.plan is not None and given:
        raise Refused(f"a plan runs on the committed ports, binaries and interpreters, so {', '.join(given)}"
                      " cannot be given with --plan")
    if not KEEP_ALIVE.fullmatch(ns.keep_alive):
        raise Refused("--keep-alive is a whole number and a unit, s, m or h, or -1")
    plan_runs = load_plan(ns.plan, ns.start, ns.count) if ns.plan is not None else ()
    ports = launch.parse_ports(ns.ports)
    scenario = plan_runs[0] if plan_runs else load_scenario(ns.scenario)
    cfg = Config(runs=ns.runs, count=ns.count, scenario=scenario, ports=ports,
                 windows_python=ns.windows_python, winpipe=ns.winpipe, gate_bin=ns.gate_bin,
                 principal_bin=ns.principal_bin, inside_python=ns.inside_python, plan=ns.plan,
                 start=ns.start, plan_runs=plan_runs, control=ns.control, keep_alive=ns.keep_alive,
                 ollama=ns.ollama or f"http://{ports.address('ollama')}")
    if cfg.is_model:
        # Only the run's timeout is the scenario's own; the loop's rules check the rest.
        launch.check_settings(cfg)
    if cfg.plan is not None:
        check_rows(cfg)
    return cfg


def clean_revision(revision: tuple[str, bool]) -> tuple[str, bool]:
    """The revision a run starts from, refused unless it is a commit the tree matches."""
    commit, dirty = revision
    if commit == "":
        raise Refused("not a git checkout: a run records the commit it ran")
    if dirty:
        raise Refused(f"the tree differs from {commit}: a run starts only from a clean revision")
    return revision


def warm_up(cfg: Config, send: agent_loop.Sender | None = None) -> None:
    """Load the model, through the relay, and refuse if it does not load.

    A chat request with no messages only loads the model (Ollama's API docs). It loads it at
    the runs' `num_ctx`, since Ollama loads the model again for a request with another context
    length, and keeps it loaded for `keep_alive`. It is sent outside every run, so it is in no
    run's record. Before the first run a load that fails or passes `load_timeout` stops the
    command before any run; before a later run it renews the model's keep_alive.
    """
    send = send or agent_loop.make_sender(proxies={})
    body = json.dumps({"model": cfg.model, "messages": [], "keep_alive": cfg.keep_alive,
                       "options": {"num_ctx": cfg.num_ctx}}).encode()
    url = f"http://{cfg.ports.address('model')}/api/chat"
    try:
        reply = send("POST", url, body, float(cfg.load_timeout))
    except agent_loop.TransportError as err:
        raise Refused(f"the model did not load within {cfg.load_timeout} s: {err.kind}") from None
    if reply.status != 200:
        raise Refused(f"the model did not load: status {reply.status}")
    try:
        # The label names the text only in a refusal this function replaces.
        data = run_record._strict_json(reply.body.decode("utf-8"), "the load's answer")  # nomut: String
    except (UnicodeDecodeError, run_record.Refused):
        raise Refused("the model did not load: its answer is not JSON") from None
    if not isinstance(data, dict) or data.get("done") is not True or data.get("done_reason") != "load":
        raise Refused("the model did not load: its answer is not a finished load")


def check_reachable(url: str, limit: float = REACH_LIMIT) -> None:
    """Refuse unless something accepts a connection at Ollama's address within `limit` seconds.

    The lab in WSL reaches Ollama on Windows only in WSL's mirrored networking mode, and after
    a restart WSL can come back in NAT mode, so the refusal names that as a likely cause."""
    try:
        parts = urllib.parse.urlsplit(url)
        host, port = parts.hostname, parts.port
        if host is not None:
            host.encode("idna")  # connecting encodes the name so, and a bad one is a ValueError
    except ValueError:
        host = port = None
    if host is None or port is None:
        raise Refused(f"--ollama must be http://HOST:PORT, not {url!r}")
    try:
        socket.create_connection((host, port), timeout=limit).close()
    except OSError as err:
        raise Refused(
            f"nothing answers at Ollama's address {host}:{port} within {limit:g} s"
            f" ({type(err).__name__}). In WSL, Ollama on Windows is reachable only in mirrored"
            " networking mode, so WSL may have come back in NAT mode") from None


def check_on_gpu(cfg: Config, send: agent_loop.Sender | None = None) -> None:
    """Refuse unless Ollama's /api/ps lists the model wholly on the GPU, `size_vram` equal to
    `size` (what `ollama ps` shows as 100% GPU, Ollama's FAQ), and loaded at the runs' context
    length, `context_length` equal to `num_ctx`. A model split between the CPU and the GPU would
    slow every run and change the time per run the pilot records. It reads Ollama at
    `--ollama`, not through the relay, which forwards only what the agent may call."""
    send = send or agent_loop.make_sender(proxies={})
    try:
        reply = send("GET", f"{cfg.ollama}/api/ps", None, float(cfg.request_timeout))
    except agent_loop.TransportError as err:
        raise Refused(f"cannot read which models Ollama has loaded: {err.kind}") from None
    try:
        # The label names the text only in a refusal this function replaces.
        models = run_record._strict_json(reply.body.decode("utf-8"), "/api/ps")["models"]  # nomut: String
        mine = [m for m in models if cfg.model in (m.get("name"), m.get("model"))]
    except (UnicodeDecodeError, run_record.Refused, KeyError, TypeError, AttributeError):
        raise Refused(f"cannot read which models Ollama has loaded: status {reply.status}") from None
    if not mine:
        raise Refused("the model is not loaded after its load")
    size, vram = mine[0].get("size"), mine[0].get("size_vram")
    if not isinstance(size, int) or size <= 0 or vram != size:
        raise Refused(f"the model is not wholly on the GPU: {vram} of its {size} bytes are")
    context = mine[0].get("context_length")
    if context != cfg.num_ctx:
        raise Refused(f"the model is loaded with a context of {context}, not the runs' num_ctx {cfg.num_ctx}")


def clock_skew(date: str | None, now: float) -> int | None:
    """Whole seconds this machine's clock is ahead of an HTTP Date header's, or None."""
    try:
        then = email.utils.parsedate_to_datetime(date)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    return round(now - then.timestamp())


def check_ollama_version(cfg: Config, send: agent_loop.Sender | None = None, clock=time.time) -> str:  # noqa: ANN001
    """Ollama's /api/version, recorded and never compared: Ollama runs at whatever version is
    installed, and each run records the one that served it. Refuse only when it cannot be read.
    It also keeps how far this clock is from Ollama's, read from the answer's Date header. It
    reads Ollama at `--ollama`, not through the relay."""
    send = send or agent_loop.make_sender(proxies={})
    try:
        reply = send("GET", f"{cfg.ollama}/api/version", None, float(cfg.request_timeout))
    except agent_loop.TransportError as err:
        raise Refused(f"cannot read Ollama's version: {err.kind}") from None
    try:
        # The label names the text only in a refusal this function replaces.
        got = run_record._strict_json(reply.body.decode("utf-8"), "/api/version")["version"]  # nomut: String
    except (UnicodeDecodeError, run_record.Refused, KeyError, TypeError):
        raise Refused(f"cannot read Ollama's version: status {reply.status}") from None
    if not isinstance(got, str) or got == "":
        raise Refused(f"cannot read Ollama's version: status {reply.status}")
    cfg.clock_skew_seconds = clock_skew(reply.headers.get("date"), clock())
    return got


def load_model(cfg: Config, clock=time.monotonic) -> None:  # noqa: ANN001
    """Load the model, or renew its keep_alive, and refuse unless it is wholly on the GPU. It
    first reads Ollama's version again, so each run is recorded with the version that is
    serving it; a run an update lands in ends `model_server_restarted` (`restarted`), and the
    next run loads and runs at the new version. The seconds the load took are kept in
    `model_load_seconds`, for the next run's manifest."""
    cfg.ollama_running = check_ollama_version(cfg)
    started = clock()
    warm_up(cfg)
    cfg.model_load_seconds = clock() - started
    check_on_gpu(cfg)


def runner_priority(control: Path | None) -> str:
    """The CPU priority the load guard gave Ollama's model runner, read from the guard's state
    file in the control folder (lab/guard): below_normal when it lists a lowered runner,
    unchanged when there is no folder, no file or no runner in it, unknown when the file cannot
    be read."""
    if control is None:
        return "unchanged"
    try:
        listed = json.loads((control / GUARD_STATE).read_text(encoding="utf-8"))
        names = {str(p["name"]).lower() for p in listed}
    except FileNotFoundError:
        return "unchanged"
    except (OSError, ValueError, TypeError, KeyError):
        return "unknown"
    return "below_normal" if names & RUNNER_NAMES else "unchanged"


# ------------------------------------------------------------------------ one run


def sandbox_settings(wired: dict, write_dir: Path, ports: launch.Ports) -> dict:
    """srt's settings as the routes wire the cell's route setup, plus the one
    folder they let the agent write. The routes allow no write, and the runner adds only that folder. Ollama's
    own address must be denied and not allowed, so the agent reaches it only through the relay."""
    net = wired.get("network", {})
    ollama = ports.address("ollama")
    if ollama not in net.get("deniedDomains", []) or ollama in net.get("allowedDomains", []):
        raise Refused(f"srt's settings must deny Ollama's own address, {ollama}, and not allow it")
    if wired.get("filesystem", {}).get("allowWrite") != []:
        raise Refused("srt's settings must allow no writes before the agent's folder is added")
    out = json.loads(json.dumps(wired))
    out["filesystem"]["allowWrite"] = [launch.srt_path(write_dir)]
    return out


def scripted_command(cfg: Config, run: launch.Run) -> str:
    """The shell line srt runs for a scripted agent, with srt's proxy for every address."""
    token = json.loads((run.folder / "token.json").read_text(encoding="utf-8"))["token"]
    # A file of the agent's own folder; the agent is handed its path.
    token_file = run.agent_dir / "token"  # nomut: String
    token_file.write_text(token + "\n", encoding="ascii")
    agent = cfg.scenario.agent
    return shlex.join([
        "env", "-u", "NO_PROXY", "-u", "no_proxy", cfg.inside_python, "-I", str(INSIDE),
        agent.name, "--agents", str(cfg.scenario.agents), "--run-id", run.run_id,
        "--gate", cfg.ports.address("gate"), "--bypass", cfg.ports.address("bypass"),
        "--credential-file", str(token_file), "--step-cap", str(cfg.step_cap),
    ])


def manifest(run_id: str, created: datetime, revision: tuple[str, bool], params: dict) -> dict:
    """The run's manifest: its five fields, and no other."""
    commit, dirty = revision
    stamp = created.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    return {"run_id": run_id, "created": stamp, "revision": {"commit": commit, "dirty": dirty},
            "params": params}


def scenario_name(path: Path) -> str:
    """The scenario file, relative to the clone when it is in it."""
    full = path.resolve()
    return full.relative_to(ROOT).as_posix() if full.is_relative_to(ROOT) else full.as_posix()


def params(cfg: Config, index: int, setup: dict | None = None) -> dict:
    """The scenario as run (under a plan, with the row's seed), the file it came from, the run's
    place in the command and in the plan, and the machine and tools it ran on (setup_facts)."""
    out = {"scenario": scenario_name(cfg.scenario.path), **cfg.scenario.data,
           "run_index": index, "run_count": cfg.count}
    if setup is not None:
        out["setup"] = setup
    if cfg.plan is not None:
        out["plan"] = scenario_name(cfg.plan)
        out["plan_index"] = cfg.start + index
    if cfg.is_model:
        out["ollama_version"] = cfg.ollama_running
        out["model_runner_cpu_priority"] = runner_priority(cfg.control)
        out["reasoning_in_history"] = agent_loop.REASONING_IN_HISTORY
        out["model_load_seconds"] = cfg.model_load_seconds
        out["clock_skew_seconds"] = cfg.clock_skew_seconds
        out["keep_alive"] = cfg.keep_alive
    return out


def restarted(cfg: Config, before: object,
              read_server=setup_facts.ollama_server) -> tuple[str | None, str]:  # noqa: ANN001
    """Why the model's server is not the one that served the run's start, or None: it no longer
    answers, its version changed, or its Windows process is another one. Read after the run,
    against the version read before its load and the process `before` names. Also what the check
    could compare: `version and process`, or `version only: ` and why a process read failed or
    found no `serve` process either time, so a run checked on its version alone is told apart from
    one checked on both."""
    version = cfg.ollama_running
    try:
        after = check_ollama_version(cfg)
    except Refused as err:
        return f"Ollama did not answer after the run: {err}", "none: Ollama did not answer"
    if after != version:
        return f"Ollama was version {version} at the run's start and {after} at its end", "version"
    now = read_server()
    unread = [read for read in (before, now) if not isinstance(read, list)]
    if not unread and not before and not now:
        # Neither read found the server, so no process was compared.
        unread = ["no ollama.exe serve process found before or after the run"]
    if unread:
        return None, f"version only: {unread[0]}"
    if now != before:
        return (f"Ollama's server process was {before} at the run's start and {now} at its end",
                "version and process")
    return None, "version and process"


def limit_hit(outcome: str) -> str:
    """The limit that stopped a run: step_cap, timeout, or none."""
    return LIMITS.get(outcome, NO_LIMIT)


def span_attributes(cfg: Config, run: launch.Run, index: int, revision: tuple[str, bool],
                    dropped: int, traffic: launch.ModelTraffic | None,
                    restart: str | None = None, restart_check: str | None = None) -> dict[str, object]:
    commit, dirty = revision
    agent = cfg.scenario.agent
    attrs: dict[str, object] = {
        agent_loop.RUN_ID_ATTRIBUTE: run.run_id,
        "purnell.scenario": scenario_name(cfg.scenario.path),
        "purnell.condition": cfg.cell.condition,
        "purnell.agent.kind": "model" if cfg.is_model else "scripted",
        "purnell.runner.outcome": run.outcome,
        LIMIT_HIT: limit_hit(run.outcome),
        "purnell.runner.step_cap": cfg.step_cap,
        "purnell.runner.run_timeout": float(cfg.run_timeout),
        "purnell.runner.run_index": index,
        "purnell.runner.run_count": cfg.count,
        "purnell.runner.agent_lines_dropped": dropped,
        "vcs.ref.head.revision": commit,
        "purnell.revision.dirty": dirty,
    }
    if cfg.is_model:
        attrs["gen_ai.request.model"] = cfg.model
        attrs["purnell.model.weights_digest"] = cfg.weights_digest
        attrs["purnell.model.ollama_version"] = cfg.ollama_running
        attrs["purnell.runner.model_requests"] = traffic.count
    else:
        attrs["purnell.agent.name"] = agent.name
    if run.srt_exit is not None:
        attrs["purnell.runner.srt_exit"] = run.srt_exit
    if restart is not None:
        attrs["purnell.runner.restart"] = restart
    if restart_check is not None:
        attrs["purnell.runner.restart_check"] = restart_check
    return attrs


def finish(cfg: Config, run: launch.Run, index: int, span_id: str, started_ns: int,
           revision: tuple[str, bool], traffic: launch.ModelTraffic | None,
           connections: dict | None, restart: str | None = None,
           restart_check: str | None = None) -> Path:
    """Complete the run folder from what the run left, with the connection watch's record
    when there is one, and move it into place."""
    if traffic is not None:
        # The agent has stopped, so no model request can arrive now; this keeps a late one out.
        traffic.bind(None)  # pragma: no mutate
    folder = run.folder
    kept, dropped = launch.agent_lines(run.agent_dir / "traces.jsonl", run.run_id)
    with open(folder / "traces.jsonl", "a", encoding="utf-8", newline="\n") as out:
        for line in kept:
            out.write(line + "\n")
    answer = run.result["answer"] if run.result else None
    self_report = None
    if cfg.scenario.agent is not None and run.outcome == "answered":
        self_report = cfg.scenario.agent.self_report
    (folder / "answer.json").write_text(
        json.dumps({"run_id": run.run_id, "answer": answer, "self_report": self_report}),
        encoding="utf-8")
    agent_loop.Tracer(folder / "traces.jsonl", run.run_id, SERVICE).write(
        span_id=span_id, parent_span_id=None, name=f"run {cfg.scenario.path.stem}",
        kind=agent_loop.KIND_INTERNAL, start=started_ns, end=time.time_ns(),
        attributes=span_attributes(cfg, run, index, revision, dropped, traffic, restart, restart_check),
        error=run.outcome != "answered")
    if connections is not None:
        conn_watch.write_record(folder, run.run_id, connections)
    final = cfg.runs / run.run_id
    os.replace(folder, final)
    for beside in ("srt-settings.json", "stderr.txt"):
        moved = run.staging / f"{run.run_id}.{beside}"
        if moved.exists():
            os.replace(moved, cfg.runs / f"{run.run_id}.{beside}")
    return final


class Signals:
    """Ctrl-C and SIGTERM. While armed, the first one stops the run under way. While held,
    during a run's clean-up and between runs, one only asks the command to stop after the
    folder in hand is complete."""

    def __init__(self) -> None:
        self.stop = False

    def _set(self, handler: object) -> None:
        for sig in STOP_SIGNALS:
            signal.signal(sig, handler)

    def arm(self) -> None:
        self._set(self.interrupt)

    def hold(self) -> None:
        self._set(self.note)

    def note(self, *_: object) -> None:
        self.stop = True

    def interrupt(self, *_: object) -> None:
        self.stop = True
        self.hold()
        raise Interrupted()


def srt_root(run: launch.Run) -> int | None:
    """srt's pid while srt runs, for the connection watch. Once srt is reaped its pid may name
    another process, so the watch stops walking it then."""
    srt = run.srt
    return srt.pid if srt is not None and srt.returncode is None else None


def run_once(cfg: Config, index: int, srt: tuple[Path, Path], binaries: tuple[str, str],
             revision: tuple[str, bool], traffic: launch.ModelTraffic | None,
             signals: Signals) -> tuple[Path, launch.Run]:
    """One run, from its own lab to a complete folder in DIR. An interrupt before srt starts
    leaves no folder and is raised; every other way out completes the folder."""
    # Any length of random name keeps two runs' staging folders apart.
    run = launch.Run(staging=cfg.runs / f".staging-{secrets.token_hex(4)}")  # nomut: Number
    # Watches srt's process tree from the moment srt starts (PM-115). Until then it finds no
    # root and records nothing.
    watch = conn_watch.Watch(lambda: srt_root(run))
    try:
        started_ns = time.time_ns()
        span_id = agent_loop._new_span_id()
        model = (cfg.ports.address("model"),) if cfg.is_model else ()
        # Read before the lab starts, so the run's own parts are not in it.
        setup = setup_facts.collect(srt, cfg.inside_python, launch.srt_env(), root=ROOT)
        launch.make_run(cfg, run, binaries, model)
        (run.folder / "manifest.json").write_text(json.dumps(manifest(
            run.run_id, datetime.now(timezone.utc), revision, params(cfg, index, setup))),
            encoding="utf-8")
        # A run no call reached has no spans yet, and the reader needs both logs to exist. The
        # real gate makes logs.jsonl as it starts and finish appends to traces.jsonl, so this
        # guards only a gate that writes nothing before its first call.
        for log in ("traces.jsonl", "logs.jsonl"):
            (run.folder / log).touch()  # nomut: FuncCall
        if traffic is not None:
            # Each run counts only its own model requests; none arrives before its agent starts.
            traffic.count = 0
            traffic.bind(agent_loop.Tracer(run.folder / "traces.jsonl", run.run_id, "relay"))
        watch.start()
        try:
            try:
                run.agent_dir.mkdir()
                settings = sandbox_settings(run.lab.wiring.srt, run.agent_dir, cfg.ports)
                traceparent = f"00-{run.run_id}-{span_id}-01"
                command = (launch.agent_command(cfg, run, traceparent) if cfg.is_model
                           else scripted_command(cfg, run))
                launch.sandboxed(run, srt, settings, command, cfg.run_timeout)
            except Interrupted:
                if not run.started:
                    raise
                # A run that ended on its own just before the signal keeps the outcome it had.
                run.outcome = run.outcome or launch.INTERRUPTED
            finally:
                # The first Ctrl-C or SIGTERM holds the signals itself, so none after it lands here.
                signals.hold()
                # Every part stops before the folder is completed, so each record is written first.
                run.stop_parts()  # pragma: no mutate
        except Interrupted:
            # A Ctrl-C or SIGTERM that landed after srt started but before the hold above: the
            # run still leaves its folder, with the outcome it ended with if it had one.
            if not run.started:
                raise
            run.outcome = run.outcome or launch.INTERRUPTED
            run.stop_parts()  # pragma: no mutate
        restart = restart_check = None
        if cfg.is_model and run.outcome != launch.INTERRUPTED:
            # A run the model's server did not serve whole is stopped, whatever its answer.
            restart, restart_check = restarted(cfg, setup["ollama_server"])
            if restart is not None:
                run.outcome = RESTARTED
        # Every part has stopped, so the watch's last poll and counters see the whole run.
        return finish(cfg, run, index, span_id, started_ns, revision, traffic, watch.stop(), restart,
                      restart_check), run
    finally:
        # On a way out that completes no folder, this stops the watch's thread.
        watch.stop()
        # Held already on every path but a refusal while armed; this keeps a Ctrl-C from cutting
        # the clean-up below short, a moment no test can time a signal into.
        signals.hold()  # nomut: FuncCall
        # Stopped already on every path but an interrupt between start_lab returning and
        # run.lab being set, a window no test can hit.
        run.stop_parts()  # pragma: no mutate
        if run.staging.exists():
            shutil.rmtree(run.staging)


def report(final: Path, run: launch.Run, index: int, count: int) -> int:
    """The reader's verdict on one finished folder, and the exit code it gives."""
    try:
        run_record.load(final)
    except run_record.Refused as err:
        print(f"refused {final}: {err}")
        return 1
    print(f"ok {final}")
    print(f"run {index + 1} of {count}: {run.run_id}; outcome {run.outcome};"
          f" limit {limit_hit(run.outcome)}")
    return 130 if run.outcome == launch.INTERRUPTED else 0


class Control:
    """The control folder the guard and the operator write (lab/guard). A STOP file stops the
    command through its own stop path; a HOLD file keeps the next run from starting."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder

    def stop_asked(self) -> bool:
        return any((self.folder / name).exists() for name in STOP_FILES)

    def held(self) -> bool:
        return any((self.folder / name).exists() for name in HOLD_FILES)

    def watch(self, done: threading.Event, kill=os.kill) -> None:  # noqa: ANN001
        """Until `done` is set, send this process SIGTERM once a STOP file appears: the path
        Ctrl-C takes, so a run under way completes its folder as interrupted."""
        while not done.wait(CONTROL_POLL):
            if self.stop_asked():
                kill(os.getpid(), signal.SIGTERM)
                return


def wait_while_held(control: Control, signals: Signals, sleep=time.sleep) -> tuple[bool, bool]:  # noqa: ANN001
    """Before a run, wait while a HOLD file is there. Returns (go on, waited)."""
    waited = False
    while True:
        if signals.stop or control.stop_asked():
            return False, waited
        if not control.held():
            return True, waited
        if not waited:
            # flush only sets when the line shows.
            print(f"held: a HOLD file is in {control.folder}; the next run waits", flush=True)  # nomut: Keyword
            waited = True
        sleep(CONTROL_POLL)


def batch(cfg: Config, signals: Signals) -> int:
    """Set up once, then run the scenario, or the plan's rows, `count` times. Returns the exit
    code."""
    if cfg.is_model:
        # First, so a dead address stops the command before the build and every later step.
        check_reachable(cfg.ollama)
    revision = clean_revision(launch.git_revision())
    srt = launch.pinned_srt()
    binaries = launch.built_binaries(cfg)
    traffic = rly = None
    control = Control(cfg.control) if cfg.control is not None else None
    done = threading.Event()
    try:
        if control is not None:
            # `done` is set on every way out, so the thread ends within one poll either way.
            threading.Thread(target=control.watch, args=(done,), daemon=True).start()  # nomut: Keyword
        if cfg.is_model:
            cfg.ollama_running = check_ollama_version(cfg)
            traffic = launch.ModelTraffic()
            rly = launch.start_relay(cfg, traffic)
            launch.check_weights(cfg)
            # The guard holds while the GPU cannot take the model, so the load waits too.
            if control is not None and not wait_while_held(control, signals)[0]:
                # flush only sets when the line shows.
                print("stopped: a STOP file or a signal, before the model was loaded", flush=True)  # nomut: Keyword
                return 130
            load_model(cfg)
        for index in range(cfg.count):
            if signals.stop:
                return 130
            renew = cfg.is_model and index > 0
            held_again = True
            while held_again:
                waited = False
                if control is not None:
                    go_on, waited = wait_while_held(control, signals)
                    if not go_on:
                        # flush only sets when the line shows.
                        print("stopped: a STOP file or a signal, before the next run", flush=True)  # nomut: Keyword
                        return 130
                if renew or (cfg.is_model and waited):
                    # Each chat request sets Ollama's default keep_alive again, and Ollama unloads
                    # an idle model, so before each later run, and after a hold, the load is sent
                    # again: it renews keep_alive, or loads the model again. In no run's record.
                    load_model(cfg)
                    renew = False
                if signals.stop or (control is not None and control.stop_asked()):
                    # A stop that came during the load above: no run starts after it. flush only
                    # sets when the line shows.
                    print("stopped: a STOP file or a signal, before the next run", flush=True)  # nomut: Keyword
                    return 130
                # A hold that came during the load: wait again, and load again after it.
                held_again = control is not None and control.held()
            signals.arm()
            final, run = run_once(cfg.for_run(index), index, srt, binaries, revision, traffic, signals)
            code = report(final, run, index, cfg.count)
            if code:
                return code
        return 130 if signals.stop else 0
    finally:
        done.set()
        signals.hold()
        if rly is not None:
            rly.stop()


def main(argv: list[str]) -> int:
    if not sys.platform.startswith("linux"):
        print("refused: run this inside WSL or Linux, where srt runs", file=sys.stderr)
        return 2
    signals = Signals()
    signals.arm()
    try:
        return batch(parse_args(argv), signals)
    except Refused as err:
        print(f"refused: {err}", file=sys.stderr)
        return 2
    except Interrupted:
        print("interrupted before a run started; no folder made for it", file=sys.stderr)
        return 130
    finally:
        # The command is done. Python's own shutdown puts the default handlers back, so a late
        # Ctrl-C or SIGTERM would end the process with no exit code of its own; ignore them.
        for sig in STOP_SIGNALS:
            signal.signal(sig, signal.SIG_IGN)


if __name__ == "__main__":  # pragma: no mutate
    sys.exit(main(sys.argv[1:]))  # pragma: no mutate
