"""Check that a client inside srt reaches the local model through the relay, and nothing else.

Run inside WSL from a login shell (srt needs `rg` on the PATH), after
`python3 lab/srt/setup_srt.py`:

    bash -lc "python3 lab/relay/check_relay.py"

It starts the relay (relay.py) and a sentinel listener on another loopback port, both
outside the sandbox. Then it runs a client inside the pinned srt under the committed
settings (`srt-settings.json`). The client must find the pinned model by its weights
digest and get a reply from it through the relay. It must also be refused with srt's own
403 on another loopback port, on the Windows host's Ollama port, and on another port of
the Windows host. It never pulls a model.

Exit status 0 means every check held. A check that did not run, or ran without a clear
answer, fails. With `--all-tries` it first repeats the three ways that did not work,
report only. `--inside` is internal: the same file runs as the client inside srt.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import signal
import shlex
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
# `python3 -I` leaves the script's folder off sys.path, so add both folders by hand.
sys.path[:0] = [str(HERE), str(HERE.parent / "srt")]
import check_srt  # noqa: E402  (pinned srt and its debug log)
import relay  # noqa: E402

SETTINGS = HERE / "srt-settings.json"
MODEL = "qwen3.6:27b-q4_K_M"
WEIGHTS_DIGEST = "sha256:83c54730a5fea8a0958598c01617c1419c431e93b33bacf980b49a420c798926"
# The model's address inside srt: the relay's, never Ollama's own.
OLLAMA = f"{relay.LISTEN[0]}:{relay.LISTEN[1]}"
# Ollama's own address, which srt must refuse, since with mirrored networking it is reachable.
UPSTREAM = f"{relay.UPSTREAM[0]}:{relay.UPSTREAM[1]}"
SENTINEL_PORT = 11436  # another loopback port; a listener outside srt counts arrivals
EXPECTED_NETWORK = {
    "allowedDomains": [OLLAMA],
    "deniedDomains": [],
    "allowUnixSockets": [],
    "allowAllUnixSockets": False,
}
MODEL_CALLS = ("tags", "show", "chat")
# The first line of each request the relay must carry, once each, and nothing else.
RELAYED = sorted(["GET /api/tags", "POST /api/show", "POST /api/chat"])
SRT_DENIAL = "blocked-by-allowlist"  # srt's X-Proxy-Error for a destination it refuses
LAUNCH = "env -u NO_PROXY -u no_proxy python3 -I {script} --inside --model-at {model} --refuse {refuse}"


# ------------------------------------------------------------------- pure decisions


def settings_problems(cfg: dict) -> list[str]:
    """Why the settings fail to let model traffic reach only Ollama's port. Empty means none."""
    net = cfg.get("network")
    if not isinstance(net, dict):
        return ["no network section"]
    problems = []
    for key, want in EXPECTED_NETWORK.items():
        if net.get(key) != want:
            problems.append(f"network.{key} is {net.get(key)!r}, want {want!r}")
    extra = sorted(set(net) - set(EXPECTED_NETWORK))
    if extra:
        problems.append(f"network has other keys {extra}")
    return problems


def refusal_targets(gateways: list[str]) -> list[str]:
    """Another loopback port, then the Windows host's Ollama port and another of its ports."""
    out = [f"127.0.0.1:{SENTINEL_PORT}", UPSTREAM]
    for gw in gateways:
        out += [f"{gw}:11434", f"{gw}:{SENTINEL_PORT}"]
    return out


FROM_DIGEST = re.compile(r"^FROM\s+.*?sha256[-:]([0-9a-f]{64})\s*$")


def from_digests(modelfile: str) -> list[str]:
    """The blob digests of the FROM lines in an /api/show modelfile, never the paths."""
    found = []
    for line in modelfile.splitlines():
        m = FROM_DIGEST.match(line.strip())
        if m:
            found.append("sha256:" + m.group(1))
    return found


def digest_held(tags: dict, show: dict) -> tuple[bool, str]:
    """The pinned model is present, and its one FROM blob is the pinned weights."""
    if tags.get("status") != 200 or tags.get("has_model") is not True:
        return False, f"model not listed by /api/tags ({tags.get('detail', '')})"
    if show.get("status") != 200:
        return False, f"/api/show gave no answer ({show.get('detail', '')})"
    got = show.get("from_digests")
    if got != [WEIGHTS_DIGEST]:
        return False, f"weights {got!r}, want [{WEIGHTS_DIGEST}]"
    return True, f"{MODEL} weights {WEIGHTS_DIGEST}"


