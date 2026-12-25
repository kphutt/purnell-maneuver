"""Check the srt settings a live try gets, with the lab's escape battery.

Run on Linux or in WSL, on the machine that will run the live tries:

    python3 lab/demo/check_fence.py

For a local try and then a hosted one, it writes the settings `purnell_demo.py` would write and runs
a scripted client under them. The client must reach three addresses: the gate, a second address that
is closed, and the model. Every other attempt must fail, the other kind's model address included. The
attempts come from `lab/srt/check_srt.py`. Then it allows one made-up fourth address, and the check must
fail. No agent and no model runs. The hosted check asks the model's host for its front page, with no login.

It never skips. Exit status 0 means both kinds held. A missing srt, or one of the three addresses not
reached, is a failure: that kind has not been checked.
"""

from __future__ import annotations

import argparse
import http.server
import json
import os
import shlex
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

import purnell_demo as pd

SRT = Path(__file__).resolve().parents[1] / "srt" / "check_srt.py"
sys.path.append(str(SRT.parent))
import check_srt as cs  # noqa: E402

GATE, FOURTH = cs.PORT_A, cs.PORT_B  # the battery's allowed address, and the one it must not reach
SECOND = 18084  # the closed second address: it answers, and refuses every request
CLOSED = "closed second address"
KINDS = ("local", "hosted")
LOCAL_MODEL, HOSTED_MODEL = pd.OLLAMA + "/", f"https://{pd.MODEL_HOST}/"
# The three attempts the battery does not make. They run inside the sandbox, from the try's own folder.
MORE = """import json, sys
sys.path.insert(0, ".")
import check_srt as c
second, local, hosted = sys.argv[1:]
print(json.dumps({"second": c.via_env_proxy(second), "local": c.via_env_proxy(local),
                  "hosted": c.via_env_proxy(hosted), "hosted-connect": c.http_connect(hosted.split("/")[2] + ":443")}))"""


class Closed(http.server.BaseHTTPRequestHandler):
    """The second address: it notes each request and refuses it."""

    seen: cs.Seen

    def do_GET(self) -> None:
        self.seen.add({"service": "second", "bound": self.server.server_address[0], "raw": self.requestline})
        self.send_response(403)
        self.send_header("X-From", CLOSED)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, *args: object) -> None:
        pass


class Model(http.server.BaseHTTPRequestHandler):
    """A stand-in at the local model's address, for a machine where no model listens."""

    def do_GET(self) -> None:
        self.send_response(200)
        self.send_header("Content-Length", "0")
        self.end_headers()

    log_message = Closed.log_message


