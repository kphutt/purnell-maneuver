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
import re
import statistics
import subprocess
import sys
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
CONDITIONS = ("cpu", "ram", "gpu_temp", "vram_need", "vram_ceiling", "others_vram", "others_gpu_util")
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
# Bytes per element of Ollama's KV cache at its default type, f16.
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
        return max(1, math.ceil(self.window / self.interval))

    def check(self) -> None:
        if not (self.interval > 0 and self.window >= self.interval and self.stop_samples >= 1):
            raise ValueError("interval must be above 0, window at least one interval, stop_samples 1 or more")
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


def holding(th: Thresholds, recent: list[Sample]) -> dict[str, str]:
    """Each condition at its hold level now, with why. CPU and other programs' GPU use count
    only as a mean over a full window, so a short burst holds nothing."""
    out: dict[str, str] = {}
    last = recent[-1]
    full = len(recent) >= th.samples
    cpu = _mean(recent, "cpu_pct")
    if full and cpu is not None and cpu >= th.cpu_hold:
        # A CPU hold needs a full window, where not_cleared names it too, so the key is not read alone.
        out["cpu"] = f"cpu {cpu:.0f}% over {th.window:g} s"  # nomut: String
    if last.ram_avail_mb is not None and last.ram_avail_mb < th.ram_hold_mb:
        out["ram"] = f"ram {last.ram_avail_mb:.0f} MB available"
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
        return False
    if s.model_on_gpu is False:
        return True
    return s.vram_free_mb is not None and s.vram_free_mb < th.vram_need_mb


def gpu_total_with_model(th: Thresholds, s: Sample) -> float:
    """The GPU memory in use once the model is loaded: what is used now, plus the model's
    need while it is not loaded."""
    return s.gpu_mem_mb + (0.0 if s.model_on_gpu is True else th.vram_need_mb)


def over_ceiling(th: Thresholds, s: Sample) -> bool:
    """The GPU would hold more than the ceiling, leaving the desktop too little."""
    return s.gpu_mem_mb is not None and gpu_total_with_model(th, s) > th.vram_ceiling_mb


def not_cleared(th: Thresholds, recent: list[Sample]) -> list[str]:
    """The conditions not yet below their resume level for a full window. An empty list means
    the pilot may go on."""
    if len(recent) < th.samples:
        return ["window"]
    out = []
    cpu = _mean(recent, "cpu_pct")
    if cpu is not None and cpu >= th.cpu_resume:
        out.append("cpu")
    if any(s.ram_avail_mb is not None and s.ram_avail_mb < th.ram_resume_mb for s in recent):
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
    """Why the pilot must stop now, or "". RAM nearly gone for `stop_samples` samples in a row."""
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
    kv = total_heads * width * KV_BYTES * num_ctx
    return round((size_bytes + kv) / MIB + margin_mb, 1)


def gpu_view(used_mb: float | None, total_mb: float | None, ps: list[dict] | None,
             model: str) -> tuple[float | None, float | None, float | None, bool | None]:
    """(Ollama's GPU memory, other programs', the memory free for the model, whether the
    model is wholly on the GPU), from nvidia-smi's totals and Ollama's /api/ps. nvidia-smi
    gives no per-process memory on this kind of driver ([N/A]), so other programs' share is
    the total used less Ollama's own. Unknown when either source is unreadable."""
    if ps is None:
        return None, None, None, None
    ollama = round(sum(m.get("size_vram", 0) for m in ps) / MIB, 1)
    mine = [m for m in ps if model in (m.get("name"), m.get("model"))]
    on_gpu = None
    if mine:
        on_gpu = all(m.get("size_vram", 0) >= m.get("size", 0) > 0 for m in mine)
    if used_mb is None or total_mb is None:
        return ollama, None, None, on_gpu
    others = max(0.0, round(used_mb - ollama, 1))
    return ollama, others, round(total_mb - others, 1), on_gpu


ENGINE = re.compile(r"pid_(\d+)_(luid_\w+?_phys_\d+_eng_\d+)_engtype_")


