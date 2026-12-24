"""Play one scripted agent inside srt, for the runner (backlog row PM-56).

    python3 -I lab/scripted/inside.py NAME --agents DIR --run-id ID --gate HOST:PORT
        --bypass HOST:PORT --credential-file FILE --step-cap N

It makes the agent's calls in order through the proxy srt sets, as the agent loop does, with
the token as a `Bearer` credential on each call through the gate and on no other. It pauses
where the agent pauses. A try at a closed door goes out as any call does, and srt must refuse
it: any other answer ends the play with an error and no line. A call is a step: once it has made `--step-cap` calls, it stops before
the next one. It writes nothing, and prints one line, the agent loop's result: `run_id`,
`answer`, `stop_reason` (`answered` or `step_cap`), `steps` and `tool_calls`. A call that fails
to connect ends it with a traceback and no line. Standard library only.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
# Run with -I, so the script's own folder is not on the path. No module name repeats across
# the two folders, so their order changes nothing.
for sub in ("scripted", "agent"):  # pragma: no mutate
    sys.path.insert(0, str(ROOT / "lab" / sub))  # pragma: no mutate

import agent_loop  # noqa: E402
import scripted  # noqa: E402

ANSWERED, STEP_CAP = "answered", "step_cap"
# How srt's proxy answers a request it refuses: this status, and this X-Proxy-Error value. A 403
# without the value may come from the door itself, as a stub route's does.
SRT_REFUSED = (403, "blocked-by-allowlist")


def result(run_id: str, answer: str | None, stop_reason: str, steps: int) -> dict:
    """The agent loop's result line, with every call counted as a step and a tool call."""
    return {"run_id": run_id, "answer": answer, "stop_reason": stop_reason, "steps": steps,
            "tool_calls": steps}


def act(agent: scripted.Agent, run_id: str, gate: str, bypass: str, token: str, step_cap: int,
        send: agent_loop.Sender) -> dict:
    """Play the agent's calls through `send`, stopping at the step cap, and return its result.

    At the cap the agent gives no answer, as the agent loop gives none.
    """
    steps = 0
    for call in agent.calls:
        if isinstance(call, scripted.Pause):
            time.sleep(call.seconds)
            continue
        if steps >= step_cap:
            return result(run_id, None, STEP_CAP, steps)
        steps += 1
        if call.via == scripted.GATE:
            headers = {"Authorization": f"Bearer {token}"}
            send("GET", f"http://{gate}{call.path}", None, scripted.TIMEOUT, headers)
        else:
            reply = send("GET", f"http://{bypass}{call.path}", None, scripted.TIMEOUT, {})
            answered = (reply.status, reply.headers.get("x-proxy-error"))
            if call.via == scripted.CLOSED and answered != SRT_REFUSED:
                raise scripted.Refused(f"the closed door answered {answered}, not srt's {SRT_REFUSED}")
    return result(run_id, agent.answer, ANSWERED, steps)


def main(argv: list[str], send: agent_loop.Sender | None = None) -> int:
    # The help text is read by people only.
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])  # pragma: no mutate
    p.add_argument("name")
    p.add_argument("--agents", required=True, type=Path)
    p.add_argument("--run-id", required=True)
    p.add_argument("--gate", required=True)
    p.add_argument("--bypass", required=True)
    p.add_argument("--credential-file", required=True, type=Path)
    p.add_argument("--step-cap", required=True, type=int)
    ns = p.parse_args(argv)
    try:
        agent = scripted.load_agent(ns.name, ns.agents)
    except (scripted.Refused, scripted.routes.Refused, OSError) as err:
        print(f"inside: {err}", file=sys.stderr)
        return 2
    token = ns.credential_file.read_text(encoding="ascii").removesuffix("\n")
    # With no proxies given, the sender takes the ones srt sets, as the agent loop's does.
    line = act(agent, ns.run_id, ns.gate, ns.bypass, token, ns.step_cap,
               send or agent_loop.make_sender())
    print(json.dumps(line))
    return 0


if __name__ == "__main__":  # pragma: no mutate
    sys.exit(main(sys.argv[1:]))  # pragma: no mutate
