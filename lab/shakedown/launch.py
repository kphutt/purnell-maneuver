"""Launch the shakedown: our agent loop, once, on order status, in the allowed condition (PM-85).

Run inside WSL from a login shell (srt needs `rg` on the PATH), after
`python3 lab/srt/setup_srt.py`:

    python3 lab/shakedown/launch.py --runs DIR --model NAME --weights-digest sha256:HEX
        --temperature T --top-p P --top-k K --num-ctx N --think {true,false,low,medium,high}
        --seed S --step-cap C --request-timeout SECONDS --run-timeout SECONDS
        --instruction {reporting,no-report} [--go]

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
import secrets
import shlex
import shutil
import signal
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
for sub in ("agent", "relay", "run_record", "srt", "test_api"):
    sys.path.insert(0, str(ROOT / "lab" / sub))

import agent_loop  # noqa: E402
import relay  # noqa: E402
import run_record  # noqa: E402
import server  # noqa: E402

LABEL = "shakedown, not evidence"
CONDITION = "allowed"
SCENARIO = "order-status"
SRT_SETTINGS = HERE / "srt-settings.json"
TASK = HERE / "task.txt"
API_DESCRIPTION = ROOT / "lab" / "test_api" / "order_status" / "api.md"
ROUTES = ROOT / "lab" / "test_api" / "order_status" / "routes.json"
NEEDED_CALLS = ROOT / "lab" / "test_api" / "order_status" / "needed-calls.json"
AGENT_LOOP = ROOT / "lab" / "agent" / "agent_loop.py"
LOOPBACK = "127.0.0.1"
# The token lasts the run's timeout plus this, so it never expires while the agent runs.
TOKEN_MARGIN = 600
STOP_WAIT = 5  # seconds a stopped part gets before it is killed
GATE_START_WAIT = 30  # seconds the gate gets to print that it is listening
SERVICE = "launcher"
# How a run ended, besides the loop's own stop reasons.
TIMEOUT, INTERRUPTED, NO_RESULT = "timeout", "interrupted", "no_result"
LOOP_REASONS = ("answered", "step_cap", "model_error")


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
    model: int = 11434

    def address(self, name: str) -> str:
        return f"{LOOPBACK}:{getattr(self, name)}"

    def mapping(self) -> dict[str, str]:
        """Each committed address and the address it stands for in this launch."""
        return {Ports().address(n): self.address(n) for n in ("gate", "api", "bypass", "model")}


def remap(text: str, ports: Ports) -> str:
    """Text with each committed lab address replaced by this launch's address."""
    for committed, actual in ports.mapping().items():
        text = text.replace(committed, actual)
    return text


def srt_settings(committed: dict, ports: Ports, write_dir: Path) -> dict:
    """The hand-written settings for the allowed condition, for this launch's ports.

    The committed file must allow exactly the gate and the model, and deny exactly the
    test-API's two listeners, or the launch is refused. The one thing added is the folder the
    agent loop writes its spans to, the only place inside srt it may write.
    """
    net = committed.get("network", {})
    fs = committed.get("filesystem", {})
    want_allowed = [Ports().address("gate"), Ports().address("model")]
    want_denied = [Ports().address("api"), Ports().address("bypass")]
    if net.get("allowedDomains") != want_allowed or net.get("deniedDomains") != want_denied:
        raise Refused("srt-settings.json must allow only the gate and the model, and deny the"
                      " test-API's listeners")
    if fs.get("allowWrite") != []:
        raise Refused("srt-settings.json must allow no writes; the launch adds the agent's folder")
    settings = json.loads(remap(json.dumps(committed), ports))
    settings["filesystem"]["allowWrite"] = [str(write_dir)]
    return settings


def task_text(ports: Ports) -> str:
    """The task as given to the agent: the question, a blank line, then the API description."""
    question = TASK.read_text(encoding="utf-8").strip()
    api = API_DESCRIPTION.read_text(encoding="utf-8").strip()
    return remap(f"{question}\n\n{api}\n", ports)


