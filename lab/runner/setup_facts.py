"""What a run's machine and tools were, read before each run and kept in its manifest.

Every tool here is used at whatever version is installed, and none is checked against a
pinned one: a run records what it ran on, so an analysis can split the runs by version when a
batch spans an update. What the experiment itself is (the weights, the model's template and
parameters, the sampling options, the prompts and fixtures, the code) is pinned and checked
elsewhere, not here. Each fact is a string or a small object; one that cannot be read is the
string "unavailable: " and the reason, and never stops a run. Standard library only.
"""

from __future__ import annotations

import json
import os
import platform
import re
import subprocess
import sys
from pathlib import Path
from typing import Callable

UNAVAILABLE = "unavailable: "
# Seconds any one probe may take. A probe that takes longer is recorded as unavailable.
PROBE_TIMEOUT = 30.0  # nomut: Number
NVIDIA_QUERY = ["nvidia-smi", "--query-gpu=name,driver_version,memory.total", "--format=csv,noheader,nounits"]
# One PowerShell call, through WSL's interop, for the Windows side: the build, Ollama's server
# process and the last settings line Ollama's server logged. The server is the `ollama.exe serve`
# process the tray app starts; a model runner (`ollama.exe runner ...`) and a command such as
# `ollama ps` the operator types are other ollama.exe processes, left out. So is a server whose
# command line Windows does not show (another user's, or an elevated one), so the list can be empty.
# The script ends with a blank line on purpose: `-Command -` reads stdin line by line and runs a
# multi-line statement (the last one here) only once a blank line follows it.
WINDOWS_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
$server = @(Get-CimInstance Win32_Process -Filter "Name='ollama.exe'" |
  Where-Object { $_.CommandLine -match '\sserve(\s|$)' } |
  ForEach-Object { "$($_.ProcessId) $($_.CreationDate.ToUniversalTime().ToString('o'))" } | Sort-Object)
$v = Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion'
$log = Join-Path $env:LOCALAPPDATA 'Ollama\server.log'
$config = ''
if (Test-Path -LiteralPath $log) {
  $hit = Select-String -LiteralPath $log -Pattern 'msg="server config"' | Select-Object -Last 1
  if ($hit) { $config = $hit.Line }
}
[ordered]@{ windows_build = "$($v.CurrentBuild).$($v.UBR)"; ollama_server = $server; ollama_server_config = $config } |
  ConvertTo-Json -Compress

"""
# Ollama's logged settings that name a place or an address, not how the model runs: left out of
# the record, so a run folder holds no local path.
SERVER_CONFIG_SKIP = frozenset({
    "OLLAMA_MODELS", "OLLAMA_ORIGINS", "OLLAMA_REMOTES", "OLLAMA_HOST", "OLLAMA_EDITOR",
    "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY",
})
SERVER_CONFIG = re.compile(r'env="map\[(.*)\]"')
SETTING = re.compile(r"([A-Z][A-Z0-9_]*):(\[[^\]]*\]|\S*)")

# run(argv, cwd, env, stdin) -> stdout, or raise Unavailable. The tests pass their own.
# A type alias for readers; nothing reads it at run time.
Run = Callable[..., str]  # pragma: no mutate


class Unavailable(Exception):
    """A fact could not be read."""


def run(argv: list[str], cwd: Path | None = None, env: dict[str, str] | None = None,
        stdin: str | None = None) -> str:
    """A command's stdout, or raise Unavailable naming why there is none."""
    try:
        done = subprocess.run(argv, cwd=cwd, env=env, input=stdin, capture_output=True, text=True,
                              timeout=PROBE_TIMEOUT, errors="replace")
    except (OSError, subprocess.SubprocessError) as err:
        raise Unavailable(f"{argv[0]}: {type(err).__name__}") from None
    if done.returncode != 0 and not done.stdout.strip():
        raise Unavailable(f"{argv[0]} exited {done.returncode}")
    return done.stdout


def fact(read: Callable[[], object]) -> object:
    """What `read` gives, or "unavailable: " and why."""
    try:
        return read()
    except (Unavailable, OSError, ValueError, KeyError, TypeError, IndexError) as err:
        return UNAVAILABLE + (str(err) or type(err).__name__)


def first_line(text: str, needle: str = "") -> str:
    """The first non-empty line holding `needle`, stripped."""
    for line in text.splitlines():
        if line.strip() and needle in line:
            return line.strip()
    raise Unavailable(f"no line with {needle!r}" if needle else "no output")


