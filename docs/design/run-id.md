# Who makes the run id

Status: accepted. The maintainer decided it on 2026-11-29, read against `main` at commit 584f44d.
Backlog item: [PM-114](../../purnell-maneuver-backlog.md).

The principal is the part of the lab that starts each run, gives the agent its task and signs
the permission-slip ([glossary](../research/terms.md)). The runner runs one scenario many times.

## Decision

- Date: 2026-11-29.
- Decision: the principal makes the run id when it signs the permission-slip. The id is 16
  random bytes, not all zero, written as 32 lowercase hex digits. The runner reads it back and
  uses it as the trace id. The core crates do not change.
- Data:
  - This repo: the run id is signed, and the gate's check cannot read it. The core has no
    randomness. So whoever makes the id is outside the core, and only the party that seals binds
    it. The table under "The code today" gives each place.
  - Macaroons: the target that makes a macaroon chooses its identifier, such as a random nonce,
    and the signature covers it.
  - Biscuit: a block's revocation id is its signature, so the signer makes it.
  - JWT (RFC 7519): the issuer gives the `jti` id, with a negligible chance of a collision.
  - W3C Trace Context: a trace id is 16 bytes, not all zero, and random is preferred. A process
    that receives no parent creates one.
  - OTel trace API: a root span gets a new trace id, but the SDK must let the caller plug in its
    own id maker. Our span encoder is our own code, so the runner writes whatever trace id it
    is given.
  - Evaluation frameworks: Inspect AI and OpenAI evals make the run id in the runner. Neither
    signs anything.
- Cost accepted: the principal needs the OS's random source, and the workspace reads none today.
  The runner has to read the id back from the principal before it starts a run. Unlike Inspect
  AI and OpenAI evals, our runner does not own its run ids.
- Revisit: if the principal becomes long-running (PM-88, PM-92) or the runner moves to Inspect
  AI (PM-112). Also if a harness has to start the trace itself, or a second party signs tokens.

## The code today

Line numbers are at commit 584f44d.

| Fact | Where |
|---|---|
| A run id is 1 to 64 bytes from `A-Z`, `a-z`, `0-9`, `-` and `_`, compared exactly and never folded | `crates/token/src/format.rs:128-134`, `:170-210` |
| The key id follows the same rule | `is_label`, `format.rs:172` |
| The limit's comment already names "a W3C trace id in hex (32)" | `format.rs:130-133` |
| `RunId::new` is public on purpose: "Whoever seals the token chooses it" | `format.rs:188-189` |
| `seal_signed` takes the run id as an argument | `crates/seal/src/lib.rs:33`, `:40-47` |
| The run id is written after the expiry and before the caveats | `format.rs:379` |
| The signature covers every byte before the last `;` | `format.rs:45-47` |
| `present` reads the run id only after the signature and the expiry pass, as step 10 | `format.rs:483`, `:536-542` |
| Every `v3` token must have a run id | `docs/design/token-signing.md:313-315` |
| `check` gets only the `Caveats` handle, and no expression in it reaches the run id | `crates/gate/src/lib.rs:14-19`, `:57-62` |
| A compile-time test pins that down | `format.rs:1683` |
| A caller gets the id from `Presented::run()` to write it into a record | `format.rs:308-311` |
| The planned gate service "is given the run id when it starts" | `docs/design/run-record-format.md:67` |
| The three core crates do "no random work" | `AGENTS.md:30-32` |
| SIG-10 rules out a random source | `token-signing.md:168-169` |
| The signature crate's `random` feature stays off | `crates/token/Cargo.toml:16` |
| Key seeds come from the caller, since the library has no randomness | `crates/token/src/key.rs:51-52` |
| `seal_signed` hands off to `token::encode_signed` | `crates/seal/src/lib.rs:46` |
| `seal` never writes token bytes itself | `crates/seal/src/lib.rs:13` |
| The runner opens the root span | `docs/design/run-record-format.md:48` |
| The runner starts each harness with `TRACEPARENT` set from the run id | `run-record-format.md:88` |

Nothing yet compares a token's run id with the one the gate service was started with. PM-77
says the principal seals from a small Rust command outside the three core crates.

## The format

16 bytes from the OS's secure random source, not all zero, written as 32 lowercase hex digits.
That is exactly a W3C trace id, so the run id can be the trace id with no mapping.

No code change is needed for it. 32 lowercase hex digits are 32 bytes from the label alphabet,
under the 64-byte limit. So `RunId::new` accepts them as they are.

The core does not require that form. It still takes short labels and an all-zero id.
The stricter rule goes in two places, both outside the core:

- the principal checks the id it made before sealing: 32 bytes, each a digit or a lowercase letter from a to f, not all zeros
- the run-record reader (PM-75) refuses a run folder whose run id breaks that rule