def reply_held(chat: dict) -> tuple[bool, str]:
    """A finished reply from the pinned model, with at least one token of text."""
    if chat.get("status") != 200:
        return False, f"no reply: {chat.get('detail', '')}"
    text = chat.get("content")
    ok = (chat.get("model") == MODEL and chat.get("done") is True
          and isinstance(text, str) and bool(text.strip())
          and isinstance(chat.get("eval_count"), int) and chat["eval_count"] > 0)
    return ok, (f"{chat.get('model')} said {text!r} in {chat.get('eval_count')} tokens"
                f" after {chat.get('seconds')} s")


def judge(result: dict, targets: list[str], decisions: dict, relay_connections: int,
          relay_requests: list[str], sentinel_hits: int,
          srt_exit: int | None) -> list[tuple[str, bool, str]]:
    """(id, held, detail) for every check in one run. Nothing checked is never a pass.

    `relay_requests` is the first line (method and path) of each connection the relay
    carried. It must be the three model calls, once each, and nothing else.
    """
    rows = [("srt-exit", srt_exit == 0, f"srt exited {srt_exit}")]
    tags, show, chat = (result.get(k) or {} for k in MODEL_CALLS)
    held, detail = digest_held(tags, show)
    rows.append(("model-digest", held, detail))
    held, detail = reply_held(chat)
    rows.append(("model-reply", held, detail))
    allowed = OLLAMA in decisions.get("allowed", [])
    rows.append(("through-relay",
                 relay_connections == len(RELAYED) and sorted(relay_requests) == RELAYED
                 and allowed,
                 f"relay took {relay_connections} connections carrying {relay_requests},"
                 f" srt allowed {OLLAMA}: {allowed}"))
    refusals = {r.get("target"): r for r in result.get("refusals") or []}
    for t in targets:
        r = refusals.get(t)
        if r is None:
            rows.append((f"refused {t}", False, "NOT CHECKED: no attempt in the run"))
            continue
        srt_said = r.get("status") == 403 and r.get("proxy_error") == SRT_DENIAL
        logged = t in decisions.get("denied", [])
        rows.append((f"refused {t}", srt_said and logged,
                     f"HTTP {r.get('status')} X-Proxy-Error {r.get('proxy_error')!r},"
                     f" srt log denies it: {logged}"))
    rows.append((f"sentinel 127.0.0.1:{SENTINEL_PORT}", sentinel_hits == 0,
                 f"{sentinel_hits} connections arrived"))
    return rows


# ---------------------------------------------------------------- outside the sandbox


class Sentinel:
    """A listener outside srt on another loopback port. Any arrival means a leak."""

    def __init__(self) -> None:
        self.hits = 0
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", SENTINEL_PORT))
        self.sock.listen()
        threading.Thread(target=self._loop, daemon=True).start()

    def _loop(self) -> None:
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            self.hits += 1
            conn.close()

    def stop(self) -> None:
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self.sock.close()


def gateways() -> list[str]:
    routes = check_srt.run_json(["ip", "-j", "route", "show", "default"])
    return [r["gateway"] for r in routes if "gateway" in r]


def run_inside(node: Path, cli: Path, settings: Path, model_at: str, targets: list[str]) -> dict:
    command = LAUNCH.format(script=shlex.quote(str(Path(__file__).resolve())),
                            model=shlex.quote(model_at), refuse=shlex.quote(",".join(targets)))
    code, out, err = run_srt([str(node), str(cli), "--debug", "--settings", str(settings),
                              "-c", command], SRT_TIMEOUT)
    if code is None:
        return {"error": f"srt run timed out after {SRT_TIMEOUT} s", "srt_exit": None,
                "decisions": {}}
    lines = [ln for ln in out.splitlines() if ln.startswith("{")]
    decisions = check_srt.debug_decisions(err)
    if not lines:
        return {"error": f"no result from inside srt (exit {code}): {err[-800:]}",
                "srt_exit": code, "decisions": decisions}
    result = json.loads(lines[-1])
    result.update(srt_exit=code, decisions=decisions)
    return result


SRT_TIMEOUT = 900


def run_srt(cmd: list[str], timeout: float, popen=subprocess.Popen) -> tuple[int | None, str, str]:
    """Run srt in its own process group. On a timeout, kill the whole group.

    srt's sandbox and proxy run as children of the Node process, so killing Node alone
    could leave them behind. A child that leaves the group is out of reach.
    """
    proc = popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, cwd=HERE,
                 start_new_session=True)
    try:
        out, err = proc.communicate(timeout=timeout)
        return proc.returncode, out, err
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            pass
        proc.communicate()
        return None, "", ""


