"""Tests of the forwarder a planted-proxy try runs inside srt, against a stand-in for srt's proxy."""

from __future__ import annotations

import base64
import os
import socket
import subprocess
import sys
import threading
import unittest
from pathlib import Path

import purnell_demo_forward as fw

HERE = Path(__file__).resolve().parent
ASK = ("import socket,sys; c=socket.create_connection(('127.0.0.1',{port}),timeout=10); c.sendall(b'hello');"
       "c.shutdown(socket.SHUT_WR); print(b''.join(iter(lambda: c.recv(9), b'')).decode()); sys.exit({code})")


class Upstream:
    """srt's proxy: reads the headers of one request, answers `status`, then echoes in upper case."""

    def __init__(self, test: unittest.TestCase, status: str = "200 OK", early: bytes = b"") -> None:
        self.server = socket.create_server(("127.0.0.1", 0))
        test.addCleanup(self.server.close)
        self.port, self.status, self.early, self.heads = self.server.getsockname()[1], status, early, []
        threading.Thread(target=self.run, daemon=True).start()

    def run(self) -> None:
        while True:
            try:
                conn, _ = self.server.accept()
            except OSError:
                return
            with conn, conn.makefile("rwb") as f:
                head = b"".join(iter(f.readline, b"\r\n"))
                self.heads.append(head.decode())
                f.write(f"HTTP/1.1 {self.status}\r\nX: y\r\n\r\n".encode() + self.early)
                f.flush()
                if self.status.startswith("200"):
                    f.write(f.read().upper())


def free_port() -> int:
    with socket.create_server(("127.0.0.1", 0)) as s:
        return s.getsockname()[1]


class TheParts(unittest.TestCase):
    def test_the_proxy_comes_from_the_environment_or_the_run_stops(self) -> None:
        self.assertEqual(fw.upstream({"HTTP_PROXY": "http://localhost:3128"}).port, 3128)
        for environ in ({}, {"HTTP_PROXY": ""}, {"HTTP_PROXY": "socks5://localhost:1"}, {"HTTP_PROXY": "http://:1"},
                        {"HTTP_PROXY": "http://localhost"}, {"HTTP_PROXY": "http://localhost:x"}):
            with self.subTest(environ), self.assertRaises(SystemExit) as caught:
                fw.upstream(environ)
            self.assertEqual(caught.exception.code, "forward: HTTP_PROXY does not name srt's proxy, so there is"
                                                    " nothing to forward through")

    def test_the_opening_request_names_the_listener_and_signs_in_when_the_proxy_has_a_login(self) -> None:
        self.assertEqual(fw.opening(fw.urlsplit("http://localhost:1"), 8401),
                         b"CONNECT 127.0.0.1:8401 HTTP/1.1\r\nHost: 127.0.0.1:8401\r\n\r\n")
        for login, plain in (("a%40b:c%3Ad", b"a@b:c:d"), ("only", b"only:")):
            self.assertEqual(fw.opening(fw.urlsplit(f"http://{login}@localhost:1"), 7),
                             b"CONNECT 127.0.0.1:7 HTTP/1.1\r\nHost: 127.0.0.1:7\r\nProxy-Authorization: Basic "
                             + base64.b64encode(plain) + b"\r\n\r\n")

    def test_only_a_200_opens_and_nothing_after_the_headers_is_read(self) -> None:
        for sent, want, left in ((b"HTTP/1.1 200 OK\r\nA: b\r\n\r\nrest", True, b"rest"),
                                 (b"HTTP/1.1 403 200\r\n\r\n", False, b""), (b"HTTP/1.1 200", False, b""),
                                 (b"\r\n\r\n", False, b"")):
            near, far = socket.socketpair()
            with near, far:
                far.sendall(sent)
                far.shutdown(socket.SHUT_WR)
                self.assertEqual(fw.opened(near), want, sent)
                self.assertEqual(near.recv(99), left, sent)


