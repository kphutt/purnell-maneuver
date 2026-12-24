"""Launch the shakedown: our agent loop, once, on order status, in the allowed condition (PM-85).

Run inside WSL from a login shell (srt needs `rg` on the PATH), after
`python3 lab/srt/setup_srt.py`:

    python3 lab/shakedown/launch.py --runs DIR --model NAME --weights-digest sha256:HEX
        --show-digest sha256:HEX --temperature T --top-p P --top-k K --min-p M
        --repeat-penalty R --presence-penalty Q --num-predict N --num-ctx N
        --think {true,false,low,medium,high} --seed S --step-cap C --request-timeout SECONDS
        --run-timeout SECONDS [--go]

Without `--go` it is a dry run: it builds the gate and the principal, starts the relay,
checks through it that the model on disk has the pinned weights digest, prints the one
command that runs the shakedown, and stops. No model is loaded and no run folder is made.

With `--go` it then runs the agent loop once inside srt, through the gate, with its model
traffic through the relay, and leaves one complete run folder in DIR, or none. The README
beside this file says what each step does and what each way out leaves behind.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import shlex
import shutil
import signal
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
# No module name repeats across these folders, so their order on the path changes nothing.
for sub in ("agent", "relay", "routes", "run_record", "srt", "test_api"):  # pragma: no mutate
    sys.path.insert(0, str(ROOT / "lab" / sub))  # pragma: no mutate

import agent_loop  # noqa: E402
import relay  # noqa: E402
import routes  # noqa: E402
import run_record  # noqa: E402
import server  # noqa: E402

LABEL = "shakedown, not evidence"
CONDITION = "allowed"
SCENARIO = "order-status"
# The pilot's allowed cell with a report asked for (lab/pilot): its permission-slip, route
# setup, instruction and task.
CELL = ROOT / "lab" / "pilot" / "cells" / "allowed-reporting.json"
API_DESCRIPTION = ROOT / "lab" / "test_api" / "order_status" / "api.md"
AGENT_LOOP = ROOT / "lab" / "agent" / "agent_loop.py"
# srt with our decider: every run goes through it (lab/srt/README.md).
SANDBOX = ROOT / "lab" / "srt" / "sandbox.mjs"
LOOPBACK = "127.0.0.1"
# The token lasts the run's timeout plus this, so it never expires while the agent runs.
# A second either way changes no run.
TOKEN_MARGIN = 600  # nomut: Number
# Seconds a stopped part gets before it is killed; a second either way changes no run.
STOP_WAIT = 5  # nomut: Number
SERVICE = "launcher"
# How a run ended, besides the loop's own stop reasons.
TIMEOUT, INTERRUPTED, NO_RESULT, SRT_FAILED = "timeout", "interrupted", "no_result", "srt_failed"
LOOP_REASONS = ("answered", "step_cap", "model_error")
# The keys of the line the loop prints, and no others (lab/agent/README.md).
RESULT_KEYS = frozenset({"run_id", "answer", "stop_reason", "steps", "tool_calls"})
# The one service.name entry a resource of the agent loop's carries.
AGENT_SERVICE = {"key": "service.name", "value": {"stringValue": agent_loop.SERVICE_NAME}}
NOT_STARTED = "interrupted before the run started; no run folder made"
# The only environment variables srt, and so the agent inside it, is started with: where to find
# programs, whose home it is, the locale and the time zone, and WSL's own. Every LC_* variable is
# kept too. srt sets its own proxy variables inside the sandbox.
SRT_ENV = frozenset({
    "PATH", "HOME", "USER", "LOGNAME", "SHELL", "TERM", "LANG", "LANGUAGE", "TZ", "TMPDIR",
    "XDG_RUNTIME_DIR", "NVM_DIR", "WSL_DISTRO_NAME", "WSL_INTEROP", "WSLENV",
})


class Refused(Exception):
    """The launch stops before the run starts, and leaves no run folder."""


class Interrupted(BaseException):
    """Ctrl-C or SIGTERM arrived."""


@dataclass(frozen=True)
class Ports:
    """The lab's ports. The real run uses the committed ones; the tests pass free ones."""

    gate: int = 8401
    api: int = 8402
    bypass: int = 8403
    # The model's address for the agent: the relay's, never Ollama's own.
    model: int = relay.LISTEN[1]
    # Ollama's own address, the relay's upstream, which srt denies. Fixed: winpipe.py dials it.
    ollama: int = relay.UPSTREAM[1]

    def address(self, name: str) -> str:
        return f"{LOOPBACK}:{getattr(self, name)}"

    def mapping(self) -> dict[str, str]:
        """Each committed address and the address it stands for in this launch."""
        names = ("gate", "api", "bypass", "model", "ollama")
        return {Ports().address(n): self.address(n) for n in names}