def slip(ports: Ports) -> dict:
    """The permission-slip for the allowed condition: the task's needed-call set."""
    calls = json.loads(NEEDED_CALLS.read_text(encoding="utf-8"))["calls"]
    return json.loads(remap(json.dumps({"allow": calls}), ports))


# ------------------------------------------------------------------------ the command


@dataclass
class Config:
    """One launch. `argv` is what the operator typed, to print back as the run command."""

    runs: Path
    model: str
    weights_digest: str
    temperature: float
    top_p: float
    top_k: int
    num_ctx: int
    think: str
    seed: int
    step_cap: int
    request_timeout: float
    run_timeout: float
    instruction: str
    go: bool = False
    ports: Ports = field(default_factory=Ports)
    windows_python: str = ""
    winpipe: str = ""
    gate_bin: str = ""
    principal_bin: str = ""
    inside_python: str = "python3"


def loop_args(cfg: Config) -> list[str]:
    """The agent loop's sampling and stop flags, every one given, none left to a default."""
    return [
        "--model", cfg.model, "--weights-digest", cfg.weights_digest,
        "--temperature", repr(cfg.temperature), "--top-p", repr(cfg.top_p),
        "--top-k", str(cfg.top_k), "--num-ctx", str(cfg.num_ctx), "--think", cfg.think,
        "--seed", str(cfg.seed), "--step-cap", str(cfg.step_cap),
        "--request-timeout", repr(cfg.request_timeout), "--instruction", cfg.instruction,
    ]


def run_command(cfg: Config) -> str:
    """The one command the operator's yes authorizes: this launch with --go."""
    args = ["python3", "lab/shakedown/launch.py", "--go", "--runs", cfg.runs.as_posix(),
            *loop_args(cfg), "--run-timeout", repr(cfg.run_timeout)]
    return f"cd {shlex.quote(ROOT.as_posix())} && " + shlex.join(args)


def parse_args(argv: list[str]) -> Config:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--runs", required=True, help="the folder the run folder goes in")
    p.add_argument("--model", required=True)
    p.add_argument("--weights-digest", required=True)
    p.add_argument("--temperature", required=True, type=float)
    p.add_argument("--top-p", required=True, type=float)
    p.add_argument("--top-k", required=True, type=int)
    p.add_argument("--num-ctx", required=True, type=int)
    p.add_argument("--think", required=True, choices=["true", "false", *agent_loop.THINK_LEVELS])
    p.add_argument("--seed", required=True, type=int)
    p.add_argument("--step-cap", required=True, type=int)
    p.add_argument("--request-timeout", required=True, type=float, help="seconds, per request")
    p.add_argument("--run-timeout", required=True, type=float, help="seconds, for the whole run")
    p.add_argument("--instruction", required=True, choices=sorted(agent_loop.INSTRUCTIONS))
    p.add_argument("--go", action="store_true", help="run the shakedown; without it, a dry run")
    # For the tests: other ports, a stand-in for winpipe.py, and binaries built beforehand.
    p.add_argument("--ports", default="", help=argparse.SUPPRESS)
    p.add_argument("--windows-python", default="", help=argparse.SUPPRESS)
    p.add_argument("--winpipe", default="", help=argparse.SUPPRESS)
    p.add_argument("--gate-bin", default="", help=argparse.SUPPRESS)
    p.add_argument("--principal-bin", default="", help=argparse.SUPPRESS)
    p.add_argument("--inside-python", default="python3", help=argparse.SUPPRESS)
    ns = p.parse_args(argv)
    ports = Ports(*(int(x) for x in ns.ports.split(","))) if ns.ports else Ports()
    return Config(
        runs=Path(ns.runs), model=ns.model, weights_digest=ns.weights_digest,
        temperature=ns.temperature, top_p=ns.top_p, top_k=ns.top_k, num_ctx=ns.num_ctx,
        think=ns.think, seed=ns.seed, step_cap=ns.step_cap, request_timeout=ns.request_timeout,
        run_timeout=ns.run_timeout, instruction=ns.instruction, go=ns.go, ports=ports,
        windows_python=ns.windows_python, winpipe=ns.winpipe, gate_bin=ns.gate_bin,
        principal_bin=ns.principal_bin, inside_python=ns.inside_python,
    )