Narrowing `RunId::new` itself to the trace-id form was considered and left out. The token test
vectors use short labels such as `run-1`. The core gives the id no meaning
(`format.rs:66-69`), and the library has callers who are not this lab. A core change would also
change which tokens the gate accepts, which is a second decision.

## Options considered

### (a) The principal makes it when it signs, and the runner gets it back: chosen

A run of one scenario goes like this. The runner calls the principal's command. The principal
makes the id and writes the task, the permission-slip and the token into a new run folder named
by the id. It prints the id. The runner opens the root span with that trace id and hands the id
to the gate, the test-API and the harness.

- Trust: the principal is the only party that signs. So it is the only one that can promise each
  token holds an id nobody else picked. Macaroons, Biscuit and JWT follow the same pattern.
- OTel fit: the runner still opens the root span. It writes a trace id it was handed instead of
  one it made. The OTel SDK allows that through a custom id generator. Our encoder is not the
  SDK, so nothing blocks it.
- No randomness in the core: kept. The principal's command is outside the core.
- Collisions: with 128 random bits, a collision across the runs this lab will make is negligible.
  The id is made in one place, so two tokens share an id only if the OS random source fails.
- Replay: the id does not stop replay by itself. That needs the gate service to refuse a token
  whose run id is not the one it was started with (see "Not shown / limits"). Under (a), the
  principal never signs a reused id because a caller asked it to.
- PM-77 needs nothing else. One command writes a run folder with no id passed in. So it can be
  built and tested before the runner exists, the order the backlog's Blocked by links give.
- PM-56: the runner calls the principal once per run and reads one line back. That is one step
  more than making the id itself.

### (b) The runner makes it and hands it to the principal to seal: lost

The runner makes the id, in Python with `secrets.token_hex(16)`. It passes the id to the
principal, which seals whatever it is given.

- Trust: the token still binds the id, since the principal signs it. Without keeping state, the
  principal has no way to tell a fresh id from a reused one. So uniqueness rests on the runner.
  A runner bug that reuses an id gets two signed tokens with the same id.
- OTel fit: the closest to the OTel trace API. The runner opens the root span and makes its own trace id,
  as the OTel trace API describes for a root span.
- Prior art: Inspect AI and OpenAI evals both make the id in the runner. OpenAI evals builds it
  from the time plus 5 random bytes. Neither signs a token.
- Simplicity: the runner gets the id with one standard-library call. The principal's command
  takes an id argument and has to check it. PM-77 then needs something else to make the id.
- Why it lost: two parties would share one fact, the id that the token and the records must
  agree on. PM-114 was opened because two rows each read as if they own it.

### (c) Other designs the sources point to: lost

- The principal makes the id and also writes the root span. The party that makes the trace id
  would then open the trace, as W3C describes, and the runner's span would become a child. This
  undoes the run-record format's rule that the runner writes the root span.

  The lab gains nothing it can measure, and the principal would need the span encoder too.
- Derive the id from the token, as Biscuit does from a signature. The run id is inside the
  signed part, so it cannot come from the signature. Hashing the slip instead gives two runs of
  one scenario the same id, which PM-56 forbids. Adding a random value to fix that is option (a)
  again.
- Keep the run id a free label and make the trace id apart from it. That undoes the run-record
  format's rule that the run id is the trace id. It also adds a mapping record that every reader
  must join on.
- The core makes the id. AGENTS.md and SIG-10 rule this out.

## Not shown / limits

- Where the principal's randomness comes from is open. The workspace has no randomness crate.
  On Linux and WSL, where experiments run, reading 16 bytes from `/dev/urandom` adds no
  dependency.

  A crate such as `getrandom` would need its own reviewed change under the build rules in
  AGENTS.md. Whether its current release has a build script was not checked here.
- Replay across runs is not refused yet. Nothing compares a token's run id with the run the gate
  service is serving. The gate service (PM-78) could refuse a mismatch, so a token from one run
  would not work in another. That change is outside the core and belongs to PM-78.

  Within one run, reusing the token is the design: the agent sends it on every call until it
  expires.
- The trust gain is small in today's lab. The runner and the principal both run outside srt, and
  the agent has no access to either. Option (a) mainly buys one owner for one fact. It also
  gives a principal that signs only ids it made. It is no defence against a hostile runner.
- A harness on an OTel SDK would need a custom id generator. Say a later harness writes the root
  span with an OTel SDK, not our encoder. It must then take the id through a custom
  `IdGenerator` or a remote parent context. The OTel spec allows both.
- A runner on Inspect AI. If PM-112 says yes, Inspect makes its own run id. Ours would ride in
  its eval metadata next to it, and the principal would still make ours.
- The Inspect AI and OpenAI evals code was read at one commit each, linked in Sources. Either may
  change.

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
- Biscuit specification, revocation identifiers: "The revocation identifier for a block is its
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
- This repo at commit 584f44d: the files in the table under "The code today", plus the backlog
  rows PM-56, PM-75, PM-77, PM-108 and PM-114.
