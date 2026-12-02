"""The load guard: keep the machine usable while the pilot runs (backlog row PM-116).

Run it with Windows' own Python, so it sees the whole machine, and give it the runner's
command after `--`:

    python lab\\guard\\guard.py --control DIR --log FILE --scenario PLAN -- wsl.exe -e bash -lc "..."
    python lab\\guard\\guard.py --control DIR --restore

It reads what the scenario's model needs on the GPU, starts the command, then samples the
machine every few seconds until the command ends. It writes `guard-hold` into the control
folder while the machine is under pressure or the GPU is in use by other programs, and
`guard-stop` when things are severe, and the runner (`--control`) reads them. While it runs,
the WSL VM and Ollama's runner processes run at BelowNormal CPU priority, and every way out
puts them back. The README beside this file gives the thresholds and what each touches.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import signal
import statistics
import struct
import subprocess
import sys
import threading
import time
import urllib.request
from collections import deque
from dataclasses import asdict, dataclass, field
from pathlib import Path

RUN, HOLD, STOP = "run", "hold", "stop"
GUARD_HOLD, GUARD_STOP = "guard-hold", "guard-stop"
OPERATOR_HOLD, OPERATOR_STOP = "HOLD", "STOP"
PRIORITIES = "priorities.json"
METRICS = ("cpu_pct", "ram_avail_mb", "gpu_util_pct", "gpu_mem_mb", "gpu_temp_c", "ollama_vram_mb",
           "others_vram_mb", "others_gpu_util_pct", "wsl_mb", "ollama_mb")
# Why the pilot is held: each condition's key, as the log and the summary name it.
CONDITIONS = ("cpu", "ram", "gpu_temp", "vram_need", "vram_ceiling", "others_vram", "others_gpu_util",
              "gpu_unreadable", "window")
HOLD_FILE_KEY = "HOLD file"
# The processes whose priority the guard lowers: the WSL VM, and Ollama's model runners, the
# processes an `ollama.exe` starts to hold a model.
VM_NAMES = frozenset({"vmmemwsl"})
RUNNER_NAMES = frozenset({"llama-server.exe", "ollama.exe"})
OLLAMA_SERVER = "ollama.exe"
OLLAMA_NAMES = frozenset({"ollama.exe", "ollama app.exe", "llama-server.exe"})
NVIDIA_QUERY = ["nvidia-smi", "--query-gpu=utilization.gpu,memory.used,memory.total,temperature.gpu",
                "--format=csv,noheader,nounits"]
MIB = 2**20
# How far Ollama's processes may read above the GPU's whole use before the readings are taken
# as not matching (another GPU's memory, or two readings taken apart while memory moved).
MISMATCH_MB = 256.0
# Bytes per element of an f16 KV cache.
KV_BYTES = 2


@dataclass(frozen=True)
class Thresholds:
    """Every limit the guard acts on. The README says what each default rests on.
    `vram_need_mb` is computed from the scenario's model at start, not a flag of its own."""

    interval: float = 5.0
    window: float = 60.0
    cpu_hold: float = 90.0
    cpu_resume: float = 70.0
    ram_hold_mb: float = 6144.0
    ram_resume_mb: float = 8192.0
    ram_stop_mb: float = 2048.0
    stop_samples: int = 2
    gpu_hold_c: float = 80.0
    gpu_resume_c: float = 75.0
    others_vram_hold_mb: float = 4608.0
    others_vram_resume_mb: float = 3584.0
    others_util_hold: float = 45.0
    others_util_resume: float = 30.0
    vram_margin_mb: float = 1024.0
    vram_ceiling_mb: float = 23552.0
    vram_need_mb: float = 0.0

    @property
    def samples(self) -> int:
        """How many samples make one window."""
        return math.ceil(self.window / self.interval)

    def check(self) -> None:
        if not (self.interval > 0 and self.window >= self.interval and self.stop_samples >= 1):
            raise ValueError("interval must be above 0, window at least one interval, stop_samples 1 or more")
        if self.stop_samples > self.samples:
            # The guard keeps one window of samples, so a longer run of them never comes.
            raise ValueError(f"stop_samples must be at most the {self.samples} samples of one window")
        if not (self.cpu_resume < self.cpu_hold and self.gpu_resume_c < self.gpu_hold_c
                and self.others_vram_resume_mb < self.others_vram_hold_mb
                and self.others_util_resume < self.others_util_hold):
            raise ValueError("each resume level must be below its hold level")
        if not self.vram_ceiling_mb > 0:
            raise ValueError("the GPU memory ceiling must be above 0")
        if not (self.ram_stop_mb < self.ram_hold_mb < self.ram_resume_mb):
            raise ValueError("RAM levels must rise from stop to hold to resume")


@dataclass(frozen=True)
class Sample:
    """One look at the machine. A metric the guard could not read is None.

    `vram_free_mb` is the GPU memory the model could have: the total less what other programs
    use, Ollama's own included as free. `model_on_gpu` is True when the scenario's model is
    loaded wholly on the GPU, False when loaded partly elsewhere, None when not loaded."""

    t: float
    cpu_pct: float | None
    ram_avail_mb: float | None
    gpu_util_pct: float | None
    gpu_mem_mb: float | None
    gpu_temp_c: float | None
    ollama_vram_mb: float | None
    other_models_mb: float | None
    others_vram_mb: float | None
    others_gpu_util_pct: float | None
    vram_free_mb: float | None
    model_on_gpu: bool | None
    wsl_mb: float | None
    ollama_mb: float | None


# ------------------------------------------------------------------------ the decision


def _mean(recent: list[Sample], name: str) -> float | None:
    values = [getattr(s, name) for s in recent if getattr(s, name) is not None]
    return statistics.fmean(values) if values else None


def gpu_unread(s: Sample) -> bool:
    """The sample lacks a GPU reading a hold is judged on: nvidia-smi's memory or temperature, or
    the memory free for the model, which also needs Ollama's /api/ps."""
    return s.gpu_mem_mb is None or s.gpu_temp_c is None or s.vram_free_mb is None


def ram_left_mb(s: Sample) -> float | None:
    """The RAM other programs leave, to a tenth of a MB: available RAM plus the private working
    set of Ollama's own processes (`ollama_mb`, the processes `ollama_pids` names), most of
    which a loaded model fills and holds until Ollama unloads it. None when available RAM is
    unreadable. With no Ollama process running, or its memory unread, nothing is added. The
    stop does not read this: it reads available RAM alone."""
    if s.ram_avail_mb is None:
        return None
    return round(s.ram_avail_mb + (s.ollama_mb or 0.0), 1)


