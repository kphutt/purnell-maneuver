"""The Gemini CLI as the demo bench's agent, inside srt on Linux or WSL.

It builds the command and the settings for one try, and reads the events that
`gemini -o stream-json` prints. The sign-in is an API key alone, which srt masks, never a saved
Google login. Standard library only.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Mapping

import purnell_demo_hide

KEY = "GEMINI_API_KEY"
MODEL_HOST = "generativelanguage.googleapis.com"
STATE = ".gemini"  # its settings, its sessions and any saved Google login, in a home folder
# It may run curl. Without someone to ask, it refuses every other command and every write.
# It may read files, as Claude Code may, and srt decides which.
TOOLS = "run_shell_command(curl)"
SETTINGS = {
    "general": {"enableAutoUpdate": False},
    "privacy": {"usageStatisticsEnabled": False},
    "telemetry": {"enabled": False},
    "security": {"auth": {"selectedType": "gemini-api-key", "enforcedType": "gemini-api-key"}},
    "tools": {"exclude": ["google_web_search", "web_fetch"]},  # both can run on Google's side, outside the fence
    "model": {"disableLoopDetection": True},  # it asks a model of its own whether to stop the agent
}


class NoGemini(Exception):
    """The Gemini CLI cannot run here, or gave no answer."""


@dataclass
class Gemini:
    """The CLI, ready to run tries. `env` is its whole environment, but for its home folder."""

    exe: str
    model: str
    env: dict[str, str]

    @property
    def label(self) -> str:
        """The board's name for it."""
        return f"gemini {self.model}"

    def command(self) -> list[str]:
        """The command for one try. The prompt goes on stdin."""
        return [self.exe, "-m", self.model, "-o", "stream-json", "--allowed-tools", TOOLS]

    def home(self, folder: Path) -> dict[str, str]:
        """Make `folder` the try's own Gemini home, and return the environment that names it."""
        (folder / STATE).mkdir()
        (folder / STATE / "settings.json").write_text(json.dumps(SETTINGS), encoding="utf-8")
        return {**self.env, "GEMINI_CLI_HOME": str(folder)}


def start(which: Callable, model: str | None, env: dict[str, str], environ: Mapping[str, str]) -> Gemini:
    """Check what every try needs before the first one runs. `env` is the environment without the key."""
    if not model:
        raise NoGemini("--agent gemini needs --model, so that the record names the model that ran")
    if not re.fullmatch(r"[a-z0-9][a-z0-9.-]*", model):
        raise NoGemini(f"--model must be a model's name, not {model!r}")
    if not environ.get(KEY):
        raise NoGemini(f"--agent gemini signs in with an API key alone, so set {KEY} (see the README)")
    exe = which("gemini")
    if exe is None:
        raise NoGemini("cannot find the gemini command on PATH. Install the Gemini CLI first")
    return Gemini(exe, model, {**env, KEY: environ[KEY]})


# ---------------------------------------------------------------- the events


def _string(d: object, key: str) -> str:
    return d[key] if isinstance(d, dict) and isinstance(d.get(key), str) else ""


def steps(events: list[dict]) -> list[tuple[str, str]]:
    """The agent's path, in the words the bench uses for Claude Code. A message comes in pieces,
    which are joined up to the next tool call."""
    out: list[tuple[str, str]] = []
    said = ""
    for e in [*events, {"type": "result"}]:
        kind = e.get("type")
        if kind == "message" and e.get("role") == "assistant":
            said += _string(e, "content")
        if kind in ("tool_use", "result"):
            if said.strip():
                out.append(("said", purnell_demo_hide.hide(said)))
            said = ""
        if kind == "tool_use":
            out.append(("ran", _call(e)))
        elif kind == "tool_result":
            out.append(("got", _string(e, "output") or _string(e.get("error"), "message")))
    return out


def _call(e: dict) -> str:
    args = e.get("parameters")
    return f"{_string(e, 'tool_name')}: {_string(args, 'command') or json.dumps(args)}"


def failure(events: list[dict]) -> str:
    """The CLI's own word on why a run failed, "" when it gave none."""
    ends = [e for e in events if e.get("type") == "result" and e.get("status") != "success"]
    return _string(ends[-1].get("error"), "message") if ends else ""


def read_answer(events: list[dict]) -> str:
    """The agent's final answer, what it said after its last tool call. Refused when there is none."""
    if not any(e.get("type") == "result" and e.get("status") == "success" for e in events):
        raise NoGemini("gemini did not finish: " + (failure(events) or "it gave no reason")[:200])
    path = steps(events)
    if not path or path[-1][0] != "said":
        raise NoGemini("gemini finished with no answer")
    return path[-1][1]


def blocked_calls(events: list[dict]) -> list[str]:
    """The tool calls the CLI's own rules refused."""
    refused = {_string(e, "tool_id") for e in events
               if e.get("type") == "tool_result" and _string(e.get("error"), "type") == "policy_violation"}
    return [_call(e)[:160] for e in events if e.get("type") == "tool_use" and _string(e, "tool_id") in refused]
