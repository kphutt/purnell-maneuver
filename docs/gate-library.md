# The gate library

The gate decides each call with a small Rust library, in three crates. This page is its reference: what works today,
an example to run, how it works, the design rules and how to build and test it. The
[README](../README.md#the-gate-library) says what the library is for.

> Use this for research only. Without the signing key, no one can change a token or make a new one that passes the
> check, but a copied one works until it expires. Read the [known limits](#known-limits) first.

The gate checks the signed token's signature and expiry, then checks each call against the destinations the token
lists. Each entry is a caveat, a condition written into the token. A caveat allows one HTTP destination, or one Model
Context Protocol (MCP) destination when the caller passes MCP facts. The lab's gate passes no MCP facts, so it checks
every call as plain HTTP. A caveat matches the method, scheme, host, port and path, plus the MCP method and name for
an MCP call.

The library can also learn destinations from requests the caller passes in from a run it trusts, and seal them into a
token. A gate can then hold later runs' calls through it to those destinations. The lab makes a new
signing key for each run, from a random seed (the secret the key is made from) that it never writes down.

## What works today

In the three crates on `main`:

- Signed `v3` tokens, using Ed25519 from `ed25519-compact` pinned to one exact version
  ([token signing](design/token-signing.md)).
- The check that allows a request only if a valid token lists it. Every other answer is one of the
  [refusals listed in What it does](what-it-does.md#every-refusal-it-can-name).
- The [signed tokens demo](signed-tokens-demo.md), whose commands a test reruns, failing if the output drifts
  (`crates/gate/tests/signed_tokens_demo.rs`).
- Shared test vectors in `testdata/vectors/`, and the Wycheproof Ed25519 vectors in `testdata/wycheproof/`.
- A toolchain pinned to Rust 1.100, and a Cargo that waits 7 days before using a new crate version
  (`.cargo/config.toml`).
- The [design rules](#design-rules) below, which hold in all three crates.

[What it does](what-it-does.md) lists every capability, every gap, and what the library will never do.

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

The token starts with its format version, `v3`. It then names its key, its latest-valid time, the run it was sealed
for and the destinations, and ends in a signature. The time is in Unix seconds (seconds since 1 January 1970, UTC).

The third command checks `/admin`, which the token does not list. The fourth edits the token to list `/admin`,
which breaks the signature.

The example's signing seed is in its source, so its tokens prove nothing outside the example. A real
deployment keeps its seed secret on the sealing side and gives each gate only the public half, as the lab does.

The example takes no MCP header values, so it only shows HTTP checks. Its `--help` lists the other commands and options.
The signed tokens demo walks through sealing, checking, a changed byte and an expired token, with a diagram.

## How it works

```text
observe a request -> learn a set of destinations -> seal it into a signed token -> check later requests against it
```

| Crate | What it contains |
|---|---|
| `token` | The request rules and token format |
| `seal` | Learning and sealing |
| `gate` | Observing and checking |

The sealing side signs with an Ed25519 key it builds from a 32-byte seed. A gate stores only the public halves of the
keys it trusts, so it can check tokens but cannot make them. The caller passes in the current time, and a token past
its latest-valid time is denied. Old unsigned `v1` tokens are denied by name. So are `v2` tokens.

An HTTP caveat matches the method, scheme, host, port and path. The default port for the scheme is never written out,
in a token or a request, so an HTTPS request to `example.com:443` is denied. Two MCP tools can share one HTTP
endpoint, so an MCP caveat also matches the `Mcp-Method` header value. It matches `Mcp-Name` too.

Learning and checking share one set of [rules for reading a request](canonicalizer.md). Apart from leaving out
the query string, those rules never fold two different spellings into one. A spelling they do not accept is denied,
such as:

```text
EXAMPLE.com    denied: uppercase host
/a/../b        denied: dot segment
/%2e           denied: encoded dot
```

## What a check costs

A gate takes two steps for each request. `present` checks the token's signature and expiry, and `check` compares the
request with the token's list. These are median times on one desktop computer (AMD Ryzen 7 7800X3D, Windows 11, Rust
1.100.0):

| Step | A list of 1 call | A list of 200 calls |
|---|---|---|
| `present` | about 37 µs | about 49 µs |
| `check`, allowed or refused | about 0.7 µs | about 97 µs |

`check` reads the whole list again for every request, so its time grows with the list. With 200 calls, the most
of this example's length that fit in a token, it takes longer than the signature. Both steps together took about
0.15 milliseconds.

`cargo run --release --locked --example bench_check` times them on your machine. It fails if a median is over five
times the baseline written in its source. These times leave out your own code that reads the request, and the network.

## Known limits

- A valid signature shows that a trusted key signed the token, not who is holding it now. Until it expires, a copied
  token works. Retiring the key that signed it revokes (cancels) it sooner, along with every other token that key signed.
- Learning keeps one entry per distinct destination the caller passes in, even ones the service refused. Learn only
  from a run you trust, and have a person approve each destination before enforcing it.
- The library does not read requests for you. Your code pulls out each request field and passes its original bytes.
- The query string (the part of a web address after `?`) is left out of the match. So an API that picks its action
  from the query string cannot be limited per action.
- MCP checks read headers and never the body. On MCP routes, your code must require both `Mcp-Method` and a
  nonempty `Mcp-Name`, and refuse a call that names no tool or resource. Pass both as MCP facts, so the call is
  not checked as plain HTTP. The destination must reject calls whose headers and body disagree.

The [full list](what-it-does.md#known-limits) has the rest.

## Design rules

These apply to all three crates:

- No I/O: no files, network, clock or threads.
- `no_std` with `alloc`.
- No panic-prone constructs in library code, denied by Clippy, with tests exempt.
- No `unsafe` code, enforced by a workspace lint.
- Plain data in, plain data out. A call that fails returns one of a fixed list of named cases.
- The secret-comparison helper compares equal-length raw bytes, up to 4,096, with no early exit. It does not hide
  lengths.
- Every core dependency must build for `wasm32v1-none`.
- Only approved build scripts in the core crates' dependency graph. A build script runs while a crate is built, with
  the full rights of whoever builds it. The core has three, through its ML-DSA signature library: `num-traits` 0.2.19,
  `cpufeatures` 0.3.2 and `libc` 0.2.191. A test fails on any other (`crates/gate/tests/no_proc_macros.rs`). A crate
  outside the core may have one only if `deny.toml` lists it by name and exact version.
- No proc-macros anywhere. A proc-macro also runs at build time, inside the compiler. A test fails on any in the
  graph (`crates/gate/tests/no_proc_macros.rs`).

## Build and test

Install Rust with [rustup](https://rustup.rs), then run `rustup toolchain install` in the repo. It installs the
version pinned in `rust-toolchain.toml`. Then install `cargo-deny` and run the checks:

```sh
cargo install --locked cargo-deny --version 0.20.2
cargo fmt --check
cargo clippy --locked --all-targets -- -D warnings
cargo deny --locked check
cargo test --locked
```