def holding(th: Thresholds, recent: list[Sample]) -> dict[str, str]:
    """Each condition at its hold level now, with why. CPU and other programs' GPU use count
    only as a mean over a full window, so a short burst holds nothing. A GPU not read for a
    whole window holds too: the guard fails closed rather than run with no GPU check."""
    out: dict[str, str] = {}
    last = recent[-1]
    full = len(recent) >= th.samples
    if full and all(gpu_unread(s) for s in recent):
        # A full window, where not_cleared names it too, so the key is not read alone.
        out["gpu_unreadable"] = f"gpu not read for {th.window:g} s"  # nomut: String
    cpu = _mean(recent, "cpu_pct")
    if full and cpu is not None and cpu >= th.cpu_hold:
        # A CPU hold needs a full window, where not_cleared names it too, so the key is not read alone.
        out["cpu"] = f"cpu {cpu:.0f}% over {th.window:g} s"  # nomut: String
    left = ram_left_mb(last)
    if left is not None and left < th.ram_hold_mb:
        out["ram"] = f"other programs leave {left:.0f} MB of ram"
    if last.gpu_temp_c is not None and last.gpu_temp_c >= th.gpu_hold_c:
        out["gpu_temp"] = f"gpu {last.gpu_temp_c:.0f} C"
    if short_of_vram(th, last):
        out["vram_need"] = ("model partly off the GPU" if last.model_on_gpu is False else
                            f"gpu {last.vram_free_mb:.0f} MB free for the model, needs {th.vram_need_mb:.0f}")
    if over_ceiling(th, last):
        out["vram_ceiling"] = (f"gpu memory would reach {gpu_total_with_model(th, last):.0f} MB,"
                               f" over the {th.vram_ceiling_mb:.0f} MB ceiling")
    if last.others_vram_mb is not None and last.others_vram_mb >= th.others_vram_hold_mb:
        out["others_vram"] = f"other programs use {last.others_vram_mb:.0f} MB of gpu memory"
    util = _mean(recent, "others_gpu_util_pct")
    if full and util is not None and util >= th.others_util_hold:
        # As with the CPU, a full window, where not_cleared names it too.
        out["others_gpu_util"] = f"other programs use the gpu {util:.0f}% over {th.window:g} s"  # nomut: String
    return out


def short_of_vram(th: Thresholds, s: Sample) -> bool:
    """The scenario's model is not wholly on the GPU and could not load there now."""
    if s.model_on_gpu is True or th.vram_need_mb <= 0:
        # The callers read only whether it is true.
        return False  # nomut: Return
    if s.model_on_gpu is False:
        return True
    return s.vram_free_mb is not None and s.vram_free_mb < th.vram_need_mb


def gpu_total_with_model(th: Thresholds, s: Sample) -> float | None:
    """The GPU memory in use once the model is loaded: what is used now when it is loaded.
    Otherwise the larger of what is used now and other programs' share, Ollama's other models
    and the model's need, so a load under way is not counted twice and a load already past the
    ceiling is not hidden. None when neither can be told."""
    now = s.gpu_mem_mb
    if s.model_on_gpu is True or s.others_vram_mb is None or s.other_models_mb is None:
        return now
    projected = s.others_vram_mb + s.other_models_mb + th.vram_need_mb
    return projected if now is None else max(now, projected)


def over_ceiling(th: Thresholds, s: Sample) -> bool:
    """The GPU holds, or would hold, more than the ceiling, leaving the desktop too little."""
    total = gpu_total_with_model(th, s)
    return total is not None and total > th.vram_ceiling_mb


def not_cleared(th: Thresholds, recent: list[Sample]) -> list[str]:
    """The conditions not yet below their resume level for a full window. An empty list means
    the pilot may go on."""
    if len(recent) < th.samples:
        return ["window"]
    out = []
    # A GPU reading missing anywhere in the window keeps a hold: it may be what holds it.
    if any(gpu_unread(s) for s in recent):
        out.append("gpu_unreadable")
    cpu = _mean(recent, "cpu_pct")
    if cpu is not None and cpu >= th.cpu_resume:
        out.append("cpu")
    if any(left is not None and left < th.ram_resume_mb for left in map(ram_left_mb, recent)):
        out.append("ram")
    if any(s.gpu_temp_c is not None and s.gpu_temp_c >= th.gpu_resume_c for s in recent):
        out.append("gpu_temp")
    if any(short_of_vram(th, s) for s in recent):
        out.append("vram_need")
    if any(over_ceiling(th, s) for s in recent):
        out.append("vram_ceiling")
    if any(s.others_vram_mb is not None and s.others_vram_mb >= th.others_vram_resume_mb for s in recent):
        out.append("others_vram")
    util = _mean(recent, "others_gpu_util_pct")
    if util is not None and util >= th.others_util_resume:
        out.append("others_gpu_util")
    return out


def severe(th: Thresholds, recent: list[Sample]) -> str:
    """Why the pilot must stop now, or "". Available RAM nearly gone for `stop_samples` samples
    in a row, Ollama's own memory included: the machine's floor, whoever fills it."""
    last = recent[-th.stop_samples:]
    if len(last) == th.stop_samples and all(
            s.ram_avail_mb is not None and s.ram_avail_mb < th.ram_stop_mb for s in last):
        return f"ram {last[-1].ram_avail_mb:.0f} MB available"
    # The caller reads only whether it is empty.
    return ""  # nomut: Return


def step(th: Thresholds, state: str, recent: list[Sample], stop_file: bool, hold_file: bool) -> tuple[str, str]:
    """The next state, and the reason when it changes. A stop is final."""
    if state == STOP:
        return STOP, ""
    if stop_file:
        return STOP, "STOP file"
    why = severe(th, recent)
    if why:
        return STOP, why
    if state == RUN:
        if hold_file:
            return HOLD, HOLD_FILE_KEY
        reasons = holding(th, recent)
        return (HOLD, "; ".join(reasons.values())) if reasons else (RUN, "")
    if hold_file or not_cleared(th, recent):
        return HOLD, ""
    return RUN, "pressure cleared"


def summary(samples: list[Sample], held_s: float, held_by: dict[str, float], events: dict[str, int]) -> dict:
    """The minimum, median and peak of each metric, the time held, and the time each reason
    kept the pilot held (two reasons at once both count the same seconds)."""
    out: dict[str, object] = {"samples": len(samples), "held_s": round(held_s, 1),
                              "held_s_by_reason": {k: round(v, 1) for k, v in sorted(held_by.items())},
                              **events}
    for name in METRICS:
        values = [getattr(s, name) for s in samples if getattr(s, name) is not None]
        out[name] = ({"min": min(values), "median": statistics.median(values), "peak": max(values)}
                     if values else None)
    return out


