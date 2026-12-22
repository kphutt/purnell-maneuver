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
python3 lab/runner/runner.py --plan lab/pilot/plan.json --start I --count N --runs DIR [--control DIR]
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
the agent loop's settings, `model`, `weights_digest`, `show_digest`, `temperature`, `top_p`,
`top_k`, `min_p`, `repeat_penalty`, `presence_penalty`, `num_predict`, `num_ctx`, `think` (a
string), `seed` and `request_timeout`, and `load_timeout`, the seconds the model may take to
load. The agent loop's own rules check them before anything starts. A scenario names no tool
version: Ollama and every other tool run at the version installed, and each run records the one
it ran on (below).

## A plan

A plan file (`--plan`) lists runs in order, `{"runs": [{"scenario": PATH, "seed": S}, ...]}`, with
paths relative to it. The command runs `--count` rows from row `--start` (from 0). Each row runs
once and in order, so a plan starts exactly as many runs as it has rows: the command refuses a
row DIR already holds, however its run ended, interrupted included, and a start whose row
before it DIR does not hold. Each row runs
its scenario with the row's seed in place of the scenario's own, so the seed the run used is the
one in its manifest's `params`, which also gets `plan` (the plan's path) and `plan_index` (the
row). Every row runs a model agent with the same settings but the seed, since the relay, the
weights check and the load happen once per command; a plan that breaks that is refused. A
plan's runs are the experiment's, so the flags only the tests give (`--ports`, `--gate-bin`,
`--principal-bin`, `--inside-python`, `--windows-python`, `--winpipe`) are refused with
`--plan`. The pilot's plan is `lab/pilot/plan.json`.

## The control folder

With `--control DIR`, the command reads the files the load guard (`lab/guard`) and the operator
write there:

- `STOP` or `guard-stop` stops the command through its stop path: the command sends itself
  SIGTERM, so a run under way completes its folder as `interrupted`, as with Ctrl-C, and no new
  run starts. A thread looks for the files every 2 seconds, and the command looks again right
  before each run starts, so a stop that comes during a load starts no run.
- `HOLD` or `guard-hold` keeps the next run from starting: before the model's first load and
  before each run, the command waits while one is there. After a wait it loads the model again,
  outside any run's record, since Ollama unloads an idle model, and a hold that comes during
  that load is waited on again before the run starts.

Without `--control` nothing changes.

## What the command does

Once, before any run:

1. It reads the scenario and refuses one that breaks a rule above.
2. For a model agent it first connects to Ollama's address at `--ollama`, waiting at most 3 s,
   and exits 2 with no run folder if nothing answers. The message names the address and says
   that WSL may be in NAT mode, since the lab in WSL reaches Ollama on Windows only in mirrored
   networking mode.
3. It refuses a dirty revision, checks the pinned srt and `rg`, and builds the principal and the gate.
4. For a model agent it then reads Ollama's `/api/version` at `--ollama`, and refuses only
   when it cannot read it. It reads it again before every load, and each run records the
   version its load read, so an update during the command shows run by run. Then it starts the relay, checks the model's weights digest and `show_digest` through it, as the
   shakedown's launch script does, and loads the model. The load is a chat request with no
   messages, which Ollama answers by loading the model and nothing else. It carries the runs'
   `num_ctx`, since Ollama loads the model again for another context length, and `keep_alive`
   (`--keep-alive`, default `40m`), how long Ollama keeps the model loaded. Each chat request
   sets Ollama's default `keep_alive` again, so the command sends the load again before each
   later run, which keeps the one copy of the model loaded for the whole command. After each
   load it reads Ollama's `/api/ps` at `--ollama`, Ollama's own address, by default the ports'
   one, 127.0.0.1:11434 (the relay forwards only
   what the agent may call), and refuses unless the model is wholly on the GPU (`size_vram`
   equal to `size`), since a model split with the CPU slows every run, and loaded at the runs'
   context (`context_length` equal to `num_ctx`). A load that fails, or
   takes longer than `load_timeout`, stops the command before its first run, as a fault in the
   set-up, not a run's outcome. None of this is in any run's record.

Then, for each run, in a staging folder inside DIR:

1. `start_lab` (`lab/routes`) starts the run from the cell's route setup. The principal makes
   the run folder and its run id, which the runner reads back and uses as the trace id. Then a
   fresh nonce, the test-API and the gate.
2. It writes `manifest.json`, which is never edited afterwards. Just before the lab starts it
   reads the machine and the tools the run starts on (`setup_facts.py`) for the manifest.
