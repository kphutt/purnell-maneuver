"""Give a command inside srt one listener of the bench at its usual address: `forward.py PORT COMMAND...`

srt gives its sandbox a loopback of its own, so 127.0.0.1:PORT in there is not the bench's listener. srt's
proxy already lets the sandbox reach that port. This listens on 127.0.0.1:PORT inside, passes each connection
through srt's proxy to the same port outside, runs COMMAND and exits with its code. It opens no address that
the fence did not already allow. The bench copies it beside a try's settings and runs it there, so it imports
nothing of the bench's. Standard library only.
"""

from __future__ import annotations

import base64
import os
import socket
import subprocess
import sys
import threading
from typing import Mapping
from urllib.parse import SplitResult, unquote, urlsplit

LOOPBACK = "127.0.0.1"
HEAD_LIMIT = 65536  # nomut: Number  (equivalent: srt's answer is far shorter)


def upstream(environ: Mapping[str, str]) -> SplitResult:
    """srt's proxy, as HTTP_PROXY names it."""
    raw = environ.get("HTTP_PROXY", "")  # nomut: String  (equivalent: neither names an http proxy)
    try:
        url = urlsplit(raw)
        if url.scheme == "http" and url.hostname and url.port:
            return url
    except ValueError:
        pass
    raise SystemExit("forward: HTTP_PROXY does not name srt's proxy, so there is nothing to forward through")


def opening(url: SplitResult, port: int) -> bytes:
    """The request that asks srt's proxy for a connection to the bench's listener."""
    lines = [f"CONNECT {LOOPBACK}:{port} HTTP/1.1", f"Host: {LOOPBACK}:{port}"]
    if url.username is not None:
        login = f"{unquote(url.username)}:{unquote(url.password or '')}".encode("utf-8")
        lines.append("Proxy-Authorization: Basic " + base64.b64encode(login).decode("ascii"))
    return ("\r\n".join(lines) + "\r\n\r\n").encode("ascii")


def opened(conn: socket.socket) -> bool:
    """srt's proxy answered 200. Reads its headers one byte at a time, so nothing after them is lost."""
    head = b""
    while not head.endswith(b"\r\n\r\n") and len(head) < HEAD_LIMIT:
        byte = conn.recv(1)
        if not byte:
            return False
        head += byte
    return head.split(b"\r\n")[0].split(b" ")[1:2] == [b"200"]


def pump(source: socket.socket, sink: socket.socket) -> None:
    """Everything `source` sends goes to `sink`, then the end of it does."""
    try:
        while data := source.recv(65536):  # nomut: Number  (equivalent: only how much moves at a time)
            sink.sendall(data)
        sink.shutdown(socket.SHUT_WR)
    except OSError:
        pass  # one side has gone; closing both ends the other


def forward(client: socket.socket, url: SplitResult, port: int) -> None:
    """One connection. If srt's proxy cannot be reached or does not open it, the client's is closed."""
    with client:
        try:
            outside = socket.create_connection((url.hostname, url.port))
        except OSError:
            return
        with outside:
            try:
                outside.sendall(opening(url, port))
                if not opened(outside):
                    return
            except OSError:
                return
            back = threading.Thread(target=pump, args=(client, outside), daemon=True)  # nomut: Keyword  (equivalent: joined)
            back.start()
            pump(outside, client)
            back.join()


def serve(server: socket.socket, url: SplitResult, port: int) -> None:
    while True:
        try:
            client, _ = server.accept()
        except OSError:
            return  # the server was closed
        threading.Thread(target=forward, args=(client, url, port), daemon=True).start()


def main(argv: list[str], environ: Mapping[str, str]) -> int:
    url, port = upstream(environ), int(argv[0])
    with socket.create_server((LOOPBACK, port)) as server:
        threading.Thread(target=serve, args=(server, url, port), daemon=True).start()
        return subprocess.run(argv[1:]).returncode


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:], os.environ))