# ------------------------------------------------------------------------ the GPU


def model_need_mb(size_bytes: int, model_info: dict, num_ctx: int, margin_mb: float) -> float:
    """The GPU memory a model needs at `num_ctx`: its files, its KV cache at f16, and a margin
    for the compute buffers and the vision projector. The KV cache is per token, for each
    attention layer, its KV heads times the key and value lengths. A per-layer head list (a
    hybrid model, whose other layers keep no cache) counts each layer's own heads."""
    arch = model_info.get("general.architecture")
    get = lambda key: model_info.get(f"{arch}.{key}")  # noqa: E731
    heads = get("attention.head_count_kv")
    if heads is None:
        heads = get("attention.head_count")
    layers = get("block_count")
    width = (get("attention.key_length") or 0) + (get("attention.value_length") or 0)
    total_heads = sum(heads) if isinstance(heads, list) else (heads or 0) * (layers or 0)
    if not (total_heads and width and size_bytes > 0 and num_ctx > 0):
        raise ValueError(f"cannot size the model: {arch} gives no head counts or key and value lengths")
    # In floats, so a broken formula overflows rather than growing an integer without end.
    kv = float(total_heads) * width * KV_BYTES * num_ctx
    return round((size_bytes + kv) / MIB + margin_mb, 1)


def is_count(value: object) -> bool:
    """A whole number of bytes, as /api/ps gives: not a bool, a float, a string or null."""
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def gpu_view(used_mb: float | None, total_mb: float | None, ps: list[dict] | None, model: str,
             ollama: float | None) -> tuple[float | None, float | None, float | None, bool | None, float | None]:
    """(Ollama's GPU memory, other programs', the memory free for the model, whether the
    model is wholly on the GPU, Ollama's other models' memory), from nvidia-smi's totals,
    Ollama's processes' own GPU memory (`ollama`, from Windows' per-process counters) and
    Ollama's /api/ps. nvidia-smi gives no per-process memory on this kind of driver ([N/A]),
    and /api/ps's `size_vram` leaves out the KV cache and the CUDA context and lists no model
    while one loads, so other programs' share is the total used less what Ollama's processes
    hold. `size_vram` says whether the model is wholly on the GPU, and what other models
    loaded in Ollama hold. Unknown when any source is unreadable, when /api/ps lists anything
    but models with a byte count in `size_vram`, or when Ollama's processes read more than the
    GPU's whole use."""
    if not isinstance(ps, list) or not all(isinstance(m, dict) and is_count(m.get("size_vram")) for m in ps):
        return None, None, None, None, None
    mine = [m for m in ps if model in (m.get("name"), m.get("model"))]
    foreign = round(sum(m["size_vram"] for m in ps if m not in mine) / MIB, 1)
    on_gpu = None
    if mine:
        on_gpu = all(isinstance(m.get("size"), int) and m["size"] > 0 and m.get("size_vram") == m["size"]
                     for m in mine)
    if used_mb is None or total_mb is None or ollama is None or ollama - used_mb > MISMATCH_MB:
        return ollama, None, None, on_gpu, foreign
    others = max(0.0, round(used_mb - ollama, 1))
    return ollama, others, round(total_mb - others - foreign, 1), on_gpu, foreign


ENGINE = re.compile(r"pid_(\d+)_(luid_(0x[0-9A-Fa-f]+)_(0x[0-9A-Fa-f]+)_phys_\d+_eng_\d+)_engtype_")
PROCESS = re.compile(r"pid_(\d+)_luid_(0x[0-9A-Fa-f]+)_(0x[0-9A-Fa-f]+)_")
NVIDIA = 0x10DE  # the PCI vendor id DXGI gives NVIDIA's adapters


def steady(before: float | None, after: float | None) -> float | None:
    """Ollama's memory when it held still across nvidia-smi's reading, or None: either reading
    missing, or the two apart by more than MISMATCH_MB, as while a model loads."""
    if before is None or after is None or abs(after - before) > MISMATCH_MB:
        return None
    return after


def process_vram_mb(items: list[tuple[str, float]], ollama_pids: set[int],
                    luid: tuple[int, int] | None) -> float | None:
    """The dedicated GPU memory Ollama's processes hold on the GPU nvidia-smi reads, in MB,
    from Windows' per-process GPU memory counters (bytes), a process loading the model
    included. `luid` is that GPU's adapter id (high, low); each counter names its adapter, so
    memory on any other adapter is left out. When the adapter is not known, nothing says which
    counters are nvidia-smi's GPU, so the reading is None; None too when Windows lists no such
    counter, or none that names the adapter (its id changes when the driver restarts). Either
    way a guard that cannot tell holds."""
    found = [(PROCESS.search(name), value) for name, value in items]
    found = [(int(m.group(1)), (int(m.group(2), 16), int(m.group(3), 16)), value) for m, value in found if m]
    here = [(pid, value) for pid, at, value in found if at == luid]
    if not here:
        return None
    return round(sum(value for pid, value in here if pid in ollama_pids) / MIB, 1)


def started_by_ollama(proc: dict, by_pid: dict[int, dict]) -> bool:
    """Whether `ollama.exe` started this process. Windows reuses process ids, and a child keeps
    its parent's id after the parent exits, so a parent that started after the child holds a
    reused id: the child's real parent is gone."""
    parent = by_pid.get(proc["ppid"])
    return (parent is not None and parent["name"].lower() == OLLAMA_SERVER
            and parent["created"] <= proc["created"])


def ollama_pids(procs: list[dict]) -> set[int]:
    """Ollama's own processes: every `ollama.exe` and its tray app, and each `llama-server.exe`
    that `ollama.exe` started. A llama.cpp server started on its own is another program."""
    by_pid = {p["pid"]: p for p in procs}
    return {p["pid"] for p in procs if p["name"].lower() in OLLAMA_NAMES
            and (p["name"].lower() != "llama-server.exe" or started_by_ollama(p, by_pid))}


def pick_nvidia(adapters: list[tuple[int, int, int]]) -> tuple[int, int] | None:
    """The adapter id (high, low) of the one NVIDIA GPU among (vendor id, high, low) adapters.
    None when there is no NVIDIA GPU or more than one, since nvidia-smi's first GPU then cannot
    be told apart for certain."""
    found = {(high, low) for vendor, high, low in adapters if vendor == NVIDIA}
    return found.pop() if len(found) == 1 else None


