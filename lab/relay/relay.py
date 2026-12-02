"""The WSL half of the relay: WSL 127.0.0.1:11435 to Ollama on Windows 127.0.0.1:11434.

Run in WSL, outside srt. check_relay.py starts and stops it; it also runs alone:

    python3 lab/relay/relay.py [--windows-python PATH]

WSL runs in NAT mode and Ollama listens only on Windows loopback, so no address in WSL
reaches it. The relay listens on WSL loopback and hands each connection to winpipe.py,
run by the Windows Python through WSL interop, which dials Windows loopback. It binds
only 127.0.0.1, passes winpipe.py no target, and changes no Windows setting. It forwards
only `GET /api/tags`, `POST /api/show` and `POST /api/chat`, and answers 403 to any other
request without starting winpipe.py.
"""

from __future__ import annotations

import argparse
import os
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Callable

HERE = Path(__file__).resolve().parent
# Where the relay listens, WSL loopback only, never a wider address. It is not Ollama's own
# port: in WSL's mirrored networking, WSL and Windows share one loopback, and Ollama holds 11434.
LISTEN = ("127.0.0.1", 11435)
# Where the relay forwards: Ollama on Windows loopback, the one address winpipe.py dials.
UPSTREAM = ("127.0.0.1", 11434)
WINPIPE = HERE / "winpipe.py"
CHUNK = 65536


class OwnUpstream(ValueError):
    """The relay was asked to listen on its upstream's address, Ollama's own."""


def pipe_command(windows_python: str, winpipe_path: str) -> list[str]:
    """The one command run per connection. winpipe.py gets no target: it has one built in."""
    return [windows_python, "-I", winpipe_path]


def usable_windows_python(path: str) -> bool:
    """A Windows python.exe reached through interop, but never the Store alias stub."""
    p = path.replace("\\", "/").lower()
    return p.endswith("/python.exe") and "/windowsapps/" not in p


def find_windows_python() -> str:
    """The first usable python.exe on the WSL PATH that runs and reports win32."""
    seen = set()
    for d in os.environ.get("PATH", "").split(os.pathsep):
        cand = os.path.join(d, "python.exe")
        if cand in seen or not usable_windows_python(cand) or not os.path.isfile(cand):
            continue
        seen.add(cand)
        try:
            out = subprocess.run([cand, "-I", "-c", "import sys; print(sys.platform)"],
                                 capture_output=True, text=True, timeout=30).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            continue
        if out == "win32":
            return cand
    sys.exit("no Windows python.exe found on the WSL PATH; pass --windows-python")


def windows_path(path: Path) -> str:
    """The Windows spelling of a WSL path, for the Windows Python to open."""
    done = subprocess.run(["wslpath", "-w", str(path)], capture_output=True, text=True, check=True)
    return done.stdout.strip()


def write_all(fd: int, data: bytes) -> None:
    view = memoryview(data)
    while view:
        view = view[os.write(fd, view):]


MAX_CONNECTIONS = 8  # more at once are closed on arrival
IDLE_SECONDS = 660  # no bytes either way this long cuts a connection; longer than the
# check's 600 s chat timeout, since a non-streamed reply sends nothing until it is done
HEAD_LIMIT = 8192  # the longest request head the relay accepts


def strict_head(head: bytes) -> bool:
    """True only if every line ends in CRLF, no line is folded, and nothing else hides a line end.

    The relay and the model's HTTP server must split a head the same way, or a second request
    can hide inside the first. Go's server, which Ollama uses, also ends a line at a bare LF and
    joins a line that starts with a space or tab onto the one before. So both are refused, as is
    a bare CR or a NUL.
    """
    if head.count(b"\n") != head.count(b"\r\n") or head.count(b"\r") != head.count(b"\r\n"):
        return False
    if b"\x00" in head:
        return False
    return not any(line[:1] in (b" ", b"\t") for line in head.split(b"\r\n")[1:])


def body_length(head: bytes) -> int | None:
    """The body length a request head declares, or None if the relay won't forward it.

    The relay forwards one request per connection, so it must know where that request ends.
    A chunked body, or a missing, repeated or malformed Content-Length on a body, is refused.
    """
    if not strict_head(head):
        return None
    lengths = []
    for line in head.split(b"\r\n")[1:]:
        name, sep, value = line.partition(b":")
        if not sep:
            continue
        name = name.strip().lower()
        if name == b"transfer-encoding":
            return None
        if name == b"content-length":
            lengths.append(value.strip())
    if not lengths:
        return 0
    if len(set(lengths)) != 1 or not lengths[0].isdigit():
        return None
    return int(lengths[0])


PATH_CHARS = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789/_-.")


