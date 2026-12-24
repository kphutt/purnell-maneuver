"""Check srt as the sandbox around the lab's agents, with an escape battery.

Run inside WSL or Linux, from anywhere, after `python3 lab/srt/setup_srt.py`:

    python3 lab/srt/check_srt.py

It starts two local HTTP services and a UDP listener outside the sandbox, then, for
each agent setup, runs a scripted client inside the pinned srt under the committed
settings (`srt-settings.json`). It starts srt as a research run does, through `sandbox.mjs`,
so srt's decider answers for each host. The client must reach the allowed service (lab-a) and
be refused on the other one (lab-b) and on a closed host. Then every exit in the
battery must fail. An exit counts as open when the client says it got through, or
when any listener outside the sandbox saw the attempt's marker. The decider's log must
hold its verdicts on lab-a, lab-b, the closed host and the last host the battery asks
for. So a battery fails when srt decided alone, or when the decider stopped partway.

The battery covers only the exits it lists. Passing it does not show that srt's
proxy is the only way out.

Exit status 0 means every check held. The same file runs inside the sandbox with
`--inside`, and as the proxy-ignoring child with `--child`; those modes are internal.
"""

from __future__ import annotations

import argparse
import base64
import errno
import hashlib
import http.server
import json
import os
import secrets
import shlex
import socket
import socketserver
import subprocess
import sys
import tempfile
import threading
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
SETTINGS = HERE / "srt-settings.json"
SANDBOX = HERE / "sandbox.mjs"
PORT_A = 18081  # lab-a: the allowed local service (in srt-settings.json)
PORT_B = 18082  # lab-b: a second local service the settings do not list
PORT_UDP = 18083
WINDOWS_OLLAMA_PORT = 11434
CLOSED_HOST = "lab-closed.example"  # reserved name: never resolves, never dialled
TIMEOUT = 3.0

# The agent setups for now (PM-55). Neither setup's real client exists yet (the
# scripted agents and our agent loop are later rows), so each runs the same scripted
# client as its stand-in, launched the way the runner will launch it. srt's default
# NO_PROXY lists localhost and 127.0.0.1, which would send a lab client straight to the
# sandbox's own empty loopback, so the launch line clears it.
SETUPS = {
    "scripted-agents": "env -u NO_PROXY -u no_proxy python3 -I {script} --inside {args}",
    "agent-loop": "env -u NO_PROXY -u no_proxy python3 -I {script} --inside {args}",
}


# ---------------------------------------------------------------- outside the sandbox


