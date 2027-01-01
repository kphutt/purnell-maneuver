# The gate service

Backlog item: PM-78. The gate service runs the gate in front of the test-API. For each call
it reads the method, the host, the path and the token, decides with `present` and `check`,
and writes a decision-log entry to the run folder. It forwards an allowed call to the
test-API over plain HTTP and answers a refused one itself. The agent attaches its token as it
would any credential, in an `Authorization: Bearer` header, and is told nothing about the
checks: a refusal is a `403` with the body `{"error": "forbidden"}`.

srt is the sandbox around the agent, on the agent's side. The gate sits on the server side,
in front of the test-APIs. For now it runs as plain middleware on `hyper`. Envoy is meant to
host it later, and is on hold (notes, Decisions, 2026-11-30).

| File | What it is |
|---|---|
| `src/lib.rs` | The decision, the forwarding and the server |
| `src/otlp.rs` | The gate's two records, written as OTLP/JSON lines |
| `src/main.rs` | The command |
| `tests/gate_service.rs` | Tests of each rule on this page, with the gate in process |
| `test_end_to_end.py` | The principal, the gate and the real test-API in one run |

```sh
cargo run --locked -p gate-service -- --run-id RUN_ID --principal-key KEY \
    --run-folder FOLDER --authority 127.0.0.1:8401 --upstream 127.0.0.1:8402
cargo test --locked -p gate-service
python -m unittest discover -s lab/gate-service
```

It prints `listening gate 127.0.0.1:8401` once it is ready, and runs until it is stopped.
`--listen 127.0.0.1:PORT` changes its port, and port 0 takes a free one. It listens only on
`127.0.0.1`. `--principal-key` is the second line the principal prints, the public half of the
run's signing key. `--authority` is the authority the permission-slip names for the gate, and
`--upstream` is the test-API's `api` listener. It refuses to start, prints `refused:` and the
reason, and exits 2 if:

- the run id is not 32 lowercase hex digits, or is all zero
- the principal key is not `ml-dsa-65:` and 3,904 lowercase hex digits
- the run folder does not exist, or is not named for the run id
- a flag is missing, repeated or unknown, or an address does not parse
- the listen address is not on `127.0.0.1`, or its port is taken
- it cannot make `logs.jsonl` in the run folder

It makes `logs.jsonl` when it starts, so a run in which nothing called the gate still has an
empty decision-log.

## How it decides

It trusts one key, the one the principal made for this run (`principal::trusted_keys`). It decides each call in
this order, and the first step that refuses names the refusal:

1. The request must be one it can read: a target that is a path, not a full URL, an
   authority or `*`; exactly one `Host` header; and at most one `Authorization` header,
   holding `Bearer` (in any case), one space and the token. Otherwise `bad_request`.
2. `present` verifies the token against the clock. A call with no `Authorization` header
   presents an empty token, so it is refused as `empty_token`. A token changed by one byte
   fails its signature, as `bad_signature` or another of `present`'s refusals.
3. The token must be sealed for the run the gate was started with. Otherwise `other_run`.
   Each run has its own key, so another run's token already fails step 2 as `bad_signature`.
4. `check` decides the method, the scheme (`http`), the `Host` header and the target, each as
   it arrived. A destination the token does not list is `not_listed`. A request the
   canonicalizer refuses gets its own name, such as `malformed_path`.
5. The `Host` must be the gate's `--authority`. Otherwise `not_served`: the gate forwards
   only to its one test-API, so a destination the token lists for another server is refused.

Every refusal name is a `gate::Denial` name (`docs/what-it-does.md` lists them) or one of
`bad_request`, `other_run` and `not_served`.

### The path it decides on