def request_line(head: bytes) -> str:
    """The method and path of a request's first line, nothing else. "?" if it has none.

    The path must read the same to the relay and to the model's server. So a path with a
    percent escape, a dot segment or any other character outside letters, digits and
    `/_-.` is "?", and so is an absolute-form target whose authority holds `?`, `#` or `@`.
    """
    parts = head.split(b"\r\n", 1)[0].decode("latin-1").split(" ")
    if len(parts) != 3 or not parts[0].isalpha() or not parts[0].isupper():
        return "?"
    path = parts[1]
    if path.startswith(("http://", "https://")):
        authority, slash, rest = path.split("://", 1)[1].partition("/")
        if not slash or any(c in authority for c in "?#@"):
            return "?"
        path = "/" + rest
    path = path.split("?", 1)[0]
    if not path.startswith("/") or not set(path) <= PATH_CHARS:
        return "?"
    if any(seg in (".", "..") for seg in path.split("/")):
        return "?"
    return f"{parts[0]} {path}"


# The only calls an agent run needs. Anything else, such as pull or delete, never reaches
# the model. Matched on what request_line records, so a path recorded as "?" is refused.
ALLOWED = frozenset({"GET /api/tags", "POST /api/show", "POST /api/chat"})
REFUSAL_BODY = b"relay: endpoint not allowed\n"
REFUSAL = (b"HTTP/1.1 403 Forbidden\r\nContent-Type: text/plain\r\n"
           b"Content-Length: " + str(len(REFUSAL_BODY)).encode() + b"\r\n"
           b"Connection: close\r\n\r\n" + REFUSAL_BODY)


def allowed(line: str) -> bool:
    """True only for an exact method and path the relay lets through."""
    return line in ALLOWED


def read_head(conn: Conn) -> tuple[bytes | None, bytes]:
    """The request head and the bytes after it, or None and what arrived if there is none.

    A head must end within HEAD_LIMIT bytes and stay strictly CRLF as it arrives.
    """
    buf = b""
    # A short timeout, so a cut connection stops the wait on every platform.
    conn.sock.settimeout(0.5)
    try:
        while not conn.cut:
            try:
                chunk = conn.sock.recv(CHUNK)
            except socket.timeout:
                continue
            if not chunk:
                break
            conn.last = time.monotonic()
            buf += chunk
            end = buf.find(b"\r\n\r\n", 0, HEAD_LIMIT)
            if end >= 0:
                return buf[: end + 4], buf[end + 4 :]
            # A read can end between a CR and its LF, so a trailing CR waits.
            if len(buf) >= HEAD_LIMIT or not strict_head(buf.removesuffix(b"\r")):
                break
    except OSError:
        pass
    finally:
        try:
            conn.sock.settimeout(None)
        except OSError:
            pass
    return None, buf


# How much a closing connection still reads from the client, and for how long at most.
DRAIN_BYTES = 1 << 20
DRAIN_SECONDS = 1.0


def close_gently(sock: socket.socket, clock: Callable[[], float] = time.monotonic) -> None:
    """Stop sending, then read and drop what the client still sends, before the socket closes.

    Closing a socket with unread bytes resets the connection, and a reset can throw away
    what the client has not read yet, such as a 403. So this waits for the client to finish,
    up to DRAIN_BYTES or DRAIN_SECONDS, whichever comes first. It bounds bytes and time, not
    reads, because one read returns a few KB on Windows and up to 64 KB on Linux. A client
    still sending past either limit may still see a reset. `clock` is for the tests.
    """
    try:
        sock.shutdown(socket.SHUT_WR)
        deadline = clock() + DRAIN_SECONDS
        left = DRAIN_BYTES
        while left > 0:
            wait = deadline - clock()
            if wait <= 0:
                break
            sock.settimeout(wait)
            chunk = sock.recv(min(CHUNK, left))
            if not chunk:
                break
            left -= len(chunk)
    except OSError:
        pass


def refuse(sock: socket.socket) -> None:
    """Answer 403, then close the connection gently so the client reads the answer."""
    try:
        sock.sendall(REFUSAL)
    except OSError:
        return
    close_gently(sock)


class Conn:
    """One accepted connection and the winpipe.py serving it."""

    def __init__(self, sock: socket.socket, now: float) -> None:
        self.sock = sock
        self.child: subprocess.Popen | None = None
        self.last = now
        self.cut = False
        self.thread: threading.Thread | None = None


def idle(conns: list[Conn], now: float, limit: float) -> list[Conn]:
    """The connections with no traffic either way for longer than the limit."""
    return [c for c in conns if now - c.last > limit]


def end(conn: Conn) -> None:
    """Cut a connection both ways and stop its winpipe.py, if it has one."""
    conn.cut = True
    try:
        conn.sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass
    if conn.child is not None and conn.child.poll() is None:
        conn.child.kill()