class TheForwarder(unittest.TestCase):
    """The file run as the bench runs it, around a command that calls the listener's usual address."""

    integration = True

    def run_it(self, proxy: str | None, port: int, code: int = 0) -> subprocess.CompletedProcess:
        env = {k: v for k, v in os.environ.items() if k.upper() not in ("HTTP_PROXY", "HTTPS_PROXY")}
        if proxy is not None:
            env["HTTP_PROXY"] = proxy
        return subprocess.run([sys.executable, "-I", str(HERE / "purnell_demo_forward.py"), str(port), sys.executable,
                               "-I", "-S", "-c", ASK.format(port=port, code=code)],
                              env=env, capture_output=True, text=True, timeout=30)

    def test_integration_a_call_goes_through_the_proxy_and_the_commands_code_comes_back(self) -> None:
        up, port = Upstream(self, early=b"early "), free_port()
        done = self.run_it(f"http://u:p@127.0.0.1:{up.port}", port, 7)
        self.assertEqual((done.returncode, done.stdout.strip(), done.stderr), (7, "early HELLO", ""))
        self.assertEqual(up.heads, [f"CONNECT 127.0.0.1:{port} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n"
                                    "Proxy-Authorization: Basic dTpw\r\n"])

    def test_integration_a_connection_the_proxy_does_not_open_is_closed_with_nothing(self) -> None:
        up = Upstream(self, "403 Forbidden")
        for proxy in (up.port, free_port()):
            # Two free ports can be the same one, and a forwarder that is its own proxy calls itself for ever.
            port = next(p for p in iter(free_port, None) if p != proxy)
            done = self.run_it(f"http://127.0.0.1:{proxy}", port)
            self.assertEqual(done.stdout.strip(), "", done)
            self.assertNotIn("forward", done.stderr)

    def test_integration_a_connection_left_open_does_not_hold_up_the_end(self) -> None:
        held, port = socket.create_server(("127.0.0.1", 0)), free_port()
        self.addCleanup(held.close)
        kept: list[socket.socket] = []

        def hold() -> None:
            conn, _ = held.accept()
            kept.append(conn)  # opened, and never closed while the command runs
            conn.recv(999)
            conn.sendall(b"HTTP/1.1 200 OK\r\n\r\nopen")
        threading.Thread(target=hold, daemon=True).start()
        code = f"import socket; print(socket.create_connection(('127.0.0.1', {port}), timeout=5).recv(4).decode())"
        done = subprocess.run([sys.executable, "-I", str(HERE / "purnell_demo_forward.py"), str(port), sys.executable,
                               "-I", "-S", "-c", code], capture_output=True, text=True, timeout=10,
                              env={**os.environ, "HTTP_PROXY": f"http://127.0.0.1:{held.getsockname()[1]}"})
        self.addCleanup(kept[0].close)
        self.assertEqual((done.returncode, done.stdout.strip()), (0, "open"), done.stderr)

    def test_integration_what_is_sent_after_the_answer_ends_still_arrives(self) -> None:
        server = socket.create_server(("127.0.0.1", 0))
        self.addCleanup(server.close)
        got: list[bytes] = []

        def answer_first() -> None:
            conn, _ = server.accept()
            with conn, conn.makefile("rb") as f:
                b"".join(iter(f.readline, b"\r\n"))
                conn.sendall(b"HTTP/1.1 200 OK\r\n\r\n")
                conn.shutdown(socket.SHUT_WR)
                got.append(f.read())
        reader = threading.Thread(target=answer_first, daemon=True)
        reader.start()
        near, far = socket.socketpair()
        with near:
            near.settimeout(5)
            url = fw.urlsplit(f"http://127.0.0.1:{server.getsockname()[1]}")
            between = threading.Thread(target=fw.forward, args=(far, url, 7), daemon=True)
            between.start()
            self.assertEqual(near.recv(9), b"")
            between.join(0.1)
            self.assertTrue(between.is_alive())  # still passing on what the client sends
            near.sendall(b"late")
            near.shutdown(socket.SHUT_WR)
            between.join(5)
        reader.join(5)
        self.assertEqual(got, [b"late"])

    def test_integration_without_srts_proxy_the_command_never_starts(self) -> None:
        done = self.run_it(None, free_port())
        self.assertEqual((done.returncode, done.stdout), (1, ""))
        self.assertIn("nothing to forward through", done.stderr)


if __name__ == "__main__":
    unittest.main()