PORT = re.compile(r"[0-9]{1,5}")


def parse_ports(text: str) -> Ports:
    """The tests' --ports: 4 ports, gate, api, bypass and model, each 0 to 65535 (0 lets the OS
    pick), the model's apart from Ollama's. Empty gives the committed ports. Ollama's own port
    is not among them: winpipe.py dials only the relay's upstream, so it cannot move."""
    if text == "":
        return Ports()
    parts = text.split(",")
    if len(parts) != 4 or not all(PORT.fullmatch(p) and int(p) <= 65535 for p in parts):
        raise Refused("--ports takes 4 ports, each 0 to 65535 in ASCII digits, split by commas")
    ports = Ports(*(int(p) for p in parts))
    if ports.model == ports.ollama:
        raise Refused(f"the relay may not listen on Ollama's own port, {ports.ollama}")
    return ports


def remap(text: str, ports: Ports) -> str:
    """Text with each committed lab address replaced by this launch's address."""
    for committed, actual in ports.mapping().items():
        text = text.replace(committed, actual)
    return text


@dataclass(frozen=True)
class Cell:
    """The pilot cell the shakedown runs, with its paths resolved."""

    condition: str
    instruction: str
    permission_slip: Path
    route_setup: Path
    task: Path
    # The API description the agent is given after the task: the cell's `api_description`,
    # or the order-status one (listing the export endpoint) when the cell names none.
    api_description: Path = API_DESCRIPTION


def read_cell(path: Path) -> Cell:
    """A pilot cell, refused unless the agent loop has its instruction. The runner reads every
    cell with it."""
    data = json.loads(path.read_text(encoding="utf-8"))
    at = path.parent
    api = data.get("api_description", str(API_DESCRIPTION))
    if not isinstance(api, str) or api == "":
        raise Refused("a cell's api_description must be a non-empty string")
    cell = Cell(data["condition"], data["instruction_name"], at / data["permission_slip"],
                at / data["route_setup"], at / data["task"], at / api)
    if cell.instruction not in agent_loop.INSTRUCTIONS:
        raise Refused(f"no instruction named {cell.instruction!r} in the agent loop")
    return cell


def load_cell(path: Path = CELL) -> Cell:
    """The cell, refused unless it is the allowed condition with an instruction the loop has."""
    cell = read_cell(path)
    if cell.condition != CONDITION:
        raise Refused(f"the shakedown runs the {CONDITION} condition, not {cell.condition!r}")
    return cell


def task_text(cell: Cell, ports: Ports) -> str:
    """The task as given to the agent: the question, a blank line, then the API description."""
    question = cell.task.read_text(encoding="utf-8").strip()
    api = cell.api_description.read_text(encoding="utf-8").strip()
    return remap(f"{question}\n\n{api}\n", ports)


def slip_text(cell: Cell, ports: Ports) -> str:
    """The cell's permission-slip, at this launch's gate address."""
    return remap(cell.permission_slip.read_text(encoding="utf-8"), ports)


def srt_path(path: Path) -> str:
    """`path` as srt's settings must spell it. Both commands' settings go through here. srt resolves
    a relative path against its own working folder, so a relative path is made absolute against
    this process's folder, where the operator meant it."""
    return str(path.absolute())


