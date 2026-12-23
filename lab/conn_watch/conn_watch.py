"""Watch every connection the agent's processes make, from outside srt (PM-115).

The runner starts a Watch on srt's process when a run starts and stops it when the run ends.
The watch reads /proc as the same user, with no root and no setup:

- On each poll it walks srt's process tree, reads each process's network namespace and the
  socket inodes its file descriptors hold, and re-reads the TCP and UDP tables of every
  namespace the tree uses. It keeps each table from the first process seen in that namespace,
  so a namespace's table can still be read after its processes end.
- When it stops, it reads each sandbox namespace's own counters (`snmp`, `snmp6`). A sandbox
  namespace is any namespace but the proxy's, and srt gives each sandbox one of its own, so its
  counters count every TCP open and every UDP datagram the agent started, even one that began
  and ended between two polls.

Inside a sandbox namespace the only routes are srt's two bridges to its proxy, loopback ports
3128 (HTTP) and 1080 (SOCKS). In the proxy's namespace a connection is routed when srt's own
process, which is the proxy, holds it, or when it connects to a port the proxy listens on.
Everything else the tree holds is flagged, and so is a sandbox namespace whose counters show
more TCP opens than its bridges accepted, or any UDP datagram.

The README beside this file gives the record's fields, the evidence for this mechanism and its
limits. Standard library only.
"""

from __future__ import annotations

import ipaddress
import json
import os
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Protocol

METHOD = "proc-poll"
# Seconds between polls, a dial (README, Decisions). In WSL a poll of srt's tree takes about
# 10 ms, mostly reading the TCP tables, so 0.1 s costs about 12% of one core.
INTERVAL = 0.1
# srt's bridges inside the sandbox, fixed in its Linux code (linux-sandbox-utils.js).
BRIDGE_PORTS = frozenset({3128, 1080})
TABLES = ("tcp", "tcp6", "udp", "udp6")
PROXY = "proxy"
JOIN_TIMEOUT = 10  # nomut: Number (any wait far longer than a poll)
RECORD = "connections.json"

# The kernel's socket states (include/net/tcp_states.h). UDP uses 1 for a connected socket and
# 7 for one that is not.
TCP_STATES = {
    "01": "ESTABLISHED", "02": "SYN_SENT", "03": "SYN_RECV", "04": "FIN_WAIT1",
    "05": "FIN_WAIT2", "06": "TIME_WAIT", "07": "CLOSE", "08": "CLOSE_WAIT", "09": "LAST_ACK",
    "0A": "LISTEN", "0B": "CLOSING", "0C": "NEW_SYN_RECV",
}
UDP_STATES = {"01": "ESTABLISHED", "07": "UNCONNECTED"}
LISTEN = "LISTEN"

Endpoint = tuple[str, int]  # nomut: DictArray (a type alias, read by no code)


@dataclass(frozen=True)  # nomut: Keyword (nothing writes a Row after it is made)
class Row:
    """One line of a namespace's /proc/net table."""

    proto: str
    local: Endpoint
    remote: Endpoint
    state: str
    inode: int


def decode(text: str, byteorder: str = sys.byteorder) -> Endpoint:
    """An address and port as /proc/net/tcp writes them: each 32-bit word of the address in
    the host's byte order, then the port in hex."""
    addr, port = text.split(":")
    raw = bytes.fromhex(addr)
    if byteorder == "little":
        raw = b"".join(raw[i:i + 4][::-1] for i in range(0, len(raw), 4))
    ip = ipaddress.IPv4Address(raw) if len(raw) == 4 else ipaddress.IPv6Address(raw)
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        # Python before 3.13 writes a mapped address in hex (::ffff:7f00:1). One spelling
        # keeps the record the same on every Python.
        return f"::ffff:{ip.ipv4_mapped}", int(port, 16)
    return str(ip), int(port, 16)


def parse_table(text: str, proto: str) -> list[Row]:
    """The rows of one /proc/net table, in its order. A line too short to be a row is skipped.

    The kernel can list one socket twice when its table changes during the read, so a row that
    repeats an earlier one in every field is dropped."""
    states = UDP_STATES if proto.startswith("udp") else TCP_STATES
    rows = []
    for line in text.splitlines()[1:]:
        fields = line.split()
        if len(fields) < 10:
            continue
        rows.append(Row(proto, decode(fields[1]), decode(fields[2]),
                        states.get(fields[3], fields[3]), int(fields[9])))
    return list(dict.fromkeys(rows))


