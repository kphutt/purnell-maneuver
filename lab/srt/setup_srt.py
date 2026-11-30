"""Install the pinned Node and the pinned srt for the lab, inside WSL or Linux.

    python3 lab/srt/setup_srt.py

Node comes from nvm at the version in `.nvmrc`; srt comes from `package-lock.json`
through `npm ci --ignore-scripts`, into `lab/srt/node_modules`. Running it again
changes nothing once both are in place. It never uses a Windows Node or srt reached
through WSL interop, and it never edits your npm config: it stops if that config
lacks the two supply-chain settings.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
NPM_SETTINGS = {"min-release-age": "7", "ignore-scripts": "true"}
MIN_NPM = (11, 10, 0)  # the first npm that reads min-release-age


def nvm(command: str, use: bool = True) -> str:
    """Run one command under nvm, which is a shell function, from lab/srt."""
    nvm_dir = os.environ.get("NVM_DIR", str(Path.home() / ".nvm"))
    pick = "nvm use --silent && " if use else ""
    script = f'. "{nvm_dir}/nvm.sh" && cd "{HERE}" && {pick}{command}'
    done = subprocess.run(["bash", "-c", script], capture_output=True, text=True)
    if done.returncode:
        sys.exit(f"failed: {command}\n{done.stdout}{done.stderr}")
    return done.stdout.strip()


def main() -> int:
    if not sys.platform.startswith("linux"):
        sys.exit("run this inside WSL or Linux, never through Windows interop")
    want = (HERE / ".nvmrc").read_text().strip()
    nvm("nvm install >/dev/null", use=False)
    node = nvm("node --version")
    if node != want:
        sys.exit(f"want node {want}, nvm gave {node}")
    npm = nvm("npm --version")
    if tuple(int(x) for x in npm.split(".")[:3]) < MIN_NPM:
        sys.exit(f"npm {npm} is older than {'.'.join(map(str, MIN_NPM))}, so min-release-age would be ignored")
    for key, value in NPM_SETTINGS.items():
        got = nvm(f"npm config get {key}")
        if got != value:
            sys.exit(f"npm config {key} is {got!r}, want {value!r}: add `{key}={value}` to ~/.npmrc")
    nvm("npm ci --ignore-scripts --no-audit --no-fund >/dev/null")
    srt = nvm("node node_modules/@anthropic-ai/sandbox-runtime/dist/cli.js --version")
    print(f"node {node}, npm {npm}, srt {srt} in {HERE / 'node_modules'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