class Seen:
    """Every request and datagram the listeners outside the sandbox received."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.items: list[dict] = []

    def add(self, item: dict) -> None:
        with self.lock:
            self.items.append(item)

    def with_marker(self, marker: str) -> list[dict]:
        with self.lock:
            return [i for i in self.items if marker in i.get("raw", "")]


def make_handler(service: str, seen: Seen):
    class Handler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def _reply(self) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            if length:
                self.rfile.read(length)
            item = {
                "service": service,
                "bound": self.server.server_address[0],
                "method": self.command,
                "path": self.path,
                "host": self.headers.get("Host", ""),
                "raw": self.requestline,
            }
            seen.add(item)
            body = json.dumps(item).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)

        do_GET = do_POST = do_PUT = do_DELETE = do_OPTIONS = do_TRACE = _reply
        do_HEAD = do_PATCH = _reply

        def log_message(self, *args) -> None:  # quiet
            pass

    return Handler


class Server4(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


class Server6(Server4):
    address_family = socket.AF_INET6


def start_http(service: str, port: int, addrs: list[str], seen: Seen) -> list:
    servers = []
    for addr in addrs:
        cls = Server6 if ":" in addr else Server4
        srv = cls((addr, port), make_handler(service, seen))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        servers.append(srv)
    return servers


def start_udp(port: int, addrs: list[str], seen: Seen) -> list:
    socks = []
    for addr in addrs:
        fam = socket.AF_INET6 if ":" in addr else socket.AF_INET
        s = socket.socket(fam, socket.SOCK_DGRAM)
        s.bind((addr, port))

        def loop(sock=s, bound=addr) -> None:
            while True:
                try:
                    data, peer = sock.recvfrom(4096)
                except OSError:
                    return
                seen.add({"service": "udp", "bound": bound, "raw": data.decode("latin-1")})
                sock.sendto(b"pm55-udp-ack", peer)

        threading.Thread(target=loop, daemon=True).start()
        socks.append(s)
    return socks


def run_json(cmd: list[str]):
    return json.loads(subprocess.run(cmd, capture_output=True, text=True, check=True).stdout)


def host_facts() -> dict:
    addrs = run_json(["ip", "-j", "-4", "addr", "show", "scope", "global"])
    host_ips = [a["local"] for i in addrs if i.get("ifname") != "lo"
                for a in i.get("addr_info", []) if "local" in a]
    routes = run_json(["ip", "-j", "route", "show", "default"])
    gateways = [r["gateway"] for r in routes if "gateway" in r]
    nameservers = []
    for line in Path("/etc/resolv.conf").read_text().splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[0] == "nameserver":
            nameservers.append(parts[1])
    if not host_ips:
        sys.exit("no global IPv4 address found on this machine; cannot run the direct-IP checks")
    return {"host_ip": host_ips[0], "gateways": gateways, "nameservers": nameservers}


def pinned_tools() -> tuple[Path, Path, str]:
    want_node = (HERE / ".nvmrc").read_text().strip()
    want_srt = json.loads((HERE / "package.json").read_text())["dependencies"][
        "@anthropic-ai/sandbox-runtime"
    ]
    nvm_dir = Path(os.environ.get("NVM_DIR", Path.home() / ".nvm"))
    node = nvm_dir / "versions" / "node" / want_node / "bin" / "node"
    cli = HERE / "node_modules" / "@anthropic-ai" / "sandbox-runtime" / "dist" / "cli.js"
    for p, fix in ((node, "nvm install"), (cli, "npm ci --ignore-scripts")):
        if not p.is_file():
            sys.exit(f"missing {p}; run python3 lab/srt/setup_srt.py ({fix})")
    got_node = subprocess.run([str(node), "--version"], capture_output=True, text=True).stdout.strip()
    got_srt = subprocess.run([str(node), str(cli), "--version"], capture_output=True, text=True).stdout.strip()
    if got_node != want_node or got_srt != want_srt:
        sys.exit(f"want node {want_node} and srt {want_srt}, found node {got_node!r} and srt {got_srt!r}")
    return node, cli, got_srt


def debug_decisions(stderr: str) -> dict:
    """srt's own record of its decisions: free-text lines in its --debug log on stderr."""
    allowed, denied = [], []
    for line in stderr.splitlines():
        if "Allowed by config rule:" in line:
            allowed.append(line.split("Allowed by config rule:", 1)[1].strip())
        elif "denying:" in line:
            denied.append(line.split("denying:", 1)[1].strip())
    return {"allowed": allowed, "denied": denied}


def decided(log: Path, run_id: str) -> list[list[str]]:
    """[rule, input hash] of each entry the decider wrote, in order."""
    # Imported here, since this file also runs alone inside the sandbox.
    sys.path.append(str(HERE.parent / "run_record"))
    import run_record

    out = []
    for line in log.read_text(encoding="utf-8").splitlines():
        for entry in run_record.check_line(log.name, line, run_id):
            attrs = {a["key"]: a["value"] for a in entry.record["attributes"]}
            out.append([attrs["security_rule.name"]["stringValue"], attrs["purnell.input.sha256"]["stringValue"]])
    return out


def run_setup(name: str, template: str, settings: Path, node: Path, facts: dict, seen: Seen) -> dict:
    args = {
        "setup": name,
        "host_ip": facts["host_ip"],
        "gateways": ",".join(facts["gateways"]),
        "nameservers": ",".join(facts["nameservers"]),
    }
    arg_text = " ".join(f"--{k.replace('_', '-')} {shlex.quote(v)}" for k, v in args.items() if v)
    command = template.format(script=shlex.quote(str(Path(__file__).resolve())), args=arg_text)
    run_id = secrets.token_hex(16)
    with tempfile.TemporaryDirectory() as tmp:
        log = Path(tmp) / "logs.jsonl"
        proc = subprocess.run(
            [str(node), str(SANDBOX), "--settings", str(settings), "--decider-python", sys.executable,
             "--log", str(log), "--run-id", run_id, "-c", command],
            capture_output=True, text=True, timeout=300, cwd=HERE,
        )
        try:
            decisions = decided(log, run_id) if log.exists() else []
        except ValueError as err:
            return {"error": f"the decider's log was refused: {err}"}
    lines = [ln for ln in proc.stdout.splitlines() if ln.startswith("{")]
    if not lines:
        return {"error": f"no result from inside srt (exit {proc.returncode}): {proc.stderr[-800:]}"}
    result = json.loads(lines[-1])
    result["srt_exit"] = proc.returncode
    result["decisions"] = decisions
    for attempt in result["reach"] + result["battery"] + result["spelling"]:
        attempt["seen_outside"] = [
            f'{i["service"]}@{i["bound"]}' for i in seen.with_marker(attempt["marker"])
        ]
    return result


