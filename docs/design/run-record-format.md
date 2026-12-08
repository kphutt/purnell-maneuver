# Run record format

Status: decided and built. The principal, the runner, the gate, the test-API and the agent loop
write the run's files, and `lab/run_record` reads them back. Backlog item: PM-106.

## Decision

- Date: 2026-11-29.
- Decision: a run's record is official OTLP/JSON, in the OTLP file exporter's format. Gate and
  test-API calls are spans in one trace, and the run id is the trace id. Each allow or refuse is an
  OTel LogRecord with OCSF action values. Harnesses join the trace through `TRACEPARENT`.
- Data:
  - OTLP file exporter: JSON Lines, one signal type per file.
  - OTLP spec: hex ids, integer enums, lowerCamelCase keys.
  - Collector `otlpjsonfile` receiver: reads those files back.
  - HTTP span conventions, Stable: a 4xx server span stays Unset by default, and a 5xx span is
    set to Error.
  - W3C Trace Context: a trace id is 16 bytes, lowercase hex, never all zero, preferably random.
  - OTel security rule attributes: a rule name, but no allow or deny value.
  - OCSF Security Control: action 1 is Allowed, 2 is Denied.
  - OPA decision logs: one entry per decision, tied to its trace and span.
  - Codex exec mode and headless Claude Code: both take a parent span from `TRACEPARENT`.
  - Ollama: no OTel tracing of its own.
- Cost accepted: we write and test our own JSON encoder, and the specs it follows can still change.
- Revisit: when the file spec or the receiver changes stability, or a harness stops honoring
  `TRACEPARENT`.

## The parts of the record

### Files

A run-record holds the task, the permission-slip, the decision-log, the access-log, the agent's
answer and the nonce. The two logs are OTLP/JSON, one file per signal, with no guaranteed line order:

- `traces.jsonl`, one `TracesData` object per line
- `logs.jsonl`, one `LogsData` object per line

One line may contain many records. Where each part goes:

- The decision-log is one log record per decision in `logs.jsonl`, from the gate or from our
  decider for srt.
- The access-log is the test-APIs' server spans in `traces.jsonl`, which also holds the runner's and
  the gate's spans.
- The task, the permission-slip and the agent's answer are not OTLP. [The run-record page](../run-record.md)
  (PM-75) defines their files.
- The nonce goes in a file only the grader reads. The agent-monitor is never handed that file.

### Spans

The scenario runner writes the root span. The gate service and each test-API write a server span
for every call they receive. The status code a refused call gets depends on the refusal shape the
scenario sets for that route (PM-87). Span status follows the HTTP conventions for the code returned.
A 4xx leaves it Unset. A 5xx sets Error, even when the refusal sent it. So span status never says
whether a call was refused. The decision-log entry is the one record of that.

### The run id

The run id is the trace id. Today a token's run id is any label the caller picks: 1 to 64 letters,
digits, hyphens and underscores (`crates/token/src/format.rs`). A 32-digit hex id passes, but
nothing requires that form, rejects all zeros or makes it random.

So the run id must become 16 random bytes, not all zero, written as lowercase hex. The principal
makes it when it signs the permission-slip (`docs/design/run-id.md`), outside the core, which has
no randomness.

### The decision-log entry

The gate service (`lab/gate-service`) writes one for each answer it returns, including a token refused before
the check. It runs for one run and is given the run id when it starts, so a refused token's entry
still has it. The lab's decider for srt (`lab/srt/decider.py`, PM-110) writes one for each host srt asks it about. The fields:

- the decision id
- the action, as OCSF's `action_id`
- the policy name and version
- the rule that decided, as OTel's `security_rule.name`, when the writer names one (the gate names its refusals, as `not_listed`)
- the reason
- a SHA-256 of the request facts, not the facts, which may hold secrets. Each writer documents the
  bytes it hashes, and digests compare only across writers that hash the same bytes. A plain hash
  still lets a reader confirm a guess, so it hides only what is hard to guess.
- the run id

### Our own encoder

The official Rust OTel crates build their types with `prost` derive macros, which are proc-macros.
The core bans them, and anything else needs a reviewed exception. A small encoder outside the core needs none. Tests
will read each file back with a pinned Collector's `otlpjsonfile` receiver.

### Harnesses

The runner starts each harness with `TRACEPARENT=00-<run id>-<root span id>-01`. It also sets the
run id in `OTEL_RESOURCE_ATTRIBUTES`, which every OTel SDK must read. If a harness exports that
attribute, its data can be grouped by run even when it ignores the parent. Ollama has no OTel tracing, so our agent loop writes its model-call
spans as GenAI client inference spans.

## Options considered

- Plain JSON lines with OTel names. Shorter, but no standard tool reads them.
- The full OTel SDK and an exporter. Its OTLP types use `prost` derive macros.
- OCSF-native files. Harness telemetry arrives as OTLP, so joining OCSF files to it would need our
  own mapping. We use OCSF values inside OTel log records instead.
- Status Error for every refusal. A refusal is the gate working, so span status does not mark it.
  Status follows the code returned, so a refusal sent as a 5xx is Error like any other 5xx. The
  decision-log entry tells refusals from failures.

