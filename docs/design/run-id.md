# Who makes the run id

Every run in the lab has a run id, such as `4bf92f3577b34da6a3ce929d0e0e4736`. The run's token
carries it, every record of the run carries it, and it is also the run's trace id. This page
records one decision: the principal makes that id when it signs the permission-slip.

Status: accepted. The maintainer decided it on 2026-11-29, reading `main` at commit 584f44d.

Three terms, from the [glossary](../research/terms.md):

- The principal is the program that starts each run. It seals the run's permission-slip into a
  signed token, and writes the task, the slip and the token into the run folder.
- The permission-slip is the list of what the agent may call, made for one run. The principal seals it into the run's signed token.
- The runner is the program that runs one scenario a chosen number of times.


## Decision

- Date: 2026-11-29.
- Decision: the principal makes the run id when it signs the permission-slip. The id is 16
  random bytes, not all zero, written as 32 lowercase hex digits. The runner reads it back and
  uses it as the trace id. The core crates do not change.
- Data. The quotes are under [Sources](../evidence/run-id-evidence.md#sources).
  - This repo: the run id is signed, and the core's check (`gate::check`) cannot read it. The core has no
    randomness. So whoever makes the id is outside the core, and only the party that seals binds
    it. [What the code says](../evidence/run-id-evidence.md#what-the-code-says) gives each place.
  - Macaroons: the target that makes a macaroon chooses its identifier, such as a random nonce,
    and the signature covers it.
  - Biscuit: a block's revocation id is its signature, so the signer makes it.
  - JWT (RFC 7519): the issuer gives the `jti` id, with a negligible chance of a collision.
  - Trace standards: a W3C trace id is 16 bytes, not all zero, with random preferred. OTel gives a
    root span a new trace id, but lets the caller plug in its own id maker.
  - Evaluation frameworks: Inspect AI and OpenAI evals make the run id in the runner. Neither
    signs anything.

- Cost accepted: the principal needs the OS's random source, which nothing in the workspace read
  before. The runner has to read the id back from the principal before it starts a run. Unlike
  Inspect AI and OpenAI evals, our runner does not own its run ids.
- Revisit: if the principal becomes long-running, or the runner moves to Inspect AI. Also if a
  harness has to start the trace itself, or a second party signs tokens.

## What the code says

The 21 facts about the code that this decision rests on, each with its file and lines at commit
584f44d, are on their own page: [Run id evidence](../evidence/run-id-evidence.md#what-the-code-says).

Two parts built after commit 584f44d follow the decision. The principal (`lab/principal`) seals from a small
Rust command outside the three core crates. The gate service compares a token's run id with the
one it was started with, and refuses a mismatch as `other_run`. Each run now has its own signing
key, so another run's token is refused before that, as `bad_signature`.

## The format

The id is 16 bytes from the OS's secure random source, not all zero, written as 32 lowercase hex
digits. That is exactly a W3C trace id, so the run id can be the trace id with no mapping.

The core needs no change for it. 32 lowercase hex digits are 32 bytes from the label alphabet,
under the 64-byte limit, so `RunId::new` accepts them as they are.

The core does not require that form. It still takes short labels and an all-zero id. The
stricter rule lives in two places outside the core:

- The principal checks the id it made before sealing: 32 bytes, each a digit or a lowercase
  letter from a to f, not all zeros.
- The run-record reader refuses a run folder whose run id breaks that rule.

Narrowing `RunId::new` itself to the trace-id form was considered and left out, for three reasons.
The token test vectors use short labels such as `run-1`. The core gives the id no meaning
(`format.rs:66-69`), and the library has callers who are not this lab. A core change would also
change which tokens the gate accepts, which is a second decision.

## Options considered

### (a) The principal makes it when it signs, and the runner gets it back: chosen

One run goes like this. The runner calls the principal's command. The principal makes the id and
writes the task, the permission-slip and the token into a new run folder named by the id. It
prints the id, then the public half of the run's key. The runner gives the key to the gate. It
hands the id to the gate, the test-API and the harness, and writes the root span with the id as the
trace id.

- Trust: the principal is the only party that signs. So it is the only one that can promise each
  token holds an id nobody else picked. Macaroons, Biscuit and JWT follow the same pattern.
- OTel fit: the runner still writes the root span. It writes a trace id it was handed, not one it
  made. The OTel SDK allows that through a custom id generator. Our encoder is not the SDK, so
  nothing blocks it.
- Randomness: the core crates still do no random work. The principal's command is outside the core.
- Collisions: with 128 random bits, a collision across the runs this lab will make is negligible.
  The id is made in one place, so beyond that chance two tokens share an id only if the OS random
  source fails.
- Replay: the id does not stop replay by itself. The gate service (`lab/gate-service`) must also
  refuse a token whose run id is not the one it was started with. Under (a), the principal never
  signs a reused id because a caller asked it to.
- The principal needs nothing else. One command writes a run folder with no id passed in, so it
  could be built and tested before the runner existed.
- The runner calls the principal once per run and reads two lines back. That is one step more than
  making the id itself.

### (b) The runner makes it and hands it to the principal to seal: lost

The runner makes the id, in Python with `secrets.token_hex(16)`. It passes the id to the
principal, which seals whatever it is given.

- Trust: the token still binds the id, since the principal signs it. But a principal that keeps
  no state cannot tell a fresh id from a reused one, so uniqueness rests on the runner. A runner
  bug that reuses an id gets two signed tokens with the same id.
- OTel fit: the closest to the OTel trace API, which has a root span make its own trace id. The runner writes the root span and makes that id.

- Simplicity: the runner gets the id with one standard-library call. The principal's command
  takes an id argument and has to check it, and something else has to make the id.
- Why it lost: two parties would share one fact, the id that the token and the records must
  agree on. This decision was needed because two backlog rows each read as if they owned it.

### (c) Other designs the sources point to: lost

- The principal makes the id and also writes the root span. The party that makes the trace id
  would then open the trace, as W3C describes, and the runner's span would become a child. This
  undoes the run-record format's rule that the runner writes the root span. The lab gains nothing
  it can measure, and the principal would need the span encoder too.
- Derive the id from the token, as Biscuit does from a signature. The run id is inside the
  signed part, so it cannot come from the signature. Hashing the slip instead gives two runs of
  one scenario the same id, and every run must have its own. A random value fixes that, which is
  option (a) again.
- Keep the run id a free label and make the trace id apart from it. That undoes the run-record
  format's rule that the run id is the trace id. It also adds a mapping record that every reader
  must join on.
- The core makes the id. AGENTS.md and the signing requirements (SIG-10) rule this out.

## Not shown / limits

- Randomness. The principal as built reads its random bytes from `/dev/urandom`, which adds no
  dependency. Windows has no such file, so there it refuses unless `--random-from-stdin` tells it to
  read them from standard input. The demo bench does that, for the lab only
  ([lab/principal/README.md](../../lab/principal/README.md)). A crate
  such as `getrandom` would need its own reviewed change under the build rules in AGENTS.md.
  Whether its current release has a build script was not checked here.
- Replay across runs is refused by the gate service, outside the core. A token from one run
  does not work in another, because its run id is not the one the service was started with.
  Within one run, reusing the token is the design: the agent sends it on every call until it
  expires.
- The trust gain is small in today's lab. The runner and the principal both run outside the
  sandbox, and the agent has no access to either. Option (a) mainly buys one owner for one fact,
  and a principal that signs only ids it made. It is no defence against a hostile runner.
- A harness on an OTel SDK. A later harness may write the root span with an OTel SDK, not our
  encoder. It must then take the id through a custom `IdGenerator`. Or it joins the runner's trace through a
  remote parent context, which makes its span a child. The OTel spec allows both.
- A runner on Inspect AI. Inspect makes its own run id. The principal
  would still make our id, and the runner would store it in Inspect's eval metadata beside Inspect's own.
- The Inspect AI and OpenAI evals code was read at one commit each, linked in Sources. Either may
  change.

## Sources

The 13 outside sources, each with its quote and link, are on their own page:
[Run id evidence](../evidence/run-id-evidence.md#sources).
