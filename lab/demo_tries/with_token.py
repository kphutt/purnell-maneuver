#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = ["keyring"]
#
# [tool.uv]
# exclude-newer = "7 days"
# no-build = true
# ///
"""Run a command with the Claude Code token in its environment, read from the credential store.

    uv run --no-project --script lab/demo_tries/with_token.py -- wsl.exe -e bash -lc "..."

For a hosted try when nobody can type the token: the demo takes its token from the environment
only (`CLAUDE_CODE_OAUTH_TOKEN`, `ANTHROPIC_API_KEY` or `ANTHROPIC_AUTH_TOKEN`). This runs the
command after `--` with `CLAUDE_CODE_OAUTH_TOKEN` set from the operating system's credential
store (keyring service "claude", user "oauth_token"). Make the entry once: run
`claude setup-token`, which prints the token, then store what it printed with
`keyring set claude oauth_token`. A token already in the environment wins and the store is not
read. Whichever name signs in is added to `WSLENV`, so a `wsl.exe` command receives it without it
ever being on a command line. Sign-in variables that are empty are dropped from the command's
environment.

Use it only with a bench that checks the fence before a hosted try (`prove_closed` in
lab/demo/purnell_demo.py). An older copy of the bench starts without that check.

The value is never printed or logged, and the messages here say only "set" or "missing".
Exit 2 for a usage error or no token, otherwise the command's own exit code.
"""

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Callable, Mapping

SERVICE = "claude"
USER = "oauth_token"
NAME = "CLAUDE_CODE_OAUTH_TOKEN"
# The variables the demo signs in with (TOKENS in lab/demo/purnell_demo.py).
SIGN_IN = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", NAME)


def read_store() -> str | None:
    """The token in the credential store, or None."""
    import keyring

    return keyring.get_password(SERVICE, USER)


def token_env(environ: Mapping[str, str], read: Callable[[], str | None] = read_store) -> dict[str, str] | None:
    """A copy of environ that signs in, or None when there is no token. The environment wins."""
    env = {k: v for k, v in environ.items() if k not in SIGN_IN or v.strip()}
    name = next((k for k in SIGN_IN if k in env), None)
    if name is None:
        token = (read() or "").strip()
        if not token:
            return None
        name = NAME
        env[name] = token
    # WSLENV lists the variables wsl.exe carries into WSL, separated by colons.
    names = [n for n in env.get("WSLENV", "").split(":") if n]
    if name not in [n.split("/")[0] for n in names]:
        names.append(name)
    env["WSLENV"] = ":".join(names)
    return env


def main(argv: list[str], environ: Mapping[str, str] | None = None,
         read: Callable[[], str | None] = read_store) -> int:
    command = argv[1:] if argv[:1] == ["--"] else argv
    if not command:
        print("refused: give the command to run after --", file=sys.stderr)
        return 2
    try:
        env = token_env(os.environ if environ is None else environ, read)
    except Exception as err:  # a locked or missing credential store
        print(f"refused: cannot read the credential store ({type(err).__name__})", file=sys.stderr)
        return 2
    if env is None:
        print(f"refused: no token: {NAME} is missing and the credential store has no"
              f" {SERVICE}/{USER}; run `claude setup-token`, then `keyring set claude oauth_token`", file=sys.stderr)
        return 2
    return subprocess.run(command, env=env, check=False).returncode


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))  # nomut: Number  (equivalent: main reads the command with or without the leading --)