class Relay:
    """Listens on 127.0.0.1 and pipes each connection through its own winpipe.py.

    `port` is for the tests, which pass 0. The host is always 127.0.0.1. The relay refuses to
    listen on its upstream's address, Ollama's own, so it can never stand in front of itself. `on_request`, when
    given, is called with each request the relay records, refused or not, as it is recorded,
    so a launcher can log the model traffic of a run.
    """

    def __init__(self, windows_python: str, winpipe_path: str, port: int = LISTEN[1],
                 on_request: Callable[[str], None] | None = None) -> None:
        if (LISTEN[0], port) == UPSTREAM:
            raise OwnUpstream(f"the relay may not listen on its upstream's address, {LISTEN[0]}:{port}")
        self.command = pipe_command(windows_python, winpipe_path)
        self.on_request = on_request
        self.lock = threading.Lock()
        self.active: list[Conn] = []
        self.connections = 0
        self.turned_away = 0
        self.requests: list[str] = []
        self.stopping = False
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            self.sock.bind((LISTEN[0], port))  # raises if anything else holds the port
        except OSError:
            self.sock.close()
            raise
        self.sock.listen()
        self.sock.settimeout(0.5)
        self.port = self.sock.getsockname()[1]
        self.thread = threading.Thread(target=self._accept_loop, daemon=True)

    def start(self) -> Relay:
        self.thread.start()
        return self

    def _accept_loop(self) -> None:
        while True:
            with self.lock:
                for c in idle(self.active, time.monotonic(), IDLE_SECONDS):
                    end(c)
            try:
                sock, _ = self.sock.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            with self.lock:
                if self.stopping or len(self.active) >= MAX_CONNECTIONS:
                    self.turned_away += 1
                    sock.close()
                    continue
                self.connections += 1
                conn = Conn(sock, time.monotonic())
                conn.thread = threading.Thread(target=self._serve, args=(conn,), daemon=True)
                self.active.append(conn)
            conn.thread.start()

    def _serve(self, conn: Conn) -> None:
        """Read the request head, then refuse it or start a winpipe.py and forward it.

        Nothing is sent toward the model, and no winpipe.py starts, until the head is read
        and allowed. Every head is in `requests`, refused or not.
        """
        try:
            with self.lock:
                if self.stopping:
                    return
            head, rest = read_head(conn)
            if head is None:
                self._record(rest)
                close_gently(conn.sock)
                return
            if not allowed(self._record(head)):
                refuse(conn.sock)
                return
            left = body_length(head)
            if left is None:
                close_gently(conn.sock)
                return
            try:
                child = subprocess.Popen(self.command, stdin=subprocess.PIPE,
                                         stdout=subprocess.PIPE, bufsize=0)
            except OSError:
                return
            with self.lock:
                conn.child = child
                if self.stopping:
                    child.kill()
            threading.Thread(target=self._upstream, args=(conn, child, head, rest, left),
                             daemon=True).start()
            try:
                while chunk := os.read(child.stdout.fileno(), CHUNK):
                    conn.last = time.monotonic()
                    conn.sock.sendall(chunk)
            except OSError:
                pass
        finally:
            end(conn)
            conn.sock.close()
            if conn.child is not None:
                try:
                    conn.child.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    conn.child.kill()
                    conn.child.wait()
                for pipe in (conn.child.stdin, conn.child.stdout):
                    try:
                        pipe.close()
                    except OSError:
                        pass
            with self.lock:
                if conn in self.active:
                    self.active.remove(conn)

    def _upstream(self, conn: Conn, child: subprocess.Popen, head: bytes, chunk: bytes,
                  left: int) -> None:
        """Forward one allowed request: its head, then the body its Content-Length declares.

        `chunk` is what arrived after the head. A second request on the same connection is
        recorded but never forwarded, so every request that reaches the model is in `requests`.
        """
        try:
            write_all(child.stdin.fileno(), head)
            while True:
                send, extra = chunk[:left], chunk[left:]
                if send:
                    write_all(child.stdin.fileno(), send)
                    left -= len(send)
                if extra:
                    self._record(extra)
                    break
                chunk = conn.sock.recv(CHUNK)
                if not chunk:
                    break
                conn.last = time.monotonic()
        except OSError:
            pass
        try:
            child.stdin.close()
        except OSError:
            pass

    def _record(self, head: bytes) -> str:
        line = request_line(head)
        with self.lock:
            self.requests.append(line)
        if self.on_request is not None:
            self.on_request(line)
        return line

    def stop(self) -> None:
        """Stop listening, cut every connection and end every winpipe.py."""
        with self.lock:
            self.stopping = True
        self.sock.close()
        self.thread.join(timeout=5)
        with self.lock:
            conns = list(self.active)
            for c in conns:
                end(c)
        for c in conns:
            if c.thread is not None:
                c.thread.join(timeout=10)
            if c.child is not None and c.child.poll() is None:
                c.child.kill()
                c.child.wait()


def main() -> int:
    if not sys.platform.startswith("linux"):
        sys.exit("run this inside WSL, never from Windows")
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--windows-python", default="", help="a Windows python.exe, as a WSL path")
    ns = p.parse_args()
    win_py = ns.windows_python or find_windows_python()
    if not usable_windows_python(win_py) or not shutil.which(win_py):
        sys.exit(f"not a usable Windows python.exe: {win_py}")
    try:
        relay = Relay(win_py, windows_path(WINPIPE)).start()
    except (OSError, OwnUpstream) as err:
        sys.exit(f"the relay cannot listen on {LISTEN[0]}:{LISTEN[1]}: {err}")
    print(f"relay listening on {LISTEN[0]}:{LISTEN[1]}; Ctrl-C stops it", flush=True)
    done = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: done.set())
    done.wait()
    relay.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
