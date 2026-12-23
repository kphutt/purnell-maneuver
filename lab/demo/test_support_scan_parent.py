"""For `test_windows_memory.py`: does a program's memory still hold the random bytes of a run?

    start hold|helper FOLDER   get the bytes to a signer, holding them here or through the bench's
                               helper, then run `scan` on this process and print what it found
    sign FOLDER                the stand-in signer: keep standard input, so `scan` knows what to look for
    scan PID FOLDER            read all of that process's memory

The bytes are thrown away: nothing is signed with them.
"""

from __future__ import annotations

import ctypes
import json
import os
import secrets
import subprocess
import sys
from ctypes import wintypes
from pathlib import Path

CHUNK = 1 << 24


class Region(ctypes.Structure):
    """MEMORY_BASIC_INFORMATION on 64-bit Windows."""
    _fields_ = [("base", ctypes.c_uint64), ("allocation", ctypes.c_uint64), ("allocated_as", wintypes.DWORD),
                ("partition", wintypes.DWORD), ("size", ctypes.c_uint64), ("state", wintypes.DWORD),
                ("protect", wintypes.DWORD), ("kind", wintypes.DWORD), ("pad", wintypes.DWORD)]


def memory(pid: int):
    """Every readable part of a process's memory, in overlapping chunks. A part it cannot read is an error."""
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.VirtualQueryEx.argtypes = [wintypes.HANDLE, ctypes.c_uint64, ctypes.POINTER(Region), ctypes.c_size_t]
    kernel.VirtualQueryEx.restype = ctypes.c_size_t
    kernel.ReadProcessMemory.argtypes = [wintypes.HANDLE, ctypes.c_uint64, ctypes.c_void_p, ctypes.c_size_t,
                                         ctypes.POINTER(ctypes.c_size_t)]
    process = kernel.OpenProcess(0x0410, False, pid)  # query and read
    if not process:
        raise ctypes.WinError(ctypes.get_last_error())
    region, at = Region(), 0
    while kernel.VirtualQueryEx(process, at, ctypes.byref(region), ctypes.sizeof(region)):
        # Committed, and neither no-access (1) nor a guard page (0x100).
        if region.state == 0x1000 and not region.protect & 0x101:
            for start in range(region.base, region.base + region.size, CHUNK):
                size = min(CHUNK + 47, region.base + region.size - start)
                got, read = ctypes.create_string_buffer(size), ctypes.c_size_t()
                if not kernel.ReadProcessMemory(process, start, got, size, ctypes.byref(read)):
                    raise ctypes.WinError(ctypes.get_last_error())
                yield got.raw
        at = region.base + region.size


def scan(pid: int, folder: Path) -> dict[str, int]:
    """How often the whole 48 bytes, and each eight of them, are in there. Any 16 in a row hold one of the six
    eights. The canary is held by the process on purpose, so not finding it means the scan does not work."""
    wanted, canary = (folder / "bytes").read_bytes(), (folder / "canary").read_bytes()
    found = {"whole": 0, "eights": 0, "canary": 0}
    for part in memory(pid):
        found["whole"] += part.count(wanted)
        found["eights"] += sum(part.count(wanted[i:i + 8]) for i in range(0, 48, 8))
        found["canary"] += part.count(canary)
    return found


def start(how: str, folder: Path) -> None:
    import purnell_demo_gate as pg
    canary = secrets.token_bytes(48)
    (folder / "canary").write_bytes(canary)
    me = [sys.executable, "-I", __file__]
    signer = [*me, "sign", str(folder), pg.FROM_STDIN]
    held = secrets.token_bytes(48) if how == "hold" else None
    if held:
        subprocess.run(signer, input=held, check=True)
    else:
        pg.signed(signer)
    subprocess.run([*me, "scan", str(os.getpid()), str(folder)], check=True)
    assert canary and (held is None or held)  # both are still held here


def main(args: list[str]) -> None:
    if args[0] == "start":
        start(args[1], Path(args[2]))
    elif args[0] == "sign":
        (Path(args[1]) / "bytes").write_bytes(sys.stdin.buffer.read())
    else:
        print(json.dumps(scan(int(args[1]), Path(args[2]))))


if __name__ == "__main__":
    main(sys.argv[1:])