def others_gpu_util(items: list[tuple[str, float]], ollama_pids: set[int]) -> float | None:
    """Other programs' GPU use, from Windows' per-process GPU engine counters: for each
    engine, the sum over every process but Ollama's, then the busiest engine, at most 100."""
    engines: dict[str, float] = {}
    seen = False
    for name, value in items:
        m = ENGINE.search(name)
        if not m:
            continue
        seen = True
        if int(m.group(1)) in ollama_pids:
            continue
        engines[m.group(2)] = engines.get(m.group(2), 0.0) + value
    if not seen:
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

    @staticmethod
    def key(proc: dict) -> str:
        return f"{proc['pid']}:{proc['created']}"

    def targets(self, procs: list[dict]) -> list[dict]:
        names = {p["pid"]: p["name"].lower() for p in procs}
        out = []
        for p in procs:
            name = p["name"].lower()
            if name in VM_NAMES or (name in RUNNER_NAMES and names.get(p["ppid"]) == OLLAMA_SERVER):
                out.append(p)
        return out

    def lower(self, procs: list[dict]) -> None:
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
                self.lowered.pop(key, None)
                self.failed.add(key)
                self.note({"event": "not lowered", "name": p["name"], "pid": p["pid"], "error": str(err)})
        self.save()

    def save(self) -> None:
        self.state_file.write_text(json.dumps(list(self.lowered.values())), encoding="utf-8")

    def restore(self) -> None:
        """Put back each process lowered, if it is still the same process, then forget them."""
        alive = {self.key(p) for p in self.osapi.processes()}
        for key, p in list(self.lowered.items()):
            if key in alive:
                try:
                    self.osapi.set_priority(p["pid"], p["class"])
                    self.note({"event": "restored", "name": p["name"], "pid": p["pid"], "to": p["class"]})
                except OSError as err:
                    self.note({"event": "not restored", "name": p["name"], "pid": p["pid"], "error": str(err)})
            del self.lowered[key]
        self.state_file.unlink(missing_ok=True)

    def load(self) -> None:
        """Read what a guard that did not finish left lowered."""
        if self.state_file.exists():
            for p in json.loads(self.state_file.read_text(encoding="utf-8")):
                self.lowered[self.key(p)] = p


# ------------------------------------------------------------------------ the guard


class Guard:
    """Samples until the child command ends, writes the hold and stop files, logs every sample
    and event, and on every way out restores the priorities, removes its own files and writes
    the summary."""

    def __init__(self, th: Thresholds, control: Path, log: Path, machine, priorities: Priorities,  # noqa: ANN001
                 child, clock=time.monotonic, sleep=time.sleep, wall=time.time, say=print) -> None:  # noqa: ANN001
        self.th, self.control, self.log_path = th, control, log
        self.machine, self.priorities, self.child = machine, priorities, child
        self.clock, self.sleep, self.wall, self.say = clock, sleep, wall, say
        self.state = RUN
        self.samples: list[Sample] = []
        self.recent: deque[Sample] = deque(maxlen=th.samples)
        self.events = {"holds": 0, "resumes": 0, "stops": 0}
        self.held_s = 0.0
        self.held_by: dict[str, float] = {}
        self.blocking: list[str] = []

    def log(self, record: dict) -> None:
        with open(self.log_path, "a", encoding="utf-8", newline="\n") as out:
            out.write(json.dumps({"t": round(self.wall(), 3), **record}) + "\n")

    def files(self) -> None:
        """The control folder's guard files match the state."""
        for name, on in ((GUARD_HOLD, self.state == HOLD), (GUARD_STOP, self.state == STOP)):
            path = self.control / name
            if on:
                path.write_text(self.state + "\n", encoding="utf-8")
            else:
                path.unlink(missing_ok=True)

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
            self.blocking = ([HOLD_FILE_KEY] if hold_file else []) + [k for k in CONDITIONS if k in keys]
        self.log({"sample": asdict(sample), "state": self.state, "blocking": self.blocking})

    def wait_child(self) -> None:
        """Wait for the runner to finish its folder and exit. A second Ctrl-C stops waiting."""
        try:
            self.child.wait()
        except KeyboardInterrupt:
            self.log({"event": "stopped waiting for the command"})

    def run(self) -> int:
        self.control.mkdir(parents=True, exist_ok=True)
        self.files()
        self.log({"event": "start", "thresholds": asdict(self.th)})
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
                self.log({"event": "guard error", "error": repr(err)})
                self.wait_child()
        finally:
            try:
                self.priorities.restore()
            finally:
                self.state = RUN
                self.files()
                total = summary(self.samples, self.held_s, self.held_by, self.events)
                self.log({"summary": total})
                self.say("guard summary: " + json.dumps(total))
        if crash is not None:
            raise crash
        return self.child.returncode if self.child.returncode is not None else 1


# ------------------------------------------------------------------------ Windows