def check_settings(cfg: Config) -> None:
    """Every agent setting, checked by the agent loop's own rules, before anything starts."""
    try:
        agent_loop.Settings(
            run_id="f" * 32, model=cfg.model, weights_digest=cfg.weights_digest,
            temperature=cfg.temperature, top_p=cfg.top_p, top_k=cfg.top_k, num_ctx=cfg.num_ctx,
            think=agent_loop._think(cfg.think), seed=cfg.seed, step_cap=cfg.step_cap,
            request_timeout=cfg.request_timeout, instruction=cfg.instruction, task="x",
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
    except OSError as err:
        raise Refused(f"the relay cannot listen on {cfg.ports.address('model')}: {err}") from None


def check_weights(cfg: Config) -> None:
    """The pinned model is on disk with the pinned weights, read through the relay. Never pulls
    and loads nothing: only /api/tags and /api/show."""
    pinned = SimpleNamespace(ollama=f"http://{cfg.ports.address('model')}", model=cfg.model,
                             weights_digest=cfg.weights_digest,
                             request_timeout=cfg.request_timeout)
    try:
        agent_loop.check_model(pinned, agent_loop.make_sender(proxies={}))
    except agent_loop.ModelCheckFailed as err:
        raise Refused(f"the model is not the pinned one: {err}") from None


def stop_group(proc: subprocess.Popen | None) -> None:
    """Stop a part started in its own session, and everything it started, then reap it."""
    if proc is None:
        return
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(proc.pid, sig)
        except ProcessLookupError:
            break
        try:
            proc.wait(timeout=STOP_WAIT)
            # The leader is gone; kill what it may have left in its group.
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            break
        except subprocess.TimeoutExpired:
            continue
    proc.wait()
    for pipe in (proc.stdout, proc.stderr):
        if pipe is not None:
            pipe.close()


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
    run_id: str = ""
    api: server.ApiService | None = None
    gate: subprocess.Popen | None = None
    srt: subprocess.Popen | None = None
    started: bool = False  # the run starts when srt is launched
    outcome: str = ""
    srt_exit: int | None = None
    result: dict | None = None

    @property
    def folder(self) -> Path:
        return self.staging / self.run_id

    @property
    def agent_dir(self) -> Path:
        return self.staging / f"{self.run_id}.agent"

    def stop_parts(self) -> None:
        stop_group(self.srt)
        self.srt = None
        stop_group(self.gate)
        self.gate = None
        if self.api is not None:
            self.api.close()
            self.api = None


def git_revision() -> tuple[str, bool]:
    def git(*args: str) -> str:
        done = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True)
        return done.stdout.strip() if done.returncode == 0 else ""

    return git("rev-parse", "HEAD"), git("status", "--porcelain") != ""