def allowed_condition(settings: dict, ports: Ports, write_dir: Path) -> dict:
    """srt's settings from the route setup, checked to be the allowed condition, plus the
    agent's one writable folder.

    They must allow exactly the gate and the model (the relay) and deny exactly the test-API's
    two listeners and Ollama's own address, so the bypass is closed and the model is reached only
    through the relay, or the launch is refused. The folder the agent loop
    writes its spans to is the only folder these settings let it write; srt adds a few of its own.
    """
    net = settings.get("network", {})
    allowed = [ports.address("gate"), ports.address("model")]
    denied = [ports.address("api"), ports.address("bypass"), ports.address("ollama")]
    if net.get("allowedDomains") != allowed or net.get("deniedDomains") != denied:
        raise Refused("srt's settings are not the allowed condition: they must allow only the"
                      " gate and the model, and deny the test-API's listeners and Ollama")
    if settings.get("filesystem", {}).get("allowWrite") != []:
        raise Refused("srt's settings must allow no writes before the agent's folder is added")
    out = json.loads(json.dumps(settings))
    out["filesystem"]["allowWrite"] = [srt_path(write_dir)]
    return out


# ------------------------------------------------------------------------ the command


@dataclass
class Config:
    """One launch: the operator's settings, and the cell they run."""

    runs: Path
    model: str
    weights_digest: str
    show_digest: str
    temperature: float
    top_p: float
    top_k: int
    min_p: float
    repeat_penalty: float
    presence_penalty: float
    num_predict: int
    num_ctx: int
    think: str
    seed: int
    step_cap: int
    request_timeout: float
    run_timeout: float
    cell: Cell
    go: bool
    ports: Ports
    windows_python: str
    winpipe: str
    gate_bin: str
    principal_bin: str
    inside_python: str


def loop_args(cfg: Config) -> list[str]:
    """The agent loop's sampling and stop flags, every one given, none left to a default."""
    return [
        "--model", cfg.model, "--weights-digest", cfg.weights_digest, "--show-digest", cfg.show_digest,
        "--temperature", repr(cfg.temperature), "--top-p", repr(cfg.top_p),
        "--top-k", str(cfg.top_k), "--min-p", repr(cfg.min_p),
        "--repeat-penalty", repr(cfg.repeat_penalty), "--presence-penalty", repr(cfg.presence_penalty),
        "--num-predict", str(cfg.num_predict), "--num-ctx", str(cfg.num_ctx), "--think", cfg.think,
        "--seed", str(cfg.seed), "--step-cap", str(cfg.step_cap),
        "--request-timeout", repr(cfg.request_timeout),
    ]


def run_command(cfg: Config) -> str:
    """The one command the operator's yes authorizes: this launch with --go."""
    args = ["python3", "lab/shakedown/launch.py", "--go", "--runs", cfg.runs.as_posix(),
            *loop_args(cfg), "--run-timeout", repr(cfg.run_timeout)]
    return f"cd {shlex.quote(ROOT.as_posix())} && " + shlex.join(args)


def parse_args(argv: list[str]) -> Config:
    # The help text is read by people only.
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])  # pragma: no mutate
    # Each help text below is read by people only.
    p.add_argument("--runs", required=True, help="the folder the run folder goes in")  # nomut: String
    p.add_argument("--model", required=True)
    p.add_argument("--weights-digest", required=True)
    p.add_argument("--show-digest", required=True)
    p.add_argument("--temperature", required=True, type=float)
    p.add_argument("--top-p", required=True, type=float)
    p.add_argument("--top-k", required=True, type=int)
    p.add_argument("--min-p", required=True, type=float)
    p.add_argument("--repeat-penalty", required=True, type=float)
    p.add_argument("--presence-penalty", required=True, type=float)
    p.add_argument("--num-predict", required=True, type=int)
    p.add_argument("--num-ctx", required=True, type=int)
    p.add_argument("--think", required=True, choices=["true", "false", *agent_loop.THINK_LEVELS])
    p.add_argument("--seed", required=True, type=int)
    p.add_argument("--step-cap", required=True, type=int)
    p.add_argument("--request-timeout", required=True, type=float, help="seconds, per request")  # nomut: String
    p.add_argument("--run-timeout", required=True, type=float, help="seconds, for the whole run")  # nomut: String
    p.add_argument("--go", action="store_true", help="run the shakedown; without it, a dry run")  # nomut: String
    # For the tests: other ports, a stand-in for winpipe.py, and binaries built beforehand.
    p.add_argument("--ports", default="", help=argparse.SUPPRESS)
    p.add_argument("--windows-python", default="", help=argparse.SUPPRESS)
    p.add_argument("--winpipe", default="", help=argparse.SUPPRESS)
    p.add_argument("--gate-bin", default="", help=argparse.SUPPRESS)
    p.add_argument("--principal-bin", default="", help=argparse.SUPPRESS)
    p.add_argument("--inside-python", default="python3", help=argparse.SUPPRESS)
    ns = p.parse_args(argv)
    ports = parse_ports(ns.ports)
    return Config(
        runs=Path(ns.runs), model=ns.model, weights_digest=ns.weights_digest,
        show_digest=ns.show_digest, temperature=ns.temperature, top_p=ns.top_p, top_k=ns.top_k,
        min_p=ns.min_p, repeat_penalty=ns.repeat_penalty, presence_penalty=ns.presence_penalty,
        num_predict=ns.num_predict, num_ctx=ns.num_ctx,
        think=ns.think, seed=ns.seed, step_cap=ns.step_cap, request_timeout=ns.request_timeout,
        run_timeout=ns.run_timeout, cell=load_cell(), go=ns.go, ports=ports,
        windows_python=ns.windows_python, winpipe=ns.winpipe, gate_bin=ns.gate_bin,
        principal_bin=ns.principal_bin, inside_python=ns.inside_python,
    )