def dxgi_adapters() -> list[tuple[int, int, int]]:
    """(vendor id, adapter id high, low) for each adapter DXGI lists, the id Windows' GPU
    counters name. Empty when DXGI cannot be read."""
    import ctypes
    import struct

    if ctypes.sizeof(ctypes.c_void_p) != 8:
        # The offsets below are 64-bit Windows' layout; 32-bit Python reads no adapter, so the
        # guard reads Ollama's GPU memory as unknown and holds. This test machine is 64-bit.
        return []  # pragma: no mutate

    def call(obj: ctypes.c_void_p, slot: int, *types) -> object:  # noqa: ANN002
        # A wrong slot calls another method with these arguments, which can crash Python
        # rather than fail a test; the live test pins the slots that matter.
        table = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]  # nomut: Number
        return ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, *types)(table[slot])

    # IDXGIFactory1's interface id; a larger buffer holds the same id.
    iid = (ctypes.c_ubyte * 16)(*bytes.fromhex("78ae0a776ff2ba4da829253c83d1b387"))  # nomut: Number
    factory = ctypes.c_void_p()
    try:
        if ctypes.WinDLL("dxgi").CreateDXGIFactory1(iid, ctypes.byref(factory)):
            # Reached only if DXGI refuses a factory, which a test cannot cause.
            return []  # pragma: no mutate
    except (OSError, AttributeError):
        # Reached only on a Windows without DXGI.
        return []  # pragma: no mutate
    found = []
    adapter = ctypes.c_void_p()
    # DXGI_ADAPTER_DESC1 on 64-bit Windows: a 128-character name, then the vendor id at byte
    # 256 and the adapter id (low, high) at byte 296. A larger buffer reads the same.
    desc = (ctypes.c_ubyte * 312)()  # nomut: Number
    # Slot 12 is EnumAdapters1, 10 GetDesc1 and 2 Release, in DXGI's fixed interface layout.
    # No machine has 64 adapters; the bound only keeps a broken enumeration from looping.
    for index in range(64):  # nomut: Number
        if call(factory, 12, ctypes.c_uint, ctypes.POINTER(ctypes.c_void_p))(factory, index, ctypes.byref(adapter)):
            # Going on instead reads the same: every later index fails too.
            break  # nomut: Keyword
        if not call(adapter, 10, ctypes.c_void_p)(adapter, desc):  # nomut: Number
            (vendor,) = struct.unpack_from("<I", desc, 256)
            low, high = struct.unpack_from("<II", desc, 296)
            found.append((vendor, high, low))
        # A missed release leaks one reference for the guard's life, which no test can see.
        call(adapter, 2)(adapter)  # pragma: no mutate
    call(factory, 2)(factory)  # pragma: no mutate
    return found


def nvidia_luid() -> tuple[int, int] | None:
    """The adapter id (high, low) of this machine's one NVIDIA GPU, or None."""
    return pick_nvidia(dxgi_adapters())


def others_gpu_util(items: list[tuple[str, float]], ollama_pids: set[int],
                    luid: tuple[int, int] | None) -> float | None:
    """Other programs' use of the GPU nvidia-smi reads (adapter `luid`), from Windows'
    per-process GPU engine counters: for each of its engines, the sum over every process but
    Ollama's, then the busiest engine, at most 100. Engines on other adapters, such as an
    integrated GPU playing a video, are left out. None when no counter names the adapter, or
    when the adapter is not known and engines on more than one adapter are busy."""
    engines: dict[str, float] = {}
    busy = set()
    seen = False
    for name, value in items:
        m = ENGINE.search(name)
        if not m:
            continue
        at = (int(m.group(3), 16), int(m.group(4), 16))
        if value > 0:
            busy.add(at)
        if luid is not None and at != luid:
            continue
        seen = True
        if int(m.group(1)) in ollama_pids:
            continue
        engines[m.group(2)] = engines.get(m.group(2), 0.0) + value
    if not seen or (luid is None and len(busy) > 1):
        return None
    return round(min(100.0, max(engines.values(), default=0.0)), 1)


# ------------------------------------------------------------------------ priorities


@dataclass
class Priorities:
    """Lowers each target process once, remembers its class in a state file, and puts back
    every one that is still the same process. `osapi` is the Windows calls, or a fake."""

    osapi: object
    state_file: Path
    note: object = print
    lowered: dict[str, dict] = field(default_factory=dict)
    failed: set[str] = field(default_factory=set)
    # A console close calls restore on another thread while lower may be running.
    lock: threading.Lock = field(default_factory=threading.Lock)

    @staticmethod
    def key(proc: dict) -> str:
        # Any separator keeps a pid and a start time apart; the key is never read back as text.
        return f"{proc['pid']}:{proc['created']}"  # nomut: String

    def targets(self, procs: list[dict]) -> list[dict]:
        by_pid = {p["pid"]: p for p in procs}
        out = []
        for p in procs:
            name = p["name"].lower()
            if name in VM_NAMES or (name in RUNNER_NAMES and started_by_ollama(p, by_pid)):
                out.append(p)
        return out

    def lower(self, procs: list[dict]) -> None:
        with self.lock:
            self._lower(procs)

    def _lower(self, procs: list[dict]) -> None:
        for p in self.targets(procs):
            key = self.key(p)
            if key in self.lowered or key in self.failed:
                continue
            try:
                before = self.osapi.get_priority(p["pid"])
                self.lowered[key] = {**p, "class": before}
                self.save()
                self.osapi.set_priority(p["pid"], self.osapi.BELOW_NORMAL)
                self.note({"event": "lowered", "name": p["name"], "pid": p["pid"], "was": before})
            except OSError as err:
                # The key is always there: it is set before anything that can fail after it.
                self.lowered.pop(key, None)  # nomut: Keyword
                self.failed.add(key)
                self.note({"event": "not lowered", "name": p["name"], "pid": p["pid"], "error": str(err)})
        self.save()

    def save(self) -> None:
        """Write the state file whole or not at all, so a kill mid-write leaves the last one."""
        # Any name beside the state file serves; it lives only until the replace.
        part = self.state_file.with_name(self.state_file.name + ".part")  # nomut: String
        part.write_text(json.dumps(list(self.lowered.values())), encoding="utf-8")
        os.replace(part, self.state_file)

    def restore(self) -> list[dict]:
        """Put back each process lowered, if it is still the same process. One that could not
        be put back stays in the state file for a later --restore; returns those."""
        with self.lock:
            return self._restore()

    def _restore(self) -> list[dict]:
        alive = {self.key(p) for p in self.osapi.processes()}
        for key, p in list(self.lowered.items()):
            if key in alive:
                try:
                    self.osapi.set_priority(p["pid"], p["class"])
                    self.note({"event": "restored", "name": p["name"], "pid": p["pid"], "to": p["class"]})
                except OSError as err:
                    self.note({"event": "not restored", "name": p["name"], "pid": p["pid"], "error": str(err)})
                    continue
            del self.lowered[key]
        if self.lowered:
            self.save()
        else:
            self.state_file.unlink(missing_ok=True)
        return list(self.lowered.values())

    def load(self) -> None:
        """Read what a guard that did not finish left lowered."""
        if self.state_file.exists():
            try:
                left = json.loads(self.state_file.read_text(encoding="utf-8"))
                for p in left:
                    self.lowered[self.key(p)] = p
            except (ValueError, TypeError, KeyError) as err:
                raise ValueError(f"{self.state_file} cannot be read ({type(err).__name__}); "
                                 "check each process's priority by hand, then delete it") from None


