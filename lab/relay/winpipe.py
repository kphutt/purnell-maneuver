"""The Windows half of the relay: copy stdin and stdout to Ollama on Windows loopback.

relay.py starts one copy per connection through WSL interop, with the Windows Python.
It dials only 127.0.0.1:11434, takes no arguments and opens no port on Windows.
"""

from __future__ import annotations

import os
import socket
import sys
import threading

TARGET = ("127.0.0.1", 11434)  # Ollama on Windows loopback, and nothing else
CHUNK = 65536


def main() -> int:
    if len(sys.argv) > 1:
        sys.exit("winpipe.py takes no arguments; it only ever dials 127.0.0.1:11434")
    if sys.platform == "win32":
        import msvcrt

        # Raw bytes both ways: no newline translation on the pipes.
        msvcrt.setmode(0, os.O_BINARY)
        msvcrt.setmode(1, os.O_BINARY)
    sock = socket.create_connection(TARGET, timeout=10)
    sock.settimeout(None)

    def upstream() -> None:
        try:
            while chunk := os.read(0, CHUNK):
                sock.sendall(chunk)
        except OSError:
            pass
        try:
            sock.shutdown(socket.SHUT_WR)
        except OSError:
            pass

    threading.Thread(target=upstream, daemon=True).start()
    try:
        while chunk := sock.recv(CHUNK):
            view = memoryview(chunk)
            while view:
                view = view[os.write(1, view):]
    except OSError:
        return 1
    finally:
        sock.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