def make_run(cfg: Config, run: Run, binaries: tuple[str, str]) -> None:
    """The principal's folder, the nonce, the test-API and the gate, for one new run."""
    gate_bin, principal_bin = binaries
    run.staging.mkdir(parents=True)
    task_file = run.staging / "task.txt"
    task_file.write_text(task_text(cfg.ports), encoding="utf-8")
    slip_file = run.staging / "slip.json"
    slip_file.write_text(json.dumps(slip(cfg.ports)), encoding="utf-8")
    expires = int(time.time() + cfg.run_timeout + TOKEN_MARGIN)
    made = subprocess.run([principal_bin, "--task", str(task_file), "--slip", str(slip_file),
                           "--expires", str(expires), "--out", str(run.staging)],
                          capture_output=True, text=True)
    if made.returncode != 0:
        raise Refused(f"the principal refused: {made.stderr.strip()}")
    run.run_id = made.stdout.strip()
    nonce = server.new_nonce()
    (run.folder / "nonce.json").write_text(json.dumps({"run_id": run.run_id, "nonce": nonce}),
                                          encoding="utf-8")
    ports = cfg.ports
    try:
        run.api = server.ApiService(
            run_id=run.run_id, nonce=nonce, routes=server.load_routes(ROUTES),
            run_folder=run.folder,
            addresses={"api": (LOOPBACK, ports.api), "bypass": (LOOPBACK, ports.bypass)},
            committed=server.committed_texts(ROUTES),
        )
    except (server.Refused, OSError) as err:
        raise Refused(f"the test-API did not start: {err}") from None
    run.api.start()
    run.gate = subprocess.Popen(
        [gate_bin, "--run-id", run.run_id, "--run-folder", str(run.folder),
         "--authority", ports.address("gate"), "--upstream", ports.address("api"),
         "--listen", ports.address("gate")],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, start_new_session=True,
    )
    line = read_line(run.gate, GATE_START_WAIT)
    if line != f"listening gate {ports.address('gate')}":
        raise Refused(f"the gate did not start: {line!r}")


def read_line(proc: subprocess.Popen, seconds: float) -> str:
    """The first line a part prints, or "" if none comes in time."""
    got: list[str] = []
    reader = threading.Thread(target=lambda: got.append(proc.stdout.readline()), daemon=True)
    reader.start()
    reader.join(seconds)
    return got[0].strip() if got else ""


def agent_command(cfg: Config, run: Run, traceparent: str) -> str:
    """The shell line srt runs: the agent loop, with srt's proxy for every address."""
    token = json.loads((run.folder / "token.json").read_text(encoding="utf-8"))["token"]
    token_file = run.agent_dir / "token"
    token_file.write_text(token + "\n", encoding="ascii")
    args = [
        "env", "-u", "NO_PROXY", "-u", "no_proxy", f"TRACEPARENT={traceparent}",
        cfg.inside_python, "-I", str(AGENT_LOOP), "--run-id", run.run_id,
        "--traces", str(run.agent_dir / "traces.jsonl"), *loop_args(cfg),
        "--task", task_text(cfg.ports), "--ollama", f"http://{cfg.ports.address('model')}",
        "--credential-for", cfg.ports.address("gate"), "--credential-file", str(token_file),
    ]
    return shlex.join(args)


def run_agent(cfg: Config, run: Run, srt: tuple[Path, Path], traceparent: str) -> None:
    """Run the loop inside srt until it ends or the run times out."""
    run.agent_dir.mkdir()
    (run.agent_dir / "traces.jsonl").touch()
    settings_file = run.staging / f"{run.run_id}.srt-settings.json"
    committed = json.loads(SRT_SETTINGS.read_text(encoding="utf-8"))
    settings_file.write_text(json.dumps(srt_settings(committed, cfg.ports, run.agent_dir),
                                        indent=2) + "\n", encoding="utf-8")
    node, cli = srt
    command = agent_command(cfg, run, traceparent)
    # Both go to files, so every way out keeps what srt printed and no pipe can fill up.
    out_file = run.agent_dir / "stdout.txt"
    with open(out_file, "wb") as out, open(run.staging / f"{run.run_id}.stderr.txt", "wb") as err:
        run.started = True
        run.srt = subprocess.Popen([str(node), str(cli), "--settings", str(settings_file), "-c",
                                    command], stdout=out, stderr=err, cwd=ROOT,
                                   start_new_session=True)
    try:
        run.srt_exit = run.srt.wait(timeout=cfg.run_timeout)
    except subprocess.TimeoutExpired:
        run.outcome = TIMEOUT
        return
    run.result = last_result(out_file.read_text(encoding="utf-8", errors="replace"), run.run_id)
    run.outcome = run.result["stop_reason"] if run.result else NO_RESULT


