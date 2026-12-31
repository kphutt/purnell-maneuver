# Run id evidence

This page holds the evidence behind [Who makes the run id](../design/run-id.md): what the code
says, and the outside sources with their quotes.

## What the code says

Line numbers are at commit 584f44d.

2026-12-31: tokens have since moved to `v4`, signed with ML-DSA-65 and no longer with Ed25519. The table still
describes commit 584f44d.

| Fact | Where |
|---|---|
| A run id is 1 to 64 bytes from `A-Z`, `a-z`, `0-9`, `-` and `_`, compared exactly and never folded | `crates/token/src/format.rs:128-134`, `:170-210` |
| The key id follows the same rule | `is_label`, `format.rs:172` |
| The limit's comment already names "a W3C trace id in hex (32)" | `format.rs:130-133` |
| `RunId::new` is public on purpose: "Whoever seals the token chooses it" | `format.rs:188-189` |
| `seal_signed` takes the run id as an argument | `crates/seal/src/lib.rs:33`, `:40-47` |
| The run id is written after the expiry and before the caveats | `format.rs:379` |
| The signature covers a fixed label and every token byte before the last `;` | `format.rs:45-47` |
| `present` reads the run id only after the signature and the expiry pass, as step 10 | `format.rs:483`, `:536-542` |
| Every `v3` token must have a run id | `docs/design/token-signing.md:313-315` |
| `check` gets only the `Caveats` handle, and no expression in it reaches the run id | `crates/gate/src/lib.rs:14-19`, `:57-62` |
| A test pins that down from inside the crate. The compile error another crate gets is recorded beside it as a command to run, not automated | `format.rs:1670-1689` |
| A caller gets the id from `Presented::run()` to write it into a record | `format.rs:308-311` |
| The gate service "is given the run id when it starts" | `docs/design/run-record-format.md:67` |
| The three core crates do "no random work" | `AGENTS.md:30-32` |
| The signing requirements rule out a random source (SIG-10) | `token-signing.md:168-169` |
| The signature crate's `random` feature stays off | `crates/token/Cargo.toml:16` |
| Key seeds come from the caller, since the library has no randomness | `crates/token/src/key.rs:51-52` |
| `seal_signed` hands off to `token::encode_signed` | `crates/seal/src/lib.rs:46` |
| `seal` never writes token bytes itself | `crates/seal/src/lib.rs:13` |
| The runner writes the root span | `docs/design/run-record-format.md:48` |
| The runner starts each harness with `TRACEPARENT` set from the run id | `run-record-format.md:88` |

## Sources

Each quote is 25 words or fewer. Each link was fetched again and each quote checked on
2026-11-29.

- W3C Trace Context, trace-id: "used to uniquely identify a distributed trace through a system".
  Also "All bytes as zero ... is considered an invalid value."
  https://www.w3.org/TR/trace-context/#trace-id
- W3C Trace Context, no traceparent received: "the vendor creates a new trace-id and parent-id
  that represents the current request." https://www.w3.org/TR/trace-context/
- W3C Trace Context, on random ids: "Randomly generated value of trace-id SHOULD be preferred
  over other algorithms." https://www.w3.org/TR/trace-context/
- OTel trace API: implementations "MUST generate a new TraceId for each root span created."
  https://opentelemetry.io/docs/specs/otel/trace/api/
- OTel trace SDK, ID generators: "The SDK MUST provide a mechanism for customizing the way IDs are
  generated." https://opentelemetry.io/docs/specs/otel/trace/sdk/
- OTel environment variables as context carriers: a parent "injects context into the copy when
  spawning child processes". Also "Child-process startup is the point where context is
  extracted." https://opentelemetry.io/docs/specs/otel/context/env-carriers/
- Birgisson et al., Macaroons, NDSS 2014, sections II and IV.A. A macaroon "is minted by a target
  service principal". Key identifiers "can be implemented, e.g., using random nonces". The
  signature is "a chained-MAC signature over the macaroon identifier id, as well as each of the
  caveats". https://www.ndss-symposium.org/wp-content/uploads/2017/09/04_3_1.pdf
- Biscuit specification, revocation identifiers:  "The revocation identifier for a block is its
  signature (as it uniquely identifies the block)". https://doc.biscuitsec.org/reference/specifications
- RFC 7519 section 4.1.7, on `jti`: it "MUST be assigned in a manner that ensures that there is a
  negligible probability" of reuse. Cited as prior art only.
  https://www.rfc-editor.org/rfc/rfc7519#section-4.1.7
- Inspect AI, `eval()` makes the run id with `run_id = uuid()`.
  https://github.com/UKGovernmentBEIS/inspect_ai/blob/757a35f8939733f3014d61d95ed3c972db0aab70/src/inspect_ai/_eval/eval.py#L837
- Inspect AI, the eval spec: `run_id` is "Unique run id", next to an eval id and a task id. The
  task log makes a task id with `uuid()` when none is given.
  https://github.com/UKGovernmentBEIS/inspect_ai/blob/757a35f8939733f3014d61d95ed3c972db0aab70/src/inspect_ai/log/_log.py#L1148-L1164
  and https://github.com/UKGovernmentBEIS/inspect_ai/blob/757a35f8939733f3014d61d95ed3c972db0aab70/src/inspect_ai/_eval/task/log.py#L294
- Inspect AI, sample ids: the dataset author gives each sample an optional id. Or the `auto_id`
  option will "Assign an auto-incrementing ID for each sample."
  https://github.com/UKGovernmentBEIS/inspect_ai/blob/757a35f8939733f3014d61d95ed3c972db0aab70/src/inspect_ai/dataset/_sources/csv.py#L79
- OpenAI evals, `RunSpec.__post_init__`: the run id is the time to the second plus a suffix.
  The suffix is 5 bytes from `os.urandom`.
  https://github.com/openai/evals/blob/8eac7a7de5215c907fbddc30efdaf316913eccdd/evals/base.py#L85-L89
- This repo at commit 584f44d: the files in the table above, plus the
  backlog rows this decision touched.