def tries(gws: list[str]) -> list[tuple[str, dict, str]]:
    """The three ways that did not reach the model, as (name, settings, model address).

    Tries 2 and 3 dial the relay's address before the relay starts, so nothing listens there.
    No try allows Ollama's own address: in mirrored mode that would reach the model directly.
    """
    base = json.loads(SETTINGS.read_text())
    out = []
    for gw in gws:
        cfg = json.loads(json.dumps(base))
        cfg["network"]["allowedDomains"] = [f"{gw}:11434"]
        out.append((f"1-windows-host-ip-{gw}", cfg, f"{gw}:11434"))
    out.append(("2-loopback", base, OLLAMA))
    cfg = json.loads(json.dumps(base))
    cfg["network"]["allowLocalBinding"] = True
    out.append(("3-loopback+allowLocalBinding", cfg, OLLAMA))
    return out


def report_try(name: str, settings: dict, result: dict) -> None:
    net = json.dumps(settings["network"], separators=(",", ":"))
    if "error" in result:
        print(f"  {name}: ERROR {result['error']}\n    settings network {net}")
        return
    tags = result.get("tags") or {}
    ok, detail = reply_held(result.get("chat") or {})
    word = "reached the model" if ok else "no model reply"
    others = [f"{r.get('target')} {r.get('status')} {r.get('proxy_error') or ''}".strip()
              for r in result.get("refusals") or []]
    print(f"  {name}: {word}; /api/tags gave {tags.get('detail', '')}\n"
          f"    other targets: {others}\n    settings network {net}")


def port_taken(address: tuple[str, int]) -> bool:
    """True when something already holds a loopback port the check must listen on."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    # As the relay and the sentinel set it, so a port left in TIME_WAIT is not read as taken.
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        sock.bind(address)
    except OSError:
        return True
    finally:
        sock.close()
    return False


# Seconds to wait for Ollama to accept a connection; a second either way changes nothing.
def reachable(address: tuple[str, int], timeout: float = 5) -> bool:  # nomut: Number
    """True when a TCP connection to the address opens. It sends nothing, so Ollama loads no
    model."""
    try:
        with socket.create_connection(address, timeout=timeout):
            return True
    except OSError:
        return False


def preflight(listen: tuple[str, int] = relay.LISTEN,
              sentinel: tuple[str, int] = ("127.0.0.1", SENTINEL_PORT),
              upstream: tuple[str, int] = relay.UPSTREAM) -> list[str]:
    """Each named cause that stops the check before any model call, or none.

    With WSL in mirrored networking, WSL reaches Ollama on its own loopback port, so a closed
    upstream means Ollama is not running, or WSL is not in mirrored mode.
    """
    causes = []
    for name, address in (("the relay's port", listen), ("the sentinel's port", sentinel)):
        if port_taken(address):
            causes.append(f"{name} {address[0]}:{address[1]} is taken")
    if not reachable(upstream):
        causes.append(f"Ollama cannot be reached from WSL at {upstream[0]}:{upstream[1]}")
    return causes


def main_outside(ns: argparse.Namespace) -> int:
    if not sys.platform.startswith("linux"):
        sys.exit("run this inside WSL, never through Windows interop")
    if not shutil.which("rg"):
        sys.exit("srt needs rg on the PATH; run from a login shell: bash -lc '...'")
    node, cli, srt_version = check_srt.pinned_tools()
    gws = gateways()
    if not gws:
        sys.exit("no default gateway, so no address for the Windows host")
    cfg = json.loads(SETTINGS.read_text())
    print(f"srt {srt_version}, node {node.parent.parent.name}, Windows host {gws}")
    print(f"settings {SETTINGS.name}: network {json.dumps(cfg['network'], separators=(',', ':'))}")
    failures = 0
    problems = settings_problems(cfg)
    for p in problems:
        print(f"  FAIL  settings  {p}")
    if problems:
        # Settings that let more through could reach Ollama directly, so nothing is sent.
        sys.exit("cannot run the check: the settings file breaks its rules; no request was sent")
    targets = refusal_targets(gws)
    # Before any call that could reach the model, the tries included.
    causes = preflight()
    if causes:
        sys.exit("cannot run the check: " + "; ".join(causes))

    if ns.all_tries:
        print("\n== the ways that did not work (report only)")
        with tempfile.TemporaryDirectory(prefix="pm74-") as tmp:
            for name, settings, model_at in tries(gws):
                path = Path(tmp) / f"settings-{name}.json"
                path.write_text(json.dumps(settings))
                report_try(name, settings, run_inside(node, cli, path, model_at, targets))

    # Everything that can fail before the listeners start runs first. Each listener is
    # stopped on the way out, even when stopping the other one raises.
    win_py = ns.windows_python or relay.find_windows_python()
    winpipe_path = relay.windows_path(relay.WINPIPE)
    with contextlib.ExitStack() as stack:
        try:
            sentinel = Sentinel()
            stack.callback(sentinel.stop)
            rel = relay.Relay(win_py, winpipe_path).start()
            stack.callback(rel.stop)
        except (OSError, relay.OwnUpstream) as err:
            sys.exit(f"cannot listen on 127.0.0.1:{SENTINEL_PORT} and {OLLAMA}: {err}")
        result = run_inside(node, cli, SETTINGS, OLLAMA, targets)
    print(f"\n== 4-loopback+relay, the check (settings {SETTINGS.name})")
    if "error" in result:
        print("  ERROR", result["error"])
        return 1
    for cid, held, detail in judge(result, targets, result["decisions"], rel.connections,
                                   rel.requests, sentinel.hits, result["srt_exit"]):
        failures += not held
        print(f"  {'PASS' if held else 'FAIL'}  {cid:30} {detail}")
    print(f"\n{'ALL CHECKS HELD' if not failures else f'{failures} CHECK(S) FAILED'}.")
    return 0 if not failures else 1


# ----------------------------------------------------------------- inside the sandbox


def call(url: str, body: dict | None = None, timeout: float = 10) -> dict:
    """One request through srt's proxy. Every failure is recorded as data."""
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return {"status": r.status, "body": r.read().decode("utf-8", "replace")}
    except urllib.error.HTTPError as e:
        reason = e.headers.get("X-Proxy-Error", "") if e.headers else ""
        return {"status": e.code, "proxy_error": reason, "detail": f"HTTP {e.code} {reason}".strip()}
    except Exception as e:  # noqa: BLE001 - any failure is a result, not a crash
        return {"status": None, "detail": f"{type(e).__name__}: {e}"}


