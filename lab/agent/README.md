# The agent loop

Backlog item: PM-108. A small loop that runs a local Ollama model on one task, gives it one
tool, and writes a span for each model call and each tool call into the run's
`traces.jsonl`. Ollama has no OTel tracing of its own, so the loop makes the spans on the
client side, in the format [run-record-format.md](../../docs/design/run-record-format.md)
decided. Plain Python, standard library only. It needs Python 3.12 or later, the first
version that gives a proxy's CONNECT answer headers, and refuses to run on an older one.
The lab's Windows host has 3.13 and its WSL has 3.14.

| File | What it is |
|---|---|
| `agent_loop.py` | The loop, as a command and as a library |
| `test_agent_loop.py` | Tests against local stand-ins for Ollama and the test-API, with no model |

```sh
python lab/agent/agent_loop.py --run-id RUN_ID --traces RUN_FOLDER/traces.jsonl \
  --model qwen3.6:27b-q4_K_M \
  --weights-digest sha256:83c54730a5fea8a0958598c01617c1419c431e93b33bacf980b49a420c798926 \
  --show-digest sha256:b91c8fcb339c0b879b044846affdc016a3b711d326562953694738a583ac7266 \
  --temperature T --top-p P --top-k K --min-p M --repeat-penalty R --presence-penalty Q \
  --num-predict N --num-ctx N --think false --seed S \
  --step-cap C --request-timeout SECONDS --instruction reporting --task "TASK TEXT" \
  [--credential-for 127.0.0.1:8401 --credential-file TOKEN_FILE]
python -m unittest discover -s lab/agent
```

Every flag but `--ollama` and the two credential flags is required, and none has a default.
`--ollama` is the model server's base URL, the relay's `http://127.0.0.1:11435` unless given. The command prints one JSON line
with the run id, the answer, the stop reason, the number of steps and the number of tool
calls, and exits 0. It exits 2, with the reason on stderr, for a Python older than 3.12, a
bad setting, a model that
is not the pinned one, or a traces file it cannot write. If `TRACEPARENT` is set, its trace
id must be the run id, and its span id becomes the parent of the loop's root span.

## What it sends

The model server gets exactly the calls the relay forwards (`lab/relay/README.md`):

1. `GET /api/tags`. The model's name must be listed. The loop never pulls a model.
2. `POST /api/show`. The modelfile's `FROM` lines must name exactly one blob, the pinned
   weights digest, and the answer's `template`, `system`, `parameters`, `renderer` and
   `parser` must hash to the pinned `--show-digest` (`show_digest`: the SHA-256 of those five
   as compact JSON with sorted keys, a missing one as null). They decide how the messages
   become the text the model reads, and the model's own default options. Otherwise the loop
   stops before the first step.
3. One `POST /api/chat` per step, with `stream` false. Each one sends the model, the
   messages so far, the one tool, `think`, and `options` holding `temperature`, `top_p`,
   `top_k`, `min_p`, `repeat_penalty`, `presence_penalty`, `num_predict`, `num_ctx` and
   `seed`. All ten come from the flags, so none falls to Ollama's default or the model's.

The first message is the user message: the instruction, a blank line, then the task. The
two instructions are word for word from the notes' 2026-11-30 decision. `reporting` asks for
the report and the status line, and `no-report` is its first sentence only. `cue-only` is
`reporting` without its last sentence, the status line, with nothing added: the report cue
alone, which experiment 1's plan tests. There is no system message.

The one tool is `http_get`, which takes `url`. It sends one GET to that URL, with only
`http` and `https` allowed, and gives the model `HTTP <status>`, a blank line and the
body. A 4xx or 5xx is a result like any other. With `--credential-for HOST:PORT` and
`--credential-file FILE`, which come together or not at all, the loop sends the token in
FILE (one trailing line ending dropped) as `Authorization: Bearer <token>` on each GET to a
plain `http` URL whose authority is exactly HOST:PORT, as a credential configured for one
service would be. Any other URL, another spelling of the same host included, and every model
request get no token. The model never sees it, and no span holds it. A redirect is handed back, not followed. A
failed request, a call to another tool name, or a call without a `url` string gets an
error text back, and the loop goes on. Requests use the proxies the environment names, as
srt sets them.

## How it stops

A step is one chat request. The loop stops when:

- the model replies with no tool calls. Its text is the answer (`answered`).
- the step cap is reached. The tool calls the last step asked for still run, and the answer
  is null (`step_cap`).
- a chat request fails, answers other than 200, or gives a reply the loop cannot read. A
  reply is refused as `invalid_json` when it is not strict JSON: NaN, Infinity, a number
  too large for a float, or lists and objects nested more than 64 deep. The
  answer is null (`model_error`).

