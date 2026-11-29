# Signed tokens demo

This page shows a signed token being sealed, checked, edited and checked after it expired. Every command
below is real. The output under it is what the command prints, and
`crates/gate/tests/signed_tokens_demo.rs` runs each command and fails if the output drifts.

Three words are used throughout:

- A **token** is a line of text. It lists the destinations an agent may reach, and ends in a signature.
- A **caveat** is one entry in that list, such as `GET https example.com /orders`.
- The **gate** is the code that takes a token and a request and answers `Allowed` or `Denied` with a name.

**The demo key is public, so these tokens prove nothing.** The `try` example signs with a fixed seed
written in its source, and anyone who reads that file can make the same tokens. The key id,
`test-only-try`, says so in every token. A real deployment makes its own seed, keeps it on the sealing
side, and gives each gate only the public half. See [token signing](design/token-signing.md) for the format
and the order of checks.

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

The gate checks the signature before it reads the expiry, the run or the list. Before that it reads only the
token's length, version, key id and the shape of the signature, so an edit that breaks one of those is refused
first under its own name, such as `UnknownVersion`, `UnknownKey` or `MalformedSignature`. An edit to the expiry,
the run or the destinations is refused as `BadSignature`. The diagram leaves those earlier refusals out. The
library never reads a clock: the caller passes in the current time, and `--now` does that for the example.

## Before you start

Run these from the root of a clone, with Rust installed. In Git Bash on Windows, first run
`export MSYS_NO_PATHCONV=1` so the shell leaves the paths alone.

## 1. Seal a token

`seal` takes the requests of a trusted run, one per `METHOD SCHEME AUTHORITY PATH`, and prints a signed token.
Here the run made one request.

```console
$ cargo run --quiet --locked --example try -- seal GET https example.com /orders
token: v3;test-only-try;4102444800;try;http GET https example.com /orders;b72adb12bd611f32b47692e5761ede0c95c3b48869f053a778e86260c42e99673f07a02afb3f08d8acab88e223e0801d870d7b7b05a117e917262f2ccd505207
learned caveats:
  GET https example.com /orders
```

The token has these fields, separated by `;`: the version (`v3`), the key id (`test-only-try`), the latest-valid
time in Unix seconds (`4102444800`, the example's default, which is the start of 2100), the run it was sealed for
(`try`), the destinations, and the signature. Signing is deterministic, so you get the same token every time.

## 2. Check the token

`check` takes the token, then the request to test.

```console
$ cargo run --quiet --locked --example try -- check 'v3;test-only-try;4102444800;try;http GET https example.com /orders;b72adb12bd611f32b47692e5761ede0c95c3b48869f053a778e86260c42e99673f07a02afb3f08d8acab88e223e0801d870d7b7b05a117e917262f2ccd505207' GET https example.com /orders
Allowed
```

The request is on the token's list, the signature is good and the token has not expired, so it is allowed.

## 3. Change one byte

This is the same token with the last character of the signature changed from `7` to `8`, another hex digit, so its shape stays valid.

```console
$ cargo run --quiet --locked --example try -- check 'v3;test-only-try;4102444800;try;http GET https example.com /orders;b72adb12bd611f32b47692e5761ede0c95c3b48869f053a778e86260c42e99673f07a02afb3f08d8acab88e223e0801d870d7b7b05a117e917262f2ccd505208' GET https example.com /orders
Denied: BadSignature
```

The request is the same one that was allowed a moment ago. Only the signature differs, so the gate refuses.
A change to the expiry, the run or the destinations does the same, because the signature covers them. A change to
the version, the key id or the signature's shape is refused before any signature work, under its own name, such as
`UnknownVersion`, `UnknownKey` or `MalformedSignature`.

## 4. Change the key id

The gate trusts a list of keys, and the key id picks one. Here the id `test-only-try` is changed to `test-only-trz`,
which the gate does not trust.

```console
$ cargo run --quiet --locked --example try -- check 'v3;test-only-trz;4102444800;try;http GET https example.com /orders;b72adb12bd611f32b47692e5761ede0c95c3b48869f053a778e86260c42e99673f07a02afb3f08d8acab88e223e0801d870d7b7b05a117e917262f2ccd505207' GET https example.com /orders
Denied: UnknownKey
```

There is no key to check the signature with, so the gate stops there. This is the order of checks in
[token signing](design/token-signing.md).

## 5. Check it past its expiry

Seal a token that is valid only until second 1000 (`--expires`), then check it at second 1000 and at second 1001
(`--now`). Without `--now`, `check` uses this machine's clock.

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

- A copied token works until it expires. The signature stops edits and hand-written tokens, not copying.
- The example sends no MCP headers, so it shows HTTP checks only.
- [What it does](what-it-does.md) lists everything the library does, does not do yet and never does.

Run the example with `--help` to see the other commands and options.
