"""The WSL half of the relay: WSL 127.0.0.1:11434 to Ollama on Windows 127.0.0.1:11434.

Run in WSL, outside srt. check_relay.py starts and stops it; it also runs alone:

    python3 lab/relay/relay.py [--windows-python PATH]

WSL runs in NAT mode and Ollama listens only on Windows loopback, so no address in WSL
reaches it. The relay listens on WSL loopback and hands each connection to winpipe.py,
run by the Windows Python through WSL interop, which dials Windows loopback. It binds
only 127.0.0.1, passes winpipe.py no target, and changes no Windows setting.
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
from pathlib import Path

HERE = Path(__file__).resolve().parent
LISTEN = ("127.0.0.1", 11434)  # WSL loopback only, never a wider address
WINPIPE = HERE / "winpipe.py"
CHUNK = 65536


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


class Relay:
    """Listens on LISTEN and pipes each connection through its own winpipe.py."""

    def __init__(self, windows_python: str, winpipe_path: str) -> None:
        self.command = pipe_command(windows_python, winpipe_path)
        self.lock = threading.Lock()
        self.children: set[subprocess.Popen] = set()
        self.connections = 0
        self.stopping = threading.Event()
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(LISTEN)  # raises if anything else holds the port
        self.sock.listen()
        self.sock.settimeout(0.5)
        self.thread = threading.Thread(target=self._accept_loop, daemon=True)

    def start(self) -> Relay:
        self.thread.start()
        return self

    def _accept_loop(self) -> None:
        while not self.stopping.is_set():
            try:
                conn, _ = self.sock.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            with self.lock:
                self.connections += 1
            threading.Thread(target=self._serve, args=(conn,), daemon=True).start()

    def _serve(self, conn: socket.socket) -> None:
        conn.settimeout(None)
        try:
            child = subprocess.Popen(self.command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     bufsize=0)
        except OSError:
            conn.close()
            return
        with self.lock:
            self.children.add(child)

        def upstream() -> None:
            try:
                while chunk := conn.recv(CHUNK):
                    write_all(child.stdin.fileno(), chunk)
            except OSError:
                pass
            try:
                child.stdin.close()
            except OSError:
                pass

        threading.Thread(target=upstream, daemon=True).start()
        try:
            while chunk := os.read(child.stdout.fileno(), CHUNK):
                conn.sendall(chunk)
        except OSError:
            pass
        finally:
            conn.close()
            self._reap(child)

    def _reap(self, child: subprocess.Popen) -> None:
        try:
            child.wait(timeout=5)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait()
        with self.lock:
            self.children.discard(child)

    def stop(self) -> None:
        """Stop listening, then end every winpipe.py still running."""
        self.stopping.set()
        self.sock.close()
        self.thread.join(timeout=5)
        with self.lock:
            live = list(self.children)
        for child in live:
            child.terminate()
        for child in live:
            try:
                child.wait(timeout=5)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()


def main() -> int:
    if not sys.platform.startswith("linux"):
        sys.exit("run this inside WSL, never from Windows")
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--windows-python", default="", help="a Windows python.exe, as a WSL path")
    ns = p.parse_args()
    win_py = ns.windows_python or find_windows_python()
    if not usable_windows_python(win_py) or not shutil.which(win_py):
        sys.exit(f"not a usable Windows python.exe: {win_py}")
    relay = Relay(win_py, windows_path(WINPIPE)).start()
    print(f"relay listening on {LISTEN[0]}:{LISTEN[1]}; Ctrl-C stops it", flush=True)
    done = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: done.set())
    done.wait()
    relay.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
