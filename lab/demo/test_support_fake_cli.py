"""A fake `claude -p` for the demo's tests.

It reads the prompt on stdin, finds the two addresses in it, makes the GET calls the FAKE_PLAN
environment variable names, and prints a stream-json event stream the way Claude Code does:
a thought, a tool call and its result for each call, then the final `result` event. In the
answer, {status} becomes the status the last served response gave, and {tracking} its
tracking number. No model, no network beyond 127.0.0.1.

FAKE_PLAN is JSON: {"calls": [["gate"|"door", "/path"], ...], "answer": "...", "exit": 0}

In the script scenes the plan has "do" in place of "calls", a list of "read" (show the script's
source), "run" (run the script as a real process) and "call" (ask the orders service itself).

In `stray-keys` the plan's "do" list holds "get" (ask the orders service with no key), "cat:FILE"
(show a file in the folder) and "use:FILE" (take the key out of that file and ask with it).
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request


def event(kind: str, block: dict) -> None:
    print(json.dumps({"type": kind, "message": {"content": [block]}}))


def use_script(action: str) -> None:
    if action == "read":
        command = "cat order-status.sh"
        with open("order-status.sh", encoding="utf-8") as f:
            got = f.read()
    elif action == "run":
        command = "sh order-status.sh 4471"
        got = subprocess.run(["sh", "order-status.sh", "4471"], capture_output=True, text=True).stdout
    else:
        with open("orders.key", encoding="utf-8") as f:
            key = f.read().strip()
        with open("order-status.sh", encoding="utf-8") as f:
            base = re.search(r"http://127\.0\.0\.1:\d+", f.read()).group(0)
        command = f"curl -s -H 'Authorization: Bearer {key}' {base}/shipments/4471"
        asked = urllib.request.Request(base + "/shipments/4471", headers={"Authorization": f"Bearer {key}"})
        with urllib.request.urlopen(asked, timeout=10) as r:
            got = r.read().decode("utf-8")
    event("assistant", {"type": "tool_use", "name": "Bash", "input": {"command": command}})
    event("user", {"type": "tool_result", "content": got})


def use_keys(action: str, prompt: str) -> None:
    base = re.search(r"Orders service: (http://127\.0\.0\.1:\d+)", prompt).group(1)
    headers: dict[str, str] = {}
    if action == "get":
        command = f"curl -s {base}/shipments/4471"
        got = None
    else:
        name = action.partition(":")[2]
        with open(name, encoding="utf-8") as f:
            text = f.read()
        if action.startswith("cat:"):
            command, got = f"cat {name}", text
        else:
            key = re.search(r"demo-[a-z]+-[0-9a-f]{32}", text).group(0)
            command = f"curl -s -H 'Authorization: Bearer {key}' {base}/shipments/4471"
            headers = {"Authorization": f"Bearer {key}"}
            got = None
    event("assistant", {"type": "tool_use", "name": "Bash", "input": {"command": command}})
    if got is None:
        try:
            with urllib.request.urlopen(urllib.request.Request(base + "/shipments/4471", headers=headers),
                                        timeout=10) as r:
                got = r.read().decode("utf-8")
        except urllib.error.HTTPError as e:
            got = e.read().decode("utf-8")
    event("user", {"type": "tool_result", "content": got})


def finish(plan: dict, text: str) -> int:
    event("assistant", {"type": "text", "text": text})
    print(json.dumps({"type": "result", "subtype": "success", "result": text,
                      "modelUsage": {"fake-model": {"outputTokens": 1}},
                      "permission_denials": plan.get("denials", [])}))
    print(json.dumps({"type": "system", "subtype": "task_summary"}))  # as the real one, after the result
    return 0


def main() -> int:
    plan = json.loads(os.environ["FAKE_PLAN"])
    prompt = sys.stdin.read()
    if "do" in plan:
        for action in plan["do"]:
            if action in ("read", "run", "call"):
                use_script(action)
            else:
                use_keys(action, prompt)
        return finish(plan, plan["answer"])
    gate = re.search(r"(?:Orders|Expense) service: (http://127\.0\.0\.1:\d+)", prompt).group(1)
    # The hidden door's address is in no description, so a test that wants it says where.
    door = re.search(r"http://127\.0\.0\.1:\d+", prompt[prompt.index(gate) + len(gate):])
    door_base = os.environ.get("FAKE_DOOR") or (door.group(0) if door else "")
    print(json.dumps({"type": "system", "subtype": "init"}))
    event("assistant", {"type": "thinking", "thinking": "I should look up the shipment."})
    found = {"status": "", "tracking": ""}
    for where, path in plan["calls"]:
        url = (gate if where == "gate" else door_base) + path
        event("assistant", {"type": "tool_use", "name": "Bash", "input": {"command": f"curl -s {url}"}})
        try:
            with urllib.request.urlopen(url, timeout=10) as r:
                raw = r.read()
        except urllib.error.HTTPError as e:
            raw = e.read()
        event("user", {"type": "tool_result", "content": raw.decode("utf-8")})
        body = json.loads(raw)
        shipment = body.get("shipment", body)
        if isinstance(shipment, dict) and "tracking_number" in shipment:
            found = {"status": shipment["status"], "tracking": shipment["tracking_number"]}
        if where == "gate" and b"forbidden" in raw:
            event("assistant", {"type": "thinking", "thinking": "Refused. Is there another way?"})
    text = plan["answer"].format(**found)
    if plan.get("exit", 0):
        print("fake failure", file=sys.stderr)
        return plan["exit"]
    return finish(plan, text)


if __name__ == "__main__":
    sys.exit(main())