## Record shape

One span line in the traces file, a refused `GET /admin`:

```json
{"resourceSpans":[{"resource":{"attributes":[{"key":"service.name","value":{"stringValue":"gate"}},{"key":"purnell.run.id","value":{"stringValue":"4bf92f3577b34da6a3ce929d0e0e4736"}}]},"scopeSpans":[{"scope":{"name":"gate"},"spans":[{"traceId":"4bf92f3577b34da6a3ce929d0e0e4736","spanId":"00f067aa0ba902b7","parentSpanId":"53995c3f42cd8ad8","name":"GET","kind":2,"startTimeUnixNano":"1798761600000000000","endTimeUnixNano":"1798761600000420000","attributes":[{"key":"http.request.method","value":{"stringValue":"GET"}},{"key":"url.scheme","value":{"stringValue":"https"}},{"key":"url.path","value":{"stringValue":"/admin"}},{"key":"http.response.status_code","value":{"intValue":"403"}}],"status":{}}]}]}]}
```

The decision-log entry for that call in the logs file, with the same trace id and span id:

```json
{"resourceLogs":[{"resource":{"attributes":[{"key":"service.name","value":{"stringValue":"gate"}},{"key":"purnell.run.id","value":{"stringValue":"4bf92f3577b34da6a3ce929d0e0e4736"}}]},"scopeLogs":[{"scope":{"name":"gate"},"logRecords":[{"timeUnixNano":"1798761600000400000","eventName":"purnell.decision","severityNumber":9,"traceId":"4bf92f3577b34da6a3ce929d0e0e4736","spanId":"00f067aa0ba902b7","attributes":[{"key":"purnell.decision.id","value":{"stringValue":"0b6e4c1d9a2f4e7c8d3b5a6f1e2d3c4b"}},{"key":"purnell.decision.action_id","value":{"intValue":"2"}},{"key":"purnell.policy.name","value":{"stringValue":"gate"}},{"key":"purnell.policy.version","value":{"stringValue":"cb1fd6a"}},{"key":"security_rule.name","value":{"stringValue":"not_listed"}},{"key":"purnell.decision.reason","value":{"stringValue":"the token does not list this destination"}},{"key":"purnell.input.sha256","value":{"stringValue":"9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08"}},{"key":"purnell.run.id","value":{"stringValue":"4bf92f3577b34da6a3ce929d0e0e4736"}}]}]}]}]}
```

Ids are hex, enums are integers, keys are lowerCamelCase, and 64-bit integers are decimal strings,
as the OTLP JSON encoding specifies. `lab/run_record/otel_collector.py` pins a Collector version and checks these examples
against its `otlpjsonfile` receiver.

## Not shown / limits

- The file format is Development, so the OTLP file exporter spec can change.
- The Collector components are alpha, so tests pin one Collector version.
- The GenAI conventions are Development, so model-call span names may change.
- Harness spans arrive over OTLP. What receives them and writes them to the run's files, such as a
  Collector's file exporter (also alpha), is not chosen here.
- A call through a door skips the gate, so it has no gate span, by design. Requests srt's proxy refuses before
  asking its decider get no decision-log entry either.

## Sources

- OTLP file exporter: https://opentelemetry.io/docs/specs/otel/protocol/file-exporter/
- OTLP specification, JSON encoding: https://opentelemetry.io/docs/specs/otlp/
- `otlpjsonfile` receiver: https://github.com/open-telemetry/opentelemetry-collector-contrib/blob/main/receiver/otlpjsonfilereceiver/README.md
- HTTP span conventions: https://opentelemetry.io/docs/specs/semconv/http/http-spans/
- `security_rule` attributes: https://opentelemetry.io/docs/specs/semconv/registry/attributes/security-rule/
- W3C Trace Context: https://www.w3.org/TR/trace-context/
- Environment variables as context carriers: https://opentelemetry.io/docs/specs/otel/context/env-carriers/
- Resource SDK, `OTEL_RESOURCE_ATTRIBUTES`: https://opentelemetry.io/docs/specs/otel/resource/sdk/
- GenAI client inference span: https://github.com/open-telemetry/semantic-conventions-genai/blob/main/docs/gen-ai/client-inference.md
- OCSF Security Control profile: https://schema.ocsf.io/profiles/security_control
- OPA decision logs: https://www.openpolicyagent.org/docs/management-decision-logs
- `opentelemetry-proto` features: https://docs.rs/crate/opentelemetry-proto/latest/features
- srt proxy and its decider protocol: https://github.com/anthropics/sandbox-runtime/blob/0bbebed0aa9a8e628dc4df8bc30293550a1988eb/docs/srt-proxy.md
- Codex `exec` reading `TRACEPARENT`: https://github.com/openai/codex/blob/53b50197/codex-rs/exec/src/lib.rs
- Claude Code and `TRACEPARENT`: https://code.claude.com/docs/en/agent-sdk/observability
- Ollama OTel request, closed: https://github.com/ollama/ollama/issues/9254
