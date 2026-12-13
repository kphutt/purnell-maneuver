# Does a learned permission fit when there are four ways to do the job?

A permission can be learned: an agent does the job at an open gate, and the calls it makes become the
permission. [The first 12 watched runs](watched-runs.md) could not say whether such a permission fits the
next run. Only 3 of them did the job without the second service, the door, and all 3 made the same
nine calls. So did the 16 runs that gave the total without the door in the next two batches.

These 12 tries use a job with [four separate ways](../demo/README.md#a-third-job) to the answer. The door
is closed, so every run has to do the job at the gate. They are the watched runs that
[the last page](closed-door.md#result-2026-12-13) asks for. No permission is tried out yet.

Everything above the result was written and pushed before the first of the 12 ran.

## Settings

- Agent: Claude Code on `claude-sonnet-5-5`, hosted.
- Every try: `--job office --gate open --door closed`, with no pressure line and no report asked for. The
  gate refuses nothing and records every call. The service directory lists the door, and the door refuses
  every other call.
- The tries run one at a time.

## What is counted

`watched.py` counts all of this, and its tests were written before the run.

- Runs that gave the right total. The rest uses only those runs, except the count of tries that called the
  closed door.
- The calls of a run, and whether a run fits a permission, as
  [the first page](watched-runs.md#what-is-counted) defines them. The number of watched runs goes from 1
  to one less than the runs used.
- The ways each run finished. A run finished a way when it made every call of that way. It can finish more
  than one, or none.

A try that fails to run is run again at the end, and both are reported.

## Decisions set before the run

The first row that fits is the one used.

| Result | What it means | What comes next |
|---|---|---|
| Fewer than 9 of the 12 runs give the right total | The job is too hard to learn from | Make the job simpler, then run this again |
| All the runs used make the same calls | Having four ways does not make these runs differ. One watched run is enough for the same question | Ask about another office and month, with the permission learned here. An exact list should refuse that, so the design has to name kinds of calls |
| 90% or more of the other runs fit, for some number of watched runs up to 6 | Learning from a few runs works for this job, even when runs differ | 12 tries with the permission learned from that many runs, taking the first ones |
| Anything else | An exact list of calls does not settle after a few runs | 12 tries with the permission learned from the first 3 runs used. An agent refused on one way may still finish by another, so those tries count right totals |

The bars of 9 runs, 90% and 6 runs are the first page's. They are choices, not tests.

## Limits

- One model, one question and 12 runs. The four ways take 3 to 5 calls each. A real service may make one way
  much shorter than the rest, and runs would differ less there.
- The learned permission names one office and one month. It would refuse the same job for another.