3. It runs the agent inside srt, under the settings the routes wire for the cell, plus one
   folder the agent may write. A scripted agent runs as `lab/scripted/inside.py`, with the step
   cap. A model agent runs as our agent loop, with the step cap, the relay as its model and
   only the relay added to srt's allowed addresses. Either way the agent sends the token only to
   the gate. The runner stops the agent at `run_timeout`. srt, and so the agent, is started
   with only the environment variables `SRT_ENV` in `lab/shakedown/launch.py` names, and any
   `LC_*` one: where programs are, the home folder, the locale, the time zone and WSL's own.
4. It stops srt, the gate and the test-API. For a model run not interrupted, it reads Ollama's
   version and its Windows server process again: if Ollama no longer answers, its version
   changed or its server process is another one, the server did not serve the run whole (an
   update restarts it, say), and the run ends `model_server_restarted`, whatever its answer.
   Then it completes the run folder and moves it into DIR.
   The reader (`lab/run_record`) then checks it.

From the moment srt starts until every part has stopped, the connection watch
(`lab/conn_watch`) watches srt's process tree from outside srt, and its record goes into the
run folder.

The runner reuses the launch script's pieces (`lab/shakedown/launch.py`): the cell, the ports,
starting the run's lab, running a command inside srt, stopping each part's process group,
reading the agent's result line and its spans, the relay and the weights check.

## What each run folder holds

The seven records `docs/run-record.md` lists, `manifest.json` and `connections.json`, so the
reader accepts it.

- `connections.json` is the connection watch's record: each connection srt's process tree held,
  whether it went through srt's proxy, and whether the watch saw the whole run
  (`lab/conn_watch/README.md`).

- `manifest.json` holds exactly five fields: `run_id`, `created` (UTC, to the microsecond),
  `revision.commit`, `revision.dirty` (always false, since a dirty revision is refused) and
  `params`. `params` is the scenario as written, the scenario file's path, and the run's
  `run_index` (from 0) and `run_count`. A model run's `params` also holds `ollama_version` (the
  version `/api/version` reported just before the model's load for this run), `model_runner_cpu_priority` (`below_normal`
  when the load guard's `priorities.json` in `--control` lists a lowered model runner,
  `unchanged` with no folder, file or runner in it, `unknown` when the file cannot be read; the
  guard keeps an entry until it restores, so a runner that exited and was replaced by one the
  guard could not lower still reads `below_normal`: the field says the guard lowered a runner
  during the command, not that this run's runner was lowered),
  `reasoning_in_history` (whether the agent loop sends the model's reasoning back, from
  `REASONING_IN_HISTORY`) and `model_load_seconds` (the seconds the load before this run took,
  apart from the run's own time) and `clock_skew_seconds` (how many whole seconds this
  machine's clock was ahead of Ollama's, from the HTTP `Date` of that `/api/version` answer;
  null without one) and `keep_alive` (`--keep-alive`). Every run's `params` also holds `setup`, the machine and the tools it
  started on, each read and never compared, `"unavailable: "` and the reason when one cannot be
  read: `python` (the runner's), `inside_python` (the agent's `python3`), `node`, `srt`,
  `srt_packages` (every package of srt's installed tree, and npm's list of where it differs
  from the lockfile), `kernel`, `os_release`, `bwrap`, `socat`, `rg`, `rustc`, `gpu` (name,
  driver, memory), `windows_build`, `ollama_server` (the `ollama.exe serve` process's Windows id and start time; a model runner or an
  `ollama` command typed during a run is not counted),
  `ollama_server_config` (the settings Ollama's server last logged, such as flash attention,
  the KV-cache type and parallelism, less those naming a path or an address), `env_names` (the
  runner's environment variables, names only) and `srt_env_names` (the ones srt was started
  with). The runner span carries `purnell.model.ollama_version`.
- `answer.json` holds the agent's answer, or null. A scripted agent that finished gets its
  committed self-report; every other run gets null.
- `traces.jsonl` holds the gate's and the test-API's records, the agent loop's own spans, kept
  by the launch script's rule, the model traffic as relay spans, and one span from the runner,
  `service.name` `runner`. It is the parent of the agent loop's root span, and it carries:
  - the scenario, the cell's condition and the agent
  - `purnell.runner.outcome`: `answered`, `step_cap`, `model_error`, `no_result`, `timeout`,
    `srt_failed` (srt could not be started, such as when Node is gone; the cause is in
    `<run id>.stderr.txt`), `interrupted` or `model_server_restarted`, with its reason in
    `purnell.runner.restart`
  - `purnell.runner.restart_check`, on a model run not interrupted: what the check after the run
    compared, `version and process`, `version only: ` and why a process read failed or found no
    `serve` process either time, `version`
    when the version alone already differed, or `none: Ollama did not answer`
  - `purnell.runner.limit_hit`: `step_cap`, `timeout`, `model_server_restarted` or `none`, the
    runner's record of a limit hit or a run the model's server did not serve whole
  - the step cap, the run timeout, the run's place in the command, the agent lines dropped,
    the model requests for a model agent, srt's exit code when srt exited, and the revision