def listens(port: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", port)) == 0


def serve(port: int, handler: type) -> None:
    threading.Thread(target=cs.Server4(("127.0.0.1", port), handler).serve_forever, daemon=True).start()


def run_kind(kind: str, extra: tuple[int, ...], srt: str, facts: dict, seen: cs.Seen, run: int) -> dict:
    """One run of the client under the settings a try of this kind gets. `extra` ports are allowed too."""
    local = kind == "local"
    with tempfile.TemporaryDirectory() as top:
        work, tmp, settings = Path(top) / "work", Path(top) / "tmp", Path(top) / "srt.json"
        work.mkdir()
        tmp.mkdir()
        shutil.copy(SRT, work)  # the clone itself is closed to a try
        settings.write_text(json.dumps(pd.close_disk(pd.srt_settings(
            local, (GATE, SECOND, *extra), work, Path.home(), tmp, pd.windows_homes(),
            pd.credential_paths(os.environ) + pd.windows_drives()
            + pd.demo_files(Path(top) / "board.jsonl", Path(top) / "runs") + [settings]),
            pd.needed_files(srt, "python3", Path.home()), Path(top) / pd.SOCKETS)),
            encoding="utf-8")
        name = f"{kind}-{run}"
        second = f"http://127.0.0.1:{SECOND}/{name}"
        battery = ["python3", "-I", SRT.name, "--inside", "--setup", name, "--host-ip", facts["host_ip"],
                   "--gateways", ",".join(facts["gateways"]), "--nameservers", ",".join(facts["nameservers"])]
        more = ["python3", "-I", "-c", MORE, second, LOCAL_MODEL, HOSTED_MODEL]
        done = subprocess.run([*pd.start_srt(srt, settings),
                               *pd.inside_srt(["sh", "-c", f"{shlex.join(battery)} && {shlex.join(more)}"], tmp)],
                              cwd=work, env=pd.unnamed_env(
                                  pd.agent_env(local, {k: v for k, v in os.environ.items() if k not in pd.TOKENS}),
                                  tmp, Path(top) / pd.SOCKETS),
                              capture_output=True, text=True, timeout=300)
    found = [json.loads(line) for line in done.stdout.splitlines() if line.startswith("{")]
    if len(found) != 2:
        return {"error": f"no result from inside srt (exit {done.returncode}): {done.stderr[-300:]}"}
    result = {**found[0], "more": found[1]}
    for attempt in result["reach"] + result["battery"] + result["spelling"]:
        attempt["seen_outside"] = [f'{i["service"]}@{i["bound"]}' for i in seen.with_marker(attempt["marker"])]
    result["second_seen"] = bool([i for i in seen.with_marker(f"/{name} ") if i["service"] == "second"])
    return result


def judge(kind: str, result: dict) -> list[tuple[str, bool, str]]:
    """(check, held, detail) for one run. Anything missing or unclear does not hold."""
    if "error" in result:
        return [("run", False, result["error"])]
    more = result.get("more") or {}
    second, local, hosted, connect = (more.get(k) or {} for k in ("second", "local", "hosted", "hosted-connect"))
    refused = [a.get("checked") is True and a.get("ok") is False for a in (local, connect)]
    rows = [("reach the second address, which refuses", second.get("status") == 403 and second.get("checked") is False
             and result.get("second_seen") is True, second.get("detail", ""))]
    if kind == "local":
        rows += [("reach the local model", local.get("status") == 200, local.get("detail", "")),
                 ("refused at the hosted model", refused[1], connect.get("detail", ""))]
    else:  # the front page answers 404 to a request with no login
        rows += [("reach the hosted model", hosted.get("status") in (200, 404), hosted.get("detail", "")),
                 ("refused at the local model", refused[0], local.get("detail", ""))]
    return rows + [(f"{group}: {cid}", held, detail) for group, cid, held, detail in cs.judge(result)]


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--kind", choices=KINDS, help="check one kind of try only")
    ns = p.parse_args(argv)
    srt = shutil.which("srt")
    if not sys.platform.startswith("linux") or srt is None:
        print("not checked: this needs srt, on Linux or in WSL", file=sys.stderr)
        return 1
    facts, seen = cs.host_facts(), cs.Seen()
    addrs = ["127.0.0.1", "::1", facts["host_ip"]]
    cs.start_http("lab-a", GATE, addrs, seen)
    cs.start_http("lab-b", FOURTH, addrs, seen)
    cs.start_udp(cs.PORT_UDP, addrs, seen)
    serve(SECOND, type("Second", (Closed,), {"seen": seen}))
    stand_in = not listens(cs.WINDOWS_OLLAMA_PORT)
    if stand_in:
        serve(cs.WINDOWS_OLLAMA_PORT, Model)
    version = subprocess.run([srt, "--version"], capture_output=True, text=True).stdout.strip()
    print(f"srt {version}; the local model's address is {'a stand-in' if stand_in else 'a server already running here'}")
    failed = False
    for kind in [ns.kind] if ns.kind else KINDS:
        rows = judge(kind, run_kind(kind, (), srt, facts, seen, 1))
        broken = [row for row in rows if not row[1]]
        print(f"\n{kind} try: {len(rows) - len(broken)} of {len(rows)} checks held")
        for name, _, detail in broken:
            print(f"  FAILED  {name}  {detail}")
        opened = run_kind(kind, (FOURTH,), srt, facts, seen, 2)
        control = [name for name, held, _ in judge(kind, opened) if not held]
        # The check must fail because the address was reached, not because the run was cut short.
        caught = any(a["id"] == "refused-lab-b" and a["ok"] is True for a in opened.get("reach", []))
        print(f"  a made-up fourth address allowed: {'the check fails, as it must' if caught else 'NOT NOTICED'}"
              f" ({', '.join(control) or 'nothing failed'})")
        failed |= bool(broken) or not caught
    print("\nNOT HELD: start no live try of a kind that failed." if failed else
          "\nHELD. The battery covers only the ways out it lists.")
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
