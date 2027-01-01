# Token signing

A token lists the destinations a run may reach. Signing lets a gate accept only the tokens the sealing side made.
Here is a signed token, with its 4,412 signature characters shortened to `<signature>`:

```text
v4;seal-2026-11;1798761600;run-1;http GET https example.com /orders;<signature>
```

A gate that trusts the key named `seal-2026-11` allows `GET https example.com /orders` with this
token, through second 1798761600 of Unix time. Change any byte and the gate refuses the token.

Status: built. Tokens are `v4`. They are signed with ML-DSA-65, the scheme in
[FIPS 204](https://nvlpubs.nist.gov/nistpubs/FIPS/NIST.FIPS.204.pdf). Older tokens are refused (DS-9):

- `v1` and `v2`, which had no signature.
- `v3`, which was signed with Ed25519.

This page gives the reason for the last change first. Then come four parts:

- the decisions (D-1 to D-7)
- the requirements (SIG-1 to SIG-17)
- the questions behind the decisions (Q-1 to Q-3)
- the design (DS-1 to DS-10)

Code comments cite these ids, so they stay stable. What was decided for `v3` is kept
[at the end](#what-was-decided-for-v3).

## Why we moved

Tokens used to be signed with Ed25519. NIST (the US National Institute of Standards and Technology)
publishes [timelines for moving to new algorithms](https://csrc.nist.gov/projects/crypto-transitions/timelines).
As read on 2026-12-31, the page says:

- Ed25519, with other elliptic curves smaller than 384 bits, is deprecated now. After December 31, 2027 it is
  disallowed, with two exceptions: checking signatures on information that is already protected, and serving as one
  part of a dual signature beside an approved algorithm.
- ML-DSA is acceptable, with no end date. NIST recommends ML-DSA-65 as the default size.

The same page plans to retire quantum-vulnerable algorithms, the kind a large quantum computer could break. ML-DSA
is one of its replacements. Tokens had one signature algorithm, so we changed it, with a new version, `v4`.

This fixes no known attack. Ed25519 is not broken today, and a token expires, so breaking Ed25519 later would not help
anyone use an old one. We moved now to follow the dates above, and to learn what the move costs while nobody depends
on the format.

What got worse:

- Tokens are longer. A signature was 64 bytes written as 128 characters. It is now 3,309 bytes written as 4,412
  characters. A public key grew from 32 bytes to 1,952.
- Fewer calls fit in a token. The limit is now 8,000 bytes, down from 8,192. With calls of 63 bytes and the other
  fields at their longest, about 124 fit before and 54 fit now.
- Three crates the core is built with now run a build script, which runs with the full rights of whoever builds.
  They are `num-traits`, `cpufeatures` and `libc`.
- On some ARM systems, `libc` is also asked which features the processor has.
- The core has more outside code. It was built with 2 outside crates, and is now built with 17, plus `libc` on
  those ARM systems. One of the 17, `autocfg`, only helps build `num-traits`.
- The signing key is no longer wiped from memory when it is dropped.
- `present` takes longer: about 79 µs for a one-call list, up from about 37 µs, on the desktop computer the
  [gate library page](../gate-library.md#what-a-check-costs) names.
- Signing takes longer, and its time varies. On the same computer the median is about 590 µs, up from 12.5 µs.
  The 99th percentile is 2.8 ms, up from 19 µs. ML-DSA draws again until a signature fits its bounds, so some messages take many
  more rounds than others. A token is signed once per run, and the gate never signs.

### If the algorithm changes again

Change these files:

- `crates/token/src/signature.rs`: the algorithm, its sizes, its keys and the text form. Its `NAME` is the prefix
  of a printed public key.
- `crates/token/Cargo.toml` and `Cargo.lock`: the library.
- `deny.toml` and `crates/gate/tests/no_proc_macros.rs`: the approved build scripts.
- `crates/token/src/format.rs` and `denial.rs`: the version, the label, the size limit and the refusal of the old
  version.
- `testdata/`: the token vectors in `vectors/` and the library's published vectors. The tests that read them are
  in `crates/token/tests/`. `.gitleaks.toml` names the public test keys a scan may pass over.
- `lab/demo/purnell_demo_hide.py`: the rule that hides signatures, which the publish step shares.
- `lab/run_record/run_record.py`: the token versions a run record may hold.
- The tests and pages that spell out the version or the sizes. `git grep` for the old version, the algorithm name and
  each old size finds them. Search for a size with and without its comma (`8,192` and `8192`).

## Problem

Before signing, anyone who could set the token header could write a valid token. The grammar is
public, so a client that controlled its own token could list any destination, and the gate allowed
it.

The attacker is whoever holds or relays a token. With signing, only the sealing side can make a
token the gate accepts.

## Terms

- A token is plain text that lists destinations. `seal` makes one from what a trusted run requested.

- A caveat is one entry in that list. "Canonical" means written in the one spelling the
  [canonicalizer](../canonicalizer.md) accepts.
- A run id is a label in the token, naming the run the token came from.
- A gate is the process that receives a request and a token. It calls `token::present` to verify
  and split the token, then `gate::check` to decide. `check` gets only an opaque `Caveats` handle,
  never the token bytes or the run id.
- The sealing side is the party that holds the private key and signs.

## Decisions

### D-1. Public-key signatures

The sealing side signs with a private key. A gate gets only the public key, so it can check tokens
but cannot make them. A shared secret would let anyone who breaks into one gate write new tokens.

### D-2. Tokens expire

The sealing side writes a latest-valid time into the signed bytes. The caller passes the current
time into verification, so the library still never reads a clock.

### D-3. Verification happens in `token::present`

It is the only place that sees the whole token. `check` keeps getting only the `Caveats` handle.

### D-4. Narrowing is out of scope

In this version, nobody can add restrictions to a sealed token. A later design may let a holder
narrow a token without a signing key.

### D-5. Use `ml-dsa`, pinned to an exact version, with `default-features = false`

2026-12-31: this replaced the choice of `ed25519-compact`, kept [below](#what-was-decided-for-v3) as it was.

The crate is [ml-dsa](https://crates.io/crates/ml-dsa), pinned at 0.1.3, with only the `alloc` feature.

- It builds `no_std` with `alloc`, and its random source and key file formats stay off.
- Accepted risks. Its own README says it has never been independently audited. It brings in other crates, three
  with build scripts. It does not wipe the signing key in the build we use.
- Why three build scripts and not two. Holding `keccak` at 0.2.2 and `cpufeatures` at 0.3.1 in `Cargo.lock` would avoid
  the script in `cpufeatures`. It would cover only builds from this repo's own lockfile, and hold both crates back from
  later fixes. That script asks the compiler for its target features and writes one file.
- Why wiping is off. The crate can wipe its own copy of the key, with one more crate. Other copies, such as the
  caller's seed, would stay in memory. In this lab a key lasts one run.
- What covers them, in part. The committed `Cargo.lock` with `--locked`. The list of approved build scripts in
  `deny.toml`, pinned by exact version. Published test vectors from NIST and Wycheproof (SIG-15). None of these is
  an audit.

Turned down:

- The `fips204` and `libcrux-ml-dsa` crates. Each needs more code run at build time than `ml-dsa` does. They were
  checked against that rule only, not run through the tests.
- Three newer crates, `qum`, `cryptokit` and `fast-ml-dsa`. Each had its first release in December 2026. They were not
  tried.
- Ed25519 and ML-DSA together. It would guard against a flaw in the newer algorithm. It also keeps Ed25519 past the
  date above and adds a second check to every request.
- P-384, a larger elliptic curve used with ECDSA. NIST's page marks it deprecated after 2028, so we would move twice.
- ML-DSA-44. It is smaller and would leave room for more calls. We did not need the room, so we took NIST's default.
- SLH-DSA. Its smallest signature is 7,856 bytes, too long for a token that must fit in one request header.

### D-6. The signature library goes in `token`, and only there

`seal` and `gate` have no line for `ml-dsa` and reach it only through `token`, so the version is pinned in one
file. It is `token`'s one runtime dependency. Inside `token`, only `src/signature.rs` uses the library.

- Who does what. `token` verifies, in `present`. It also builds the signed bytes, which start with a fixed label
  (DS-2), and signs them, because only `token::format` knows the token bytes. `seal` signs by calling `token`
  and never builds token bytes itself.
- Why not a separate signer crate. `ml-dsa` 0.1.3 has no feature that leaves signing out, so its signing code ships
  inside `token` either way. A second crate would keep no code out.

### D-7. The token names its key, and the signature covers the name

The caller gives a gate each public key together with a key id it chooses. The sealing side writes
the id of its signing key into the token, inside the signed bytes. `present` reads the id, finds
that one key among the caller's keys and verifies once. An id the caller did not supply is refused
as an unknown key, before any signature work.

- Why not try each key. Verifying against the wrong key costs as much as verifying against the right one:
  51 to 71 µs either way across the measured runs (1 KiB message, one desktop CPU, Ed25519, the algorithm
  before `v4`). Trying each of
  N keys costs up to N verifies, and a forged token always pays all N. So an attacker gets N
  verifies per request. A named key costs one verify, or none for an unknown id. Trying each key
  also cannot tell an unknown key from a bad signature, and SIG-5 keeps those apart.
- The signature must cover the id. A caller may list one key under two ids. If the id were not
  signed, swapping it would still verify: an edit that is not denied (SIG-1), and a second spelling
  of one token (SIG-8). The id names a key, never an algorithm, and carries no key bytes.
- Key replacement. During a switch, a gate holds the old and the new key under different ids, and
  each token names the one that signed it. The cap on the number of keys now bounds the key list,
  not the verifies per request, which are at most one.
- Prior art. Comparable formats name the key: the JWS `kid` header
  ([RFC 7515 §4.1.4](https://www.rfc-editor.org/rfc/rfc7515#section-4.1.4)), PASETO's footer
  `kid`, whose ids must be independent of the keys and whose lookup must fail closed
  ([PASETO, Key-ID Support](https://github.com/paseto-standard/paseto-spec/blob/master/docs/02-Implementation-Guide/01-Payload-Processing.md)),
  Biscuit's `rootKeyId`
  ([specification](https://github.com/eclipse-biscuit/biscuit/blob/main/SPECIFICATIONS.md)) and a
  macaroon's public identifier
  ([libmacaroons](https://github.com/rescrv/libmacaroons/blob/master/README)). Timings are in the
  [notes](../../purnell-maneuver-notes.md).

## Requirements

Each requirement has an id, so tests and the design can point at it. The last column names the
design part that meets it and holds the detail.

| ID | Requirement | Met by |
|---|---|---|
| SIG-1 | An edited token is denied. Changing, adding or removing any byte of a signed token, the signature included, makes it deny, unless the holder of the private key signs the result again. | DS-2: the signature covers every byte before it, the key id included. DS-3: the signature has one spelling. DS-7 steps 3 to 7: an edit to the version, the key id or the signature denies before or at verification, and any other edit fails step 7. |
| SIG-2 | A hand-written token is denied. A token the sealing side did not sign is denied, even when every caveat in it is canonical. The test `a_hand_written_canonical_token_is_denied` pins this. | DS-7 step 7: only a trusted key's signature passes. DS-9: the test that recorded the gap now expects a denial. |
| SIG-3 | An expired token is denied. A token whose latest-valid time is before the time the caller passes in is denied. A token with no latest-valid time cannot be sealed. | DS-4: the field, the boundary, and a required argument when sealing. DS-7 step 9. |
| SIG-4 | Only a verified token can reach a decision. The only way to get a `Caveats` handle is a token whose signature and expiry passed. No public function can return `Allowed`, or answer `token::lists`, from an unverified token. | DS-7: a `Caveats` handle exists only after steps 7 and 9. DS-9: the unsigned writers are removed. |
| SIG-5 | Each failure has its own named denial. `Denial` cases cover at least an unsigned old token, an unknown key, a bad signature and an expired token. Nothing panics or returns a text message. | DS-8. |
| SIG-6 | A fixed order of checks. Before verification, `present` may read only these, each with a fixed format and a size limit: the length, the version, the key choice and the signature. No caveat or run id is read until the signature passes. The order of denials is: empty, too long, unknown version, unknown key, bad signature, expired. After that, `check` reads the request, then the caveats. | DS-1: the fixed front and back. DS-7. |
| SIG-7 | The token never chooses how it is checked. The version fixes the algorithm. A key choice in the token only picks among keys the caller supplied, and the signature covers it. A key of the wrong length, or a blank one, is denied before any signature work. The caller supplies only public keys that were honestly made. | DS-1: `v4` fixes ML-DSA-65, and no field names an algorithm. DS-2: the key id is signed. DS-5: keys are checked for length and blankness when the list is built. |
| SIG-8 | One valid spelling per signed token. The scheme must reject a second spelling of a valid signature. The signature is written in a fixed-length encoding that is read strictly. It uses printable ASCII, contains no `;` or space, and fits in an HTTP header. Each key, expiry, run and set still has exactly one token. | DS-3. DS-4: one spelling of the expiry. DS-6: deterministic, so one token per key, expiry, run and set. |
| SIG-9 | A signature cannot be reused elsewhere. The signed bytes start with a fixed label naming this library and the token version, so a signature made for anything else does not verify. | DS-2. |
| SIG-10 | No I/O, no randomness. Neither signing nor verifying reads a file, a network, a clock or a random source, or starts a thread. Keys and the current time come in from the caller. Signing is deterministic, so the same key, expiry, run and set always give the same token. | DS-4: `now` comes from the caller. DS-6: deterministic, the library's random source off. |
| SIG-11 | The same build rules. Every core crate follows the [design rules](../gate-library.md#design-rules): `no_std` with `alloc`, no panics in library code, no `unsafe` code, plain data in and out, and the three wasm builds in `.github/workflows/ci.yml`. Nothing in the core crates' dependency graph has a proc-macro, or a build script beyond the three approved ones (`deny.toml`). | D-5: the library's features. D-6: where the library goes. |
| SIG-12 | Bounded cost. Before any signature work, the token length, each key's length and the number of keys are checked: the token's length by `present`, and the keys when the caller builds the key list. A signed token, signature included, stays within `MAX_TOKEN_BYTES` (8,000). `seal` counts the signature when it checks that limit, so it never makes a token that `present` would deny as too long. | DS-1: the size limits. DS-5: key checks when the list is built. DS-6: sealing counts the signature. DS-7 steps 1 and 2. |
| SIG-13 | Tokens stay plain text. A signed token is still printable ASCII that fits in an HTTP header. It is not encrypted, so the existing limit still applies: do not learn paths that contain secrets. | DS-1. DS-3. |
| SIG-14 | Key replacement without an outage. A gate can accept a new key and an old key at the same time, up to a small fixed number of keys. That lets the sealing side switch keys, then retire the old one. | DS-5: up to four keys under distinct ids. |
| SIG-15 | Shared test vectors. Signed tokens have vectors in `testdata/vectors/`, made with test keys that are marked as test-only. They include bad cases, such as an edited signature and a second spelling of one. A binding in another language can then check that it gives the same answers. Published ML-DSA-65 vectors are vendored from Wycheproof (`testdata/wycheproof/`) and NIST (`testdata/acvp/`). | DS-6: deterministic signing. DS-10. |
| SIG-16 | Unsigned tokens are retired. `v1` and `v2` tokens deny with a named case, and signed tokens use a new version. No tokens were in use, so there was no period where both were accepted. `v3` tokens deny with their own name since `v4`. | DS-8: `UnsignedToken` and `RetiredVersion`. DS-9. |
| SIG-17 | A key id is a label, not a key. The caller assigns each key an id (D-7). An id is not derived from the key bytes, so reading one is a plain lookup with no hashing. It is not secret: every token carries it in plain text. It uses the run id's alphabet (`A-Z`, `a-z`, `0-9`, `-` and `_`), so it cannot break the token grammar. It is never empty, as a run id is never empty, and it has a byte limit. All three are checked before the id is read, and it is compared as exact bytes, never folded. A key list with two keys under one id is refused when the caller builds it, so a lookup finds at most one key. | DS-5. DS-7 steps 4 and 5. |

## Non-goals

- Revocation lists. They need a list fetched from outside the library. Expiry (D-2) and key
  retirement are the only ways to stop a token.
- Narrowing a sealed token. See D-4.
- Key generation, storage and distribution. Making keys needs randomness, and where keys live is
  the deployment's job.
- Encrypting tokens. See SIG-13.

## Risks

These are accepted for this version:

- A copied token works until it expires. Signing proves who made a token, not who holds it. Anyone
  who copies one from a log or a hop can use it until its latest-valid time.
- Retiring a key stops every token signed with it. It is the only way to stop a token early.
- A token works at any gate that trusts the same key. Nothing ties a token to one deployment.
- Signing uses no fresh randomness.
  [FIPS 204](https://nvlpubs.nist.gov/nistpubs/FIPS/NIST.FIPS.204.pdf), section 3.4, says not to sign this way where
  side-channel attacks (reading or disturbing the machine as it signs) are a concern and nothing else prevents them.
  This library adds no countermeasure of its own.
- Neither the signing key nor the public key is wiped from memory.
- A token may be up to 8,000 bytes. Some servers and proxies limit one header to less than 8 KiB, so a deployment
  should check the limit of every hop.

## The questions behind the decisions

### Q-1. Which signature library? Answered by D-5

These answers were given for Ed25519. 2026-12-31: the library is now `ml-dsa` (D-5). Where it goes (Q-2) and how a
gate picks a key (Q-3) did not change.

`ed25519-compact` 2.6.1 passed 9 of 9 tests. The other three libraries passed 7, 5 and 2. The tests,
the results and the Wycheproof run are on their own page:
[The signature library trial](../evidence/signature-library-trial.md).

### Q-2. Where does the crypto dependency go? Answered by D-6

In `token`, where `present` verifies. D-6 gives the reason a separate signer crate was turned down.

### Q-3. How does a gate pick a key? Answered by D-7

The other way was for the gate to try each of its keys, up to the cap in SIG-14. That keeps the
token from choosing anything, but SIG-7 already allows a signed choice among the caller's keys. D-7
gives the costs that decided it.

## Design

This part describes the code as it is now. The module docs of `crates/token/src/format.rs` hold the grammar, and
`crates/token/src/signature.rs` holds everything that knows the algorithm. Each part ends with the alternatives
considered and turned down.

### DS-1. The token layout

Signed tokens use the version tag `v4`. In ABNF (a notation for grammars), where `SP` is one space:

```text
token       = v4-token
v4-token    = signed-part ";" signature
signed-part = "v4" ";" key-id ";" expires ";" run-id *( ";" caveat )
key-id      = 1*32( ALPHA / DIGIT / "-" / "_" )
expires     = "0" / ( %x31-39 0*19DIGIT )   ; a u64: at most 18446744073709551615
run-id      = 1*64( ALPHA / DIGIT / "-" / "_" )
signature   = 4412( ALPHA / DIGIT / "-" / "_" )  ; 3,309 bytes as unpadded base64url
caveat      = kind SP body                  ; unchanged since v1
```

The example at the top of this page follows it.

- Fields, in order. The version, the key id (DS-5), the latest-valid time (DS-4), the run id, the caveats, and
  last the signature (DS-3). `;` goes between fields and between caveats, one space inside a caveat. No field can
  hold a `;`.
- The front and the back are fixed. Before verification, `present` reads only the first two fields and the last
  4,413 bytes (`;` plus the signature). It finds each by position, never by parsing the fields between them. So
  the expiry, the run id and the caveats stay unread until the signature passes.
- The run id is required. Every `v4` token names a run. A caller with no run to name passes a fixed id of its
  own. The token has one shape, so the reader never decides how to read it from what it finds.
- The caveats are unchanged. The `Caveats` handle covers the caveat region only: everything after the run id's
  `;`, up to the signature's `;`. It holds no version, key id, expiry, run id or signature, so `check` depends on
  nothing but the caveats and the request. A token with no caveats ends `<run-id>;<signature>`, and its region is
  empty.
- Size limits. The whole token, signature included, stays within `MAX_TOKEN_BYTES` (8,000), checked first. The
  signature and its `;` take 4,413, which leaves 3,587 for the signed part. The fields before the calls take at
  most 121: `v4;` (3), a key id (32), `;` (1), an expiry (20), `;` (1) and a run id (64). So at least 54 calls of
  63 bytes fit, each with its `;`. The build fails if fewer than 50 would.

Turned down:

- A standard token format (JWS, PASETO, Biscuit). Each brings a decoder and a JSON or Protobuf parser into the
  core, so the core would parse on someone else's terms. Each also hides the caveats behind an encoding a person
  cannot read in a log. A standard format later stays a change inside the token format.
- The signature at the front, after the key id. It could also be found by position, but the signed bytes would be
  two pieces with the signature cut out of the middle. At the end, the signed part is one prefix of the token.
- The signature in a second header. Hops can drop, repeat or reorder headers, and a pair of values is no longer
  one token per sealed set.
- An optional run id, written as an empty field or as a second signed version. Either gives the token two shapes,
  or a field whose emptiness changes what `present` returns. `v1` and `v2` were two versions only because the run
  id came later.

### DS-2. The signed bytes and their label

The signed bytes are a fixed 26-byte label followed by the signed part of the token, which is every byte before
the token's last `;`:

```text
signed-bytes = label signed-part
label        = "purnell-maneuver token v4" %x00
```

- The label names this library and the token version. It ends in a zero byte, which no token byte can be, since
  every token byte is printable ASCII. So the label always ends at the same place and no token text can pass for
  it.
- The signed part starts with `v4;` and the key id, so the version and the key choice are both signed. Swapping
  the key id, even for another id the caller lists for the same key, fails the signature.
- Each version has its own label, so a signature made for one version never verifies as another.
- The library gets the signed bytes in full, with an empty context string (FIPS 204's optional label of its own,
  left unused). The signed bytes are at most 3,613 bytes: the label plus 3,587.

Turned down:

- Signing the token text with no label. A signature the same key made for another purpose, over bytes that also
  read as a token, would verify.
- Signing a hash of the token. A hash step gains nothing: the input is at most 3,613 bytes, and ML-DSA hashes it
  anyway.

### DS-3. The signature encoding

The signature is the 3,309 bytes ML-DSA-65 produces, written as 4,412 characters of base64url (RFC 4648) with no
padding.

- Read strictly. Exactly 4,412 characters, each `A-Z`, `a-z`, `0-9`, `-` or `_`. Anything else, `=`, `+` and `/`
  included, denies as `MalformedSignature`, before any signature work.
- One spelling. Every three bytes are four characters and 3,309 divides by three, so no bits are spare. Bytes
  that do not decode as an ML-DSA-65 signature deny as `BadSignature`.
- It fits a header. It is printable ASCII and holds no `;` or space.

Turned down:

- Hex. It would take 6,618 characters and leave room for far fewer calls. `v3` used hex, for reasons that no
  longer apply ([below](#what-was-decided-for-v3)).
- Raw bytes. Not printable, so not a header value.

### DS-4. Expiry

- The field. `expires` is the latest-valid time, in whole seconds since 1970-01-01T00:00:00Z not
  counting leap seconds (Unix time), as an unsigned 64-bit number. It is written exactly as Rust's
  `Display` writes a `u64`: decimal, no sign, no leading zero, and `0` on its own. Any other
  spelling, or a value above `u64::MAX`, is `MalformedToken`. It sits in the signed part, so it is
  read only after the signature passes.
- The time source. The caller passes the current time into `present` as a `u64` in the same unit
  (`now`). The library never reads a clock. Where `now` comes from, and how far gate clocks may
  drift, is the deployment's job.
- The boundary. A token is valid while `now <= expires`, and denies as `Expired` once
  `now > expires`. So a token still works during the second its latest-valid time names. SIG-3
  denies a time "before" the caller's time, and equal is not before.
- Sealing. The sealing call takes `expires` as a required argument, so no token is sealed without
  one. The library sets no lifetime limit. Sealing has no clock either, so how far ahead to set it
  is the sealing side's choice.

Turned down:

- Milliseconds. Finer than any token lifetime needs, and three more bytes on every request. JWT's
  `exp` is in seconds too (RFC 7519 §4.1.4, with NumericDate in §2).
- A leeway argument for clock drift. A caller who wants one passes `now` minus its leeway, so the
  library needs no second time parameter.
- A not-before or issued-at time. No requirement asks for one, and each is a second field and a
  second comparison.
- Fixed-width hex. One spelling either way, but decimal Unix time is what a person reading a log
  can turn into a date with common tools.

### DS-5. Key ids and the key list

Two types in `token`, re-exported from `gate`:

- `KeyId`. Built like `RunId`. `KeyId::new(bytes)` accepts 1 to
  `MAX_KEY_ID_BYTES` (32) bytes, each `A-Z`, `a-z`, `0-9`, `-` or `_`, and otherwise returns
  `Denial::MalformedKeyId`. That is the same rule and the same name that deny a token carrying such
  an id, as `RunId::new` shares `MalformedRunId`. It is compared as exact
  bytes, never folded.
- `TrustedKeys`. The caller's key list, built once and passed to every `present` call.
  `TrustedKeys::new(&[(KeyId, &[u8])])` takes each id with its 1,952-byte ML-DSA-65 public key and
  keeps its own copy of both. It refuses a bad list with a named `KeyListError` case:

  | Case | When |
  |---|---|
  | `NoKeys` | An empty list. A gate with no keys would deny every token, which is a setup mistake, not a policy. |
  | `TooManyKeys` | More than `MAX_TRUSTED_KEYS` (4) entries. |
  | `DuplicateKeyId` | Two entries with one id, so a lookup finds at most one key. One key listed under two ids is allowed, because the signature covers the id (D-7). |
  | `MalformedKey` | A key that is not 1,952 bytes, or whose last 1,920 bytes are all one value, as in a key never filled in. Anyone can make a signature that passes when that value is `0x00` or `0xff`. Every other 1,952 bytes are taken, and some of those are keys anyone can sign for, so this does not show that a key was honestly made. |

- The limits. `MAX_KEY_ID_BYTES = 32` holds a ULID (26), a 128-bit id in hex (32), or a dated name
  such as `seal-2026-11`. `MAX_TRUSTED_KEYS = 4` holds an old and a new key during a switch, with
  room to spare.
- Where the key checks run. Each key's length and the number of keys are checked when the caller
  builds `TrustedKeys`. `present` takes only a built `TrustedKeys`. So on every call those checks
  have passed before any signature work, and `present` does not repeat them.

Turned down:

- A 64-byte limit, the run id's. A key id names one of at most four keys and never holds another
  system's id, so the extra 32 bytes buy nothing and ride on every request.
- A key id derived from the key, such as a hash. SIG-17 rules it out: the lookup would need hashing,
  and the id would be tied to the key bytes.
- Keys passed as a plain list on each `present` call. `present` would then check lengths, validity
  and duplicate ids on every request. A built type checks them once, and an unchecked list cannot be
  passed at all.
- More than four keys. A switch needs two. A larger cap only grows a list the caller can get wrong.

### DS-6. The signing key and the sealing call

- `SigningKey`. Built by `SigningKey::from_seed(id: KeyId, seed: &[u8])` from a 32-byte seed. It expands the seed
  into the ML-DSA-65 signing key and keeps that on the heap. It refuses a seed that is not 32 bytes, or is all
  zeros, with `SigningKeyError::MalformedSeed`. A seed is the only form it takes.
- Its `Debug` prints the key id and no key byte.
- `token::encode_signed(key, expires, run, set)`. Writes the signed part, signs the label and the signed part,
  and appends `;` and the signature. It returns `SealError::TokenTooLong` if the finished token would be longer
  than `MAX_TOKEN_BYTES`, so it never makes a token that `present` denies for length. It returns
  `SealError::SigningFailed` if the library cannot sign. `seal::seal_signed` calls it and builds no token bytes
  itself (D-6).
- The public half. `SigningKey::public_key()` returns the 1,952-byte public half, derived from the seed. It is
  not secret. The sealing side hands those bytes to each gate, which passes them to `TrustedKeys::new` under the
  key's id, so a gate never holds the seed. It returns plain bytes, so the library stays out of the public API.
- Deterministic. The same key, expiry, run and set always give the same token. No fresh randomness is used, which
  has a cost (see [Risks](#risks)).
- Stack. Reading a key and checking a signature, and the whole round trip in a release build, each fit a thread
  with 256 KiB of stack. Tests in `signature.rs` check it.
- A two-step form, for a key held in a key service, is deferred. No caller holds one there today, and each public
  function adds to the surface `docs/what-it-does.md` lists in full. DS-2 fixes the bytes such a service would
  have to sign.

Turned down:

- Randomness from the caller on each signature. It makes signing non-deterministic, against SIG-10.
- Verifying each new signature inside `encode_signed`. It adds an error case no test can reach. Deterministic
  signing lets the vectors pin each token's exact bytes instead.

### DS-7. `present`: the order of checks

`present(token: &[u8], keys: &TrustedKeys, now: u64) -> Result<Presented, Denial>` runs these steps
in this order and stops at the first failure. Steps 1 to 6 do no signature work.

| Step | Reads | Fails as |
|---|---|---|
| 1 | the length is zero | `EmptyToken` |
| 2 | the length is over `MAX_TOKEN_BYTES` | `TokenTooLong` |
| 3 | the version: the bytes before the first `;`, or the whole token | `UnsignedToken` for `v1` or `v2`. `RetiredVersion` for `v3`. `UnknownVersion` for anything else but `v4` |
| 4 | the key id: the bytes after `v4;` up to the next `;`, which must exist | `MalformedKeyId`: missing, empty, over 32 bytes, or a byte outside the alphabet |
| 5 | the key id, looked up in `keys` as exact bytes | `UnknownKey` |
| 6 | the last 4,413 bytes: `;` then 4,412 base64url characters, starting after the key id's `;` | `MalformedSignature` |
| 7 | the signature over the label and the signed part, with the key from step 5 | `BadSignature`, also when the bytes do not decode as a signature |
| 8 | the expiry: after the key id's `;`, up to the next `;` | `MalformedToken` |
| 9 | `now` against the expiry | `Expired`, when `now > expires` |
| 10 | the run id: the next field, up to a `;` or the end of the signed part | `MalformedRunId`, also when it is missing |

The rest of the signed part is the caveat region. `present` does not read it. `check` reads it
later.

- Steps 1 to 3 were the first checks before signing too, with the old versions moved to named refusals.
- Steps 4 to 6 read the only things SIG-6 allows before verification besides the length and the
  version: the key choice and the signature, each with a fixed format and a size limit. Step 6
  requires the signature to start after the key id's `;`, so the two can never overlap in a short
  token.
- SIG-6's six denials keep their order: empty, too long, unknown version, unknown key, bad
  signature, expired. The three other token checks before the expiry sit at the step that reads the
  same field: `UnsignedToken` and `RetiredVersion` with the version, `MalformedKeyId` with the key id, and
  `MalformedSignature` with the signature, before the signature work.
- Step 7 is one check, made once. A key error cannot happen there, because `TrustedKeys` holds only keys it
  could decode.
- After step 10, `Presented` gives the caller the run id (`run()`, no longer an `Option`), the key
  id (`key_id()`) and the expiry (`expires_at()`), and gives `check` the `caveats()`. A `Caveats`
  handle exists only on this path, after steps 7 and 9 have passed. Its field stays private, so no
  other code can make one.
- `gate::check` reads the request, then the
  caveats, and its denials follow these.

Turned down:

- Checking the expiry before the signature. It reads a field before the signature is verified, against SIG-6, and answers "expired" to a forged token.
- `MalformedToken` for every format failure in steps 4 and 6. SIG-5 asks for a name per failure,
  and a separate name tells an operator whether the key id or the signature was garbled.
- Folding a malformed key id into `UnknownKey`. It can never match a key, so the verdict would be
  the same. But `MalformedKeyId` is also what `KeyId::new` returns, and one rule should have one
  name in both places.

### DS-8. The `Denial` names for tokens

Each is a case in `Denial`, named by `Denial::name` and listed with the other refusals in
`docs/what-it-does.md`:

| Case | Name | When |
|---|---|---|
| `UnsignedToken` | `unsigned_token` | a `v1` or `v2` token (SIG-16), step 3 |
| `RetiredVersion` | `retired_version` | a `v3` token, step 3 |
| `MalformedKeyId` | `malformed_key_id` | step 4, and `KeyId::new` |
| `UnknownKey` | `unknown_key` | step 5 |
| `MalformedSignature` | `malformed_signature` | step 6 |
| `BadSignature` | `bad_signature` | step 7 |
| `Expired` | `expired` | step 9 |

`UnknownVersion`'s documentation names `v4` as the version this build knows. The key list and the signing key
fail with their own enums, `KeyListError` and `SigningKeyError`, as sealing does with `SealError`. They are a
caller's setup errors, not refusals of a token. Each is `#[non_exhaustive]`.

Turned down: `UnknownVersion` for old versions. SIG-5 asks for an unsigned old token to have its own name, and a
name of its own tells an operator a client still sends an old format.

### DS-9. Retiring `v1`, `v2` and `v3`

When `v1` and `v2` were retired:

- Signing landed first. It added `KeyId`, `SigningKey`, `token::encode_signed` and
  `seal::seal_signed`, which wrote `v3` tokens that no `present` accepted yet. Nothing was accepted
  that was not accepted before.
- Verification landed as one change. `present` took `keys` and `now` and ran DS-7. `v1` and `v2`
  denied as `UnsignedToken`. `token::encode`, `token::encode_for`, `seal::seal` and `seal::seal_for`
  were removed, so nothing writes an unsigned token. The test
  `known_gap_until_signing_a_hand_written_canonical_token_is_allowed`
  (`crates/gate/src/lib.rs`) flipped to expect a denial, under its new name (SIG-2). No build
  accepts both an unsigned and a signed token.

When `v3` was retired (2026-12-31): `present` moved to `v4` and refuses `v3` as `RetiredVersion`, before any
signature work. The Ed25519 library was removed, so this build cannot check a `v3` signature. No build accepts
both `v3` and `v4`, so a sealing side and its gates move together. The run-record reader still takes `v3`, so old
records open. It does not check signatures.

Turned down: add the verifying code without calling it from `present`, then wire it in a second
change that also retires `v1` and `v2`. The second change would still hold everything that decides
behavior: the order of checks, the retirement and the flipped test. The first could test the
verifier only on its own, not the order SIG-6 fixes. That is two reviews of one decision, with no
risk removed.

### DS-10. The signed-token vectors

- Keys. Each key in `testdata/vectors/signed_tokens.json` is listed with its seed, its public key and its id.
  Every id starts with `test-only-`, so a key from the file is recognizable wherever it turns up. Signing is
  deterministic (DS-6), so each good case is an exact token.
- Good cases. An empty set, a set with both caveat kinds, one key listed under two ids, a second listed key, and
  `now` equal to `expires`.
- Bad cases, in that file:
  - an edited, short or padded signature, or one with `+` or `/` in it
  - an edited or added byte, or a swapped key id
  - another key's signature, an unlisted key or a blank trusted key
  - a signature made without the label or with the `v3` label
  - an Ed25519 signature padded to the new length
  - a real `v3` token, or a `v4` token renamed to `v3`
  - a token over the limit, or `now` one second past `expires`
- Denials that need no valid signature are in `testdata/vectors/flow.json`.
- The library's own vectors. `crates/token/tests/mldsa_wycheproof.rs` and `mldsa_acvp.rs` run Wycheproof's and
  NIST's ML-DSA-65 cases against the library. `testdata/ml-dsa/` holds one answer made with a second
  implementation.

Turned down: keys made fresh for each test run. Key generation needs randomness, which the core has none of, and
fresh keys give a binding no fixed token to compare against.

## What was decided for `v3`

2026-12-31: everything under this heading is about Ed25519 and `v3` tokens, which this build no longer makes or
checks. D-5 and D-6 are kept as written. The rest is shortened. The files and line numbers it names are of that time.

### D-5. Use `ed25519-compact`, pinned to an exact version, with `default-features = false`

The crate is [ed25519-compact](https://crates.io/crates/ed25519-compact), at 2.6.1 today.

- Why this one. It is the only candidate that meets the build rules with no exception (the trial is
  under Q-1). It has zero build scripts, zero proc-macros and zero dependencies. So
  `cargo deny --locked check` passed with the `allow-build-scripts` list empty, as it was then. That
  list now names two crates for the lab gate service, and the core reaches neither. The crate builds
  `no_std` with `alloc` on all three wasm targets. Its checks on non-canonical signatures pass. It
  is maintained: 2.6.1 was released on 2026-11-07.
- Prior use. [pasetors](https://github.com/brycx/pasetors), a `no_std` PASETO token library,
  switched from `ed25519-dalek` to it for fewer dependencies
  ([changelog](https://github.com/brycx/pasetors/blob/master/CHANGELOG.md),
  [issue 48](https://github.com/brycx/pasetors/issues/48)). Google's
  [OpenSK](https://github.com/google/OpenSK/blob/develop/libraries/opensk/Cargo.toml) uses it as
  an optional software backend, at version 1.x (`version = "1"`).
- Accepted risks. The crate has one owner on crates.io. We found no public audit of it.
- What covers them. The committed `Cargo.lock` with `--locked`. Dependabot's 7-day cooldown for
  Rust crates (`.github/dependabot.yml`). Reading the diff of each version bump, which is one diff,
  since the crate has no dependencies. Our own test vectors (SIG-15).
- What would make us switch. We would move to `ed25519-dalek` and add a reviewed build-script
  exception to `deny.toml` if a Wycheproof or speccheck vector fails on a properly made key, a
  security advisory is filed against the crate, or the crate goes unmaintained.

### D-6. The signature library goes in `token`, and only there

`crates/token/Cargo.toml` has `ed25519-compact = { version = "=2.6.1", default-features = false }`.
`seal` and `gate` have no line for it and reach it only through `token`, so the version is pinned in
one file. It is `token`'s one dependency. Before signing, `token` had none, on purpose.

- Who does what. `token` verifies, in `present`. It also builds the signed bytes, which start with a fixed label
  (DS-2), and signs them, because only `token::format` knows the token bytes. `seal` signs by calling `token` and
  never builds token bytes itself.
- Why not a separate signer crate. `seal` would build the bytes to sign and the new crate would sign
  them. But the library has no verify-only build. Its one switch, `disable-signatures`, removes
  signing and verifying together and leaves only X25519. In the published 2.6.1 crate that is line
  56 of the packaged `Cargo.toml` (line 24 of the author's `Cargo.toml.orig`) and `src/lib.rs` lines
  95-96 and 118-123. The signing code ships inside `token` either way, so a second crate would add a
  crate and keep no code out.
- What was checked. On 2026-11-28, in a scratch copy with the line added to `token` alone:
  `cargo tree` shows the library has no dependencies of its own, `cargo deny --locked check`
  passes, the three wasm builds pass, and `cargo metadata` shows no build-script or proc-macro
  target. Signing is deterministic when `sign` gets `None` for its noise argument. Detail is in the
  [notes](../../purnell-maneuver-notes.md).

### The `v3` signature encoding (DS-3 then)

The signature was the 64 bytes Ed25519 produces, written as 128 lowercase hex digits. Turned down then:

- Base64url without padding (86 characters). It saves 42 bytes, but 86 characters carry 516 bits
  for 512, and a decoder that ignores the 4 spare bits accepts 16 spellings of one signature
  (RFC 4648 §3.5). Hex has no spare bits, and the repo already writes its own hex decoding to
  avoid a crate for it (`AGENTS.md:37-41`).

### Keys outside the contract

SIG-7 then asked for keys of prime order. A key of prime order is a normal key, the kind honest key
generation makes. Small-order and mixed-order keys are malformed points that honest key generation
never makes, and they are outside the contract.

The reason is how the library treats them. A cofactored check multiplies both sides of the signature
equation by 8, so it also accepts some signatures made under a mixed-order key. Of the speccheck
vectors with a mixed-order key (2, 3, 4, 5, 8 and 9, in the table in the ed25519-speccheck README),
only 3, 4 and 5 verify with `ed25519-compact`, and 4 and 5 verify only because its check is
cofactored. Only the trusted sealing side, which can sign anyway, could supply such a key.

The 29 vectors Wycheproof marks "acceptable" use such keys, and are recorded with the result this
library gives: the 8 small-order keys are rejected and the 21 mixed-order keys verify. These
vectors are informational. The test `crates/token/tests/wycheproof.rs` keeps each one's observed
result plus an `outside_contract` flag, and a binding may skip or report them without failing.
Speccheck 3 to 5 are informational in the same way. The repo holds no vectors for them.