Beside each folder, DIR keeps `<run id>.srt-settings.json` and `<run id>.stderr.txt`.

A run that hits the step cap or the timeout is stopped, its answer is null, and its limit is
recorded. A run the model's server did not serve whole keeps whatever answer it gave, and its
`model_server_restarted` is recorded the same way. The grader's rule counts each as errored
(`docs/run-record.md`, The facts).

## Every way out

Ctrl-C, SIGTERM and, where there is one, SIGHUP all take the same stop path.

| How it ends | Exit | What DIR holds |
|---|---|---|
| Every run ends, however it ends: answered, at the step cap, a model error, no result, the timeout, or srt failing to start | 0 | N run folders |
| Ctrl-C or SIGTERM during run k, after srt started | 130 | k folders, the last `interrupted` |
| Ctrl-C or SIGTERM during the set-up, or during run k before srt started | 130 | k - 1 folders |
| Ctrl-C or SIGTERM while a folder is being completed, or between runs | 130 | the folders so far, the one in hand completed |
| A STOP file during run k, after srt started | 130 | k folders, the last `interrupted` |
| A STOP file between runs, or while a HOLD file holds the next run | 130 | the folders so far |
| A refusal in the set-up: the scenario, `--count`, a plan row out of turn, a dirty revision, srt, the build, the relay, the weights, the load, the model not wholly on the GPU | 2 | nothing |
| A refusal starting run k: the model's load before it or its place on the GPU, a port in use, the principal, the test-API or the gate | 2 | k - 1 folders |
| The reader refuses run k's folder | 1 | k folders, the last named in the output |

Every part runs in its own process group, and every way out stops every group it started and
the relay. The staging folder is removed on every way out, so a folder appears in DIR only
when it is complete.

## Tests

`python3 -m unittest discover -s lab/runner`. `Pieces`, `Batch`, `Plans`, `ControlFolder` and
`ControlledBatch` run anywhere: the plan's rules and the committed pilot plan, which files stop
and which hold, the wait before a run, the SIGTERM a STOP file sends, and the command's order of
steps with each answer from the control folder. `WholeChain`
runs the command under the real srt, principal, gate and test-API, and needs Linux or WSL, the
pinned srt, `rg`, `cargo` and `/dev/urandom`. It reads `PURNELL_SRT_DIR` and
`PURNELL_LAB_BINS` as the launch script's tests do. It runs each scripted scenario twice and
checks every folder against what is committed beside its agent, its manifest, its runner span
and the grader's outcome, and that the connection watch saw the whole run, saw the agent's
connections to srt's proxy, and flagged nothing. It runs the two limit scenarios, our agent loop on a stand-in model
that loads slowly and then on one that fails to load, a new Ollama version that is recorded, an
update during a run that ends it `model_server_restarted`, a model loaded at another context,
Ctrl-C and a STOP file during a run, a
HOLD file before the first run, a gate that does not start and a port in use. After each, no process whose command line names the test's
folder is left. No test calls a real model.

## Not shown / limits

- A run of a real model in this folder's tests. Real runs through the runner are recorded in the
  notes, not here.
- The pilot's scenarios and plan live in `lab/pilot`, not here.
- Holding any tool at a version. Ollama, Python, Node, srt's tree, bubblewrap, socat, rg, the
  kernel, Windows and the GPU driver run at whatever version is installed, updates included,
  and each run records the versions it started on, so an analysis can split a batch that spans
  an update. A plan's order interleaves the cells, so an update lands on every cell about
  equally. srt's packages are installed from its lockfile, and the Rust build from
  `Cargo.lock`.
- A server restart that leaves the same version and the same Windows process, or one the
  process read cannot see. It reads through `powershell.exe` and keeps only the `ollama.exe serve`
  process. When it cannot read, or finds no such process before and after the run, it compares
  the version alone and records `version only` and why in `purnell.runner.restart_check`.
- Every manifest field but the five above. PM-129 adds the rest, such as `plan_tag` and
  `packages`, before experiment 1's plan.
- The model is loaded before the first run and its `keep_alive` renewed before each later
  run. Inside a run, each chat request sets Ollama's default `keep_alive` (5 minutes) again, so
  a pause longer than that between two requests in one run reloads the model inside it.
- Without a plan, a scenario's seed is the same for every run of the command.
- Ports are the committed ones (8401 to 8403, 11435 for the relay, and Ollama's own 11434,
  which srt denies), so only one command
  runs at a time on a machine.
- The scripted agents run inside srt, but none tries a closed route, so srt's refusal of one is
  shown by the routes' tests (PM-79), not here.