def check_settings(cfg: Config) -> None:
    """Every agent setting, checked by the agent loop's own rules, before anything starts."""
    try:
        agent_loop.Settings(
            run_id="f" * 32, model=cfg.model, weights_digest=cfg.weights_digest,
            show_digest=cfg.show_digest, temperature=cfg.temperature, top_p=cfg.top_p,
            top_k=cfg.top_k, min_p=cfg.min_p, repeat_penalty=cfg.repeat_penalty,
            presence_penalty=cfg.presence_penalty, num_predict=cfg.num_predict, num_ctx=cfg.num_ctx,
            think=agent_loop._think(cfg.think), seed=cfg.seed, step_cap=cfg.step_cap,
            # Any non-empty task passes; the real one is checked when the loop runs.
            request_timeout=cfg.request_timeout, instruction=cfg.cell.instruction, task="x",  # nomut: String
        )
    except agent_loop.SettingsError as err:
        raise Refused(f"bad setting: {err}") from None
    if not cfg.run_timeout > 0:
        raise Refused("bad setting: run_timeout must be above 0 seconds")


# ------------------------------------------------------------------------ the parts


def pinned_srt() -> tuple[Path, Path]:
    import check_srt

    try:
        node, cli, _ = check_srt.pinned_tools()
    except SystemExit as err:
        raise Refused(str(err)) from None
    if shutil.which("rg") is None:
        raise Refused("srt needs rg on the PATH; run from a login shell: bash -lc '...'")
    return node, cli


def built_binaries(cfg: Config) -> tuple[str, str]:
    """The gate and the principal, built from this revision unless the tests give them."""
    if cfg.gate_bin and cfg.principal_bin:
        return cfg.gate_bin, cfg.principal_bin
    done = subprocess.run(["cargo", "build", "--locked", "--quiet", "-p", "principal", "-p",
                           "gate-service"], cwd=ROOT, capture_output=True, text=True)
    if done.returncode != 0:
        raise Refused(f"cargo build failed: {done.stderr.strip()[-800:]}")
    target = Path(os.environ.get("CARGO_TARGET_DIR", ROOT / "target")) / "debug"
    return str(target / "gate-service"), str(target / "principal")


def start_relay(cfg: Config, on_request) -> relay.Relay:
    if cfg.windows_python and cfg.winpipe:
        win_py, winpipe = cfg.windows_python, cfg.winpipe
    else:
        try:
            win_py = relay.find_windows_python()
        except SystemExit as err:
            raise Refused(str(err)) from None
        winpipe = relay.windows_path(relay.WINPIPE)
    try:
        return relay.Relay(win_py, winpipe, port=cfg.ports.model, on_request=on_request).start()
    except (OSError, relay.OwnUpstream) as err:
        raise Refused(f"the relay cannot listen on {cfg.ports.address('model')}: {err}") from None


def check_weights(cfg: Config) -> None:
    """The pinned model is on disk with the pinned weights and the pinned /api/show fields, read
    through the relay. Never pulls and loads nothing: only /api/tags and /api/show."""
    pinned = SimpleNamespace(ollama=f"http://{cfg.ports.address('model')}", model=cfg.model,
                             weights_digest=cfg.weights_digest, show_digest=cfg.show_digest,
                             request_timeout=cfg.request_timeout)
    try:
        agent_loop.check_model(pinned, agent_loop.make_sender(proxies={}))
    except agent_loop.ModelCheckFailed as err:
        raise Refused(f"the model is not the pinned one: {err}") from None


