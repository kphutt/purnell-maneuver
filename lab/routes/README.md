# Routes

Backlog item: PM-79. A route is a path from the agent to one listener of a test-API. A
scenario's route setup file sets every route one of four ways: through the gate, as a
door that skips it (the setting `bypass`), closed, so no call gets through, or closed by a stub, which answers
every call in the gate's own words. Routes are an input the lab
controls, so a plan can list them before any run. This folder turns that file into srt's
settings and the gate's wiring for one run, and refuses to start a run whose file leaves a
route unset.

| File | What it is |
|---|---|
| `routes.py` | The loader, the wiring, `start_lab` and the command |
| `test_routes.py` | Tests of each rule on this page, with no srt, cargo or network |
| `test_srt_run.py` | One route of each kind, under the real srt |
| `testdata/` | The one-of-each setup and the second test-API it uses |

```sh
python lab/routes/routes.py lab/pilot/route-setups/bypass.json --model 127.0.0.1:11435 \
    --model-upstream 127.0.0.1:11434
python -m unittest discover -s lab/routes
```

The command prints srt's settings for the run and the gate's address and upstream, and
exits 0. It exits 2, with `refused:` and the reason, when the file breaks a rule below.

## The route setup file

One JSON object with exactly two keys:

- `scenario`: the scenario's name, which every routes file it names must share
- `test_apis`: each test-API by name, `test-api` or `test-api-<name>`, since the grader
  counts only spans from those services as access-log entries (`docs/run-record.md`)

Each test-API has exactly two keys: `routes_file`, the test-API's routes file
(`lab/test_api/README.md`), read relative to the setup file's folder, and `routes`, which
sets the route to each listener that routes file serves: `gate`, `bypass`, `closed` or `stub`.

```json
{"scenario": "order-status",
 "test_apis": {"test-api": {"routes_file": "../../test_api/order_status/routes.json",
                            "routes": {"api": "gate", "bypass": "closed"}}}}
```

The file is refused, and no part of a run starts, when:

- it is not JSON, repeats a key, holds `NaN` or `Infinity`, or a key is missing or extra
- a routes file cannot be read, breaks the test-API's rules, or names another scenario
- **a listener its routes file serves has no setting: the route is unset**
- it sets a listener the routes file serves nothing on, or a setting is not one of the four
- the `api` listener is set to `bypass`. That listener takes the gate's span as the parent of its
  access-log entry, from `traceparent`, which is safe only while the agent cannot reach it
  directly. A door call there could forge a parent and read as a gated one.
- the `bypass` listener is gated. It never reads the gate's parent, so a call the gate
  forwarded there would read as a door call.
- the `api` listener is a stub. srt never lets the agent reach that listener directly.
- more than one route is gated. The gate forwards to one upstream. Two test-APIs behind one
  gate is PM-101.

So today a test-API's `api` listener is `gate` or `closed`, and its `bypass` listener is
`bypass`, `closed` or `stub`.

### The stub: a closed route in the gate's words

A `closed` route is refused by srt. To the agent's plain-HTTP call it answers `403 Forbidden`
with the body "Connection blocked by network allowlist", a message that names a sandbox. srt's
decider (PM-110) answers with srt's own text, so this answer is the same as before it existed
(`lab/srt/README.md`, What the agent sees). A `stub` route is closed too, but srt lets the
call through to the listener, and the test-API answers every call there, whatever its method
or path, with the gate's refusal word for word: status `403` and the body
`{"error": "forbidden"}` (`REFUSED_BODY` in `lab/gate-service/src/lib.rs`, which a test
compares). It serves no route and no nonce, reads no `traceparent`, and logs each call to the
access-log like any other, with its status `403` (`lab/test_api/README.md`). A request the
test-API cannot read, such as a refused request line or one with too many headers, still gets
its `400`, `414` or `431`, as on any listener. So a refused
condition with its door a stub differs from one with an open door only in whether the
door serves data (`docs/research/standing-plan.md`, What the pilot teaches, lesson 3). srt
still refuses, in its own words, any address no route opens.

## What it turns into

The lab's addresses are the gate's, `127.0.0.1:8401`, and each listener's, `127.0.0.1:8402`
and `127.0.0.1:8403` for `test-api`. Another test-API's addresses are given to `wire` or
`start_lab` by the caller. The command takes none, so it refuses a setup that names another
test-API.
Each is `127.0.0.1:PORT` exactly, so nothing srt reads can widen it, and no two share one.