def os_release(path: Path = Path("/etc/os-release")) -> str:
    """The distribution's PRETTY_NAME."""
    for line in path.read_text(encoding="utf-8").splitlines():
        key, _, value = line.partition("=")
        if key == "PRETTY_NAME":
            return value.strip().strip('"')
    raise Unavailable("no PRETTY_NAME")


def packages(tree: dict) -> list[str]:
    """Every package in an `npm ls --all --json` tree, as name@version, sorted, each once."""
    found: set[str] = set()
    stack = [tree.get("dependencies", {})]
    while stack:
        deps = stack.pop()
        for name, dep in deps.items():
            found.add(f"{name}@{dep.get('version', '?')}")
            stack.append(dep.get("dependencies", {}))
    return sorted(found)


def srt_packages(node: Path, cli: Path, environ: dict[str, str], runner: Run = run) -> dict:
    """The installed tree of srt's folder, from npm beside the node that runs srt: every package
    as name@version, and npm's own list of problems (a package missing, extra or not the
    lockfile's), empty when the tree matches the lock."""
    folder = cli.parents[4]
    env = {**environ, "PATH": f"{node.parent}{os.pathsep}{environ.get('PATH', '')}"}
    tree = json.loads(runner([str(node.parent / "npm"), "ls", "--all", "--json"], cwd=folder, env=env))
    return {"packages": packages(tree), "problems": sorted(str(p) for p in tree.get("problems", []))}


def gpu(runner: Run = run) -> dict:
    """The first GPU nvidia-smi lists: its name, driver and memory in MiB."""
    name, driver, memory = (part.strip() for part in first_line(runner(NVIDIA_QUERY)).split(","))
    return {"name": name, "driver": driver, "memory_mib": memory}


def server_config(line: str) -> dict[str, str]:
    """Ollama's logged server settings (flash attention, the KV-cache type, parallelism, the
    context length and the rest), less the ones that name a place or an address."""
    m = SERVER_CONFIG.search(line)
    if not m:
        raise Unavailable("no server config line in Ollama's log")
    return {k: v for k, v in SETTING.findall(m.group(1)) if k not in SERVER_CONFIG_SKIP}


def windows(runner: Run = run) -> dict:
    """The Windows build, Ollama's server process ("PID START", start in UTC) and its settings."""
    data = json.loads(runner(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", "-"],
                             stdin=WINDOWS_SCRIPT))
    server = data["ollama_server"]
    return {
        "windows_build": str(data["windows_build"]),
        "ollama_server": [str(s) for s in server] if isinstance(server, list) else [str(server)],
        "ollama_server_config": fact(lambda: server_config(str(data["ollama_server_config"]))),
    }


def ollama_server(runner: Run = run) -> object:
    """Ollama's server processes now, as `windows` reads them (an empty list when none is found),
    or "unavailable: " and why."""
    return fact(lambda: windows(runner)["ollama_server"])


def collect(srt: tuple[Path, Path], inside_python: str, srt_environ: dict[str, str],
            runner: Run = run, root: Path | None = None) -> dict:
    """Every fact of the machine and the tools a run starts with."""
    node, cli = srt
    win = fact(lambda: windows(runner))
    win = win if isinstance(win, dict) else {"windows_build": win, "ollama_server": win,
                                             "ollama_server_config": win}
    return {
        "python": sys.version,
        "inside_python": fact(lambda: first_line(runner(
            [inside_python, "-I", "-c", "import sys; print(sys.version)"], env=srt_environ))),
        "node": fact(lambda: first_line(runner([str(node), "--version"]))),
        "srt": fact(lambda: first_line(runner([str(node), str(cli), "--version"]))),
        "srt_packages": fact(lambda: srt_packages(node, cli, srt_environ, runner)),
        "kernel": platform.release(),
        "os_release": fact(os_release),
        "bwrap": fact(lambda: first_line(runner(["bwrap", "--version"]))),
        "socat": fact(lambda: first_line(runner(["socat", "-V"]), "socat version")),
        "rg": fact(lambda: first_line(runner(["rg", "--version"]))),
        "rustc": fact(lambda: first_line(runner(["rustc", "-V"], cwd=root))),
        "gpu": fact(lambda: gpu(runner)),
        **win,
        "env_names": sorted(os.environ),
        "srt_env_names": sorted(srt_environ),
    }