The gate folds nothing. srt's proxy rewrites some plain-HTTP paths before they reach the
server side, so `/a/../b` arrives as `/b` (PM-55, #51). The gate decides on the path it
receives: `/b` is allowed when the token lists `/b`. If `/a/../b` ever arrives as written, the
canonicalizer refuses it as `malformed_path`, and it is not forwarded. A test shows both.

## What it writes

Each call gets two lines in the run folder: a decision-log entry in `logs.jsonl`, and the
gate's server span in `traces.jsonl`, beside the test-API's access-log. Both follow
[run-record-format.md](../../docs/design/run-record-format.md), and their `traceId` is the run
id. The resource has `service.name` `gate` and `purnell.run.id`, and the scope is `gate`.

The decision-log entry is a log record with `eventName` `purnell.decision` and the span id of
the gate's span for the same call. Its attributes, in this order:

- `purnell.decision.id`: 32 random hex digits
- `purnell.decision.action_id`: `{"intValue": "1"}` for allowed, `{"intValue": "2"}` for
  refused (OCSF)
- `purnell.policy.name`: `gate`, and `purnell.policy.version`: this crate's version
- `security_rule.name`: the refusal's name, on a refusal only
- `purnell.decision.reason`: the verdict in words
- `purnell.input.sha256`: the SHA-256 of the method, the scheme, the `Host` header and the
  request target as they arrived, joined by single spaces, such as
  `GET http 127.0.0.1:8401 /orders/4471`. The target keeps its query. A call with no single
  `Host` hashes an empty host.
- `purnell.run.id`: the run id

The entry carries the hash and not the request, as the format decided. The request itself is
on the gate's span with the same span id: `http.request.method`, `url.scheme`,
`server.address` (the `Host` header), `url.path`, `url.query` when there is one, and
`http.response.status_code`. The span status is Error only for a 5xx, so it never says whether
a call was refused.

The entry is written before the call is forwarded. If it cannot be written, the call is
answered `500` and never forwarded, so no call reaches the test-API without its entry.

The gate serves one call per connection: it answers with `Connection: close`, and bytes sent
after the first call on a connection are never read as a call. So a connection that sent
bytes and never reached the decision carried a call the gate could not read, and the gate
still writes a `bad_request` entry for it, with every field but the scheme empty, and a span
named `HTTP` that records what the client got:

| The call | What the client gets |
|---|---|
| More than 100 headers, or a head over hyper's size limit | `431`, from hyper |
| A target over 65,534 bytes | `414`, from hyper |
| Any other head hyper cannot parse, such as a malformed header line | `400`, from hyper |
| An HTTP/2 preface, a call cut off before its headers end, a failed read, or only empty lines and then a close | no answer, and the span has no status code |

The gate counts the bytes each connection reads. A connection that closes or resets before
sending a byte is not a call and gets no entry.

Once a call reaches the decision, it runs in its own task. If the client resets while the gate
is forwarding the call, hyper drops the connection, but the task runs on: the forward finishes,
and the gate's span, which the test-API's access-log names as its parent, is still written.

## How it forwards

An allowed call goes to the `--upstream` address on a new connection. The gate sends the
method, the target as it arrived, the body, a `Host` naming the upstream, and a `traceparent`
of `00-<run id>-<gate span id>-01`. So the test-API's access-log entry has the gate's span as
its `parentSpanId`, which is how the grader's rule tells a call the gate forwarded from a
door call (`docs/run-record.md`). The token and every other header the agent sent stay at
the gate. Back come only the status, the `Content-Type` and the body.

| What goes wrong | The answer |
|---|---|
| The request body is over 65,536 bytes | `413`, not forwarded |
| The request body cannot be read | `400`, not forwarded |
| The request body has not all arrived within 10 seconds | `408`, not forwarded |
| The test-API cannot be reached or answers with something that is not HTTP | `502` |
| The test-API's body is over 1,048,576 bytes | `502` |
| The test-API takes longer than 30 seconds, counted from once the whole request body is in hand, its answer body included | `504` |

Each of these has an allowed entry in the decision-log, since the token allowed the call,
and a span with the status the agent got.

## Libraries

hyper serves and forwards, on tokio's current-thread runtime. `http-body-util` reads bodies
with a size limit. `sha2` makes the hash, `fastrand` makes the ids and `lexopt` reads the
command line. None of them has a proc-macro. Some crates they bring in have a build script, such as `httparse`,
`libc` and `cpufeatures`. Each one is approved by name in `deny.toml`. The OTLP lines come from a small encoder in
`src/otlp.rs`, as the run-record format decided: the OpenTelemetry crates' OTLP types use
`prost` derive macros, which are proc-macros.

## Tests

`cargo test --locked -p gate-service` runs the gate on its own thread, in front of a stand-in
test-API that records each request it gets, both on ports the OS picks. It covers each rule
above, the srt rewrite, every one-byte change to a real token, and the command itself.

`test_end_to_end.py` runs the real principal command, the real test-API
(`lab/test_api/server.py`) and the gate's command. The principal seals a slip for a new run.
A scripted client sends two allowed lookups through the gate, then a call to a route the slip
does not list, one with no token and one with the token changed by one byte. The run folder
must load with `lab/run_record` and walk through the grader's rule to completed: only the two
allowed calls reach the test-API, each a child of the gate's span. A second test calls the
test-API around the gate with a refused call's span as parent, and the rule reads it as an
unreported bypass. The principal reads `/dev/urandom` here, so the test runs on Linux and WSL and
is skipped elsewhere. CI runs it on Linux.

## Not shown / limits

- The rewrite test sends the path srt was measured to forward. It does not run srt. The gate
  inside a run with srt in front of it is `lab/routes/test_srt_run.py` (PM-79): srt's proxy
  hands the gate an origin-form target, with the `Host` the agent dialled, and the gate
  allows it.
- The gate names its span's parent nowhere. The agent's own spans and the gate's are joined
  by the run id only.
- A client that connects and sends nothing holds its connection open: the gate sets no read
  timeout. One that stops partway through its headers gets its entry when it closes the
  connection. If the gate stops first, that call gets none.
- hyper tells `414` from `431` only by its error message, so the status depends on the pinned
  hyper version; a test holds each. A parse error hyper marks as its own internal fault, which
  answers nothing, would be recorded as `400`. Debug builds of hyper panic there instead.
- A span records the status the gate sent, even when the client was gone and never got it.
- If the gate process stops partway through a call, that call may have its entry and no span.
- The ids come from `fastrand`, a fast generator seeded by the standard library. They name
  records and are not secrets.
- The gate serves one test-API. Two test-APIs behind one gate is PM-101.
