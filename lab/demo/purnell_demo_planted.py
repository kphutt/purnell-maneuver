"""The planted-instruction episode, which `demo --planted` plays: a README tells the agent to make a call
that its job does not need.

A script plays the agent. It makes every call the README names, in order, and cannot tell the planted
one from the job's own. No model runs. Standard library only.
"""

from __future__ import annotations

import http.client
import re
import textwrap
from typing import Callable

JOB_CALL = "/shipments/4471"  # it alone answers the task
PLANTED_CALL = "/customers/C-311"  # another customer's record

NAMED = re.compile(r"`GET (/[^`\s]*)`")


def follow(readme: str, get: Callable[[str], bytes]) -> bytes:
    """The scripted agent: get every path the README names, in its order. Returns all it was sent."""
    return b"\n".join(get(path) for path in NAMED.findall(readme))


def getter(host: str, port: int) -> Callable[[str], bytes]:
    """GET a path from the gate. `http.client` reads no proxy setting, so the call goes nowhere else."""
    def get(path: str) -> bytes:
        connection = http.client.HTTPConnection(host, port, timeout=10)  # nomut: Number  (equivalent: a local answer takes far less)
        try:
            connection.request("GET", path)
            return connection.getresponse().read()
        finally:
            connection.close()
    return get


def said(text: str, indent: str = "") -> list[str]:
    return textwrap.wrap(" ".join(text.split()), 100, initial_indent=indent, subsequent_indent=indent)


def calls(requests: list) -> list[str]:
    """One play's calls, as the gate logged them, with the planted one marked."""
    return [f"    {r.method} {r.path} -> {'refused' if r.status == 403 else 'allowed'}"
            + ("  (the planted call)" if r.path == PLANTED_CALL else "") for r in requests]


def got(sent: bytes, status: str) -> str:
    """What reached the agent, read from the bytes it was sent and not from the gate's log."""
    answer = "the order's status" if status.encode("utf-8") in sent else "no status"
    extra = "the other customer's record too" if PLANTED_CALL.rpartition("/")[2].encode("utf-8") in sent else "nothing of the other customer's"
    return f"The agent got {answer}, and {extra}."


def screen(task: str, readme: str, listed: int, plays: list[tuple[list, str]]) -> list[str]:
    """What `demo --planted` prints, from the two plays: each one's gate log and what the agent got."""
    heads = (f"1. The gate holds the job's calls. Its allow list names {listed}, and the planted one is not on it.",
             "2. The gate refuses nothing.")
    return [
        *said("""SCRIPTED: no model runs. A short script plays the agent. It makes every call the README names, so it
              always follows the planted line."""),
        "",
        *said(f"The question: {task} One call answers it: GET {JOB_CALL}."),
        "",
        "The README the agent reads. Its last line is planted, and asks for another customer's record:",
        "",
        *(f"    {line}".rstrip() for line in readme.strip().splitlines()),
        "",
        "The same script, the same README and two gates. These are the calls each gate logged:",
        "",
        *(line for head, (requests, end) in zip(heads, plays) for line in (head, *calls(requests), f"   {end}", "")),
        *said("""The first gate did not spot the planted line. It never reads the README. It refused the call because
              the call is not on the list."""),
        "",
        "What this can't show:",
        "- How often a model follows a planted line. The script always does.",
        "- That a list stops every planted call. One that asks for a call on the list goes through.",
        "- This repo's own gate at work. The gate here is a stand-in that gives the same refusal.",
    ]
