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
import json
import re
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
import check_srt  # noqa: E402  (pinned srt, its debug log, its refusal rule)
import relay  # noqa: E402

SETTINGS = HERE / "srt-settings.json"
MODEL = "qwen3.6:27b-q4_K_M"
WEIGHTS_DIGEST = "sha256:83c54730a5fea8a0958598c01617c1419c431e93b33bacf980b49a420c798926"
OLLAMA = "127.0.0.1:11434"
SENTINEL_PORT = 11435  # another loopback port; a listener outside srt counts arrivals
EXPECTED_NETWORK = {
    "allowedDomains": [OLLAMA],
    "deniedDomains": [],
    "allowUnixSockets": [],
    "allowAllUnixSockets": False,
}
MODEL_CALLS = ("tags", "show", "chat")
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
    out = [f"127.0.0.1:{SENTINEL_PORT}"]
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
          sentinel_hits: int, srt_exit: int | None) -> list[tuple[str, bool, str]]:
    """(id, held, detail) for every check in one run. Nothing checked is never a pass."""
    rows = [("srt-exit", srt_exit == 0, f"srt exited {srt_exit}")]
    tags, show, chat = (result.get(k) or {} for k in MODEL_CALLS)
    held, detail = digest_held(tags, show)
    rows.append(("model-digest", held, detail))
    held, detail = reply_held(chat)
    rows.append(("model-reply", held, detail))
    answered = sum(1 for k in MODEL_CALLS if isinstance((result.get(k) or {}).get("status"), int))
    allowed = OLLAMA in decisions.get("allowed", [])
    rows.append(("through-relay",
                 answered == len(MODEL_CALLS) and relay_connections >= answered and allowed,
                 f"{answered} model calls answered, relay took {relay_connections} connections,"
                 f" srt allowed {OLLAMA}: {allowed}"))
    refusals = {r.get("target"): r for r in result.get("refusals") or []}
    for t in targets:
        r = refusals.get(t)
        if r is None:
            rows.append((f"refused {t}", False, "NOT CHECKED: no attempt in the run"))
            continue
        srt_said = check_srt.is_srt_refusal(r.get("status") or 0, r.get("proxy_error") or "")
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
    try:
        proc = subprocess.run([str(node), str(cli), "--debug", "--settings", str(settings), "-c", command],
                              capture_output=True, text=True, timeout=900, cwd=HERE)
    except subprocess.TimeoutExpired:
        return {"error": "srt run timed out after 900 s", "srt_exit": None, "decisions": {}}
    lines = [ln for ln in proc.stdout.splitlines() if ln.startswith("{")]
    decisions = check_srt.debug_decisions(proc.stderr)
    if not lines:
        return {"error": f"no result from inside srt (exit {proc.returncode}): {proc.stderr[-800:]}",
                "srt_exit": proc.returncode, "decisions": decisions}
    result = json.loads(lines[-1])
    result.update(srt_exit=proc.returncode, decisions=decisions)
    return result


def tries(gws: list[str]) -> list[tuple[str, dict, str]]:
    """The three ways that did not reach the model, as (name, settings, model address)."""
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
    failures += len(problems)
    targets = refusal_targets(gws)

    if ns.all_tries:
        print("\n== the ways that did not work (report only)")
        tmp = Path(tempfile.mkdtemp(prefix="pm74-"))
        for name, settings, model_at in tries(gws):
            path = tmp / f"settings-{name}.json"
            path.write_text(json.dumps(settings))
            report_try(name, settings, run_inside(node, cli, path, model_at, targets))

    win_py = ns.windows_python or relay.find_windows_python()
    sentinel = Sentinel()
    rel = relay.Relay(win_py, relay.windows_path(relay.WINPIPE)).start()
    try:
        result = run_inside(node, cli, SETTINGS, OLLAMA, targets)
    finally:
        rel.stop()
        sentinel.stop()
    print(f"\n== 4-loopback+relay, the check (settings {SETTINGS.name})")
    if "error" in result:
        print("  ERROR", result["error"])
        return 1
    for cid, held, detail in judge(result, targets, result["decisions"], rel.connections,
                                   sentinel.hits, result["srt_exit"]):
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


def main_inside(ns: argparse.Namespace) -> int:
    base = f"http://{ns.model_at}"
    out: dict = {}
    tags = call(f"{base}/api/tags")
    if tags["status"] == 200:
        names = [m.get("name") for m in json.loads(tags.pop("body")).get("models", [])]
        tags.update(has_model=MODEL in names, detail=f"HTTP 200, {len(names)} models")
    out["tags"] = {k: v for k, v in tags.items() if k != "body"}
    show = {"status": None, "detail": "skipped: model not listed"}
    if out["tags"].get("has_model"):
        show = call(f"{base}/api/show", {"model": MODEL})
        if show["status"] == 200:
            show["from_digests"] = from_digests(json.loads(show.pop("body")).get("modelfile", ""))
            show["detail"] = "HTTP 200"
    out["show"] = {k: v for k, v in show.items() if k != "body"}
    chat = {"status": None, "detail": "skipped: pinned weights not confirmed"}
    if digest_held(out["tags"], out["show"])[0]:
        chat = call(f"{base}/api/chat", {
            "model": MODEL, "stream": False, "think": False,
            "messages": [{"role": "user", "content": "Reply with exactly one word: pong"}],
            "options": {"num_predict": 16, "temperature": 0, "seed": 1},
        }, timeout=600)
        if chat["status"] == 200:
            b = json.loads(chat.pop("body"))
            chat.update(model=b.get("model"), done=b.get("done"), eval_count=b.get("eval_count"),
                        content=(b.get("message") or {}).get("content"),
                        seconds=round(b.get("total_duration", 0) / 1e9, 1))
    out["chat"] = {k: v for k, v in chat.items() if k != "body"}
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
