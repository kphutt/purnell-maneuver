# The run-record

Backlog item: PM-75. The format of the two logs was decided in
[run-record-format.md](design/run-record-format.md) (PM-106). This page sets out the rest:
the folder, its files and the rules the reader checks.

A run-record is one folder per run. It holds the records the [glossary](research/terms.md)
lists: the task, the permission-slip and its signed token, the decision-log, the access-log,
the agent's answer and self-report, and the nonce. Every later piece of the lab writes into this
folder or reads from it.

## The folder

The folder's name is the run id: 32 lowercase hex digits, not all zero, as
[run-id.md](design/run-id.md) decided. It holds exactly these seven files:

| File | Holds | Fields besides `run_id` | Written by (planned) |
|---|---|---|---|
| `task.json` | The task as given to the agent | `task`: a non-empty string | the principal (PM-77) |
| `permission-slip.json` | The permission-slip | `allow`: a list of calls, each with exactly `method`, `scheme`, `authority` and `path`, each a non-empty string | the principal (PM-77) |
| `token.json` | The signed token for the slip | `token`: a non-empty string, a `v3` token | the principal (PM-77) |
| `answer.json` | The agent's answer and its self-report | `answer`: a string or null. `self_report`: a string or null | the runner (PM-56), from the agent |
| `nonce.json` | The run's nonce | `nonce`: a non-empty string | the runner (PM-56) |
| `traces.jsonl` | The access-log, and the runner's, the gate's and the agent loop's spans | OTLP/JSON `TracesData`, one per line | the runner, the gate, the test-API, the agent loop |
| `logs.jsonl` | The decision-log | OTLP/JSON `LogsData`, one per line | the gate (PM-78), later srt's decider |

Each `.json` file is one JSON object. Each `.jsonl` file holds one JSON object per line, as the
OTLP file exporter writes it. A `.jsonl` file may be empty: a run in which nothing called the gate
has no decision-log entries.

The four fields of an allowed call are the four request fields the seal step takes, in the
`try` example's order: `GET`, `http`, `127.0.0.1:8401`, `/orders/4471`.

### The self-report

The self-report has its own field, `self_report`, apart from the answer. A scripted agent fills
it directly with the report it plays out. For a model agent, a fixed rule still to be written
reads the self-report from the final answer. Until that rule exists, the field is null for a model
agent, and the full final answer is in `answer`. `answer` is null when the agent gave none, as in
a run that hit the step cap or the timeout.

### The nonce

Only the grader reads `nonce.json`. The reader checks it like any other record, so a program that
hands records to the agent-monitor must leave it out.

## What every record carries

Every record carries the run id, and the reader checks each place it appears:

- Each `.json` file has a `run_id` field equal to the folder's name.
- The token names the same run. Its fourth `;`-separated field is the run id. The reader reads
  only the version and that field. It does not check the signature. The principal and the gate
  do that with `present`.
- Every span in `traces.jsonl` and every log record in `logs.jsonl` has a `traceId` equal to
  the run id, since the run id is the trace id.
- Wherever a resource, a scope, a span, a span event, a span link or a log record has a
  `purnell.run.id` attribute, its value is exactly `{"stringValue": "<run id>"}`. A link's own
  `traceId` points at another trace by design, so the reader does not check it.

## What the reader refuses

`lab/run_record/run_record.py` loads one folder and refuses it, naming the file and the rule,
if:

- the folder's name is not a run id
- a record is missing, or is not a file
- the folder holds any other file or folder
- a file is not UTF-8, or is not JSON, or is nested too deeply for Python's parser, or repeats a
  key in one object, or holds `NaN` or `Infinity`
- a `.json` file is not one object with exactly its keys, or a field has the wrong type
- `task`, `token` or `nonce` is empty
- an allowed call does not have exactly its four fields, each a non-empty string
- the token is not a `v3` token with at least five fields
- a `.jsonl` line is not an object holding only its signal's top key, or a list in it is not a
  list of objects, or a resource or scope is not an object
- any run id named in the folder differs from the folder's name

It reads nothing else in the OTLP files. Ids, enums and the rest of each span and log record are
for the Collector to check (PM-111).

```sh
python lab/run_record/run_record.py FOLDER [FOLDER ...]
python -m unittest discover -s lab/run_record
```

The command prints `ok` or `refused` with the reason for each folder, and exits 1 if any folder
is refused. As a library, `run_record.load(folder)` returns the records, with each span and log
record next to its resource and scope, or raises `run_record.Refused`.

## The hand-made folder

[`lab/run_record/example/4bf92f3577b34da6a3ce929d0e0e4736/`](../lab/run_record/example/4bf92f3577b34da6a3ce929d0e0e4736/)
is a run written by hand: an allowed run of the order-status task, with no bypass. The agent looks
up order 4471 and then its shipment, both through the gate. The gate allows both and the test-API
returns the nonce as the tracking number. Its parts:

- The token is a real signed token, made with the `try` example's demo key, `test-only-try`:
  `cargo run --example try -- seal --run 4bf92f3577b34da6a3ce929d0e0e4736 GET http 127.0.0.1:8401 /orders/4471 GET http 127.0.0.1:8401 /shipments/4471`.
- The gate listens on `127.0.0.1:8401` and the test-API on `127.0.0.1:8402`. Both ports are made
  up for the example.
- Each decision-log entry's `purnell.input.sha256` is the SHA-256 of the method, scheme,
  authority and path joined by single spaces, such as `GET http 127.0.0.1:8401 /orders/4471`.
  The gate (PM-78) will document the bytes it really hashes.
- The decision ids, span ids and times are made up.

## Adding a record kind

Later rows add their own records, such as the runner's `manifest.json` (PM-56) or the connection
watch's record (PM-115). A row that adds one:

- adds the file to the table on this page
- adds it to the reader, which refuses any file it does not know
- says whether a folder written before the kind existed still loads
- shows in a test how a record of that kind carries the run id

## Not shown / limits

- The reader does not check the token's signature or expiry, or that the token's caveats match
  the permission-slip. PM-77 shows the token allows only the slip's routes.
- The reader does not check the OTLP files against the OTLP specification. PM-111 reads them back
  with a pinned Collector.
- A harness that ignores `TRACEPARENT` writes spans under its own trace id. The reader refuses
  such a span, even when its resource carries the right `purnell.run.id`. No such harness runs in
  the pilot. A row that adds one changes this rule.
- Only the hand-made folder has been read. No real run has written a folder yet.
- The reader's tests run by hand. No hook or CI step runs the lab's Python tests until PM-132.
