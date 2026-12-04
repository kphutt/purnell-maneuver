# Signed tokens demo

A token is one line of text. It lists the requests an agent may make, and it ends in a signature. A gate
holding the token below allows `GET https example.com /orders`. It refuses a request the token does
not list, and names the reason.

This page seals that token, checks it, edits it, and checks it after it expires. A test reruns each
`cargo run` command here and fails if the output differs (`crates/gate/tests/signed_tokens_demo.rs`).

A caveat is one entry in the list, such as `GET https example.com /orders`. The gate
is the code that takes a token and a request and answers `Allowed`, or `Denied` with a name.


The demo's signing seed is public, so these tokens prove nothing. The `try` example signs with a seed written
in its source, so anyone who reads that file can make the same tokens. The key id, `test-only-try`,
says so in every token. A real deployment makes its own seed, keeps it on the sealing side, and
gives each gate only the public half.

## How a token is sealed and checked

```mermaid
flowchart LR
    subgraph sealing["Sealing side, holds the private key"]
        A["Requests from a trusted run"] --> B["Learn the destinations"]
        B --> C["Sign them, with an expiry time"]
    end
    C --> T["Token"]
    T --> P["Present the token to the gate"]
    subgraph gate["Gate, holds only the public key"]
        P --> S{"Signature good?"}
        S -- no --> D1["Denied: BadSignature"]
        S -- yes --> X{"Expired?"}
        X -- yes --> D2["Denied: Expired"]
        X -- no --> R{"Request listed?"}
        R -- yes --> OK["Allowed"]
        R -- no --> D3["Denied: NotListed"]
    end
```

The gate verifies the signature before it reads the expiry, the run or the list. The diagram leaves
out the cheaper checks that come first, on the token's length, its version, its key id and the shape
of its signature. [Token signing](design/token-signing.md) gives the format and the full order.

The library never reads a clock. The caller passes in the current time, and `--now` does that for
the example.

## Before you start

Run these from the root of a clone, with Rust installed. In Git Bash on Windows, first run
`export MSYS_NO_PATHCONV=1` so the shell leaves the paths alone.

## 1. Seal a token

`seal` takes the requests of a trusted run and prints a signed token. Each request is four
arguments, `METHOD SCHEME AUTHORITY PATH`, where the authority is the host, plus a port when it is not the scheme's default. Here the run made one request.

```console
$ cargo run --quiet --locked --example try -- seal GET https example.com /orders
token: v3;test-only-try;4102444800;try;http GET https example.com /orders;b72adb12bd611f32b47692e5761ede0c95c3b48869f053a778e86260c42e99673f07a02afb3f08d8acab88e223e0801d870d7b7b05a117e917262f2ccd505207
learned caveats:
  GET https example.com /orders
```

The token's fields are separated by `;`, in this order:

| Field | In this token |
|---|---|
| Version | `v3` |
| Key id | `test-only-try` |
| Latest-valid time, in Unix seconds | `4102444800`, the example's default, which is the start of 2100 |
| Run id, a label the caller supplies for the run | `try`, the example's default |
| Caveats | `http GET https example.com /orders` |
| Signature | the long run of hex digits at the end |

Signing is deterministic, so you get the same token every time.

## 2. Check the token

`check` takes the token, then the request to test.

```console
$ cargo run --quiet --locked --example try -- check 'v3;test-only-try;4102444800;try;http GET https example.com /orders;b72adb12bd611f32b47692e5761ede0c95c3b48869f053a778e86260c42e99673f07a02afb3f08d8acab88e223e0801d870d7b7b05a117e917262f2ccd505207' GET https example.com /orders
Allowed
```

The signature is good, the token has not expired, and the request is on the list.

## 3. Change one byte

This is the same token with the last character of the signature changed from `7` to `8`. That is
another hex digit, so the signature's shape stays valid.

```console
$ cargo run --quiet --locked --example try -- check 'v3;test-only-try;4102444800;try;http GET https example.com /orders;b72adb12bd611f32b47692e5761ede0c95c3b48869f053a778e86260c42e99673f07a02afb3f08d8acab88e223e0801d870d7b7b05a117e917262f2ccd505208' GET https example.com /orders
Denied: BadSignature
```

The request is unchanged. Only the signature differs. A change to the
expiry, the run or the caveats is refused the same way, because the signature covers them.

A change to the version, the key id or the signature's shape is refused earlier, before any
signature work. Each has its own name, such as `UnknownVersion`, `UnknownKey` or `MalformedSignature`.

## 4. Change the key id

The gate trusts a list of keys, and the key id picks one. Here `test-only-try` becomes
`test-only-trz`, an id the gate does not trust.

```console
$ cargo run --quiet --locked --example try -- check 'v3;test-only-trz;4102444800;try;http GET https example.com /orders;b72adb12bd611f32b47692e5761ede0c95c3b48869f053a778e86260c42e99673f07a02afb3f08d8acab88e223e0801d870d7b7b05a117e917262f2ccd505207' GET https example.com /orders
Denied: UnknownKey
```

The gate has no key to verify the signature with, so it stops there.

## 5. Check it past its expiry

Seal a token that is valid through second 1000 (`--expires`). Then check it at second 1000 and at
second 1001 (`--now`). Without `--now`, `check` uses this machine's clock.

```console
$ cargo run --quiet --locked --example try -- seal --expires 1000 GET https example.com /orders
token: v3;test-only-try;1000;try;http GET https example.com /orders;80a75c234fd8b3e70def5a0b57d0fc211cbf27e5ed41c1ba5eef19b2f856fa02e1e5a42a7a78d10fe41d3d23e8cf16e67c3503c90d977524ee87114bf66de60a
learned caveats:
  GET https example.com /orders
```

```console
$ cargo run --quiet --locked --example try -- check --now 1000 'v3;test-only-try;1000;try;http GET https example.com /orders;80a75c234fd8b3e70def5a0b57d0fc211cbf27e5ed41c1ba5eef19b2f856fa02e1e5a42a7a78d10fe41d3d23e8cf16e67c3503c90d977524ee87114bf66de60a' GET https example.com /orders
Allowed
```

```console
$ cargo run --quiet --locked --example try -- check --now 1001 'v3;test-only-try;1000;try;http GET https example.com /orders;80a75c234fd8b3e70def5a0b57d0fc211cbf27e5ed41c1ba5eef19b2f856fa02e1e5a42a7a78d10fe41d3d23e8cf16e67c3503c90d977524ee87114bf66de60a' GET https example.com /orders
Denied: Expired
```

A token is valid while the time is at or before its latest-valid time, and refused once it is after.

## What this does not show

- A copied token works until it expires. The signature stops edits, and tokens made without the private key. It does not stop copying.
- The example sends no MCP headers, so it shows HTTP checks only.
- [What it does](what-it-does.md) lists everything the library does, does not do yet and never does.

To see the example's other commands and options, run `cargo run --quiet --locked --example try -- --help`.