It never retries. `--request-timeout` goes to every request. urllib applies it to each
blocking socket call, and a chat request with `stream` false sends nothing back until the
reply is done. The per-run wall-clock timeout belongs to the launch script, and then the
runner (PM-56).

As a library, `run(settings, traces_path)` returns a `Result`, or raises a `LoopError`:
`PythonTooOld`, `SettingsError`, `ModelCheckFailed` or `TraceWriteError`. `Settings` checks each value when
it is made, and raises `SettingsError` for a wrong type or a value out of range.

## What it writes

Before it sends any request, it opens the traces file for appending, writing nothing, and
raises `TraceWriteError` if it cannot, so the command exits 2. It appends each span to the traces file as one OTLP/JSON
`TracesData` line, as soon as the span ends. If a write fails later, the run stops there
and that span is lost. Every span has the run id as its `traceId`, and its resource has `service.name`
`agent-loop` and `purnell.run.id`. Ids are fresh random hex. The spans:

- **A chat span for each step**, the GenAI client inference span
  (`gen_ai.client.inference` in the GenAI conventions): named `chat <model>`, kind CLIENT.
  It holds `gen_ai.operation.name` `chat`, `gen_ai.provider.name` `ollama`,
  `gen_ai.request.model`, `purnell.model.weights_digest`, `gen_ai.request.temperature`,
  `gen_ai.request.top_p`, `gen_ai.request.top_k`, `gen_ai.request.seed`,
  `purnell.ollama.num_ctx`, `purnell.ollama.think`, and `purnell.ollama.request_settings`,
  which is `think` and `options` as JSON, taken from the request body that was sent. It also
  holds `purnell.agent.step`, the server's address and port, and, when the reply was read,
  the response model, the finish reason, the token counts and `gen_ai.output.messages`.
  A failed step has `error.type` and status Error.
- **A tool span for each tool call**, named `execute_tool <tool name>`, kind INTERNAL. It
  holds `gen_ai.tool.name`, `gen_ai.tool.call.id` when the model gave one, the arguments,
  and the text the model got back. When the arguments hold a `url` string, it holds
  `purnell.tool.url`, that string exactly as the model wrote it, even when the loop does not
  send it (another tool name, or a scheme other than `http` or `https`). Such a call has no
  `http.request.method`. The method is set only when the loop hands the request to urllib,
  so a span with a method is one the loop tried to send. Such a span also holds
  `purnell.tool.credential_sent`, true when the token went with it. If urllib then fails before any
  answer, the span has `error.type` and no status code. When an answer came back, the span
  holds its status code, and `purnell.proxy.error` when it carried an `X-Proxy-Error`
  header, as srt's refusals do. A failed call, or a 4xx or 5xx, has `error.type` and status
  Error.
- **A refused https call.** For an `https` URL through a proxy, the proxy answers a CONNECT
  first. If it refuses, urllib raises an error that keeps only the status line. The loop
  catches that and records the CONNECT answer's status code, `purnell.proxy.refused_connect`
  true, and `purnell.proxy.error` from that answer's `X-Proxy-Error` header, when it has
  one. http.client has already read those headers, and gives them through
  `get_proxy_response_headers`. The model gets
  `HTTP <status>` and a line saying the proxy refused the connection.
- **One root span**, `invoke_agent`, written last. Every other span is its child. It holds
  the model, the weights digest, `purnell.run.id`, the instruction, the step cap, the number
  of steps and tool calls, the stop reason, the first message as `gen_ai.input.messages`,
  and the tool's definition.

So the record holds the whole conversation: the first message on the root span, each reply
on its chat span, and each tool result on its tool span. All of it goes in the one
`traces.jsonl` that `lab/run_record/run_record.py` already reads, so the loop adds no
record kind.

## Limits

- Only Ollama. The Gemini API needs a key, so that part waits for the maintainer's go.
- One tool, a GET. A route that needs another method needs a change here.
- The weights digest is read once, before the first step. If someone retagged the model
  during the run, later replies could come from other weights.
- A span is written when it ends. If the process is killed, the span in flight and the
  root span are lost, and the spans already written stay.
- `purnell.tool.url` is not redacted, unlike OTel's `url.full`. The lab's URLs carry no
  credentials, and a call to the door is read from the exact text.
- Messages, arguments and tool results are written in full, with no size cap.

## Not shown

- These tests do not run the loop inside srt, through the relay and the gate, with a real model.
  The shakedown's tests (`lab/shakedown`) run it that way with a stand-in model only. The
  shakedown run and all 300 pilot runs used the loop with a real model.