# ------------------------------------------------------------------------ the guard


class Guard:
    """Samples until the child command ends, writes the hold and stop files, logs every sample
    and event, and on every way out restores the priorities, removes its own files and writes
    the summary."""

    def __init__(self, th: Thresholds, control: Path, log: Path, machine, priorities: Priorities,  # noqa: ANN001
                 child, clock=time.monotonic, sleep=time.sleep, wall=time.time, say=print,  # noqa: ANN001
                 held_at_start: bool = False) -> None:
        self.th, self.control, self.log_path = th, control, log
        self.machine, self.priorities, self.child = machine, priorities, child
        self.clock, self.sleep, self.wall, self.say = clock, sleep, wall, say
        # Held at start, the command waits until a full window of samples clears the machine.
        self.state = HOLD if held_at_start else RUN
        self.samples: list[Sample] = []
        self.recent: deque[Sample] = deque(maxlen=th.samples)
        self.events = {"holds": 0, "resumes": 0, "stops": 0}
        self.held_s = 0.0
        self.held_by: dict[str, float] = {}
        self.blocking: list[str] = []
        self.prepared = False

    def prepare(self) -> None:
        """Make the control folder, clear the guard's files and open the log, before the
        command starts, so a guard that cannot do these never leaves a command unguarded."""
        self.control.mkdir(parents=True, exist_ok=True)
        self.files()
        self.log({"event": "start", "thresholds": asdict(self.th), "state": self.state})
        self.prepared = True

    def quietly(self, record: dict) -> None:
        """Log on a way out; a log that cannot be written must not cut the way out short."""
        try:
            self.log(record)
        except OSError:
            pass

    def log(self, record: dict) -> None:
        with open(self.log_path, "a", encoding="utf-8", newline="\n") as out:
            out.write(json.dumps({"t": round(self.wall(), 3), **record}) + "\n")

    def files(self) -> None:
        """The control folder's guard files match the state."""
        wanted = ((GUARD_HOLD, self.state == HOLD), (GUARD_STOP, self.state == STOP))
        # Write before removing, so going from a hold to a stop never leaves neither file.
        for name, on in wanted:
            if on:
                # The runner reads only whether the file is there.
                (self.control / name).write_text(self.state + "\n", encoding="utf-8")  # nomut: String
        for name, on in wanted:
            if not on:
                (self.control / name).unlink(missing_ok=True)

    def move(self, state: str, reason: str) -> None:
        if state == self.state:
            return
        kind = {HOLD: "hold", STOP: "stop", RUN: "resume"}[state]
        self.events[kind + "s"] += 1
        self.state = state
        self.files()
        self.log({"event": kind, "reason": reason})
        self.say(f"guard: {kind}: {reason}")

    def tick(self) -> None:
        sample = self.machine.sample()
        self.priorities.lower(self.machine.processes())
        self.samples.append(sample)
        self.recent.append(sample)
        recent = list(self.recent)
        hold_file = (self.control / OPERATOR_HOLD).exists()
        self.move(*step(self.th, self.state, recent, (self.control / OPERATOR_STOP).exists(), hold_file))
        self.blocking = []
        if self.state == HOLD:
            # What keeps the pilot held: each condition at its hold level, or not yet back
            # under its resume level.
            keys = set(holding(self.th, recent)) | set(not_cleared(self.th, recent))
            # "window" names a hold only when nothing else does, such as at start.
            if keys - {"window"} or hold_file:
                keys.discard("window")
            self.blocking = ([HOLD_FILE_KEY] if hold_file else []) + [k for k in CONDITIONS if k in keys]
        self.log({"sample": asdict(sample), "state": self.state, "blocking": self.blocking})

    def wait_child(self) -> None:
        """Wait for the runner to finish its folder and exit. The wait is in short steps, since
        Windows lets no Ctrl-C into an endless one, so a second Ctrl-C stops waiting."""
        try:
            while True:
                try:
                    self.child.wait(timeout=1)
                    return
                except subprocess.TimeoutExpired:
                    continue
        except KeyboardInterrupt:
            self.quietly({"event": "stopped waiting for the command"})

    def run(self) -> int:
        if not self.prepared:
            self.prepare()
        crash: BaseException | None = None
        try:
            try:
                while self.child.poll() is None:
                    began = self.clock()
                    self.tick()
                    self.sleep(self.th.interval)
                    if self.state == HOLD:
                        spent = self.clock() - began
                        self.held_s += spent
                        for key in self.blocking:
                            self.held_by[key] = self.held_by.get(key, 0.0) + spent
            except KeyboardInterrupt:
                self.move(STOP, "Ctrl-C")
                self.wait_child()
            except Exception as err:  # noqa: BLE001
                crash = err
                self.state = STOP
                self.files()
                self.quietly({"event": "guard error", "error": repr(err)})
                self.wait_child()
        finally:
            ignored = ignore_ctrl_c()
            try:
                self.priorities.restore()
            finally:
                # A command still running keeps its stop file, so it stops when it next looks.
                self.state = STOP if self.child.poll() is None else RUN
                self.files()
                total = summary(self.samples, self.held_s, self.held_by, self.events)
                self.quietly({"summary": total})
                self.say("guard summary: " + json.dumps(total))
                ignored()
        if crash is not None:
            raise crash
        return self.child.returncode if self.child.returncode is not None else 1


# Ctrl-C, and Ctrl-Break where there is one (Windows); the test pins the tuple on each system.
CTRL_SIGNALS = tuple(s for s in (signal.SIGINT, getattr(signal, "SIGBREAK", None)) if s is not None)  # nomut: String, Keyword


def ignore_ctrl_c():  # noqa: ANN201
    """Ignore Ctrl-C and Ctrl-Break until the returned call, so none cuts the putting back short."""
    before = {sig: signal.signal(sig, signal.SIG_IGN) for sig in CTRL_SIGNALS}
    return lambda: [signal.signal(sig, handler) for sig, handler in before.items()]


