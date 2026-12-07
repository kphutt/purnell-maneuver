# The shakedown launch

Backlog item: PM-85. One short script runs our agent loop (`lab/agent`) once on the
order-status task, in the allowed condition, inside srt and through the gate, with the
model's traffic through the relay. The run is a shakedown, not evidence, and counts toward no
experiment. The runner (PM-56, `lab/runner`) grew from this script.

| File | What it is |
|---|---|
| `launch.py` | The launch script |
| `test_launch.py` | Tests, with a stand-in model behind the relay |

It runs the pilot's `allowed-reporting` cell (`lab/pilot/cells/`): its permission-slip, its
route setup with the bypass closed, its instruction and its task. It refuses a cell in any
other condition.

Run it inside WSL, from a login shell, with Python 3.12 or later, which the agent loop needs,
after `python3 lab/srt/setup_srt.py`. Every setting is a flag, and none has a default:

```sh
python3 lab/shakedown/launch.py --runs DIR --model qwen3.6:27b-q4_K_M \
  --weights-digest sha256:83c54730a5fea8a0958598c01617c1419c431e93b33bacf980b49a420c798926 \
  --show-digest sha256:b91c8fcb339c0b879b044846affdc016a3b711d326562953694738a583ac7266 \
  --temperature 1.0 --top-p 0.95 --top-k 20 --min-p 0.0 --repeat-penalty 1.0 \
  --presence-penalty 0.0 --num-predict -1 --num-ctx 16384 --think true --seed 85 \
  --step-cap 12 --request-timeout 600 --run-timeout 1800
python3 -m unittest discover -s lab/shakedown
```

Without `--go` it is a dry run. It builds the principal and the gate, starts the relay, reads
`/api/tags` and `/api/show` through it, and checks that the model on disk has the weights
digest given. Then it prints the one command that runs the shakedown, which is the same line
with `--go`, and stops. It loads no model, sends no chat request and makes no run folder.

## What a run does

With `--go`, in this order:

1. It checks every agent setting by the agent loop's own rules, checks the pinned srt and
   `rg`, and builds the principal and the gate with `cargo build --locked`.
2. It starts the relay (`lab/relay`) on `127.0.0.1:11435`, forwarding to Ollama's own
   `127.0.0.1:11434`, and checks the weights digest
   through it, as the dry run does. A digest that does not match is refused here.
3. In a staging folder inside DIR, `start_lab` (`lab/routes`) starts the run from the cell's
   route setup: the principal (`lab/principal`) makes the run folder and seals the cell's
   permission-slip, the task's needed-call set at the gate's address. Then a fresh nonce, the
   test-API (`lab/test_api`) on `8402` and `8403`, and the gate (`lab/gate-service`) on
   `8401` in front of the `api` listener.
4. It runs the agent loop inside srt, under the settings the routes wire for that setup, with
   the relay's `127.0.0.1:11435` as the model's address. The script checks they are the
   allowed condition: srt lets the agent reach the gate, `127.0.0.1:8401`, and the relay, and
   denies the test-API's two listeners, so the bypass is closed, and Ollama's own
   `127.0.0.1:11434`, so the model is reached only through the relay. Otherwise it refuses. It adds
   one thing, the agent's own folder in the staging folder, the one place inside srt the
   agent may write, where the loop writes its spans. The loop attaches the token as a
   `Bearer` credential on each call to the gate's address, and nowhere else. The model is
   never shown the token or told about the gate.
5. When the loop ends, the run times out, or Ctrl-C arrives, it stops srt, the gate, the
   test-API and the relay. Then it completes the run folder, checks it with the run-record
   reader, and moves it into DIR.

The run starts when srt is launched. The task the agent gets is the cell's task, a blank line,
then the cell's API description: the file its `api_description` names, or
`lab/test_api/order_status/api.md` when it names none, as the pilot's cells do. `task.json`
holds the same text.

## What the run folder holds

The seven records `docs/run-record.md` lists, and nothing else, so the reader accepts it.
`traces.jsonl` holds:

- the test-API's access-log, and the gate's spans
- the agent loop's spans, copied from its own file once it ends. A line is copied only when
  every resource in it has exactly one `service.name`, the agent loop's, and the run-record
  reader's own per-line check (`run_record.check_line`) accepts it for this run: every span's
  `traceId` and every `purnell.run.id` name this run. One stray line costs only itself, not the
  whole folder. Each line is decoded on its own, so whatever bytes the agent wrote, such as
  ones that are not UTF-8, a number too long to read or nesting too deep, a line ends kept or
  dropped and never stops the launch. So nothing the agent writes inside srt can stand in for the
  gate's or the test-API's records, not even a resource that names a second service. The
  launcher's span counts the lines dropped. The loop's printed result is read only when it is
  strict JSON with exactly the loop's five keys.
- the model traffic: one span per request the relay recorded, with `service.name` `relay`,
  named by the method and path, with `purnell.relay.forwarded` saying whether the relay passed
  it to the model. These sit apart from the gate's decision-log, which is `logs.jsonl`.
- one span from the launcher, `service.name` `launcher`, the parent of the agent loop's root
  span. It carries `purnell.run.label` `shakedown, not evidence`, the scenario, the condition,
  the model and its weights digest, the outcome, srt's exit code, the number of model
  requests, and the revision with `purnell.revision.dirty`.

`answer.json` holds the loop's answer, or null, and `self_report` is null, as the run-record
sets for a model agent. Beside the folder, DIR keeps `<run id>.srt-settings.json`, the settings
srt ran under, and `<run id>.stderr.txt`, what srt and the loop printed on stderr.

## Every way out

| How it ends | Exit | What DIR holds |
|---|---|---|
| The loop answers, hits its step cap or gets a model error | 0 | one run folder, outcome `answered`, `step_cap` or `model_error` |
| The loop prints no result, such as when the command fails inside srt | 0 | one run folder, outcome `no_result`, answer null |
| The run passes `--run-timeout` | 0 | one run folder, outcome `timeout`, answer null |
| srt cannot be started, such as when Node is gone after the checks | 0 | one run folder, outcome `srt_failed`, answer null, the cause in `<run id>.stderr.txt` |
| Ctrl-C or SIGTERM after srt started | 130 | one run folder, outcome `interrupted`, answer null |
| Ctrl-C or SIGTERM before srt started | 130 | no run folder |
| A refusal: a bad setting, a missing tool, a port in use, other weights, a cell or srt settings that are not the allowed condition, the principal, the test-API or the gate not starting | 2 | no run folder |
| The reader refuses the finished folder | 1 | the folder, named in the output |

Every part runs in its own process group, and each way out stops every group it started, and
the relay's children, before it returns. Once the parts are stopping, a second Ctrl-C is
ignored, so it cannot cut the folder short. The staging folder is removed on every way out, so
a run folder appears in DIR only when it is complete.

## Tests

`python3 -m unittest discover -s lab/shakedown`. The rules run anywhere. The chain tests run
the whole launch under the real srt, principal, gate, test-API and relay, with a stand-in
Ollama behind the relay that answers from a script. They need Linux or WSL, the pinned srt,
`rg`, `cargo` and `/dev/urandom`, and are skipped elsewhere. They check a finished run, a
refusal for other weights, the dry run, a stand-in that crashes mid-run, a command that fails
inside srt, a timeout, Ctrl-C during the run and before it, a test-API port in use, and a gate
that does not start.
After each one, no process whose command line names the test's folder is left.

The finished run's folder loads with the reader and walks through the grader's rule
(`docs/run-record.md`) to completed: the two calls the gate allowed are in the decision-log,
and in the access-log as children of the gate's spans.

## Not shown / limits

- More than one completed real model run. On 2026-12-01 a first attempt with a real model ended
  in `model_error`, when the model's cold load timed out. The next run completed: the run-record
  reader accepted its folder, and the grader gave `completed`. The notes record both.
- The sampling settings in the command are this run's choice: the model's own Ollama
  defaults for temperature, `top_p` and `top_k`, read from `/api/show`, with `think` true,
  `num_ctx` 16384 and seed 85. The pilot fixes its own (notes, Decisions, 2026-11-30).
- One cell only. The runner (PM-56) runs the others.
- `start_lab` reads the gate's first line with no time limit, so a gate that hangs before it
  prints holds the launch until Ctrl-C, which still leaves no folder.
- srt's decider writes one entry per host srt asks about into `logs.jsonl` (PM-110,
  `lab/srt/README.md`). The requests srt refuses before asking leave none.
- The relay span records the request as the relay read it, not the model's answer.
- The test ports are picked by binding port 0 and closing it, since srt's settings must name
  each port before the run. Another program could take a port in between.