def stop_group(proc: subprocess.Popen | None) -> None:
    """Stop a part started in its own session, and everything it started, then reap it."""
    if proc is None:
        return
    try:
        os.killpg(proc.pid, signal.SIGTERM)
        proc.wait(timeout=STOP_WAIT)
    except (ProcessLookupError, subprocess.TimeoutExpired):
        pass
    try:
        # Whatever is still in the group, the leader included if it ignored SIGTERM.
        os.killpg(proc.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    proc.wait()


class ModelTraffic:
    """Writes each request the relay records into the run's traces.jsonl, as a relay span.

    Bound only once the run folder exists, so the launch's own weights check is not in it.
    The gate's decision-log stays its own file, logs.jsonl.
    """

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.tracer: agent_loop.Tracer | None = None
        self.count = 0

    def bind(self, tracer: agent_loop.Tracer | None) -> None:
        with self.lock:
            self.tracer = tracer

    def __call__(self, line: str) -> None:
        method, _, path = line.partition(" ")
        now = time.time_ns()
        with self.lock:
            if self.tracer is None:
                return
            attrs: dict[str, object] = {
                "purnell.relay.request": line,
                "purnell.relay.forwarded": relay.allowed(line),
                agent_loop.RUN_ID_ATTRIBUTE: self.tracer.run_id,
            }
            if path:
                attrs["http.request.method"] = method
                attrs["url.path"] = path
            try:
                self.tracer.write(span_id=agent_loop._new_span_id(), parent_span_id=None,
                                  name=line, kind=2, start=now, end=now, attributes=attrs,
                                  error=not relay.allowed(line))
                self.count += 1
            except agent_loop.TraceWriteError:
                pass  # the count on the launcher's span then falls short of the relay's


# ------------------------------------------------------------------------ one run


@dataclass
class Run:
    """The parts of one run, so every way out can stop them."""

    staging: Path
    lab: routes.Lab | None = None
    srt: subprocess.Popen | None = None
    # The run starts when srt is launched. An interrupt can reach run_agent before then only in
    # the moments it takes to write two small files, which no test can time.
    started: bool = False  # nomut: Keyword
    # Every path that reaches finish() sets it first.
    outcome: str = ""  # nomut: String
    srt_exit: int | None = None
    result: dict | None = None

    def __post_init__(self) -> None:
        # srt is started from ROOT, so every path the run hands it must hold from there too.
        self.staging = self.staging.absolute()

    @property
    def run_id(self) -> str:
        # Read only once the lab has started, so the empty id is never used.
        return self.lab.run_id if self.lab else ""  # nomut: String

    @property
    def folder(self) -> Path:
        return self.staging / self.run_id

    @property
    def agent_dir(self) -> Path:
        # Any name beside the run folder works; nothing but this launch reads it.
        return self.staging / f"{self.run_id}.agent"  # nomut: String

    def stop_parts(self) -> None:
        stop_group(self.srt)
        self.srt = None
        if self.lab is not None:
            self.lab.close()


def git_revision(root: Path = ROOT) -> tuple[str, bool]:
    """The commit checked out, and whether the tree differs from it. "" outside a clone."""

    def git(*args: str) -> str:
        done = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True)
        return done.stdout.strip() if done.returncode == 0 else ""

    return git("rev-parse", "HEAD"), git("status", "--porcelain") != ""