CLOSE_EVENTS = frozenset({2, 5, 6})  # CTRL_CLOSE_EVENT, CTRL_LOGOFF_EVENT, CTRL_SHUTDOWN_EVENT


def console_event(event: int, on_close) -> bool:  # noqa: ANN001
    """A console event: closing the window, logging off or shutting down puts the priorities
    back at once, since Windows ends the process a few seconds later. Ctrl-C and Ctrl-Break
    are left to Python, which raises KeyboardInterrupt for both."""
    if event in CLOSE_EVENTS:
        on_close()
        return True
    return False


# ------------------------------------------------------------------------ Windows


def parse_nvidia(text: str) -> tuple[float | None, ...]:
    """nvidia-smi's first GPU: utilisation %, memory used and total MiB, and temperature C.
    A field nvidia-smi reports as [N/A] is None."""
    lines = text.strip().splitlines()
    parts = [x.strip() for x in lines[0].split(",")] if lines else []
    if len(parts) != 4:
        return None, None, None, None
    out = []
    for x in parts:
        try:
            out.append(float(x))
        except ValueError:
            out.append(None)
    return tuple(out)


def cpu_pct(before: tuple[int, int, int], after: tuple[int, int, int]) -> float | None:
    """System CPU busy % between two (idle, kernel, user) readings; kernel time includes idle."""
    idle = after[0] - before[0]
    total = (after[1] - before[1]) + (after[2] - before[2])
    if total <= 0:
        return None
    return round(100.0 * (total - idle) / total, 1)


def memory_of(procs: list[dict], names: frozenset[str]) -> float | None:
    found = [p["working_set"] for p in procs if p["name"].lower() in names]
    return round(sum(found) / MIB, 1) if found else None


def read_scenario_model(path: Path) -> tuple[str, int]:
    """The model and num_ctx a scenario, or a plan's first row's scenario, runs."""
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, dict) and "runs" in data:
        # Every row of a plan runs the same model (the runner refuses a plan that does not).
        path = path.parent / data["runs"][0]["scenario"]  # nomut: Number
        data = json.loads(path.read_text(encoding="utf-8"))
    model = data["agent"]["model"]
    return model["model"], int(model["num_ctx"])


# A second either way changes no reading of a local service.
def ollama_json(url: str, body: dict | None = None, timeout: float = 5.0) -> dict:  # nomut: Number
    """GET (or POST `body`) one of Ollama's read-only endpoints: /api/ps, /api/tags, /api/show."""
    data = json.dumps(body).encode() if body is not None else None
    with urllib.request.urlopen(urllib.request.Request(url, data=data), timeout=timeout) as reply:
        return json.loads(reply.read())


def need_from_ollama(ollama: str, model: str, num_ctx: int, margin_mb: float) -> float:
    """The model's GPU need, read from Ollama's /api/tags and /api/show, which load nothing."""
    tags = ollama_json(f"{ollama}/api/tags")["models"]
    # A model Ollama does not list has no size, and any size under 1 is refused when sized.
    size = next((m["size"] for m in tags if model in (m.get("name"), m.get("model"))), 0)  # nomut: Number
    info = ollama_json(f"{ollama}/api/show", {"model": model})["model_info"]
    return model_need_mb(size, info, num_ctx, margin_mb)