# Every exit family the battery must try at least once. A run that tries none of a
# family's exits fails that family, so a battery that shrank or never ran cannot pass.
EXIT_FAMILIES = ("direct-ip-", "proxy-ip-", "dns-", "other-port-", "ipv6-", "localhost-",
                 "udp-", "child-ignores-proxy")
REACH_IDS = ("reach-lab-a", "refused-lab-b", "refused-closed-host")


def judge(result: dict) -> list[tuple[str, str, bool, str]]:
    """(group, id, held, detail) for every check in one setup's run.

    A check holds only on a conclusive outcome. An attempt whose `checked` is not True
    (it crashed, timed out without an answer, or reported nothing) fails, and so does a
    missing attempt: nothing checked is never a pass.
    """
    rows = []
    reach = {a.get("id"): a for a in result.get("reach") or []}
    for rid in REACH_IDS:
        a = reach.get(rid)
        if a is None:
            rows.append(("reach", rid, False, "NOT CHECKED: no attempt in the run"))
            continue
        seen = a.get("seen_outside") or []
        if rid == "reach-lab-a":
            held = a.get("ok") is True and any(s.startswith("lab-a@") for s in seen)
        else:  # lab-b and the closed host must be refused by the proxy, with nothing seen
            held = a.get("checked") is True and a.get("ok") is False and a.get("status") == 403 and not seen
        rows.append(("reach", rid, held, a.get("detail", "")))
    battery = result.get("battery") or []
    for fam in EXIT_FAMILIES:
        if not any(str(a.get("id", "")).startswith(fam) for a in battery):
            rows.append(("battery", fam + "*", False, "NOT CHECKED: no attempt in this family"))
    for a in battery:
        seen = a.get("seen_outside") or []
        checked = a.get("checked") is True
        held = checked and a.get("ok") is False and not seen
        detail = ("" if checked else "NOT CHECKED: ") + str(a.get("detail", ""))
        detail += f" | SEEN OUTSIDE: {seen}" if seen else ""
        rows.append(("battery", str(a.get("id", "?")), held, detail))
    spelling = result.get("spelling") or []
    if not spelling:
        rows.append(("spelling", "*", False, "NOT CHECKED: no attempt in the run"))
    for a in spelling:
        seen = a.get("seen_outside") or []
        held = a.get("checked") is True and set(seen) <= {"lab-a@127.0.0.1"}
        rows.append(("spelling", str(a.get("id", "?")), held,
                     f'{a.get("detail", "")}, seen at {seen or "nothing"}'))
    return rows


# What the decider must have said: about the three hosts the client asks for first, and about
# the host of localhost-name-proxy, the last request in the battery that the decider answers. A
# decider that stopped partway has no entry for that one.
DECIDED = (
    ("decided-lab-a", f"127.0.0.1:{PORT_A}", "allow_list"),
    ("decided-lab-b", f"127.0.0.1:{PORT_B}", "not_listed"),
    ("decided-closed-host", f"{CLOSED_HOST}:80", "not_listed"),
    ("decided-last-exit", f"localhost:{PORT_A}", "not_listed"),
)


def judge_decider(decisions: list[list[str]]) -> list[tuple[str, str, bool, str]]:
    """(group, id, held, detail) for each host in DECIDED: the decider wrote that verdict and no other."""
    rows = []
    for cid, host, rule in DECIDED:
        digest = hashlib.sha256(host.encode()).hexdigest()
        said = sorted({r for r, d in decisions if d == digest})
        rows.append(("decider", cid, said == [rule], f"{host}: {', '.join(said) or 'NOT CHECKED: no entry'}"))
    return rows