def parse_nvidia(text: str) -> tuple[float | None, ...]:
    """nvidia-smi's first GPU: utilisation %, memory used and total MiB, and temperature C.
    A field nvidia-smi reports as [N/A] is None."""
    line = text.strip().splitlines()[0] if text.strip() else ""
    parts = [x.strip() for x in line.split(",")]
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
        path = path.parent / data["runs"][0]["scenario"]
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
    size = next((m["size"] for m in tags if model in (m.get("name"), m.get("model"))), 0)
    info = ollama_json(f"{ollama}/api/show", {"model": model})["model_info"]
    return model_need_mb(size, info, num_ctx, margin_mb)


class WindowsMachine:
    """System CPU, available RAM, the GPU and process memory, read with Windows' own calls,
    nvidia-smi and Ollama's /api/ps. Process names and memory come from one system call that
    needs no handle to the process, so the WSL VM's memory is read without admin rights."""

    BELOW_NORMAL = 0x4000
    GPU_ENGINE = "\\GPU Engine(*)\\Utilization Percentage"

    def __init__(self, ollama: str, model: str = "", nvidia: list[str] = NVIDIA_QUERY) -> None:
        import ctypes
        from ctypes import wintypes

        self.ctypes, self.wintypes = ctypes, wintypes
        self.ollama, self.model, self.nvidia = ollama, model, nvidia
        self.k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self.ntdll = ctypes.WinDLL("ntdll")
        self.pdh = ctypes.WinDLL("pdh")
        self.k32.OpenProcess.restype = wintypes.HANDLE
        self.times = self._times()
        self.query = wintypes.HANDLE()
        self.counter = wintypes.HANDLE()
        # The None arguments are a data source and user data the counters never read.
        if (self.pdh.PdhOpenQueryW(None, None, ctypes.byref(self.query))  # nomut: Keyword
                or self.pdh.PdhAddEnglishCounterW(self.query, self.GPU_ENGINE, None,  # nomut: Keyword
                                                  ctypes.byref(self.counter))):
            self.query = None
        else:
            self.pdh.PdhCollectQueryData(self.query)

    def _times(self) -> tuple[int, int, int]:
        ft = [self.wintypes.FILETIME() for _ in range(3)]
        if not self.k32.GetSystemTimes(*(self.ctypes.byref(f) for f in ft)):
            raise OSError(self.ctypes.get_last_error(), "GetSystemTimes failed")
        return tuple((f.dwHighDateTime << 32) | f.dwLowDateTime for f in ft)

    def _ram_avail_mb(self) -> float:
        ctypes = self.ctypes

        class Status(ctypes.Structure):
            # Only the layout and `avail` are read, so the other names change nothing.
            _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),  # nomut: String
                        *((n, ctypes.c_ulonglong) for n in ("total", "avail", "tp", "ap", "tv", "av", "ae"))]  # nomut: String

        st = Status()
        st.dwLength = ctypes.sizeof(Status)
        if not self.k32.GlobalMemoryStatusEx(ctypes.byref(st)):
            raise OSError(ctypes.get_last_error(), "GlobalMemoryStatusEx failed")
        return round(st.avail / MIB, 1)

    def processes(self, size: int = 1 << 20) -> list[dict]:
        """Every process: pid, parent pid, image name, creation time and working set. Read
        with NtQuerySystemInformation(SystemProcessInformation), at its x64 offsets. The buffer
        grows until the list fits."""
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
        while True:
            # Each field is read whole; one byte fewer changes no value below 2**24.
            nxt = int.from_bytes(raw[off:off + 4], "little")  # nomut: Number
            length = int.from_bytes(raw[off + 56:off + 58], "little")
            ptr = int.from_bytes(raw[off + 64:off + 72], "little")
            name = raw[ptr - base:ptr - base + length].decode("utf-16-le") if ptr else "System Idle Process"
            out.append({
                "pid": int.from_bytes(raw[off + 80:off + 88], "little"),  # nomut: Number
                "ppid": int.from_bytes(raw[off + 88:off + 96], "little"),  # nomut: Number
                "name": name,
                "created": int.from_bytes(raw[off + 32:off + 40], "little"),
                "working_set": int.from_bytes(raw[off + 144:off + 152], "little"),  # nomut: Number
            })
            if nxt == 0:
                break
            off += nxt
        return out

    def engine_items(self) -> list[tuple[str, float]]:
        """Every GPU engine counter instance and its value since the last call."""
        ctypes, w = self.ctypes, self.wintypes
        if self.query is None or self.pdh.PdhCollectQueryData(self.query):
            return []

        class Item(ctypes.Structure):
            _fields_ = [("name", w.LPWSTR), ("status", w.DWORD), ("value", ctypes.c_double)]

        # The first call sets both, so their start values are never read.
        size, count = w.DWORD(0), w.DWORD(0)  # nomut: Number
        fmt = 0x200  # PDH_FMT_DOUBLE
        self.pdh.PdhGetFormattedCounterArrayW(self.counter, fmt, ctypes.byref(size), ctypes.byref(count), None)
        if not size.value:
            # Reached only when Windows lists no GPU engine counter at all.
            return []  # nomut: Return
        buf = ctypes.create_string_buffer(size.value)
        if self.pdh.PdhGetFormattedCounterArrayW(self.counter, fmt, ctypes.byref(size), ctypes.byref(count), buf):
            return []
        items = ctypes.cast(buf, ctypes.POINTER(Item))
        # PDH_CSTATUS_VALID_DATA and PDH_CSTATUS_NEW_DATA
        # A counter's first reading can be NEW_DATA rather than VALID_DATA; both are kept.
        return [(items[i].name, items[i].value) for i in range(count.value) if items[i].status in (0, 1)]  # nomut: Number

    def _gpu(self) -> tuple[float | None, ...]:
        try:
            done = subprocess.run(self.nvidia, capture_output=True, text=True, timeout=10)
        except (OSError, subprocess.TimeoutExpired):
            return None, None, None, None
        return parse_nvidia(done.stdout) if done.returncode == 0 else (None, None, None, None)

    def _ps(self) -> list[dict] | None:
        try:
            return ollama_json(f"{self.ollama}/api/ps")["models"]
        except (OSError, ValueError, KeyError):
            return None

    def sample(self) -> Sample:
        now = self._times()
        cpu = cpu_pct(self.times, now)
        self.times = now
        procs = self.processes()
        util, used, total, temp = self._gpu()
        ollama_vram, others_vram, free, on_gpu = gpu_view(used, total, self._ps(), self.model)
        pids = {p["pid"] for p in procs if p["name"].lower() in OLLAMA_NAMES}
        # The time is for the log only.
        return Sample(t=round(time.time(), 3), cpu_pct=cpu, ram_avail_mb=self._ram_avail_mb(),  # nomut: Number
                      gpu_util_pct=util, gpu_mem_mb=used, gpu_temp_c=temp, ollama_vram_mb=ollama_vram,
                      others_vram_mb=others_vram, others_gpu_util_pct=others_gpu_util(self.engine_items(), pids),
                      vram_free_mb=free, model_on_gpu=on_gpu,
                      wsl_mb=memory_of(procs, VM_NAMES), ollama_mb=memory_of(procs, OLLAMA_NAMES))

    def _open(self, pid: int) -> int:
        # PROCESS_SET_INFORMATION | PROCESS_QUERY_LIMITED_INFORMATION
        handle = self.k32.OpenProcess(0x0200 | 0x1000, False, pid)
        if not handle:
            err = self.ctypes.get_last_error()
            raise OSError(err, "access denied" if err == 5 else f"OpenProcess failed ({err})")
        return handle

    def get_priority(self, pid: int) -> int:
        handle = self._open(pid)
        try:
            cls = self.k32.GetPriorityClass(handle)
            if not cls:
                raise OSError(self.ctypes.get_last_error(), "GetPriorityClass failed")
            return cls
        finally:
            self.k32.CloseHandle(handle)

    def set_priority(self, pid: int, cls: int) -> None:
        handle = self._open(pid)
        try:
            if not self.k32.SetPriorityClass(handle, cls):
                raise OSError(self.ctypes.get_last_error(), "SetPriorityClass failed")
        finally:
            self.k32.CloseHandle(handle)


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
         sizing=need_from_ollama, say=print, sleep=time.sleep) -> int:  # noqa: ANN001
    """The command. The tests give a fake machine, a fake start for the command and a fake
    sizing; the real ones read Windows and Ollama."""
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
    priorities.load()
    if ns.restore:
        priorities.restore()
        for name in (GUARD_HOLD, GUARD_STOP):
            (ns.control / name).unlink(missing_ok=True)
        return 0
    if priorities.lowered:
        print("refused: a guard left priorities lowered; run --restore first", file=sys.stderr)
        return 2
    child = start(command)
    guard = Guard(th, ns.control, ns.log, machine, priorities, child, sleep=sleep, say=say)
    priorities.note = guard.log
    return guard.run()


if __name__ == "__main__":  # pragma: no mutate
    sys.exit(main(sys.argv[1:]))  # pragma: no mutate