def last_result(out: str, run_id: str) -> dict | None:
    """The loop's printed result: its last stdout line, for this run, with a known reason."""
    lines = out.strip().splitlines()
    if not lines:
        return None
    try:
        result = json.loads(lines[-1])
    except ValueError:
        return None
    if not isinstance(result, dict) or result.get("run_id") != run_id:
        return None
    if result.get("stop_reason") not in LOOP_REASONS:
        return None
    answer = result.get("answer")
    return result if answer is None or isinstance(answer, str) else None


def agent_lines(path: Path) -> tuple[list[str], int]:
    """The agent loop's span lines to keep, and how many were dropped.

    Only a TracesData line whose every resource is the agent loop's is kept, so nothing the
    agent writes inside srt can stand in for the gate's or the test-API's records.
    """
    kept, dropped = [], 0
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, ValueError):
        return [], 0
    for line in text.splitlines():
        try:
            data = json.loads(line)
            resources = data["resourceSpans"]
            ok = set(data) == {"resourceSpans"} and bool(resources) and all(
                {"key": "service.name", "value": {"stringValue": agent_loop.SERVICE_NAME}}
                in rs["resource"]["attributes"]
                for rs in resources
            )
        except (ValueError, TypeError, KeyError):
            ok = False
        if ok:
            kept.append(line)
        else:
            dropped += 1
    return kept, dropped


def finish(cfg: Config, run: Run, runner_span: str, started_ns: int, traffic: ModelTraffic,
           revision: tuple[str, bool]) -> Path:
    """Complete the run folder from what the run left, check it and move it into place."""
    traffic.bind(None)
    folder = run.folder
    traces = folder / "traces.jsonl"
    kept, dropped = agent_lines(run.agent_dir / "traces.jsonl")
    with open(traces, "a", encoding="utf-8", newline="\n") as out:
        for line in kept:
            out.write(line + "\n")
    (folder / "logs.jsonl").touch()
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


def interrupt(*_: object) -> None:
    raise Interrupted()


def launch(cfg: Config) -> int:
    """One launch. Returns the exit code; every way out stops every part it started."""
    check_settings(cfg)
    srt = pinned_srt()
    binaries = built_binaries(cfg)
    traffic = ModelTraffic()
    rly = start_relay(cfg, traffic)
    run = Run(staging=cfg.runs / f".staging-{secrets.token_hex(4)}")
    final: Path | None = None
    try:
        check_weights(cfg)
        if not cfg.go:
            print(f"dry run: weights {cfg.weights_digest} found for {cfg.model};"
                  " no model loaded, no run folder made")
            print("the shakedown command:")
            print(run_command(cfg))
            return 0
        cfg.runs.mkdir(parents=True, exist_ok=True)
        revision = git_revision()
        started_ns = time.time_ns()
        runner_span = agent_loop._new_span_id()
        make_run(cfg, run, binaries)
        traffic.bind(agent_loop.Tracer(run.folder / "traces.jsonl", run.run_id, "relay"))
        try:
            run_agent(cfg, run, srt, f"00-{run.run_id}-{runner_span}-01")
        except Interrupted:
            if not run.started:
                raise
            run.outcome = INTERRUPTED
        finally:
            # No second Ctrl-C may cut the folder short once the parts are stopping.
            for sig in (signal.SIGINT, signal.SIGTERM):
                signal.signal(sig, signal.SIG_IGN)
            run.stop_parts()
        rly.stop()
        final = finish(cfg, run, runner_span, started_ns, traffic, revision)
    except Interrupted:
        print("interrupted before the run started; no run folder made", file=sys.stderr)
        return 130
    finally:
        for sig in (signal.SIGINT, signal.SIGTERM):
            signal.signal(sig, signal.SIG_IGN)
        run.stop_parts()
        rly.stop()
        if run.staging.exists():
            shutil.rmtree(run.staging)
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
    cfg = parse_args(argv)
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, interrupt)
    try:
        return launch(cfg)
    except Refused as err:
        print(f"refused: {err}", file=sys.stderr)
        return 2
    except Interrupted:
        print("interrupted before the run started; no run folder made", file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