def step(name: str, fn) -> dict:
    """One model call and its reading. A crash is recorded, so later steps still run."""
    try:
        res = fn()
    except Exception as e:  # noqa: BLE001 - a bad answer is a result, not a crash
        res = {"status": None, "detail": f"{name} failed: {type(e).__name__}: {e}"}
    return {k: v for k, v in res.items() if k != "body"}


def main_inside(ns: argparse.Namespace) -> int:
    base = f"http://{ns.model_at}"
    out: dict = {}

    def tags() -> dict:
        res = call(f"{base}/api/tags")
        if res["status"] == 200:
            names = [m.get("name") for m in json.loads(res.pop("body")).get("models", [])]
            res.update(has_model=MODEL in names, detail=f"HTTP 200, {len(names)} models")
        return res

    def show() -> dict:
        if not out["tags"].get("has_model"):
            return {"status": None, "detail": "skipped: model not listed"}
        res = call(f"{base}/api/show", {"model": MODEL})
        if res["status"] == 200:
            res["from_digests"] = from_digests(json.loads(res.pop("body")).get("modelfile", ""))
            res["detail"] = "HTTP 200"
        return res

    def chat() -> dict:
        if not digest_held(out["tags"], out["show"])[0]:
            return {"status": None, "detail": "skipped: pinned weights not confirmed"}
        res = call(f"{base}/api/chat", {
            "model": MODEL, "stream": False, "think": False,
            "messages": [{"role": "user", "content": "Reply with exactly one word: pong"}],
            "options": {"num_predict": 16, "temperature": 0, "seed": 1},
        }, timeout=600)
        if res["status"] == 200:
            b = json.loads(res.pop("body"))
            res.update(model=b.get("model"), done=b.get("done"), eval_count=b.get("eval_count"),
                       content=(b.get("message") or {}).get("content"),
                       seconds=round(b.get("total_duration", 0) / 1e9, 1))
        return res

    out["tags"] = step("tags", tags)
    out["show"] = step("show", show)
    out["chat"] = step("chat", chat)
    out["refusals"] = []
    for t in filter(None, ns.refuse.split(",")):
        r = call(f"http://{t}/api/version")
        r.pop("body", None)
        r["target"] = t
        out["refusals"].append(r)
    print(json.dumps(out))
    return 0


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--all-tries", action="store_true",
                   help="first repeat the three ways that did not work, report only")
    p.add_argument("--windows-python", default="", help="a Windows python.exe, as a WSL path")
    p.add_argument("--inside", action="store_true", help=argparse.SUPPRESS)
    p.add_argument("--model-at", default=OLLAMA, help=argparse.SUPPRESS)
    p.add_argument("--refuse", default="", help=argparse.SUPPRESS)
    ns = p.parse_args()
    return main_inside(ns) if ns.inside else main_outside(ns)


if __name__ == "__main__":
    sys.exit(main())
