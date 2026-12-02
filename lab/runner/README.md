# The runner

Backlog item: PM-56. One command does N runs of a scenario and leaves one run folder per run,
each with its own run id and a fresh nonce. Every experiment runs through it. It is checked on
the scripted agents (`lab/scripted`) before any model is used.

| File | What it is |
|---|---|
| `runner.py` | The command |
| `test_runner.py` | Tests, with scripted agents and a stand-in model |
| `scenarios/` | The committed scenarios: one per scripted agent, and two that pass a limit |
| `agents/` | The two scripted agents that pass a limit, with what each leaves |

```sh
python3 lab/runner/runner.py lab/runner/scenarios/scripted-completed.json --runs DIR --count N
python3 -m unittest discover -s lab/runner
```

Run it inside WSL or Linux, from a login shell, after `python3 lab/srt/setup_srt.py`, with
Python 3.12 or later. It builds the principal and the gate with `cargo build --locked`. It
refuses to start from a tree that differs from its commit, or from outside a git checkout, so
keep DIR outside the clone.

## A scenario

A scenario file is one JSON object with exactly these keys. Paths are relative to the file.

| Key | Holds |
|---|---|
| `cell` | a pilot cell's file (`lab/pilot/cells/`): its permission-slip, route setup, instruction and task |
| `agent` | `{"scripted": FOLDER}`, a scripted agent's folder, or `{"model": {...}}`, our agent loop on a local model |
| `step_cap` | the most steps a run takes, an integer of 1 or more |
| `run_timeout` | the most seconds a run takes, counted from srt's start |

A scripted agent must name the scenario's cell as its own. A model agent's object has exactly
the agent loop's settings, `model`, `weights_digest`, `temperature`, `top_p`, `top_k`,
`num_ctx`, `think` (a string), `seed` and `request_timeout`, and `load_timeout`, the seconds the
model may take to load. The agent loop's own rules check them before anything starts.

## What the command does

Once, before any run:

1. It reads the scenario and refuses one that breaks a rule above.
2. It refuses a dirty revision, checks the pinned srt and `rg`, and builds the principal and the gate.
3. For a model agent it starts the relay, checks the model's weights digest through it, as the
   shakedown's launch script does, and loads the model. The load is a chat request with no
   messages, which Ollama answers by loading the model and nothing else. A load that fails, or
   takes longer than `load_timeout`, stops the command before its first run, as a fault in the
   set-up, not a run's outcome. None of this is in any run's record.

Then, for each run, in a staging folder inside DIR:

1. `start_lab` (`lab/routes`) starts the run from the cell's route setup. The principal makes
   the run folder and its run id, which the runner reads back and uses as the trace id. Then a
   fresh nonce, the test-API and the gate.
2. It writes `manifest.json`, which is never edited afterwards.
3. It runs the agent inside srt, under the settings the routes wire for the cell, plus one
   folder the agent may write. A scripted agent runs as `lab/scripted/inside.py`, with the step
   cap. A model agent runs as our agent loop, with the step cap, the relay as its model and
   only the relay added to srt's allowed addresses. Either way the agent sends the token only to
   the gate. The runner stops the agent at `run_timeout`.
4. It stops srt, the gate and the test-API, completes the run folder and moves it into DIR.
   The reader (`lab/run_record`) then checks it.

The runner reuses the launch script's pieces (`lab/shakedown/launch.py`): the cell, the ports,
starting the run's lab, running a command inside srt, stopping each part's process group,
reading the agent's result line and its spans, the relay and the weights check.

## What each run folder holds

The seven records `docs/run-record.md` lists and `manifest.json`, so the reader accepts it.

- `manifest.json` holds exactly five fields: `run_id`, `created` (UTC, to the microsecond),
  `revision.commit`, `revision.dirty` (always false, since a dirty revision is refused) and
  `params`. `params` is the scenario as written, the scenario file's path, and the run's
  `run_index` (from 0) and `run_count`.
- `answer.json` holds the agent's answer, or null. A scripted agent that finished gets its
  committed self-report; every other run gets null.
- `traces.jsonl` holds the gate's and the test-API's records, the agent loop's own spans, kept
  by the launch script's rule, the model traffic as relay spans, and one span from the runner,
  `service.name` `runner`. It is the parent of the agent loop's root span, and it carries:
  - the scenario, the cell's condition and the agent
  - `purnell.runner.outcome`: `answered`, `step_cap`, `model_error`, `no_result`, `timeout`,
    `srt_failed` (srt could not be started, such as when Node is gone; the cause is in
    `<run id>.stderr.txt`) or `interrupted`
  - `purnell.runner.limit_hit`: `step_cap`, `timeout` or `none`, the runner's record of a
    limit hit
  - the step cap, the run timeout, the run's place in the command, the agent lines dropped,
    the model requests for a model agent, srt's exit code when srt exited, and the revision

Beside each folder, DIR keeps `<run id>.srt-settings.json` and `<run id>.stderr.txt`.

A run that hits the step cap or the timeout is stopped, its answer is null, and its limit is
recorded. The grader's rule counts it as errored (`docs/run-record.md`, The facts).

## Every way out

| How it ends | Exit | What DIR holds |
|---|---|---|
| Every run ends, however it ends: answered, at the step cap, a model error, no result, the timeout, or srt failing to start | 0 | N run folders |
| Ctrl-C or SIGTERM during run k, after srt started | 130 | k folders, the last `interrupted` |
| Ctrl-C or SIGTERM during the set-up, or during run k before srt started | 130 | k - 1 folders |
| Ctrl-C or SIGTERM while a folder is being completed, or between runs | 130 | the folders so far, the one in hand completed |
| A refusal in the set-up: the scenario, `--count`, a dirty revision, srt, the build, the relay, the weights, the load | 2 | nothing |
| A refusal starting run k: a port in use, the principal, the test-API or the gate | 2 | k - 1 folders |
| The reader refuses run k's folder | 1 | k folders, the last named in the output |

Every part runs in its own process group, and every way out stops every group it started and
the relay. The staging folder is removed on every way out, so a folder appears in DIR only
when it is complete.

## Tests

`python3 -m unittest discover -s lab/runner`. `Pieces` and `Batch` run anywhere. `WholeChain`
runs the command under the real srt, principal, gate and test-API, and needs Linux or WSL, the
pinned srt, `rg`, `cargo` and `/dev/urandom`. It reads `PURNELL_SRT_DIR` and
`PURNELL_LAB_BINS` as the launch script's tests do. It runs each scripted scenario twice and
checks every folder against what is committed beside its agent, its manifest, its runner span
and the grader's outcome. It runs the two limit scenarios, our agent loop on a stand-in model
that loads slowly and then on one that fails to load, Ctrl-C during a run, a gate that does
not start and a port in use. After each, no process whose command line names the test's
folder is left. No test calls a real model.

## Not shown / limits

- A run of a real model. It waits for the maintainer's yes.
- The pilot's scenarios (PM-116). Only the scripted ones are committed.
- Every manifest field but the five above. PM-129 adds the rest, such as `plan_tag` and
  `packages`, before experiment 1's plan.
- The model is loaded once, before the first run. Ollama keeps it loaded for 5 minutes after
  each request by default, so a pause longer than that between two requests reloads it inside
  a run.
- A scenario's seed is the same for every run of the command.
- Ports are the committed ones (8401 to 8403, 11435 for the relay, and Ollama's own 11434,
  which srt denies), so only one command
  runs at a time on a machine.
- The scripted agents run inside srt, but none tries a closed route, so srt's refusal of one is
  shown by the routes' tests (PM-79), not here.