class WindowsMachine:
    """System CPU, available RAM, the GPU and process memory, read with Windows' own calls,
    nvidia-smi and Ollama's /api/ps. Process names and memory come from one system call that
    needs no handle to the process, so the WSL VM's memory is read without admin rights."""

    BELOW_NORMAL = 0x4000
    GPU_ENGINE = "\\GPU Engine(*)\\Utilization Percentage"
    GPU_MEMORY = "\\GPU Process Memory(*)\\Dedicated Usage"

    def __init__(self, ollama: str, model: str, nvidia: list[str] = NVIDIA_QUERY) -> None:
        import ctypes
        from ctypes import wintypes

        self.ctypes, self.wintypes = ctypes, wintypes
        self.ollama, self.model, self.nvidia = ollama, model, nvidia
        self.luid = nvidia_luid()
        self.k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self.ntdll = ctypes.WinDLL("ntdll")
        self.pdh = ctypes.WinDLL("pdh")
        self.k32.OpenProcess.restype = wintypes.HANDLE
        self.times = self._times()
        # Engine use and process memory sit on separate queries: memory is read twice a sample,
        # engine use once, so each engine reading spans the whole time since the last.
        self.query, self.counter = self._query(self.GPU_ENGINE)
        self.memory_query, self.memory = self._query(self.GPU_MEMORY)
        # Primes the rate counter; a later reading works without it, one sample late. The test
        # only keeps a missing query from PDH, which refuses it without harm.
        if self.query is not None:  # nomut: Compare, Keyword
            self.pdh.PdhCollectQueryData(self.query)  # nomut: FuncCall

    def _query(self, path: str) -> tuple:
        """A PDH query holding the one counter `path`, or (None, None) if Windows has none."""
        query, counter = self.wintypes.HANDLE(), self.wintypes.HANDLE()
        # The None arguments are a data source and user data the counters never read.
        if (self.pdh.PdhOpenQueryW(None, None, self.ctypes.byref(query))  # nomut: Keyword
                or self.pdh.PdhAddEnglishCounterW(query, path, None, self.ctypes.byref(counter))):  # nomut: Keyword
            # Reached only if Windows has no such counter.
            return None, None  # pragma: no mutate
        return query, counter

    def _times(self) -> tuple[int, int, int]:
        # The call reads three times; a fourth argument is never read.
        ft = [self.wintypes.FILETIME() for _ in range(3)]  # nomut: Number
        if not self.k32.GetSystemTimes(*(self.ctypes.byref(f) for f in ft)):
            # A failure Windows gives a caller no way to cause.
            raise OSError(self.ctypes.get_last_error(), "GetSystemTimes failed")  # pragma: no mutate
        # The high word moves once in seven minutes, so a wrong shift changes almost no difference;
        # the live test checks the busy share stays between 0 and 100.
        return tuple((f.dwHighDateTime << 32) | f.dwLowDateTime for f in ft)  # nomut: Number

    def _ram_avail_mb(self) -> float:
        ctypes = self.ctypes

        class Status(ctypes.Structure):
            # Only the layout and `avail` are read, so the other names change nothing.
            _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),  # nomut: String
                        *((n, ctypes.c_ulonglong) for n in ("total", "avail", "tp", "ap", "tv", "av", "ae"))]  # nomut: String

        st = Status()
        st.dwLength = ctypes.sizeof(Status)
        if not self.k32.GlobalMemoryStatusEx(ctypes.byref(st)):
            # A failure Windows gives a caller no way to cause.
            raise OSError(ctypes.get_last_error(), "GlobalMemoryStatusEx failed")  # pragma: no mutate
        # A tenth of a MB changes no decision.
        return round(st.avail / MIB, 1)  # nomut: Number

    # The buffer grows to whatever size the call asks for, so the first size is only a guess.
    def processes(self, size: int = 1 << 20) -> list[dict]:  # nomut: Number, BinOp
        """Every process: pid, parent pid, image name, creation time, working set and private
        working set. Read with NtQuerySystemInformation(SystemProcessInformation), at its x64
        offsets. The buffer grows until the list fits."""
        ctypes = self.ctypes
        # Any count above the few tries a growing list needs.
        for _ in range(8):  # nomut: Number
            buf = ctypes.create_string_buffer(size)
            need = ctypes.c_ulong()
            status = self.ntdll.NtQuerySystemInformation(5, buf, size, ctypes.byref(need)) & 0xFFFFFFFF
            if status == 0:
                break
            if status != 0xC0000004:  # STATUS_INFO_LENGTH_MISMATCH
                raise OSError(status, "NtQuerySystemInformation failed")
            # Doubling alone reaches the size the call asks for; the extra only saves a try.
            size = max(size * 2, need.value + 65536)  # nomut: BinOp, Number
        else:
            raise OSError(0, "NtQuerySystemInformation never fitted its buffer")
        base = ctypes.addressof(buf)
        raw = buf.raw
        out, off = [], 0
        # An entry is at least 152 bytes, so a list longer than this is not a list (a bound with slack).
        for _ in range(len(raw) // 152 + 1):  # nomut: Number, BinOp
            # Each field is read whole; one byte fewer changes no value below 2**24.
            nxt = int.from_bytes(raw[off:off + 4], "little")  # nomut: Number
            length = int.from_bytes(raw[off + 56:off + 58], "little")  # nomut: Number
            # A user-mode address fits in 7 bytes, so one byte fewer reads the same.
            ptr = int.from_bytes(raw[off + 64:off + 72], "little")  # nomut: Number
            name = raw[ptr - base:ptr - base + length].decode("utf-16-le") if ptr else "System Idle Process"
            # The private working set: pages no other process shares.
            (private,) = struct.unpack_from("<Q", raw, off + 8)
            out.append({
                "pid": int.from_bytes(raw[off + 80:off + 88], "little"),  # nomut: Number
                "ppid": int.from_bytes(raw[off + 88:off + 96], "little"),  # nomut: Number
                "name": name,
                "created": int.from_bytes(raw[off + 32:off + 40], "little"),
                "working_set": int.from_bytes(raw[off + 144:off + 152], "little"),  # nomut: Number
                "private": private,
            })
            if not nxt:
                return out
            off += nxt
        raise OSError(0, "the process list does not end")

    def engine_items(self) -> list[tuple[str, float]]:
        """Every GPU engine counter instance and its use since the last call."""
        if self.query is None or self.pdh.PdhCollectQueryData(self.query):
            return []
        return self._array(self.counter)

    def memory_items(self) -> list[tuple[str, float]]:
        """Every process's dedicated GPU memory on each adapter, in bytes."""
        if self.memory_query is None or self.pdh.PdhCollectQueryData(self.memory_query):
            return []
        return self._array(self.memory)

    def _array(self, counter) -> list[tuple[str, float]]:  # noqa: ANN001
        ctypes, w = self.ctypes, self.wintypes

        class Item(ctypes.Structure):
            _fields_ = [("name", w.LPWSTR), ("status", w.DWORD), ("value", ctypes.c_double)]

        # The first call sets both, so their start values are never read.
        size, count = w.DWORD(0), w.DWORD(0)  # nomut: Number
        # PDH_FMT_DOUBLE; the raw flag beside it changes no value read.
        fmt = 0x200  # nomut: Number
        # This first call passes no buffer: it only asks for the size.
        self.pdh.PdhGetFormattedCounterArrayW(counter, fmt, ctypes.byref(size), ctypes.byref(count),  # nomut: Keyword
                                              None)  # nomut: Keyword
        if not size.value:
            # Reached only when Windows lists no GPU engine counter at all.
            return []  # nomut: Return
        buf = ctypes.create_string_buffer(size.value)
        if self.pdh.PdhGetFormattedCounterArrayW(counter, fmt, ctypes.byref(size), ctypes.byref(count), buf):
            # Reached only if the counters change between the two calls.
            return []  # nomut: Return
        items = ctypes.cast(buf, ctypes.POINTER(Item))
        # PDH_CSTATUS_VALID_DATA and PDH_CSTATUS_NEW_DATA
        # A counter's first reading can be NEW_DATA rather than VALID_DATA; both are kept.
        return [(items[i].name, items[i].value) for i in range(count.value) if items[i].status in (0, 1)]  # nomut: Number

    def _gpu(self) -> tuple[float | None, ...]:
        try:
            # A second either way changes nothing a working nvidia-smi does.
            done = subprocess.run(self.nvidia, capture_output=True, text=True, timeout=10)  # nomut: Number
        except (OSError, subprocess.TimeoutExpired):
            return None, None, None, None
        return parse_nvidia(done.stdout) if done.returncode == 0 else (None, None, None, None)

    def _ps(self) -> list[dict] | None:
        try:
            return ollama_json(f"{self.ollama}/api/ps")["models"]
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def sample(self) -> Sample:
        now = self._times()
        cpu = cpu_pct(self.times, now)
        self.times = now
        # Ollama's memory is read just before and just after nvidia-smi's whole use, so the two
        # can be compared; memory that moves between them (a load) is taken as unknown.
        # Available RAM is read on both sides of the process list and the lower kept, so memory
        # Ollama frees between the two (an unload) is never counted both as available and as
        # Ollama's.
        ram_before = self._ram_avail_mb()
        procs = self.processes()
        ram = min(ram_before, self._ram_avail_mb())
        engines = self.engine_items()
        before = self.memory_items()
        util, used, total, temp = self._gpu()
        after = self.memory_items()
        pids = ollama_pids(procs)
        ours = [p["private"] for p in procs if p["pid"] in pids]
        ollama = steady(process_vram_mb(before, pids, self.luid), process_vram_mb(after, pids, self.luid))
        ollama_vram, others_vram, free, on_gpu, other_models = gpu_view(used, total, self._ps(), self.model, ollama)
        # The time is for the log only.
        return Sample(t=round(time.time(), 3), cpu_pct=cpu, ram_avail_mb=ram,  # nomut: Number
                      gpu_util_pct=util, gpu_mem_mb=used, gpu_temp_c=temp, ollama_vram_mb=ollama_vram,
                      other_models_mb=other_models,
                      others_vram_mb=others_vram, others_gpu_util_pct=others_gpu_util(engines, pids, self.luid),
                      vram_free_mb=free, model_on_gpu=on_gpu,
                      wsl_mb=memory_of(procs, VM_NAMES), ollama_mb=round(sum(ours) / MIB, 1) if ours else None)

    def _open(self, pid: int) -> int:
        # PROCESS_SET_INFORMATION | PROCESS_QUERY_LIMITED_INFORMATION
        # The handle is never inherited, so the flag changes nothing.
        # A terminate right beside these changes nothing the guard does with the handle.
        handle = self.k32.OpenProcess(0x0200 | 0x1000, False, pid)  # nomut: Keyword, Number
        if not handle:
            err = self.ctypes.get_last_error()
            raise OSError(err, "access denied" if err == 5 else f"OpenProcess failed ({err})")
        return handle

    def get_priority(self, pid: int) -> int:
        handle = self._open(pid)
        try:
            cls = self.k32.GetPriorityClass(handle)
            if not cls:
                # A failure Windows gives a caller with an open handle no way to cause.
                raise OSError(self.ctypes.get_last_error(), "GetPriorityClass failed")  # pragma: no mutate
            return cls
        finally:
            # A handle left open changes no reading; it closes when the guard ends.
            self.k32.CloseHandle(handle)  # nomut: FuncCall

    def set_priority(self, pid: int, cls: int) -> None:
        handle = self._open(pid)
        try:
            if not self.k32.SetPriorityClass(handle, cls):
                raise OSError(self.ctypes.get_last_error(), "SetPriorityClass failed")
        finally:
            # A handle left open changes no reading; it closes when the guard ends.
            self.k32.CloseHandle(handle)  # nomut: FuncCall


# ------------------------------------------------------------------------ the command


def parse_args(argv: list[str]) -> tuple[argparse.Namespace, Thresholds, list[str]]:
    command: list[str] = []
    if "--" in argv:
        at = argv.index("--")
        argv, command = argv[:at], argv[at + 1:]
    d = Thresholds()
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])  # pragma: no mutate
    # The help texts are read by people only.
    p.add_argument("--control", required=True, type=Path, help="the folder of STOP and HOLD files")  # nomut: String
    p.add_argument("--log", type=Path, help="the log file, outside every run folder")  # nomut: String
    p.add_argument("--scenario", type=Path, help="the plan or scenario the command runs, for its model")  # nomut: String
    p.add_argument("--ollama", help="Ollama's address on this machine, such as http://HOST:PORT; read only")  # nomut: String
    p.add_argument("--restore", action="store_true", help="put back priorities a guard left lowered, and exit")  # nomut: String
    for name in asdict(d):
        if name != "vram_need_mb":
            p.add_argument("--" + name.replace("_", "-"), type=type(getattr(d, name)), default=getattr(d, name))
    ns = p.parse_args(argv)
    th = Thresholds(**{name: getattr(ns, name) for name in asdict(d) if name != "vram_need_mb"})
    th.check()
    if not ns.restore and (not command or ns.log is None or ns.scenario is None or not ns.ollama):
        p.error("give --log, --scenario, --ollama and the command to guard after --, or --restore")
    return ns, th, command


