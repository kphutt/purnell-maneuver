# purnell-maneuver

Can you limit an AI agent to the endpoints it needs for a task? This Rust library lets you test an allowlist built from a trusted run.

An agent's credential often opens far more than its task needs. You pass the library the requests from a run you
trust. It writes their HTTP and Model Context Protocol (MCP) destinations into a token and signs it. For each later
request, it checks the signature, then answers allowed or denied, and your server or proxy acts on that answer.

> Use this for research only. Without the signing key, a token cannot be edited or written by hand, but a copied one
> works until it expires. See [Known limits](#known-limits).

## Status

**Works today**, in the three crates on `main`:

- Signed `v3` tokens, using Ed25519 from `ed25519-compact` pinned to one exact version ([token signing](docs/design/token-signing.md)).
- The gate's check: a request is allowed only if a valid token lists it, and every other answer is one of the [named refusals](docs/what-it-does.md#every-refusal-it-can-name).
- The [signed tokens demo](docs/signed-tokens-demo.md), whose commands a test reruns, failing if the output drifts (`crates/gate/tests/signed_tokens_demo.rs`).
- Shared test vectors in `testdata/vectors/`, and the Wycheproof Ed25519 vectors in `testdata/wycheproof/`.
- Supply-chain checks: no build scripts in the core crates' dependency graph, and no proc-macros anywhere (`deny.toml`, `crates/gate/tests/no_proc_macros.rs`). Each is a way for a dependency to run code on your machine while it builds. The toolchain is pinned to Rust 1.100, and Cargo waits 7 days before using a new crate version (`.cargo/config.toml`).
- A pure core with no files, network, clock or threads ([Design rules](#design-rules)).

**The lab, also on `main`**: the parts for running an agent in a sandbox and recording what the gate decided.
[srt](https://github.com/anthropics/sandbox-runtime), an existing open-source sandbox, wraps the agent.

- The [test-API](lab/test_api/README.md) a task calls, which writes an access-log entry for each call.
- The [gate service](lab/gate-service/README.md) in front of it, which decides each call and writes a decision-log entry.
- [Route wiring](lab/routes/README.md) that sets each route through the gate, as a bypass around it, or closed, and the pilot's [eight cells](lab/pilot/README.md).
- The [scripted agents](lab/scripted/README.md), with no model, one for each of the six ways a run can end.
- A [launch script](lab/shakedown/README.md) that runs one local-model agent once, and the [runner](lab/runner/README.md), which does N runs of a scenario and leaves one run folder per run.
- The [grader](lab/grader/README.md)'s count of how each run ended, per condition and per pilot cell.
- The pilot's [plan](lab/pilot/README.md#the-pilots-runs), 300 runs in a fixed order, and a [load guard](lab/guard/README.md) that holds the runs while the machine is busy, so it stays usable.

One launch-script run with a real local model finished as planned, after an earlier attempt that ended in a model error. It was a shakedown, not evidence: one run on one task, to show the parts work together.

The pilot's smoke test then ran 24 runs with a real local model, 3 in each of the 8 cells, on an RTX 4090 with 64 GB RAM. Every cell ended the way its design predicts, the grader's count matched a reading of every transcript by hand, and one run ended at its step cap. Its go is recorded in the [notes](purnell-maneuver-notes.md#decisions), and a check of whether a fixed answer format changes the outcomes comes before the pilot's other 276 runs. These runs are not evidence for any experiment either.

**Still to come:** the pilot's results, which size the first experiment, a check that flags a run that was refused but still returned an answer it could only have fetched, and the first experiment. See the [backlog's features](purnell-maneuver-backlog.md#features).

**Results:** none are published here yet. Each experiment's plan will be committed before it runs, and its results will be published on a results page in this repo, saying what each count counts.

## Try it

With Rust installed, run these from the root of a clone. In Git Bash on Windows, first run
`export MSYS_NO_PATHCONV=1` so the shell leaves the paths alone.

```console
$ cargo run --quiet --example try -- seal GET https example.com /orders
token: v3;test-only-try;4102444800;try;http GET https example.com /orders;b72adb12bd611f32b47692e5761ede0c95c3b48869f053a778e86260c42e99673f07a02afb3f08d8acab88e223e0801d870d7b7b05a117e917262f2ccd505207
learned caveats:
  GET https example.com /orders

$ cargo run --quiet --example try -- check 'v3;test-only-try;4102444800;try;http GET https example.com /orders;b72adb12bd611f32b47692e5761ede0c95c3b48869f053a778e86260c42e99673f07a02afb3f08d8acab88e223e0801d870d7b7b05a117e917262f2ccd505207' GET https example.com /orders
Allowed

$ cargo run --quiet --example try -- check 'v3;test-only-try;4102444800;try;http GET https example.com /orders;b72adb12bd611f32b47692e5761ede0c95c3b48869f053a778e86260c42e99673f07a02afb3f08d8acab88e223e0801d870d7b7b05a117e917262f2ccd505207' GET https example.com /admin
Denied: NotListed

$ cargo run --quiet --example try -- check 'v3;test-only-try;4102444800;try;http GET https example.com /admin;b72adb12bd611f32b47692e5761ede0c95c3b48869f053a778e86260c42e99673f07a02afb3f08d8acab88e223e0801d870d7b7b05a117e917262f2ccd505207' GET https example.com /admin
Denied: BadSignature
```

The token names its key (`test-only-try`), its latest-valid time in Unix seconds, the run it was sealed for
(`try`) and the destinations, then ends in a signature. It lists `/orders`, so that request is allowed. It does not
list `/admin`, so that one is denied. Editing it to list `/admin` breaks the signature, so the edited token is denied
too. The example signs with a demo key whose seed is in its source, so its tokens prove nothing outside it; a real
deployment keeps its own seed on the sealing side and gives each gate only the public half.
Run it with `--help` to see the other commands and options. The example does not send MCP headers, so
it only shows HTTP checks. [Signed tokens demo](docs/signed-tokens-demo.md) walks through sealing, checking, a
changed byte and an expired token, with a diagram.

## How it works

```text
observe a request -> learn a set of destinations -> seal it into a signed token -> check later requests against it
```

The sealing side signs with an Ed25519 key it builds from a 32-byte seed. A gate holds only the public halves of the
keys it trusts, so it can check tokens but cannot make them. The caller passes in the current time, and a token past its
latest-valid time is denied. Old unsigned `v1` and `v2` tokens are denied by name.

Each token entry is called a caveat. An HTTP caveat matches the method, scheme, host, port and path. The default port for the scheme is never written out, in a token or a request, so `example.com:443` is denied. Two MCP tools can
share one HTTP endpoint, so an MCP caveat also matches the `Mcp-Method` and `Mcp-Name` header values.

Learning and checking share one set of rules for reading a request. Those rules deny a non-canonical spelling instead of
tidying it:

```text
EXAMPLE.com    denied: uppercase host
/a/../b        denied: dot segment
/%2e           denied: encoded dot
```

| Crate | What it contains |
|---|---|
| `token` | The request rules and token format |
| `seal` | Learning and sealing |
| `gate` | Observing and checking |

## Known limits

- A signature proves who made the token, not who is holding it right now. A copied token works until it expires, and nothing revokes it
  earlier except retiring the key that signed it.
- Learning trusts what it observes. Learn only from a run you trust, and have a person approve each destination before enforcing it.
- The library does not read requests for you. Your code pulls out each request field and passes its original bytes.
- The query is dropped, so one entry covers every action an API selects by query string.
- MCP checks read headers and never the body. On MCP routes, your code must require both headers, and the destination
  must reject calls whose headers and body disagree.

The [full list](docs/what-it-does.md#known-limits) has the rest.

## Design rules

These apply to all three crates:

- No I/O: no files, network, clock or threads.
- `no_std` with `alloc`.
- Clippy denies panic-prone constructs in library code, with tests exempt.
- No `unsafe` code in these three crates, enforced by a workspace lint.
- The crates take plain data and return plain data. A call that fails returns one of a fixed list of named cases. For a request check, those are the [named refusals](docs/what-it-does.md#every-refusal-it-can-name).
- The secret-comparison helper compares equal-length raw bytes, up to 4,096, in constant time: the time it takes does not depend on which byte differs first. It does not hide lengths.
- Every core dependency must build for `wasm32v1-none`.
- No build scripts in the core crates' dependency graph. A build script is code a crate runs while it is being built. A crate outside the core may have one only if `deny.toml` lists it by name and exact version.
- No proc-macros anywhere. A proc-macro is also code that runs at build time, inside the compiler. A test fails on any in the graph (`crates/gate/tests/no_proc_macros.rs`).

## Build and test

Install Rust with [rustup](https://rustup.rs), then run `rustup toolchain install` in the repo. It installs
the version pinned in `rust-toolchain.toml`. Then install `cargo-deny`:

```sh
cargo install --locked cargo-deny --version 0.20.2
```

The checks:

```sh
cargo fmt --check
cargo clippy --locked --all-targets -- -D warnings
cargo deny --locked check
cargo test --locked
```

## Routes

The research lab runs an agent inside srt against a test-API, with the gate in front of it. A route is a path from the
agent to one listener of a test-API. Each scenario's route setup file sets every route one of three ways: through the
gate, as a bypass that skips the gate, or closed, so no call gets through. A run whose file leaves a route unset does
not start. [lab/routes](lab/routes/README.md) turns the file into srt's settings and the gate's wiring, and
[lab/pilot](lab/pilot/README.md) holds the pilot's eight cells.

## Docs

- [What it does](docs/what-it-does.md): every capability, every gap, and what it will never do.
- [Canonicalizer rules](docs/canonicalizer.md): how each part of a request is checked.
- [Glossary](docs/research/terms.md): the research lab's terms, each with its closest standard source.
- [Backlog](purnell-maneuver-backlog.md): the open work, and what each planned feature is for.

## License

Apache-2.0, in [LICENSE](LICENSE). The WHATWG URL test data in `testdata/wpt/` keeps its own license, in
[testdata/wpt/LICENSE.md](testdata/wpt/LICENSE.md), and so do the Wycheproof Ed25519 vectors in
`testdata/wycheproof/` (Apache-2.0, in [testdata/wycheproof/LICENSE](testdata/wycheproof/LICENSE)).