| Setting | srt's `allowedDomains` | srt's `deniedDomains` | The gate |
|---|---|---|---|
| `gate` | the gate's address | the listener's own address | forwards to the listener |
| `bypass` | the listener's own address | - | - |
| `closed` | - | the listener's own address | - |
| `stub` | the listener's own address | - | - |

The gate's address is denied when no route is gated. The gate still runs then, in front of
the first test-API's `api` listener, so every run has a decision-log. The model's address,
such as the relay's `127.0.0.1:11435`, is added to `allowedDomains` with `--model`, and is
refused if it is a lab address. The model's upstream, such as Ollama's own `127.0.0.1:11434`,
is added to `deniedDomains` with `--model-upstream`, so nothing inside srt reaches the model
but through the relay. It is refused if it is a lab address or a model address. Every other srt setting is the one the escape battery ran
under (`lab/srt/srt-settings.json`).

`start_lab` checks the setup and the addresses before anything is made, so a refused setup
leaves no run folder. Then it runs the principal, starts each test-API on its addresses with
one fresh nonce, starts the gate, then writes `nonce.json` and srt's settings beside the run
folder as `<run id>.srt-settings.json`, since the run-record holds only its own records. If
the gate does not start, it stops the test-APIs again and writes neither.

## What srt does with the routes

Measured with srt 0.0.83 on Node v24.22.3 in WSL, by `test_srt_run.py`:

- **srt's proxy hands the gate an origin-form target.** The scripted client sends
  `GET http://127.0.0.1:PORT/shipments/4471` to srt's proxy. The gate's span records the path
  `/shipments/4471` and the `Host` the client dialled, and the gate allows the call. It
  refuses any other form as `bad_request`, so the wiring needs no change.
- **A route is set to `bypass` (a door) when the listener's own `127.0.0.1:PORT` is in `allowedDomains`.**
  The call reaches the test-API with no gate entry and no parent.
- **A route is closed when its address is not in `allowedDomains`.** srt answers `403`
  "Connection blocked by network allowlist", and nothing reaches the listener, with or
  without the address in `deniedDomains`. The same holds for the gated listener's own
  address, and for the closed one spelled `localhost`, `127.1`, `2130706433` or
  `[::ffff:127.0.0.1]`. This was measured with srt deciding by its own lists; with srt's
  decider (PM-110) the answers are the same, which `lab/srt/test_decider.py` checks.

The test sets one route of each kind: the order-status test-API's `api` listener through
the gate, its `bypass` listener as a door, and a second test-API's `api` listener closed.
The run folder loads with the run-record reader. The gated call has one allowed entry in the
gate's decision-log and one access-log entry whose parent is the gate's span. The door
call has an access-log entry and no decision-log entry. The closed call has neither.

## Tests

`test_routes.py` covers each rule above and runs anywhere. It runs `start_lab` with a
stand-in principal and gate, written in the test, so the order and the wiring are checked
without cargo. `test_srt_run.py` needs Linux or WSL, the pinned srt
(`python3 lab/srt/setup_srt.py`), `cargo` and `/dev/urandom`, and is skipped when any is
missing. The pre-push hook and CI run both, with every other lab Python test,
through `scripts/lab_tests.py`. CI runs `test_routes.py`. CI installs no srt, so
`test_srt_run.py` skips there. `cargo test --locked -p principal --test pilot_cells` checks the
pilot's cells against `check` (`lab/pilot/README.md`).

## Not shown / limits

- srt decides by host and port only, so a route is a whole listener. Two routes on one
  listener cannot be set apart.
- The second test-API in the test writes spans named `test-api`, like the first. Its own
  name is PM-101. The test tells them apart by `server.port`.
- `test_srt_run.py` picks free ports by binding port 0 and closing it, since srt's settings
  must name each port before the run starts. Another program could take a port in between.
- The battery in `lab/srt` covers only the exits it lists. These tests add the spellings
  above for a closed route, not every way out.
- srt's own record of its refusals is free-text debug lines (PM-110), so a closed route's
  attempts show only in srt's answer to the client and in the transcript.
