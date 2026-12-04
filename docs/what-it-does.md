# What purnell-maneuver does, and what it does not

`purnell-maneuver` is a small Rust library that limits which HTTP and MCP destinations a client can
reach. It records the requests of a run you trust as a list and signs the list into a token. Later it
allows a request only if a valid token lists it.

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

The tests behind list 1 come after all three, under
[What stands behind each capability](#what-stands-behind-each-capability). 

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

Everything else the crates export is a type, a method on a type, a named error case or a byte limit.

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
| Signs a token | Signs a learned set into a `v3` token with a key id, a latest-valid time and a run id. The signature is deterministic Ed25519 over a fixed label and every token byte before the last `;`, written as lowercase hex. One key, expiry, run and set have exactly one token: caveats are sorted with no repeats. Every byte is printable ASCII that fits in an HTTP header, and the signature counts toward the byte limit. The key is built from a 32-byte seed under an id the caller chooses, and its `Debug` prints only that id. | `seal::seal_signed`, which is `token::encode_signed`. Also `SigningKey::from_seed` and `KeyId::new` |
| Gives the public key | Returns the 32-byte public half of a signing key, which is not secret, for a gate to trust. | `SigningKey::public_key` |

### Verifying and deciding

| Capability | What it does | The call |
|---|---|---|
| Checks the key list once | A gate's key list holds one to four keys, each under an id, and is checked when it is built. Each of these is refused by name: an empty list, a fifth key, a key that is not 32 bytes, not a canonical point or of small order, and one id used twice. One key under two ids is allowed. | `TrustedKeys::new`, re-exported from `gate` |
| Verifies before it reads | Verifies a presented token in a fixed order: the length, the version, the key id, the key, the signature's spelling, the signature, the expiry, then the run id. Nothing after the key id is read as a field until the signature passes. A token is refused if it is edited in any byte, hand-written, signed by a key the gate does not list, or past its latest-valid time. The unsigned `v1` and `v2` tokens of earlier builds are refused by name. The caller passes in the current time, and the token is valid through the second it names. | `token::present`, re-exported as `gate::present` |
| Keeps the run id out of the check | Splits a verified token into the run id and the caveats. The bytes the check is handed hold no version, key id, expiry, run id or signature. The handle's field is private to another crate, so no expression inside the check can reach them. A handle exists only for a token whose signature and expiry passed. | `token::present`, re-exported as `gate::present` |
| Reads caveats strictly | Refuses a signed token that is not in the exact form sealing writes, byte for byte, including a caveat of a kind this build does not know. A caveat is never skipped. One harmless exception: a stored MCP value whose required wire form is over its byte limit reads back, but no request can match it. | `token::present` and `token::lists` |
| Decides one request | Decides one request against a caveat set: one lookup, exact bytes, no prefixes, no wildcards, no options. An empty set allows nothing. | `gate::check` |
| Names every refusal | Twenty-one cases, each with a stable lowercase name an adapter can log. | `Denial::name` |

### Bounds and build

| Capability | What it does | The call |
|---|---|---|
| Limits every input | Checks every input against a byte limit before reading it, and never counts characters. | every entry point |
| Always answers | Random bytes as the token and as the four HTTP request fields give a destination or a named refusal, with no panic in the tested paths. A random token never allows anything, and neither does a signed token with random edits. Allocation failure is left to the host. | `gate::check` |
| Compares secrets | Compares two secrets as raw bytes in constant time, up to 4096 bytes. It answers with a named case, not a bare yes or no, and does not hide the lengths of its inputs. | `gate::compare_secrets` |
| Builds with no standard library | No `unsafe` in the three crates, no panics, no files, no network, no clock, no threads, and two runtime dependencies (`subtle` in `gate`, `ed25519-compact` in `token`). It builds for three wasm targets, including one with no standard library at all. | none |

### Every refusal it can name

```text
empty_token
token_too_long
unknown_version
unsigned_token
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
| The library does not wipe a seed. | The caller's seed bytes, and the copy `SigningKey::from_seed` makes of them, stay in memory until something overwrites them. The signature library wipes its own secret key on drop. A caller that needs the seed wiped wipes its own buffer. |
| Nothing lists the request facts an adapter can see and a caveat cannot express. | A server adapter holds the whole request head. An HTTP destination is five fields, and an MCP destination is seven. Any fact outside them is one the server may act on and the list never checked. The sharp case is a method-override header: the check approves a `POST`, and a destination that honours the header performs a `DELETE`. An adapter should refuse any request carrying such a fact. That rule needs the facts listed by name, and the list does not exist. |
| The gate cannot confirm a run id. | A run id is whatever the sealing side wrote. The signature covers it, but a copied token carries it too, so it does not prove which client sent a request. Confirming it needs an identity the gate gets some other way, in the layer that deploys the library. |
| One gate in front of two listeners can allow a destination learned on the wrong one. | A destination is built only from what the request says, not from which socket it arrived on. A process serving a public listener and an admin listener that report the same host cannot tell them apart. A fix would record the socket's local port as its own observed fact, separate from the authority's port. None of it is built. |
| Five of the machine-checked proofs do not finish. | Three state the invariants over a whole request: every input gets an answer, a destination written back reads as itself, and no two requests merge. The other two cover IPv6 spellings and MCP values read back. All five stay in the tree, named under [What stands behind each capability](#what-stands-behind-each-capability). Until they finish, sampled tests pin those invariants. |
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
| See a response. | The library has no response anywhere. So a destination the server refused is learned exactly like one it served: three refused probes during a learning window become three allowed destinations. Confirming a learned destination against the answer belongs in the layer in the response path. Here it would give the check a second source of truth, and the design rests on learning and checking seeing the same facts. |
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

Each row names the tests, proofs and vector files behind one line of list 1. A sampled test tries
many inputs. A machine-checked proof (Kani) checks every input its harness models, when it finishes.

| Capability | What stands behind it |
|---|---|
| One request, one destination | The shared vector file `testdata/vectors/canonical_target.json`, read by `canonical_target_vectors_pass`. |
| Refuses, never tidies | The `disagree_*` cases in that vector file. Six proofs: `a_scheme_is_accepted_only_as_exact_lowercase_bytes`, `the_authority_split_loses_no_byte_and_denies_user_info`, `a_port_is_accepted_only_in_its_one_canonical_spelling`, `every_accepted_port_is_written_back_the_way_it_was_read`, `an_accepted_host_name_is_already_in_its_one_spelling` and `every_byte_is_classified_the_way_the_rules_say`. |
| No two requests merge | `no_merge_one_target_means_the_same_method_scheme_host_port_and_path`, a sampled test. The Kani proof of the same name does not finish. Also the WHATWG oracle `whatwg_url_test_data_agrees_where_the_canonicalizer_accepts`, over vendored web-platform-tests data. |
| Drops the query | The `query_*` cases in the vector file, and `a_query_byte_outside_printable_ascii_is_denied_through_check`, over all 256 byte values. |
| Writes a destination back | `idempotence_a_target_written_back_canonicalizes_to_itself`, a sampled test. The Kani proof of the same name does not finish. |
| Tells MCP calls apart | The `mcp_*` cases in the vector file, `one_value_one_spelling_no_two_accepted_mcp_values_stand_for_the_same_thing`, and the proof `every_mcp_value_byte_is_classified_the_way_the_rule_says`. |
| Learns a set | Unit tests in `crates/token/src/caveat.rs`, and the flow vectors in `testdata/vectors/flow.json`. |
| Shows the set | Nothing. It is an accessor with no rule to test. Reviewing the set is a step a deployment performs, not something the library can check. |
| Signs a token | `the_same_key_and_set_always_give_the_same_token`, `the_signed_bytes_are_the_label_then_the_signed_part`, `the_signature_is_ed25519_over_the_label_and_the_signed_part`, `a_signed_token_at_the_limit_is_written_and_one_byte_over_is_refused`, `a_debug_of_a_signing_key_prints_the_id_and_no_seed_byte`, `a_sealed_token_carries_the_run_the_key_and_the_expiry`, and the flow vectors. |
| Gives the public key | `the_public_half_is_derived_from_the_seed`. |
| Checks the key list once | `an_empty_key_list_is_refused`, `more_than_four_keys_are_refused_before_any_key_is_read`, `two_keys_under_one_id_are_refused_and_one_key_under_two_ids_is_not`, `a_malformed_key_is_refused`, and the two small-order keys flagged as outside the contract in `testdata/vectors/signed_tokens.json`, read by `signed_token_vectors_pass`. |
| Verifies before it reads | `the_checks_run_in_the_documented_order`, `any_edit_to_a_signed_token_denies`, `a_hand_written_canonical_token_is_denied`, `an_expired_token_is_denied`, `v1_and_v2_tokens_deny_as_unsigned`, `the_key_id_only_picks_among_the_callers_keys_and_is_signed` and `a_malformed_signature_is_denied_before_any_signature_work`. Also the hand-written tokens and signed parts in the flow vectors, and the exact signed tokens in `testdata/vectors/signed_tokens.json`, read by `signed_token_vectors_pass` (edited, second-spelling, expired and wrong-key cases). |
| Keeps the run id out of the check | `the_run_is_read_beside_the_check_and_never_inside_it`, `the_caveat_region_is_the_caveats_and_nothing_else`, `only_a_verified_current_token_gives_a_caveats_handle`, and the compiler. No test automates the compile error, because that would need a dependency the workspace bans. A comment in `crates/token/src/format.rs` records the command to run and the error to expect. |
| Reads caveats strictly | `malformed_caveat_bodies_are_denied`, `a_malformed_expiry_is_denied_after_the_signature`, and the signed parts in the flow vectors. |
| Decides one request | `an_empty_caveat_set_allows_nothing`, and `every_observed_subset_allows_exactly_what_the_oracle_says`, which checks every subset of a small set of tricky requests against a separate hand-written oracle. |
| Names every refusal | `every_variant_has_a_unique_name`, backed by a match with no catch-all, so a new case cannot be added without being named. |
| Limits every input | `each_field_over_its_limit_is_denied_before_any_field_is_read`, `over_long_token_is_denied_before_reading` and `the_cost_of_presenting_is_bounded_before_any_signature_work`. |
| Always answers | `random_input_never_panics_and_always_gets_a_named_answer`, a fixed-seed random-input loop. That loop does not set the two MCP values. Random MCP bytes are tested through `gate::observe` only, in `totality_and_bounded_cost_any_bytes_give_a_bounded_target_or_a_named_denial`. |
| Compares secrets | `testdata/vectors/compare_secrets.json`, read by `shared_vectors_pass`. The constant-time property has no behaviour test: swapping the constant-time comparison for `==` changes no answer. `compare_secrets_still_compares_in_constant_time` is a guard on the source text, which is weaker than a measurement. |
| The five proofs that do not finish | `totality_any_bytes_give_a_bounded_target_or_a_named_denial`, `idempotence_a_target_written_back_canonicalizes_to_itself`, `no_merge_one_target_means_the_same_method_scheme_host_port_and_path`, `every_ipv6_address_has_exactly_one_accepted_spelling` and `a_written_mcp_value_reads_back_unchanged`. |
| Builds with no standard library | The compiler enforces `unsafe_code = "forbid"`. Clippy enforces the panic lints. The three wasm builds and `cargo deny` run in the pull-request check (`Verify`) and in the pre-push hook. |

## What on this page is checked, and what is not

A page like this goes stale silently, so `crates/gate/tests/what_it_does.rs` derives what it can
from the source. It runs with the ordinary test suite and fails if:

- the refusal names listed here are not exactly the names the code can produce
- the destination kinds listed here are not exactly the kinds the token format knows
- the public surface listed here is not exactly the public functions the three crates define
- a function this page names does not exist anywhere in the crates' sources

The last check reads only snake_case names of 12 or more characters, so it skips short names and
paths such as `Denial::name`. It also runs in one direction. Naming a function the code no longer
has is a false claim, so the test fails. Leaving a new proof unmentioned is not, so the test passes.

Everything else here is prose, and a reader has to trust it. No test can say whether a limit belongs
in the third list or the second: the source does not mark a limit as deliberate or unfinished. Those
sentences are reviewed like any other change.