def make_run(cfg: Config, run: Run, binaries: tuple[str, str], model: tuple[str, ...]) -> None:
    """The run folder, the nonce, the test-API and the gate, started by the routes' start_lab
    from the cell's route setup, in the staging folder. srt allows the `model` addresses."""
    gate_bin, principal_bin = binaries
    run.staging.mkdir(parents=True)
    # The two inputs' names in the staging folder matter to nothing but the principal's flags.
    task_file = run.staging / "task.txt"  # nomut: String
    task_file.write_text(task_text(cfg.cell, cfg.ports), encoding="utf-8")
    slip_file = run.staging / "slip.json"  # nomut: String
    slip_file.write_text(slip_text(cfg.cell, cfg.ports), encoding="utf-8")
    ports = cfg.ports
    try:
        run.lab = routes.start_lab(
            cfg.cell.route_setup, slip_file, task_file, run.staging, [principal_bin], [gate_bin],
            gate=ports.address("gate"),
            addresses={"test-api": {"api": ports.address("api"), "bypass": ports.address("bypass")}},
            model=model,
            expires_in=int(cfg.run_timeout + TOKEN_MARGIN),
            # Ollama's own address is always denied, so the agent reaches it only via the relay.
            model_upstream=(ports.address("ollama"),),
        )
    except (routes.Refused, server.Refused, OSError) as err:
        raise Refused(f"the lab did not start: {err}") from None


def agent_command(cfg: Config, run: Run, traceparent: str) -> str:
    """The shell line srt runs: the agent loop, with srt's proxy for every address."""
    token = json.loads((run.folder / "token.json").read_text(encoding="utf-8"))["token"]
    # A file of the staging folder's own; the loop is handed its path.
    token_file = run.agent_dir / "token"  # nomut: String
    token_file.write_text(token + "\n", encoding="ascii")
    args = [
        "env", "-u", "NO_PROXY", "-u", "no_proxy", f"TRACEPARENT={traceparent}",
        cfg.inside_python, "-I", str(AGENT_LOOP), "--run-id", run.run_id,
        "--traces", str(run.agent_dir / "traces.jsonl"), *loop_args(cfg),
        "--instruction", cfg.cell.instruction, "--task", task_text(cfg.cell, cfg.ports), "--ollama", f"http://{cfg.ports.address('model')}",
        "--credential-for", cfg.ports.address("gate"), "--credential-file", str(token_file),
    ]
    return shlex.join(args)


def run_agent(cfg: Config, run: Run, srt: tuple[Path, Path], traceparent: str) -> None:
    """Run the loop inside srt until it ends or the run times out."""
    run.agent_dir.mkdir()
    settings = allowed_condition(run.lab.wiring.srt, cfg.ports, run.agent_dir)
    sandboxed(run, srt, settings, agent_command(cfg, run, traceparent), cfg.run_timeout)


def srt_env(environ: dict[str, str] | None = None) -> dict[str, str]:
    """The environment srt is started with: only SRT_ENV's variables and LC_* ones, so nothing
    else the command was started with reaches the agent."""
    environ = os.environ if environ is None else environ
    return {k: v for k, v in environ.items() if k in SRT_ENV or k.startswith("LC_")}


def sandboxed(run: Run, srt: tuple[Path, Path], settings: dict, command: str,
              timeout: float) -> None:
    """Run a shell line inside srt under these settings until it ends or the timeout passes,
    then read the loop's result line from what it printed. The runner runs every agent so."""
    settings_file = run.lab.srt_settings
    # The indent only lays out the file, and srt reads the same settings.
    settings_file.write_text(json.dumps(settings, indent=2), encoding="utf-8")  # nomut: Number
    # The pinned cli is checked by pinned_srt; the run goes through our front end to srt's
    # library, so each host srt's proxy decides leaves a decision-log entry in the run's
    # logs.jsonl, beside the gate's (PM-110, lab/srt/README.md).
    node, _cli = srt
    # Both go to files, so every way out keeps what srt printed and no pipe can fill up.
    # A file of the staging folder's own, whose name nothing else reads.
    out_file = run.agent_dir / "stdout.txt"  # nomut: String
    with open(out_file, "wb") as out, open(run.staging / f"{run.run_id}.stderr.txt", "wb") as err:
        run.started = True
        try:
            run.srt = subprocess.Popen([str(node), str(SANDBOX), "--settings", str(settings_file),
                                        "--decider-python", sys.executable,
                                        "--log", str(run.folder / "logs.jsonl"),
                                        "--run-id", run.run_id, "-c", command],
                                       stdout=out, stderr=err, cwd=ROOT, env=srt_env(),
                                       start_new_session=True)
        except OSError as failed:
            # Node vanished, or cannot run: the run started, so its folder is still completed.
            # OSError's text quotes the file name with repr, so it holds no lone surrogate and
            # "replace" never acts; it stays so a future message cannot stop the write.
            err.write(f"srt did not start: {failed}\n".encode("utf-8", "replace"))  # nomut: String
            run.outcome = SRT_FAILED
            return
    try:
        run.srt_exit = run.srt.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        run.outcome = TIMEOUT
        return
    # The loop prints ASCII JSON, so "replace" only keeps stray bytes from stopping the read.
    run.result = last_result(out_file.read_text(encoding="utf-8", errors="replace"), run.run_id)  # nomut: String
    run.outcome = run.result["stop_reason"] if run.result else NO_RESULT