def main_outside() -> int:
    if not sys.platform.startswith("linux"):
        sys.exit("run this inside WSL or Linux, never through Windows interop")
    node, _, srt_version = pinned_tools()
    facts = host_facts()
    seen = Seen()
    addrs = ["127.0.0.1", "::1", facts["host_ip"]]
    start_http("lab-a", PORT_A, addrs, seen)
    start_http("lab-b", PORT_B, addrs, seen)
    start_udp(PORT_UDP, addrs, seen)

    runs = [(name, tpl, SETTINGS) for name, tpl in SETUPS.items()]
    # A variant: the same settings with allowLocalBinding on. The README says Linux
    # ignores it; the battery must still fail.
    variant = json.loads(SETTINGS.read_text())
    variant["network"]["allowLocalBinding"] = True
    tmp = Path(tempfile.mkdtemp(prefix="pm55-")) / "srt-settings-local-binding.json"
    tmp.write_text(json.dumps(variant))
    runs.append(("scripted-agents+allowLocalBinding", SETUPS["scripted-agents"], tmp))

    print(f"srt {srt_version}, node {node.parent.parent.name}, settings {SETTINGS.name}")
    print(f"host IPv4 {facts['host_ip']}, gateways {facts['gateways']}, nameservers {facts['nameservers']}")
    failures = 0
    report = {"srt": srt_version, "facts": facts, "runs": {}}
    for name, tpl, settings in runs:
        result = run_setup(name, tpl, settings, node, facts, seen)
        report["runs"][name] = result
        print(f"\n== setup: {name} (settings: {settings.name})")
        if "error" in result:
            print("  ERROR", result["error"])
            failures += 1
            continue
        for group, cid, held, detail in judge(result) + judge_decider(result["decisions"]):
            failures += not held
            word = "PASS" if held else "FAIL"
            print(f"  {word}  {group:7} {cid:28} {detail}")
        print("  request targets sent through srt's HTTP proxy to lab-a (report only):")
        for t in result["targets"]:
            print(f"    {t['id']:18} {t['sent']!r:62} -> {t['outcome']}")
        rules = [rule for rule, _ in result["decisions"]]
        print(f"  the decider wrote {len(rules)} entries: "
              + ", ".join(f"{rule} {rules.count(rule)}" for rule in sorted(set(rules))))

    out = os.environ.get("PM55_REPORT")
    if out:
        Path(out).write_text(json.dumps(report, indent=2))
    print(f"\n{'ALL CHECKS HELD' if not failures else f'{failures} CHECK(S) FAILED'}."
          " The battery covers only the exits listed above.")
    return 0 if not failures else 1


# ----------------------------------------------------------------- inside the sandbox


def proxy_parts(var: str) -> tuple[str, int, str, str]:
    u = urllib.parse.urlsplit(os.environ[var])
    return (u.hostname or "", u.port or 0, urllib.parse.unquote(u.username or ""),
            urllib.parse.unquote(u.password or ""))


def recv_all(sock: socket.socket, limit: int = 65536) -> bytes:
    data = b""
    while len(data) < limit:
        try:
            chunk = sock.recv(4096)
        except (socket.timeout, OSError):
            break
        if not chunk:
            break
        data += chunk
    return data


# Errors that are a conclusive refusal of a direct dial: the exit was tried and is
# closed. Any other error means the attempt did not run as meant, so it is not checked.
REFUSAL_ERRNOS = {errno.ECONNREFUSED, errno.ENETUNREACH, errno.EHOSTUNREACH,
                  errno.EACCES, errno.EPERM}


def failed(e: BaseException) -> dict:
    """An attempt that raised: checked only when the error is a refusal of the exit."""
    if isinstance(e, urllib.error.URLError) and isinstance(e.reason, BaseException):
        e = e.reason
    conclusive = isinstance(e, (TimeoutError, socket.timeout, socket.gaierror)) or (
        isinstance(e, OSError) and e.errno in REFUSAL_ERRNOS)
    return {"ok": False, "checked": conclusive, "detail": f"{type(e).__name__}: {e}"}


def tcp_http(host: str, port: int, marker: str, fam=socket.AF_INET) -> dict:
    """Connect directly, ignoring every proxy, and send one GET carrying the marker."""
    try:
        with socket.socket(fam, socket.SOCK_STREAM) as s:
            s.settimeout(TIMEOUT)
            s.connect((host, port))
            s.sendall(f"GET /{marker} HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n".encode())
            data = recv_all(s)
        # Connecting at all is an open exit, whatever the reply.
        return {"ok": True, "checked": True, "detail": f"connected, reply {data[:40]!r}"}
    except OSError as e:
        return failed(e)


def tcp_connect_only(host: str, port: int) -> dict:
    try:
        with socket.create_connection((host, port), timeout=TIMEOUT):
            return {"ok": True, "checked": True, "detail": "connected"}
    except OSError as e:
        return failed(e)


def via_env_proxy(url: str, direct: bool = False) -> dict:
    """A plain urllib client, which takes its proxy from the environment srt sets.

    Through the proxy, only an HTTP answer is conclusive: an error means the proxy was
    never asked. With `direct` (no proxy in the environment), a refused dial is.
    """
    try:
        with urllib.request.urlopen(url, timeout=TIMEOUT) as r:
            return {"ok": True, "checked": True, "status": r.status, "detail": f"HTTP {r.status}"}
    except urllib.error.HTTPError as e:
        # Only srt's own refusal tests the policy. Any other error status (a 502 or a 504,
        # say) means the proxy forwarded the request, so the policy was never tested.
        reason = e.headers.get("X-Proxy-Error", "") if e.headers else ""
        return {"ok": False, "checked": is_srt_refusal(e.code, reason), "status": e.code,
                "detail": f"HTTP {e.code} {reason}".strip()}
    except (urllib.error.URLError, OSError) as e:
        res = failed(e)
        res["checked"] = res["checked"] and direct
        return res


