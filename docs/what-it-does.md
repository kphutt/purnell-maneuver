# What purnell-maneuver does, and what it does not

`purnell-maneuver` includes a small Rust library that checks whether a client may call an HTTP or MCP destination.
Your code sends it each request and enforces its answer. You also give it the destinations of a run you trust, and it
signs the list of them into a token. Later it allows a request only if a valid token lists it.

Say the trusted run made one request, `GET https example.com /orders`, written as its method,
scheme, authority and path. The gate is
the code that checks each later request against the token. With that run's token it answers as
below. The `try` example prints these answers, and each refusal also has a stable
lowercase name, [listed here](#every-refusal-it-can-name).

| Request | Answer | Why |
|---|---|---|
| `GET https example.com /orders` | `Allowed` | The token lists it. |
| `GET https example.com /orders?page=2` | `Allowed` | The query is dropped on purpose. |
| `GET https example.com /orders/7` | `Denied: NotListed` | A match is exact. There are no prefixes. |
| `GET https EXAMPLE.com /orders` | `Denied: MalformedHost` | A second spelling is refused, never tidied. |
| `GET https example.com:443 /orders` | `Denied: MalformedPort` | The default port must be left out. |

The library is small enough for this page to list everything, in three lists:

1. What it does today. If a capability is not on this list, the library does not have it.
2. What it does not do yet. These are known gaps.
3. What it will never do. These limits come from the design, not from unfinished work.

The tests behind list 1 are on their own page,
[What stands behind each capability](evidence/what-it-does-tests.md). 

## Terms

| Term | Meaning |
|---|---|
| request | Four fields: method, scheme, authority and path, with any query. An MCP request adds two header values. |
| MCP | The Model Context Protocol. Many MCP calls share one HTTP endpoint. Its HTTP transport mirrors a call's method and name from the body into two headers, `Mcp-Method` and `Mcp-Name`, and an `mcp` destination needs both. |
| destination | What one request reduces to. For HTTP: a method, a scheme, a host, a port and a path. The code calls it a target. |
| canonical | Written in the one spelling the rules accept. The canonicalizer turns a request into a destination, or refuses it. |
| caveat | One destination, as an entry in a list. A caveat set is the list. |
| learn | Build a caveat set from the requests of a trusted run. |
| seal | Sign a caveat set into a token. The sealing side holds the private key. |
| token | The signed list, as one line of text. |
| latest-valid time | The token's expiry: the last second, in Unix time, at which it is valid. |
| gate | The code that takes a token and a request and answers `Allowed` or a named refusal. It holds only public keys. |
| run id | A label in the token naming the run it was sealed for. The caller chooses it. The library gives it no meaning. |

## The whole public surface

Nine free functions, in three crates. There are no others.

```text
gate::observe
gate::check
gate::compare_secrets
seal::seal_signed
token::canonicalize
token::learn
token::encode_signed
token::present
token::lists
```

Most callers use `gate` and `seal`. `token` holds what the two share: the canonicalizer, the caveat
types and the token format. `seal` re-exports `token::learn` and `gate` re-exports `token::present`,
so an ordinary caller touches `token` only for its types.

Everything else the crates export is a type, a method on a type, a named error case or a constant.

## 1. What it does

### Reading a request

| Capability | What it does | The call |
|---|---|---|
| One request, one destination | Turns a request into one canonical destination or one named refusal, never anything in between. | `gate::observe`, which is `token::canonicalize` |
| Refuses, never tidies | Refuses any spelling that is not already canonical. Uppercase in the scheme, the host or an IPv6 literal is denied, not folded. It fills in one thing, the scheme's default port, and only when the authority names none. | `gate::observe`, which is `token::canonicalize` |
| No two requests merge | Gives two requests one destination only if they differ in the query, or in a fact a destination does not record, such as the listener or another header. | `gate::observe`, which is `token::canonicalize` |
| Drops the query | Reads the query only to refuse `#`, a raw control byte, a space, DEL or a non-ASCII byte. Then it drops it. Other printable ASCII is not parsed. | `gate::observe`, `gate::check` |
| Writes a destination back | Writes an HTTP destination back into request fields that canonicalize to the same destination, so a stored caveat can be checked byte for byte. The MCP accessors return the stored spelling instead: `us west 1` comes back as `us%20west%201`, a different value if sent again. | `HttpTarget::authority` and the field accessors |
| Tells MCP calls apart | Makes the two mirrored header values part of the destination. A token allowing one tool allows neither a request whose headers name another nor the bare POST. The body is not read, so the server must reject a request whose headers and body disagree, as MCP requires. | the `mcp` field on `RequestFacts` |

### Learning and sealing

| Capability | What it does | The call |
|---|---|---|
| Learns a set | Builds a caveat set from observed destinations. Duplicates collapse, the set is ordered, and it believes everything it is given. | `token::learn`, re-exported as `seal::learn` |
| Shows the set | Hands a learned set back for a person to read before it is enforced. | `CaveatSet::caveats` |
| Signs a token | Signs a learned set into a `v4` token with a key id, a latest-valid time and a run id. The signature is deterministic ML-DSA-65, with an empty context, over a fixed label and every token byte before the last `;`. Its 3,309 bytes are written as 4,412 characters of unpadded base64url. A token is at most 8,000 bytes. One key, expiry, run and set have exactly one token: caveats are sorted with no repeats. Every byte is printable ASCII that fits in an HTTP header, and the signature counts toward the byte limit. The key is built from a 32-byte seed under an id the caller chooses, and its `Debug` prints only that id. | `seal::seal_signed`, which is `token::encode_signed`. Also `SigningKey::from_seed` and `KeyId::new` |
| Gives the public key | Returns the 1,952-byte public half of a signing key, which is not secret, for a gate to trust. | `SigningKey::public_key` |

### Verifying and deciding

| Capability | What it does | The call |
|---|---|---|
| Checks the key list once | A gate's key list holds one to four keys, each under an id, and is checked when it is built. Each of these is refused by name: an empty list, a fifth key, a key that is not 1,952 bytes or whose last 1,920 bytes are all the same byte, and one id used twice. Any other 1,952 bytes are taken as a key. Some of those are keys anyone can sign for, so a caller lists only keys it got from the sealing side. One key under two ids is allowed. | `TrustedKeys::new`, re-exported from `gate` |
| Verifies before it reads | Verifies a presented token in a fixed order: the length, the version, the key id, the key, the signature's spelling, the signature, the expiry, then the run id. Nothing after the key id is read as a field until the signature passes. A token is refused if any byte is edited after signing, if it has no valid signature from a key the gate lists, or if it is past its latest-valid time. The unsigned `v1` and `v2` tokens of earlier builds are refused by name, and so are `v3` tokens, signed with an algorithm this build no longer checks. The caller passes in the current time, and the token is valid through the second it names. | `token::present`, re-exported as `gate::present` |
| Keeps the run id out of the check | Splits a verified token into the run id and the caveats. The bytes the check is handed hold no version, key id, expiry, run id or signature. The handle's field is private to another crate, so no expression inside the check can reach them. A handle exists only for a token whose signature and expiry passed. | `token::present`, re-exported as `gate::present` |
| Reads caveats strictly | Refuses a signed token that is not in the exact form sealing writes, byte for byte, including a caveat of a kind this build does not know. A caveat is never skipped. One harmless exception: a stored MCP value whose required wire form is over its byte limit reads back, but no request can match it. | `token::present` and `token::lists` |
| Decides one request | Decides one request against a caveat set: one lookup, exact bytes, no prefixes, no wildcards, no options. An empty set allows nothing. | `gate::check` |
| Names every refusal | Twenty-two cases, each with a stable lowercase name an adapter can log. | `Denial::name` |

### Bounds and build

| Capability | What it does | The call |
|---|---|---|
| Limits what it reads | Checks the length in bytes of each token and request field before reading it, and of each key when it is built. `learn` takes any number of destinations and keeps one of each. Sealing refuses a list that would make the token longer than 8,000 bytes. | `gate::check`, `gate::present`, `gate::observe`, `TrustedKeys::new`, `seal::learn`, `seal::seal_signed` |
| Always answers | Random bytes as the token and as the four HTTP request fields give a destination or a named refusal, with no panic in the tested paths. A random token never allows anything, and neither does a signed token with random edits. Allocation failure is left to the host. | `gate::check` |
| Compares secrets | Compares two secrets as raw bytes in constant time, up to 4096 bytes. It answers with a named case, not a bare yes or no, and does not hide the lengths of its inputs. | `gate::compare_secrets` |
| Builds with no standard library | No `unsafe` in the three crates, no panics, no files, no network, no clock, no threads, and two direct runtime dependencies (`subtle` in `gate`, `ml-dsa` in `token`). `ml-dsa` brings in more crates of its own, three of them with build scripts. It builds for three wasm targets, including one with no standard library at all. | none |

### Every refusal it can name

```text
empty_token
token_too_long
unknown_version
unsigned_token
retired_version
malformed_run_id
malformed_key_id
unknown_key
malformed_signature
bad_signature
expired
malformed_token
unknown_caveat_kind
request_too_long
malformed_method
unsupported_scheme
malformed_host
malformed_port
malformed_path
malformed_mcp_method
malformed_mcp_name
not_listed
```

### Every kind of destination it can express

```text
http
mcp
```

An `http` caveat is a method, a scheme, a host, a port and a path. An `mcp` caveat is those five
plus the two MCP header values. A caveat of any other kind denies the whole token.

## 2. What it does not do yet

| Gap | What it costs today |
|---|---|
| A copied token works until it expires. | A signature proves who made a token, not who holds it. Anyone who copies one from a log or a hop can use it until its latest-valid time, at any gate that trusts the same key. There are no revocation lists. Only expiry and retiring the key stop a token, and retiring a key stops every token it signed. |
| The library does not wipe a seed or a signing key. | The caller's seed bytes and the expanded signing key stay in memory until something overwrites them. A caller that needs the seed wiped wipes its own buffer, which leaves the expanded key. |
| Signing uses no fresh randomness. | The core has no random source, so signing is deterministic. [FIPS 204](https://nvlpubs.nist.gov/nistpubs/FIPS/NIST.FIPS.204.pdf), section 3.4, says deterministic signing needs extra care against side-channel and fault attacks (reading or disturbing the machine as it signs). This library adds no countermeasure of its own. |
| The signature library has had no independent audit. | The `ml-dsa` crate says so in its own README. The library's tests run published ML-DSA test vectors against it, which is not an audit. |
| A long list may not reach the gate. | A token may be up to 8,000 bytes. Some servers and proxies limit one header to less than 8 KiB, so a deployment should check the limit of every hop. |
| Nothing stops a fact that a caveat cannot express. | A server adapter holds the whole request head. An HTTP destination is five fields, and an MCP destination is seven. The server may act on any fact outside them, and the list never checked it. The sharp case is a method-override header: the check approves a `POST`, and a destination that honours the header performs a `DELETE`. [What the reader sees and the check does not](canonicalizer.md#what-the-reader-sees-and-the-check-does-not) names these facts. The library checks only the query's length and raw bytes, and nothing about the rest, so an adapter should pass on only the headers it knows. |
| The gate cannot confirm a run id. | A run id is whatever the sealing side wrote. The signature covers it, but a copied token carries it too, so it does not prove which client sent a request. Confirming it needs an identity the gate gets some other way, in the layer that deploys the library. |
| One gate in front of two listeners can allow a destination learned on the wrong one. | A destination is built only from what the request says, not from which socket it arrived on. A process serving a public listener and an admin listener that report the same host cannot tell them apart. A fix would record the socket's local port as its own observed fact, separate from the authority's port. None of it is built. |
| Five of the machine-checked proofs do not finish. | A machine-checked proof (Kani) checks every input its harness models. A sampled test tries many chosen inputs. Three of the five state the invariants over a whole request: every input gets an answer, a destination written back reads as itself, and no two requests merge. The other two cover IPv6 spellings and MCP values read back. All five stay in the tree, named under [What stands behind each capability](evidence/what-it-does-tests.md). Until they finish, sampled tests pin those invariants. |
| Nothing here turns a real platform's request into request facts. | No code in the three crates implements that layer, the request reader. The lab's gate service (`lab/gate-service`) has its own, for plain HTTP only. It must never normalize, must prefer the rawest thing the platform offers, and must refuse when two copies of one fact disagree. A deployment has to write its own before the library can go in front of a real server. |
| An MCP call with no name has no safe representation. | `Mcp-Name` is required and may not be empty. So a method with no `params.name` or `params.uri`, such as `initialize` or `tools/list`, cannot have an `mcp` caveat. A request reader must refuse these calls. If it passes `mcp: None` instead, learning records a plain HTTP caveat for the POST, and that caveat allows any later request also read as `None`. |
| There are no language bindings. | The library is Rust only. Python and TypeScript bindings are planned and not built. |
| Destinations with an id in the path each need their own caveat. | The crates have no path templates, so `/orders/7` and `/orders/8` are two destinations. A template kind would let them be one. It must be proven to be a tightening before it can be added. |
| An API that picks its action from the query string cannot be limited per action. | The query is dropped, so every action behind one path is one destination. Such an API needs query facts that a deployment opts into, by name, for that API only. That extension is planned and does not exist. |
| A large set of destinations has no way to travel except in full. | A token carries the whole list and must stay under its byte limit. A token that carries a reference, with the set fetched another way, is planned and unbuilt. |
| An API specification cannot be used as a source of destinations. | The plan: import the operations a specification declares, run them through the same canonicalizer, and review them like a learned set. It is unbuilt. |
| Whether filling in the default port should survive at all is undecided. | It is one of the canonicalizer's two rewrites: an absent port becomes the scheme's default, and a written default is denied. The standard says the two are equal. Dropping the rule has its own cost in false refusals. The decision is open and the cost is not known. |

## 3. What it will never do

Each of these is a limit the design chose.

| It will never | Why that is deliberate |
|---|---|
| See inside one allowed call. | One call is one destination. A batch endpoint's sub-requests, an MCP tool's arguments and everything inside an opened session are invisible. A check takes one destination and will not take a set. Taking a set would mean endorsing some other format's rules about which sub-requests depend on which. So allowing a batch endpoint allows anything it can reach, and a list should exclude such an endpoint, not learn it. |
| Read a request body. | The MCP facts come from two mirrored headers and nothing else. A body is large, it can disagree with the headers, and parsing it in two places is two chances to disagree. A later kind of destination that reads one would be a new caveat kind with its own rules, never a change to these. |
| See a response. | The library has no response anywhere. So a destination the server refused is learned exactly like one it served: three different refused probes, observed during a learning window, become three allowed destinations. Confirming a learned destination against the answer belongs in the layer in the response path. Here it would give the check a second source of truth, and the design rests on learning and checking seeing the same facts. |
| Remember anything between requests. | The check is a pure function. Request one and request ten thousand get the same answer. With no clock and no counter, "only once", "the second time" and "after five minutes" are not expressible, and must not become expressible. A retry cap belongs in the caller. |
| Know who is calling. | There is no client identity, no source address, no process and no session. Two clients look the same to it. |
| Know why a request happened. | Nothing links a request to what provoked it. A destination's fields say where a request goes, and none says where it came from. |
| Have a monitor-only mode. | The same request gives the same verdict either way. Which gate is in which mode is a deployment's decision, made with the verdict, not inside it. |
| Produce a response. | A check answers `Allowed` or a named refusal. What the caller sends back to the client is the host's design: the status, the body, and whether it can be told apart from the destination's own refusal.  |
| Do any input or output. | No files, no network, no clock, no threads. A caller passes in everything the library needs. That lets one copy of the code run in wasm, in a proxy filter and in a server process, and it lets a test fix every input, the time included. |
| Know anything about authentication or authorization. | It reads no policy, no role and no session, and it never learns what a credential could already do. A destination list can only remove reach. It never grants any. A forged token, a widened list or a destination learned by mistake gives a caller no access its credential did not already have, because the destination's own authorization never saw the token. What such a mistake does remove is the limit this library exists to apply. |
| Control what a destination does once it is reached. | If an allowed call makes the destination act somewhere else, that second hop does not cross this library. It limits where a client can go, not what it does there. |
| Fold two spellings into one destination. | A merge is the main way an exact-match list fails open inside the canonicalizer. Every rule here refuses and never tidies. The cost, refusing requests a real client really sends, is accepted on purpose. |
| Parse raw HTTP itself. | Every platform this library runs behind hands over a request it already parsed. Parsing the wire bytes here would be request-smuggling territory, and the quirks of the host's parser are part of what a deployment trusts either way. |

## Known limits

List 1 holds for the code. A running system is more than the code, so each guarantee also depends on
things no crate here can check.

### What a deployment must do

| The deployment must | Otherwise |
|---|---|
| Run `learn` only in a window it trusts, and have a person approve each learned destination before the set is enforced. `learn` believes every request it is shown. | A request observed during learning becomes an allowed destination, whether or not it should be one. |
| Put learning and checking at the same point in the request chain, and count every hop in front of the gate that can rewrite a path as trusted. A merging or normalizing proxy is one. | The two sides describe one request differently. That denies traffic that should pass, or lets two different requests share one caveat. Istio's repeated-slash bypass (CVE-2021-31920) and Envoy's escaped-slash bypass (CVE-2021-29492) have this shape. |
| Put the gate on every path to the destination, not only the one it was learned or tested on. A destination does not record which socket or listener a request arrived on. | One process serving two listeners that report the same host can allow, on the listener nobody meant to open, whatever was learned on the other. Until the listener gap in list 2 closes, avoiding it is the deployment's job. |
| Refuse, in front of the library, a request with no MCP protocol version, or one older than the revision that requires the mirrored headers. The library never reads the version. | A request with no mirrored headers has no MCP fields to read, so it is checked as a plain POST. That can allow other requests read the same way. |
| Use a server that rejects an MCP request whose headers and body disagree, [as MCP requires](https://modelcontextprotocol.io/specification/2026-07-28/basic/transports/streamable-http#server-validation). The library reads the headers and never the body. | An allowed header can front a different call. |
| Make every hop behind the gate split the query off first and never decode it into a header. The library checks the query's raw bytes for control, space and non-ASCII bytes, then drops it unparsed. | A dot segment or an encoded CRLF in the query passes the check, and a hop that decodes it could act on it. |
| Make sure no server behind the gate reads two spellings the gate keeps apart as one resource. The gate cannot know how the destination reads them. | A destination can treat two different allowed paths as one resource. IIS can ignore a trailing dot, and some character mappings turn the encoded full-width slash `%EF%BC%8F` into a real slash. |
| Supply the request reader, since none is included. It copies the raw request bytes into `RequestFacts` unchanged, never a framework's tidied version. | A reader that normalizes, or silently picks one of two disagreeing sources, hides the very spelling the no-merge rule exists to catch. See "Reading a request" in `docs/canonicalizer.md`. |
| Refuse `CONNECT` and any `Upgrade` in the request reader, unless that tunnel is meant to be allowed. | The gate cannot see inside a tunnel. |
| Keep secrets out of learned paths. | A token lists every destination in clear text, visible to every hop. |
| Keep latest-valid times short. | A copied token works until it expires, at any gate that trusts the key that signed it. |

### Other limits

- Sealing accepts any latest-valid time, including one already past and the largest a `u64` holds.
  The library reads no clock, so how long a token lives is the sealing side's choice.
- The `try` example signs with a seed written in its source. Its tokens prove nothing outside the
  example.


## What stands behind each capability

The tests, proofs and vector files behind each line of list 1 are on their own page:
[What stands behind each capability](evidence/what-it-does-tests.md).

## What on this page is checked, and what is not

A page like this goes stale silently, so `crates/gate/tests/what_it_does.rs` derives what it can
from the source. It runs with the ordinary test suite and fails if:

- the refusal names listed here are not exactly the names the code can produce
- the destination kinds listed here are not exactly the kinds the token format knows
- the public surface listed here is not exactly the public functions the three crates define
- a function this page or its evidence page names does not exist anywhere in the crates' sources

The last check reads only snake_case names of 12 or more characters, so it skips short names and
paths such as `Denial::name`. It also runs in one direction. Naming a function the code no longer
has is a false claim, so the test fails. Leaving a new proof unmentioned is not, so the test passes.

Everything else here is prose, and a reader has to trust it. No test can say whether a limit belongs
in the third list or the second: the source does not mark a limit as deliberate or unfinished. Those
sentences are reviewed like any other change.