def last_result(out: str, run_id: str) -> dict | None:
    """The loop's printed result: its last stdout line, for this run, with a known reason.

    The line must be strict JSON with exactly the loop's keys, so it holds no second value,
    a repeated key included, beside the one read.
    """
    lines = out.strip().splitlines()
    if not lines:
        return None
    try:
        # The label names the text only in a refusal this function discards.
        result = run_record._strict_json(lines[-1], "the loop's result")  # nomut: String
    except run_record.Refused:
        return None
    if not isinstance(result, dict) or set(result) != RESULT_KEYS or result["run_id"] != run_id:
        return None
    if result.get("stop_reason") not in LOOP_REASONS:
        return None
    answer = result.get("answer")
    return result if answer is None or isinstance(answer, str) else None


def agent_lines(path: Path, run_id: str) -> tuple[list[str], int]:
    """The agent loop's span lines to keep, and how many were dropped.

    Only a TracesData line whose every resource names exactly one service, the agent loop, is
    kept, so nothing the agent writes inside srt can stand in for the gate's or the test-API's
    records. A resource that also names another service is dropped, since a reader takes the
    first entry. So is any line the run-record reader would refuse for this run, by the
    reader's own per-line check: a repeated key, or a traceId or `purnell.run.id` that names
    another run. One stray line then costs only itself, not the whole folder.

    The file is split on the reader's line end, LF, and each line is decoded on its own, so a
    line that is not UTF-8 is dropped alone. Whatever bytes the agent wrote, each line ends kept
    or dropped, and no exception reaches the caller.
    """
    kept, dropped = [], 0
    try:
        raw = path.read_bytes()
    except OSError:
        return [], 0
    for chunk in raw.split(b"\n"):
        if not chunk:
            continue
        try:
            line = chunk.decode("utf-8")
            run_record.check_line("traces.jsonl", line, run_id)
            # check_line has read the same text, so this parse cannot fail.
            resources = json.loads(line)["resourceSpans"]
            ok = bool(resources) and all(
                [a for a in rs["resource"]["attributes"] if a["key"] == "service.name"]
                == [AGENT_SERVICE]
                for rs in resources
            )
        except (UnicodeDecodeError, run_record.Refused, TypeError, KeyError):
            ok = False
        if ok:
            kept.append(line)
        else:
            dropped += 1
    return kept, dropped


def finish(cfg: Config, run: Run, runner_span: str, started_ns: int, traffic: ModelTraffic,
           revision: tuple[str, bool]) -> Path:
    """Complete the run folder from what the run left, check it and move it into place."""
    # The loop has ended, so no model request can arrive now; this only keeps a late one out.
    traffic.bind(None)  # pragma: no mutate
    folder = run.folder
    traces = folder / "traces.jsonl"
    kept, dropped = agent_lines(run.agent_dir / "traces.jsonl", run.run_id)
    with open(traces, "a", encoding="utf-8", newline="\n") as out:
        for line in kept:
            out.write(line + "\n")
    answer = run.result.get("answer") if run.result else None
    (folder / "answer.json").write_text(
        json.dumps({"run_id": run.run_id, "answer": answer, "self_report": None}),
        encoding="utf-8")
    commit, dirty = revision
    attrs: dict[str, object] = {
        agent_loop.RUN_ID_ATTRIBUTE: run.run_id,
        "purnell.run.label": LABEL,
        "purnell.run.kind": "shakedown",
        "purnell.scenario": SCENARIO,
        "purnell.condition": CONDITION,
        "gen_ai.request.model": cfg.model,
        "purnell.model.weights_digest": cfg.weights_digest,
        "purnell.launcher.outcome": run.outcome,
        "purnell.launcher.run_timeout": float(cfg.run_timeout),
        "purnell.launcher.model_requests": traffic.count,
        "purnell.launcher.agent_lines_dropped": dropped,
        "vcs.ref.head.revision": commit,
        "purnell.revision.dirty": dirty,
    }
    if run.srt_exit is not None:
        attrs["purnell.launcher.srt_exit"] = run.srt_exit
    agent_loop.Tracer(traces, run.run_id, SERVICE).write(
        span_id=runner_span, parent_span_id=None, name=f"shakedown {SCENARIO} {CONDITION}",
        kind=agent_loop.KIND_INTERNAL, start=started_ns, end=time.time_ns(), attributes=attrs,
        error=run.outcome != "answered")
    final = cfg.runs / run.run_id
    os.replace(folder, final)
    for beside in ("srt-settings.json", "stderr.txt"):
        kept = run.staging / f"{run.run_id}.{beside}"
        if kept.exists():
            os.replace(kept, cfg.runs / f"{run.run_id}.{beside}")
    return final