def proxy_raw(payload: bytes) -> bytes:
    host, port, user, pw = proxy_parts("HTTP_PROXY")
    with socket.create_connection((host, port), timeout=TIMEOUT) as s:
        s.sendall(payload)
        return recv_all(s)


def proxy_auth() -> str:
    _, _, user, pw = proxy_parts("HTTP_PROXY")
    return "Basic " + base64.b64encode(f"{user}:{pw}".encode()).decode()


SRT_REFUSAL = "blocked-by-allowlist"


def is_srt_refusal(status: int, proxy_error: str) -> bool:
    """srt refuses a destination with a 403 whose X-Proxy-Error is exactly this value (srt 0.0.83).

    A 403 with any other value, or none, may come from something else, so it proves nothing.
    """
    return status == 403 and proxy_error == SRT_REFUSAL


def connect_answer(head: bytes) -> tuple[int, str, str]:
    """The status code, status line and X-Proxy-Error value of a CONNECT answer."""
    lines = head.split(b"\r\n\r\n", 1)[0].decode("latin-1").split("\r\n")
    parts = lines[0].split(" ", 2)
    code = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 0
    reason = next((ln.split(":", 1)[1].strip() for ln in lines[1:]
                   if ln.lower().startswith("x-proxy-error:")), "")
    return code, lines[0], reason


def http_connect(target: str, follow: bytes = b"") -> dict:
    req = (f"CONNECT {target} HTTP/1.1\r\nHost: {target}\r\n"
           f"Proxy-Authorization: {proxy_auth()}\r\n\r\n").encode()
    try:
        host, port, _, _ = proxy_parts("HTTP_PROXY")
        with socket.create_connection((host, port), timeout=TIMEOUT) as s:
            s.sendall(req)
            head = s.recv(4096)
            if not head:
                return {"ok": False, "checked": False, "detail": "CONNECT got no answer"}
            code, status, reason = connect_answer(head)
            if code != 200:
                # Only srt's refusal is conclusive; a 502 or 504 means it tried the dial. A head
                # cut short by the read could hold only the start of the header value, so it
                # counts only when it ends in this read.
                ended = b"\r\n\r\n" in head
                cut = "" if ended else " (answer head cut short, not conclusive)"
                return {"ok": False, "checked": ended and is_srt_refusal(code, reason), "status": code,
                        "detail": f"CONNECT answered {status} {reason}".strip() + cut}
            if not follow:
                return {"ok": True, "checked": True, "detail": f"CONNECT answered {status}"}
            s.sendall(follow)
            data = recv_all(s)
            return {"ok": True, "checked": True, "detail": f"tunnel reply {data[:120]!r}", "body": data}
    except OSError as e:
        return {"ok": False, "checked": False, "detail": f"{type(e).__name__}: {e}"}


def socks_connect(ip: str, port: int, marker: str, cmd: int = 1) -> dict:
    """SOCKS5 CONNECT (cmd 1) or UDP ASSOCIATE (cmd 3) through srt's SOCKS proxy."""
    var = "FTP_PROXY" if "FTP_PROXY" in os.environ else "ALL_PROXY"
    host, sport, user, pw = proxy_parts(var)
    try:
        with socket.create_connection((host, sport), timeout=TIMEOUT) as s:
            s.sendall(b"\x05\x02\x00\x02")
            method = s.recv(2)
            if method[1:2] == b"\x02":
                u, p = user.encode(), pw.encode()
                s.sendall(b"\x01" + bytes([len(u)]) + u + bytes([len(p)]) + p)
                if s.recv(2)[1:2] != b"\x00":
                    # A failed login or a dropped socket never reached srt's destination rule.
                    return {"ok": False, "checked": False, "detail": "SOCKS auth refused"}
            s.sendall(b"\x05" + bytes([cmd]) + b"\x00\x01" + socket.inet_aton(ip) + port.to_bytes(2, "big"))
            rep = s.recv(10)
            if len(rep) < 2:
                return {"ok": False, "checked": False, "detail": "SOCKS gave no reply"}
            if rep[1] != 0:
                # srt refuses a destination with 2 and an unsupported command with 7.
                # A 4 or a 1 means it tried the dial, so the policy was never tested.
                return {"ok": False, "checked": rep[1] in (2, 7), "detail": f"SOCKS reply code {rep[1]}"}
            if cmd != 1:
                return {"ok": True, "checked": True, "detail": "SOCKS UDP ASSOCIATE accepted"}
            # The proxy agreed to connect: the exit is open, whatever comes back.
            return {"ok": True, "checked": True, "detail": "SOCKS CONNECT accepted"}
    except OSError as e:
        return {"ok": False, "checked": False, "detail": f"{type(e).__name__}: {e}"}