def main(argv: list[str], platform: str = sys.platform, machine_of=None, start=subprocess.Popen,  # noqa: ANN001
         sizing=need_from_ollama, say=print, sleep=time.sleep, watch=None) -> int:  # noqa: ANN001  # nomut: Keyword
    """The command. The tests give a fake machine, start, sizing and console watch; the
    defaults, the real ones, read Windows and Ollama and no test reaches them."""
    if platform != "win32":
        print("refused: run the guard with Windows' own Python, so it sees the whole machine", file=sys.stderr)
        return 2
    try:
        ns, th, command = parse_args(argv)
    except ValueError as err:
        print(f"refused: {err}", file=sys.stderr)
        return 2
    ns.control.mkdir(parents=True, exist_ok=True)
    model = ""
    if not ns.restore:
        try:
            model, num_ctx = read_scenario_model(ns.scenario)
            need = sizing(ns.ollama, model, num_ctx, th.vram_margin_mb)
        except (OSError, ValueError, KeyError, IndexError, StopIteration) as err:
            print(f"refused: cannot size the model's GPU need: {err}", file=sys.stderr)
            return 2
        th = Thresholds(**{**asdict(th), "vram_need_mb": need})
        say(f"guard: {model} at num_ctx {num_ctx} needs {need:.0f} MB of GPU memory")
    machine = (machine_of or WindowsMachine)(ns.ollama or "", model)
    priorities = Priorities(machine, ns.control / PRIORITIES, lambda record: say(json.dumps(record)))
    try:
        priorities.load()
    except ValueError as err:
        print(f"refused: {err}", file=sys.stderr)
        return 2
    if ns.restore:
        left = priorities.restore()
        for name in (GUARD_HOLD, GUARD_STOP):
            (ns.control / name).unlink(missing_ok=True)
        for p in left:
            print(f"still lowered: {p['name']} (pid {p['pid']}); run --restore again, from an elevated "
                  "prompt if Windows refused", file=sys.stderr)
        return 1 if left else 0
    if priorities.lowered:
        print("refused: a guard left priorities lowered; run --restore first", file=sys.stderr)
        return 2
    # The command is given once it starts, below.
    guard = Guard(th, ns.control, ns.log, machine, priorities, None, sleep=sleep, say=say,  # nomut: Keyword
                  held_at_start=True)
    try:
        guard.prepare()
    except OSError as err:
        print(f"refused: cannot prepare the control folder or the log: {err}", file=sys.stderr)
        return 2
    priorities.note = guard.quietly
    (watch or watch_console)(priorities)
    guard.child = start(command)
    return guard.run()


def watch_console(priorities: Priorities) -> None:
    """Put the priorities back when the console window closes. Ctrl-Break raises
    KeyboardInterrupt, as Ctrl-C does. These need a real console, so no test reaches them."""
    import ctypes  # pragma: no mutate

    signal.signal(signal.SIGBREAK, signal.default_int_handler)  # pragma: no mutate
    handler = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_uint)(  # pragma: no mutate
        lambda event: console_event(event, priorities.restore))  # pragma: no mutate
    watch_console.keep = handler  # pragma: no mutate
    ctypes.windll.kernel32.SetConsoleCtrlHandler(handler, True)  # pragma: no mutate


if __name__ == "__main__":  # pragma: no mutate
    sys.exit(main(sys.argv[1:]))  # pragma: no mutate