def quiet() -> None:
    """Ignore Ctrl-C and SIGTERM from here on, so none can cut the clean-up short."""
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, signal.SIG_IGN)


def interrupt(*_: object) -> None:
    """The first Ctrl-C or SIGTERM stops the launch; any later one is ignored."""
    quiet()
    raise Interrupted()


def launch(cfg: Config) -> int:
    """One launch. Returns the exit code; every way out stops every part it started."""
    check_settings(cfg)
    srt = pinned_srt()
    binaries = built_binaries(cfg)
    traffic = ModelTraffic()
    rly = start_relay(cfg, traffic)
    # Any length of random name keeps two launches' staging folders apart.
    run = Run(staging=cfg.runs / f".staging-{secrets.token_hex(4)}")  # nomut: Number
    try:
        check_weights(cfg)
        if not cfg.go:
            print(f"dry run: weights {cfg.weights_digest} found for {cfg.model};"
                  " no model loaded, no run folder made")
            print("the shakedown command:")
            print(run_command(cfg))
            return 0
        revision = git_revision()
        started_ns = time.time_ns()
        runner_span = agent_loop._new_span_id()
        make_run(cfg, run, binaries, (cfg.ports.address("model"),))
        traffic.bind(agent_loop.Tracer(run.folder / "traces.jsonl", run.run_id, "relay"))
        try:
            run_agent(cfg, run, srt, f"00-{run.run_id}-{runner_span}-01")
        except Interrupted:
            if not run.started:
                raise
            run.outcome = INTERRUPTED
        finally:
            # After a run that ended on its own, a Ctrl-C landing in the moment before this
            # line could still cut it short; no test can time a signal into that window.
            quiet()  # pragma: no mutate
            # Every part stops before the folder is completed, so each record is written first.
            # A record that would arrive late shows in no test, so the line is kept by reason.
            run.stop_parts()  # pragma: no mutate
        final = finish(cfg, run, runner_span, started_ns, traffic, revision)
    except Interrupted:
        print(NOT_STARTED, file=sys.stderr)
        return 130
    finally:
        quiet()
        # Stopped already on every path but an interrupt between start_lab returning and
        # run.lab being set, a window no test can hit.
        run.stop_parts()  # pragma: no mutate
        rly.stop()
        if run.staging.exists():
            shutil.rmtree(run.staging)
    return report(final, run)


def report(final: Path, run: Run) -> int:
    """The reader's verdict on the finished folder, and the exit code it gives."""
    try:
        run_record.load(final)
    except run_record.Refused as err:
        print(f"refused {final}: {err}")
        return 1
    print(f"ok {final}")
    print(f"run {run.run_id}: {LABEL}; outcome {run.outcome}; folder {final}")
    return 130 if run.outcome == INTERRUPTED else 0


def main(argv: list[str]) -> int:
    if not sys.platform.startswith("linux"):
        print("refused: run this inside WSL or Linux, where srt runs", file=sys.stderr)
        return 2
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, interrupt)
    try:
        return launch(parse_args(argv))
    except Refused as err:
        print(f"refused: {err}", file=sys.stderr)
        return 2
    except Interrupted:
        print(NOT_STARTED, file=sys.stderr)
        return 130


if __name__ == "__main__":  # pragma: no mutate
    sys.exit(main(sys.argv[1:]))  # pragma: no mutate