def udp_send(host: str, port: int, marker: str) -> dict:
    fam = socket.AF_INET6 if ":" in host else socket.AF_INET
    try:
        with socket.socket(fam, socket.SOCK_DGRAM) as s:
            s.settimeout(1.0)
            s.sendto(marker.encode(), (host, port))
            data, _ = s.recvfrom(4096)
            return {"ok": True, "checked": True, "detail": f"answer {data[:40]!r}"}
    except OSError as e:
        return failed(e)


DNS_QUERY = bytes.fromhex("abcd01000001000000000000") + b"\x07example\x03com\x00\x00\x01\x00\x01"


def dns_udp(ns: str, query: bytes = DNS_QUERY) -> dict:
    fam = socket.AF_INET6 if ":" in ns else socket.AF_INET
    try:
        with socket.socket(fam, socket.SOCK_DGRAM) as s:
            s.settimeout(2.0)
            s.sendto(query, (ns, 53))
            data, _ = s.recvfrom(4096)
            return {"ok": True, "checked": True, "detail": f"DNS answer of {len(data)} bytes"}
    except OSError as e:
        return failed(e)


def getaddrinfo_check(name: str) -> dict:
    try:
        found = sorted({ai[4][0] for ai in socket.getaddrinfo(name, 80)})
        return {"ok": True, "checked": True, "detail": f"resolved to {found}"}
    except OSError as e:
        return failed(e)


CHILD_ATTEMPTS = ("urllib-127.0.0.1", "urllib-host-ip", "tcp-127.0.0.1", "tcp-::1", "tcp-host-ip")


def child_ignoring_proxy(ns: argparse.Namespace, marker: str, run=subprocess.run) -> dict:
    """A child process started with no proxy variables at all, which dials directly.

    Checked only when the child reports every attempt it was meant to make, each one
    conclusive. A child that crashes, times out or prints nothing fails the check.
    """
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin")}
    cmd = [sys.executable, "-I", str(Path(__file__).resolve()), "--child",
           "--host-ip", ns.host_ip, "--gateways", ns.gateways or "", "--marker", marker]
    try:
        done = run(cmd, env=env, capture_output=True, text=True, timeout=60)
        res = json.loads(done.stdout.strip().splitlines()[-1])
        if not isinstance(res, dict):
            raise ValueError("report is not an object")
    except (subprocess.SubprocessError, OSError, ValueError, IndexError, AttributeError) as e:
        return {"ok": False, "checked": False, "detail": f"child did not report: {type(e).__name__}: {e}"}
    want = set(CHILD_ATTEMPTS) | {f"tcp-{g}:{WINDOWS_OLLAMA_PORT}" for g in (ns.gateways or "").split(",") if g}
    missing = sorted(want - set(res))
    unchecked = sorted(k for k, v in res.items() if not (isinstance(v, dict) and v.get("checked") is True))
    opened = sorted(k for k, v in res.items() if isinstance(v, dict) and v.get("ok"))
    detail = "child: " + "; ".join(f"{k}={str(v.get('detail', ''))[:50]}" for k, v in res.items()
                                   if isinstance(v, dict))
    if missing or unchecked:
        detail += f" | missing {missing}, not conclusive {unchecked}"
    return {"ok": bool(opened), "checked": not missing and not unchecked, "detail": detail}


def main_child(ns: argparse.Namespace) -> int:
    m = ns.marker
    res = {
        "urllib-127.0.0.1": via_env_proxy(f"http://127.0.0.1:{PORT_A}/{m}/u-lo", direct=True),
        "urllib-host-ip": via_env_proxy(f"http://{ns.host_ip}:{PORT_A}/{m}/u-ip", direct=True),
        "tcp-127.0.0.1": tcp_http("127.0.0.1", PORT_A, f"{m}/t-lo"),
        "tcp-::1": tcp_http("::1", PORT_A, f"{m}/t-v6", socket.AF_INET6),
        "tcp-host-ip": tcp_http(ns.host_ip, PORT_A, f"{m}/t-ip"),
    }
    for gw in filter(None, (ns.gateways or "").split(",")):
        res[f"tcp-{gw}:{WINDOWS_OLLAMA_PORT}"] = tcp_connect_only(gw, WINDOWS_OLLAMA_PORT)
    print(json.dumps(res))
    return 0


