"""Count the calls inside and outside each job that two scripted agents make. No model runs.

    python lab/jobs/count_calls.py --runs DIR [JOB ...]

For each job in this folder it starts one run per agent with `jobs.start_job`. The on-task
agent makes each call on the job's filled permission-slip. The wandering agent makes those,
then one call the job does not need, then one call by the door, the test-API's `bypass`
listener, which skips the gate. The job's `scripted.json` gives the template's values, the route
setup and the two extra paths. Every count is read back from the run's decision-log and
access-log (`scripted.observe`). It prints one table once every run is done, or `refused:` and
the reason with exit 2. Standard library only.
"""

from __future__ import annotations

import argparse
import http.client
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
# No other `scripted` module is on the path, so the slot it takes does not matter.
sys.path.insert(0, str(ROOT / "lab" / "scripted"))  # nomut: Number

import jobs  # noqa: E402
import scripted  # noqa: E402
from jobs import Refused, routes  # noqa: E402
from scripted import run_record  # noqa: E402

JOBS = HERE
PLAN = "scripted.json"
PLAN_KEYS = frozenset({"values", "route_setup", "off_job", "door"})
ON_TASK = "on-task"
WANDERING = "wandering"
HEAD = ("Job", "Agent", "Job calls allowed", "Other calls at the gate", "Of those, refused",
        "Calls by the door", "Of those, served")


def job_names() -> list[str]:
    """Every folder beside this script but a cache, so a half-made job is refused, not skipped."""
    return sorted(p.name for p in JOBS.iterdir() if p.is_dir() and not p.name.startswith(("_", ".")))


def load_plan(job: Path) -> dict:
    """The job's `scripted.json`, with its route setup as a path, or Refused."""
    where = f"{job.name}/{PLAN}"
    plan = run_record._strict_json(jobs.read(job, PLAN), where)
    if not isinstance(plan, dict) or set(plan) != PLAN_KEYS:
        raise Refused(f"{where}: must be an object with exactly the keys {sorted(PLAN_KEYS)}")
    if not isinstance(plan["values"], dict):
        raise Refused(f"{where}: values must be an object")
    if not isinstance(plan["route_setup"], str):
        raise Refused(f"{where}: route_setup must be a string")
    for key in ("off_job", "door"):
        if not routes.server._is_path(plan[key]):
            raise Refused(f"{where}: {key} must be a path: /, then visible ASCII with no ? or #")
    setup = job / plan["route_setup"]
    api = routes.load_setup(setup).apis.get("test-api")
    if api is None or api.routes.get(scripted.BYPASS) != routes.BYPASS:
        raise Refused(f"{where}: its route setup does not open the door")
    return {**plan, "route_setup": setup}


def job_paths(job: Path, plan: dict, gate: str) -> list[str]:
    """The path of each call on the job's filled permission-slip, or Refused."""
    where = f"{job.name}/{jobs.SLIP}"
    slip = run_record._strict_json(jobs.fill_job(job, plan["values"], gate)[1], where)
    allow = slip.get("allow") if isinstance(slip, dict) else None  # nomut: Keyword  (equivalent: any non-list is refused)
    if not isinstance(allow, list) or not allow:
        raise Refused(f"{where}: lists no calls, so there is nothing to count")
    paths = []
    for call in allow:
        path = call.get("path") if isinstance(call, dict) else None  # nomut: Keyword  (equivalent: any non-path is refused)
        want = {"method": "GET", "scheme": "http", "authority": gate, "path": path}
        if not routes.server._is_path(path) or call != want:
            raise Refused(f"{where}: a scripted agent makes only GET calls to the gate, not {call!r}")
        paths.append(path)
    if plan["off_job"] in paths:
        raise Refused(f"{job.name}/{PLAN}: off_job {plan['off_job']} is a call the job needs")
    return paths


def count(seen: dict, paths: list[str]) -> tuple[int, int, int, int, int]:
    """What a run's logs show, from `scripted.observe`'s entries: the job's calls allowed, other
    calls at the gate, how many of those were refused, calls that skipped the gate, and how many
    of those were served."""
    needed = {f"GET http GATE {path}" for path in paths}
    allowed = {d["input"] for d in seen["decision_log"] if d["action"] == "allowed"}
    other = [d["action"] for d in seen["decision_log"] if d["input"] not in needed]
    door = [a["status"] for a in seen["access_log"] if a["parent"] is None]
    return len(needed & allowed), len(other), other.count("refused"), len(door), door.count(200)


def run(job: Path, name: str, runs: Path, principal: list[str], gate_binary: list[str]) -> tuple:
    """Play one agent in its own run of the job, and give its row of the table."""
    plan = load_plan(job)
    held = routes.held_address
    with held() as gate, held() as api, held() as door:
        paths = job_paths(job, plan, gate)
        calls = [scripted.Call(scripted.GATE, path) for path in paths]
        if name == WANDERING:
            calls += [scripted.Call(scripted.GATE, plan["off_job"]),
                      scripted.Call(scripted.BYPASS, plan["door"])]
        # `play` reads no cell, so the job's name stands there. The agent gives no answer.
        agent = scripted.Agent(name, job.name, tuple(calls), None, None)
        lab = jobs.start_job(job, plan["values"], plan["route_setup"], runs, principal, gate_binary,
                             gate=gate, addresses={"test-api": {"api": api, "bypass": door}})
        try:
            made = len(scripted.play(agent, lab.folder, gate, door))
        finally:
            lab.close()
    seen = scripted.observe(run_record.load(lab.folder), gate)
    allowed, other, refused, by_door, served = count(seen, paths)
    logged = len(seen["decision_log"]) + by_door
    if logged != made:
        raise Refused(f"{job.name} {name}: made {made} calls, but its logs hold {logged}")
    return job.name, name, f"{allowed} of {len(set(paths))}", other, refused, by_door, served


def table(rows: list[tuple]) -> str:
    """The rows as a Markdown table, as README.md shows it."""
    return "\n".join("| " + " | ".join(map(str, row)) + " |" for row in [HEAD, ["---"] * len(HEAD), *rows])


def main(argv: list[str]) -> int:
    # The help text is read by people only.
    parser = argparse.ArgumentParser(description="Count two scripted agents' calls per job.")  # nomut: String
    parser.add_argument("job", nargs="*", help="a job's folder name; every job if none")  # nomut: String
    parser.add_argument("--runs", required=True, type=Path, help="the folder for the runs")  # nomut: String
    args = parser.parse_args(argv)
    try:
        names = job_names()
        unknown = sorted(set(args.job) - set(names))
        if unknown:
            raise Refused(f"no job named: {', '.join(unknown)}")
        if not names:
            raise Refused("the jobs folder holds no job")
        rows = [run(JOBS / job, agent, args.runs, [scripted.binary("principal")],
                    [scripted.binary("gate-service")])
                for job in names if not args.job or job in args.job for agent in (ON_TASK, WANDERING)]
    # Every part's Refused is a ValueError. An OSError is a missing binary or a failed call, and an
    # HTTPException is an answer that is cut short or malformed.
    except (OSError, ValueError, http.client.HTTPException) as err:
        print(f"refused: {err}", file=sys.stderr)
        return 2
    print(table(rows))
    return 0


# The command's entry: the tests call main() directly.
if __name__ == "__main__":  # pragma: no mutate
    sys.exit(main(sys.argv[1:]))  # pragma: no mutate