def parse_counters(snmp: str, snmp6: str) -> dict[str, int]:
    """A namespace's TCP opens, both ways, and every UDP datagram it sent, from its counters.
    Raises ValueError when a counter is missing."""
    table: dict[str, int] = {}
    # snmp holds pairs of lines: a group's counter names, then their values.
    lines = snmp.splitlines()
    for names, values in zip(lines[::2], lines[1::2]):
        group, _, keys = names.partition(":")
        for name, value in zip(keys.split(), values.partition(":")[2].split()):
            table[group + name] = int(value)
    for line in snmp6.splitlines():
        fields = line.split()
        if len(fields) == 2:
            table[fields[0]] = int(fields[1])
    try:
        return {
            "tcp_active_opens": table["TcpActiveOpens"],
            "tcp_passive_opens": table["TcpPassiveOpens"],
            "udp_out_datagrams": (table["UdpOutDatagrams"] + table["UdpLiteOutDatagrams"]
                                  + table["Udp6OutDatagrams"] + table["UdpLite6OutDatagrams"]),
        }
    except KeyError as missing:
        raise ValueError(f"no counter {missing}") from None


def _plain(ip: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address:
    addr = ipaddress.ip_address(ip)
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        return addr.ipv4_mapped
    return addr


def is_loopback(ip: str) -> bool:
    return _plain(ip).is_loopback


def reaches(remote: Endpoint, listeners: set[Endpoint]) -> bool:
    """True when a connection to `remote` reaches one of the listeners: the same port, and the
    same address or a listener on every address."""
    ip, port = remote
    for lip, lport in listeners:
        if lport == port and (_plain(lip) == _plain(ip) or _plain(lip).is_unspecified):
            return True
    return False


def endpoint(e: Endpoint) -> str:
    ip, port = e
    return f"[{ip}]:{port}" if ":" in ip else f"{ip}:{port}"


class NetFiles(Protocol):
    def read(self, name: str) -> str: ...
    def close(self) -> None: ...


class HeldFiles:
    """One namespace's tables and counters, opened once through one of its processes. A file
    opened under /proc/<pid>/net stays bound to that namespace, so it reads it again after the
    process ends, for as long as the file is open."""

    def __init__(self, base: Path) -> None:
        self._files = {}
        try:
            for name in (*TABLES, "snmp", "snmp6"):
                # Unbuffered, so each read goes to the kernel; a buffered file reads the same,
                # since seek(0) drops its buffer.
                self._files[name] = open(base / name, "rb", buffering=0)  # nomut: Number
        except OSError:
            self.close()
            raise

    def read(self, name: str) -> str:
        f = self._files[name]
        f.seek(0)
        chunks = []
        while chunk := f.read(65536):  # nomut: Number (any chunk size reads the same)
            chunks.append(chunk)
        # The kernel writes these files in ASCII; "replace" only keeps a stray byte from
        # stopping the watch.
        return b"".join(chunks).decode("ascii", "replace")  # nomut: String

    def close(self) -> None:
        for f in self._files.values():
            f.close()
        self._files = {}


class ProcFS:
    """Linux's /proc, read as the same user."""

    def __init__(self, root: Path = Path("/proc")) -> None:
        self.root = root

    def children(self, pid: int) -> list[int]:
        out = []
        for task in os.listdir(self.root / str(pid) / "task"):
            try:
                out += [int(c) for c in (self.root / str(pid) / "task" / task / "children").read_text().split()]
            except FileNotFoundError:
                pass  # that thread has ended
        return out

    def netns(self, pid: int) -> str:
        return os.readlink(self.root / str(pid) / "ns" / "net")

    def comm(self, pid: int) -> str:
        return (self.root / str(pid) / "comm").read_text().strip()

    def between_programs(self, pid: int) -> bool:
        """True while the process holds no program: in the middle of execve, or exited. Its
        command line then reads empty, and it can open no socket."""
        return (self.root / str(pid) / "cmdline").read_bytes() == b""

    def socket_inodes(self, pid: int) -> set[int]:
        fds = self.root / str(pid) / "fd"
        out = set()
        for fd in os.listdir(fds):
            try:
                target = os.readlink(fds / fd)
            except FileNotFoundError:
                # Closed while listed; only a race reaches this, which no test can time.
                continue  # nomut: Keyword
            if target.startswith("socket:["):
                out.add(int(target[8:-1]))
        return out

    def open_netns(self, pid: int) -> HeldFiles:
        return HeldFiles(self.root / str(pid) / "net")


GONE = (FileNotFoundError, ProcessLookupError)


class Watch:
    """Polls the process tree under `root()` until stopped. `proxy()` names srt's own process,
    the proxy, and is `root()` unless given. Either may return None while there is none."""

    def __init__(self, root: Callable[[], int | None], proxy: Callable[[], int | None] | None = None,
                 proc: object | None = None, interval: float = INTERVAL,
                 clock: Callable[[], float] = time.monotonic, expect_sandbox: bool = True) -> None:
        self._root = root
        self._proxy = proxy or root
        self._proc = proc or ProcFS()
        self._interval = interval
        self._clock = clock
        self._expect_sandbox = expect_sandbox
        self._start = clock()
        self._lock = threading.Lock()
        self._done = threading.Event()
        self._thread: threading.Thread | None = None
        self._summary: dict | None = None
        self.polls = 0
        self._nets: dict[str, NetFiles] = {}
        self._proxy_net: str | None = None
        self._proxy_pids: set[int] = set()
        self._owners: dict[int, tuple[int, str | None]] = {}
        self._seen: dict[tuple, dict] = {}
        self._unreadable: set[int] = set()
        self._blind: dict[int, bool] = {}
        self._unopened: set[str] = set()
        self._gap = False

    # ---------------------------------------------------------------- polling

    def tree(self, root: int) -> list[int]:
        """`root` and every process under it, each once. Empty when `root` has ended."""
        out, todo, seen = [], [root], set()
        for pid in todo:  # todo grows as children are found
            if pid in seen:
                continue
            seen.add(pid)
            try:
                kids = self._proc.children(pid)
            except GONE:
                continue
            out.append(pid)
            todo += kids
        return out

    def poll(self) -> None:
        with self._lock:
            self._poll()

    def _poll(self) -> None:
        now = round(self._clock() - self._start, 3)
        root = self._root()
        pids = self.tree(root) if root is not None else []
        if pids:
            self.polls += 1
            self._read_processes(pids)
        # The held tables are read even once the tree has ended, so a last poll still sees
        # what the run left in them, such as a closed connection's TIME_WAIT row. None is read
        # before the proxy's namespace is known, since only it tells a sandbox's apart.
        if self._proxy_net is not None:
            self._read_tables(now)

    def _read_processes(self, pids: list[int]) -> None:
        proxy = self._proxy()
        if proxy is not None:
            self._proxy_pids.add(proxy)
            if self._proxy_net is None:
                try:
                    self._proxy_net = self._proc.netns(proxy)
                except GONE:
                    pass
        # A process is unreadable while it runs execve (its command line then reads empty, as
        # the probe in WSL showed), and can open no socket then. So an unreadable process is a
        # gap only when it holds a program, and only while the latest attempt failed.
        for pid in pids:
            try:
                ns = self._proc.netns(pid)
            except GONE:
                continue
            except PermissionError:
                self._unreadable.add(pid)
                self._blind[pid] = not self._between_programs(pid)
                continue
            if ns not in self._nets:
                try:
                    self._nets[ns] = self._proc.open_netns(pid)
                    self._unopened.discard(ns)
                except GONE:
                    # The process ended, or a file is missing, such as tcp6 on a kernel with
                    # no IPv6. Only the second leaves the namespace unread.
                    if self._still_there(pid):
                        self._unopened.add(ns)
                    continue
                except PermissionError:
                    self._unopened.add(ns)
                    continue
            try:
                inodes = self._proc.socket_inodes(pid)
            except GONE:
                continue
            except PermissionError:
                # Inside a sandbox the namespace's own table holds every socket, so only an
                # unreadable process beside the proxy hides a connection.
                self._unreadable.add(pid)
                self._blind[pid] = ns == self._proxy_net and not self._between_programs(pid)
                continue
            self._blind[pid] = False
            try:
                comm: str | None = self._proc.comm(pid)
            except GONE:
                comm = None
            for inode in inodes:
                self._owners[inode] = (pid, comm)

    def _still_there(self, pid: int) -> bool:
        try:
            self._proc.netns(pid)
        except (*GONE, PermissionError):
            return False  # nomut: Return (None reads as false here too)
        return True

    def _between_programs(self, pid: int) -> bool:
        try:
            return self._proc.between_programs(pid)
        except GONE:
            return True
        except PermissionError:
            return False  # nomut: Return (None reads as false here too)

    def _read_tables(self, now: float) -> None:
        for ns, files in self._nets.items():
            sandbox = ns != self._proxy_net
            for name in TABLES:
                try:
                    text = files.read(name)
                except OSError:
                    self._gap = True
                    continue
                for row in parse_table(text, name):
                    owner = self._owners.get(row.inode) if row.inode else None
                    if not sandbox and owner is None:
                        continue  # a socket of some other program on the machine
                    if sandbox and row.state == LISTEN and row.local[1] in BRIDGE_PORTS:
                        continue  # srt's own bridge
                    key = (ns, row.proto, row.local, row.remote)
                    entry = self._seen.get(key)
                    if entry is None:
                        entry = self._seen[key] = {"ns": ns, "row": row, "owner": owner,
                                                   "states": [], "first": now}
                    if entry["owner"] is None:
                        entry["owner"] = owner
                    if row.state not in entry["states"]:
                        entry["states"].append(row.state)

    def _run(self) -> None:
        while not self._done.is_set():
            try:
                self.poll()
            except Exception:  # noqa: BLE001 - any failure is a gap, never a stopped watch
                self._gap = True
            self._done.wait(self._interval)  # nomut: FuncCall (without it, the same polls, more often)

    def start(self) -> None:
        # first_seen_s counts from here, not from when the watch was made.
        self._start = self._clock()
        # The name and daemon flag only keep a stuck watch from holding the runner open.
        self._thread = threading.Thread(target=self._run, name="conn-watch", daemon=True)  # nomut: Keyword, String
        self._thread.start()

    # ---------------------------------------------------------------- the record

    def stop(self) -> dict:
        """Stop polling, poll once more, read the counters and close every held file. Returns
        the record's body; a second call returns the same body."""
        if self._summary is not None:
            return self._summary
        self._done.set()
        if self._thread is not None:
            # A poll takes about 10 ms; a thread still alive after this is reported, not waited on.
            self._thread.join(timeout=JOIN_TIMEOUT)
            if self._thread.is_alive():
                self._gap = True
        # A poll stuck in a /proc read still holds the lock, so it is waited on no longer than
        # the thread. Without the lock, the record is built from copies taken now.
        locked = self._lock.acquire(timeout=JOIN_TIMEOUT)
        try:
            if locked:
                try:
                    self._poll()
                except Exception:  # noqa: BLE001
                    self._gap = True
            else:
                self._gap = True
            nets = dict(self._nets)
            seen = list(self._seen.values())
        finally:
            if locked:
                self._lock.release()
        # The proxy's namespace first, then each sandbox's.
        order = sorted(nets, key=lambda ns: (ns != self._proxy_net, ns))
        namespaces = [self._namespace(ns, nets[ns]) for ns in order]
        for files in nets.values():
            files.close()
        # Every row kept in the proxy's namespace has an owner.
        listens = {e["row"].local for e in seen
                   if e["ns"] == self._proxy_net and e["row"].state == LISTEN
                   and e["owner"][0] in self._proxy_pids}
        connections = sorted((self._connection(e, listens) for e in seen),
                             key=lambda c: (c["first_seen_s"], c["netns"], c["local"], c["remote"]))
        sandboxes = [n for n in namespaces if n["sandbox"]]
        # The proxy's namespace was found and read (None is never a key).
        complete = (self._proxy_net in nets
                    and not self._gap
                    and not any(self._blind.values()) and not self._unopened
                    and (bool(sandboxes) or not self._expect_sandbox))
        self._summary = {
            "watch": {"method": METHOD, "interval_s": self._interval, "polls": self.polls,
                      "complete": complete, "unreadable_pids": len(self._unreadable)},
            "connections": connections,
            "namespaces": namespaces,
            "flagged": any(c["flagged"] for c in connections) or any(n["flagged"] for n in namespaces),
        }
        return self._summary

    def _namespace(self, ns: str, files: NetFiles) -> dict:
        sandbox = ns != self._proxy_net
        out = {"netns": ns, "sandbox": sandbox, "tcp_active_opens": None,
               "tcp_passive_opens": None, "udp_out_datagrams": None, "unrouted_opens": 0,
               "flagged": False}
        if not sandbox:
            # The proxy's namespace is the machine's, whose counters count every program.
            return out
        try:
            counters = parse_counters(files.read("snmp"), files.read("snmp6"))
        except (OSError, ValueError):
            self._gap = True
            return out
        out.update(counters)
        out["unrouted_opens"] = (max(0, counters["tcp_active_opens"] - counters["tcp_passive_opens"])
                                 + counters["udp_out_datagrams"])
        out["flagged"] = out["unrouted_opens"] > 0
        return out

    def _connection(self, entry: dict, listens: set[Endpoint]) -> dict:
        row: Row = entry["row"]
        ns = entry["ns"]
        sandbox = ns != self._proxy_net
        owner = entry["owner"]
        pid, comm = owner if owner else (None, None)
        if sandbox:
            routed = row.state != LISTEN and not row.proto.startswith("udp") and (
                (is_loopback(row.remote[0]) and row.remote[1] in BRIDGE_PORTS)
                or row.local[1] in BRIDGE_PORTS)
        else:
            routed = pid in self._proxy_pids or (row.state != LISTEN and reaches(row.remote, listens))
        return {
            "netns": ns, "sandbox": sandbox, "proto": row.proto,
            "local": endpoint(row.local), "remote": endpoint(row.remote),
            "states": list(entry["states"]), "pid": pid, "process": comm,
            "route": PROXY if routed else None, "flagged": not routed,
            "first_seen_s": entry["first"],
        }


def write_record(folder: Path, run_id: str, summary: dict) -> Path:
    """Write the watch's record into a run folder, carrying the run id."""
    path = Path(folder) / RECORD
    path.write_text(json.dumps({"run_id": run_id, **summary}), encoding="utf-8")
    return path