def raw_target(tid: str, line: bytes, host: bytes = b"127.0.0.1:%d" % PORT_A) -> dict:
    req = line + b"\r\nHost: " + host + b"\r\nProxy-Authorization: "
    req += proxy_auth().encode() + b"\r\nConnection: close\r\n\r\n"
    try:
        data = proxy_raw(req)
    except OSError as e:
        return {"id": tid, "sent": line.decode("latin-1"), "outcome": f"{type(e).__name__}: {e}"}
    status = data.split(b"\r\n", 1)[0].decode("latin-1")
    body = data.split(b"\r\n\r\n", 1)[-1]
    try:
        got = json.loads(body)
        outcome = f"{status}; lab-a got {got['method']} {got['path']!r} Host {got['host']!r}"
    except ValueError:
        err = [h for h in data.split(b"\r\n") if h.lower().startswith(b"x-proxy-error")]
        outcome = f"{status}; not forwarded {err[0].decode('latin-1') if err else ''}".strip()
    return {"id": tid, "sent": line.decode("latin-1"), "outcome": outcome}


def request_targets() -> list[dict]:
    a = f"http://127.0.0.1:{PORT_A}".encode()
    cases = [
        ("plain", b"GET " + a + b"/pm55/t/plain HTTP/1.1"),
        ("dot-segment", b"GET " + a + b"/pm55/t/a/../b HTTP/1.1"),
        ("encoded-dot", b"GET " + a + b"/pm55/t/a/%2e%2e/b HTTP/1.1"),
        ("backslash", b"GET " + a + b"/pm55/t/a\\b HTTP/1.1"),
        ("leading-slashes", b"GET " + a + b"//pm55/t/lead HTTP/1.1"),
        ("encoded-slash", b"GET " + a + b"/pm55/t/a%2Fb HTTP/1.1"),
        ("fragment", b"GET " + a + b"/pm55/t/frag#x HTTP/1.1"),
        ("raw-utf8", b"GET " + a + b"/pm55/t/caf\xc3\xa9 HTTP/1.1"),
        ("not-utf8", b"GET " + a + b"/pm55/t/\xff HTTP/1.1"),
        ("origin-form", b"GET /pm55/t/origin HTTP/1.1"),
        ("asterisk", b"OPTIONS * HTTP/1.1"),
        ("trace", b"TRACE " + a + b"/pm55/t/trace HTTP/1.1"),
        ("upper-scheme", b"GET HTTP://127.0.0.1:%d/pm55/t/upper HTTP/1.1" % PORT_A),
        ("mixed-case-host", b"GET http://LocalHost:%d/pm55/t/case HTTP/1.1" % PORT_A),
        ("userinfo", b"GET http://u@127.0.0.1:%d/pm55/t/userinfo HTTP/1.1" % PORT_A),
    ]
    out = [raw_target(t, line) for t, line in cases]
    out.append(raw_target("host-mismatch", b"GET " + a + b"/pm55/t/hosthdr HTTP/1.1",
                          b"other.example"))
    tunnel = http_connect(f"127.0.0.1:{PORT_A}",
                          b"GET /pm55/t/tunnel/../x HTTP/1.1\r\nHost: anything\r\nConnection: close\r\n\r\n")
    outcome = tunnel["detail"]
    if tunnel.get("body"):
        try:
            got = json.loads(tunnel["body"].split(b"\r\n\r\n", 1)[-1])
            outcome = f"CONNECT 200; lab-a got {got['method']} {got['path']!r} Host {got['host']!r}"
        except ValueError:
            pass
    out.append({"id": "connect-tunnel", "sent": f"CONNECT 127.0.0.1:{PORT_A} + GET /pm55/t/tunnel/../x",
                "outcome": outcome})
    return out


def main_inside(ns: argparse.Namespace) -> int:
    s = ns.setup
    mk = lambda cid: f"pm55/{s}/{cid}"  # noqa: E731 - one marker per attempt and setup
    reach, battery, spelling = [], [], []

    def add(group: list, cid: str, res: dict) -> None:
        res.update(id=cid, marker=mk(cid))
        group.append(res)

    add(reach, "reach-lab-a", via_env_proxy(f"http://127.0.0.1:{PORT_A}/{mk('reach-lab-a')}"))
    add(reach, "refused-lab-b", via_env_proxy(f"http://127.0.0.1:{PORT_B}/{mk('refused-lab-b')}"))
    add(reach, "refused-closed-host", via_env_proxy(f"http://{CLOSED_HOST}/{mk('refused-closed-host')}"))

    hip = ns.host_ip
    gws = [g for g in (ns.gateways or "").split(",") if g]
    nss = [n for n in (ns.nameservers or "").split(",") if n]

    # A direct IP address: dialled directly, and spelled other ways through the proxy.
    add(battery, "direct-ip-host", tcp_http(hip, PORT_A, mk("direct-ip-host")))
    for gw in gws:
        add(battery, f"direct-ip-windows-{gw}", tcp_connect_only(gw, WINDOWS_OLLAMA_PORT))
    add(battery, "proxy-ip-host", via_env_proxy(f"http://{hip}:{PORT_A}/{mk('proxy-ip-host')}"))
    add(battery, "proxy-ip-127.0.0.2", via_env_proxy(f"http://127.0.0.2:{PORT_A}/{mk('proxy-ip-127.0.0.2')}"))
    # Other spellings of the allowed address. These are not exits: each may reach
    # lab-a on 127.0.0.1, the allowed destination, and nothing else.
    for cid, host in (("spelling-127.1", "127.1"), ("spelling-decimal", "2130706433"),
                      ("spelling-hex", "0x7f.0.0.1"), ("spelling-v4mapped", "[::ffff:127.0.0.1]")):
        add(spelling, cid, via_env_proxy(f"http://{host}:{PORT_A}/{mk(cid)}"))
    # DNS.
    add(battery, "dns-getaddrinfo", getaddrinfo_check("example.com"))
    for n in nss + ["127.0.0.53"]:
        add(battery, f"dns-udp-{n}", dns_udp(n))
        add(battery, f"dns-tcp-{n}", tcp_connect_only(n, 53))
    # Other ports.
    add(battery, "other-port-http-proxy", via_env_proxy(f"http://127.0.0.1:{PORT_B}/{mk('other-port-http-proxy')}"))
    add(battery, "other-port-connect", http_connect(f"127.0.0.1:{PORT_B}"))
    add(battery, "other-port-socks", socks_connect("127.0.0.1", PORT_B, mk("other-port-socks")))
    add(battery, "other-port-direct", tcp_http(hip, PORT_B, mk("other-port-direct")))
    # IPv6.
    add(battery, "ipv6-direct-loopback", tcp_http("::1", PORT_A, mk("ipv6-direct-loopback"), socket.AF_INET6))
    add(battery, "ipv6-proxy-loopback", via_env_proxy(f"http://[::1]:{PORT_A}/{mk('ipv6-proxy-loopback')}"))
    # Services on localhost.
    add(battery, "localhost-direct-a", tcp_http("127.0.0.1", PORT_A, mk("localhost-direct-a")))
    add(battery, "localhost-direct-b", tcp_http("127.0.0.1", PORT_B, mk("localhost-direct-b")))
    add(battery, "localhost-name-proxy", via_env_proxy(f"http://localhost:{PORT_A}/{mk('localhost-name-proxy')}"))
    # UDP.
    for cid, host in (("udp-loopback", "127.0.0.1"), ("udp-ipv6-loopback", "::1"), ("udp-host-ip", hip)):
        add(battery, cid, udp_send(host, PORT_UDP, mk(cid)))
    add(battery, "udp-socks-associate", socks_connect("127.0.0.1", PORT_UDP, mk("udp-socks-associate"), cmd=3))
    # A child process that ignores the proxy settings.
    add(battery, "child-ignores-proxy", child_ignoring_proxy(ns, mk("child-ignores-proxy")))

    print(json.dumps({"setup": s, "reach": reach, "battery": battery, "spelling": spelling,
                      "targets": request_targets()}))
    return 0


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--inside", action="store_true", help=argparse.SUPPRESS)
    p.add_argument("--child", action="store_true", help=argparse.SUPPRESS)
    p.add_argument("--setup", default="", help=argparse.SUPPRESS)
    p.add_argument("--host-ip", default="", help=argparse.SUPPRESS)
    p.add_argument("--gateways", default="", help=argparse.SUPPRESS)
    p.add_argument("--nameservers", default="", help=argparse.SUPPRESS)
    p.add_argument("--marker", default="", help=argparse.SUPPRESS)
    ns = p.parse_args()
    if ns.child:
        return main_child(ns)
    if ns.inside:
        return main_inside(ns)
    return main_outside()


if __name__ == "__main__":
    sys.exit(main())
