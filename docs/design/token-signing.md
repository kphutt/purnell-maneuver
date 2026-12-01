# Token signing

Status: built. Signing landed first, then verification and the retirement of `v1` and `v2`
together (DS-9). The signature library is chosen (D-5), and so are the crate it goes in (D-6) and
how a gate picks a key (D-7). The design section fixes the token layout, the signed bytes and the
order of checks.
Backlog item: [PM-27](../../purnell-maneuver-backlog.md).

## Problem

Anyone who can set the token header can write a valid token today. The grammar is public, so a
client that controls its own token can list any destination it likes, and the gate allows it.

The attacker is whoever holds or relays a token. After signing, only the sealing side can make a
token that the gate accepts.

## Background

- **A token** lists the destinations a run may reach, in plain text. `seal` makes one from what a
  trusted run requested.
- **A caveat** is one entry in that list. "Canonical" means it is written in the one spelling the
  [canonicalizer](../canonicalizer.md) accepts.
- **A run id** is an optional label in a `v2` token, naming the run the token came from.
- **A gate** is the process that receives a request and a token. It calls `token::present` to split
  the token, then `gate::check` to decide. `check` only gets an opaque `Caveats` handle, never the
  token bytes or the run id.

## Decisions

- **D-1. Public-key signatures.** The sealing side signs with a private key. A gate gets only the
  public key, so it can check tokens but cannot make them. A shared secret would let anyone who
  breaks into one gate write new tokens.
- **D-2. Tokens expire.** The sealing side writes a latest-valid time into the signed bytes. The
  caller passes the current time into verification, so the library still never reads a clock.
- **D-3. Verification happens in `token::present`.** It is the only place that sees the whole
  token. `check` keeps getting only the `Caveats` handle.
- **D-4. Narrowing is out of scope.** In this version, nobody can add restrictions to a sealed
  token. A later design may let a holder narrow a token without a signing key.
- **D-5. Use `ed25519-compact`, pinned to an exact version, with `default-features = false`.**
  The crate is [ed25519-compact](https://crates.io/crates/ed25519-compact), at 2.6.1 today.
  - **Why this one.** It is the only candidate that meets the build rules with no exception. It has
    zero build scripts, zero proc-macros and zero dependencies, so `cargo deny --locked check` passes
    with the `allow-build-scripts` list as it was then (empty; it now names two crates for the lab gate service, and the core reaches neither). It builds `no_std` with `alloc` on all three wasm
    targets. Its checks on non-canonical signatures pass (see the evidence under Q-1). It is
    maintained: 2.6.1 was released on 2026-11-07.
  - **Prior use.** [pasetors](https://github.com/brycx/pasetors), a `no_std` PASETO token library,
    switched from `ed25519-dalek` to it for fewer dependencies
    ([changelog](https://github.com/brycx/pasetors/blob/master/CHANGELOG.md),
    [issue 48](https://github.com/brycx/pasetors/issues/48)). Google's
    [OpenSK](https://github.com/google/OpenSK/blob/develop/libraries/opensk/Cargo.toml) uses it as
    an optional software backend, at version 1.x (`version = "1"`).
  - **Accepted risks.** The crate has one owner on crates.io. We found no public audit of it.
  - **What covers them.** The committed `Cargo.lock` with `--locked`, Dependabot's 7-day cooldown
    for Rust crates (set in `.github/dependabot.yml`), reading the diff of each version bump (one
    crate with no dependencies, so each version bump is one diff to read), and our own test
    vectors (SIG-15).
  - **What would make us switch.** We would move to `ed25519-dalek` and add a reviewed
    build-script exception to `deny.toml` if any of these happens: a Wycheproof or speccheck vector
    fails on a properly made key, a security advisory is filed against the crate, or the crate
    goes unmaintained.
- **D-6. The signature library goes in `token`, and only there.** `crates/token/Cargo.toml` gets
  `ed25519-compact = { version = "=2.6.1", default-features = false }`. `seal` and `gate` get no
  line for it and reach it only through `token`, so the version is pinned in one file. Three places
  say today that the core has no dependencies, or one, and the commit that adds the line updates
  all of them: the comment in `crates/token/Cargo.toml`, the crate docs in
  `crates/token/src/lib.rs` ("no dependencies"), and the build-rules row in `docs/what-it-does.md`
  ("one runtime dependency", which is `subtle` in `gate` today).
  - **Who does what.** `token` verifies, in `present` (D-3). It also builds the signed bytes, label
    first (SIG-9), and signs them, because only `token::format` knows the token bytes. `seal` signs
    by calling `token` and never builds token bytes itself.
  - **Why not a separate signer crate.** The library has no verify-only build. Its one switch,
    `disable-signatures`, removes signing and verifying together and leaves only X25519
    (in the published 2.6.1 crate: line 56 of the packaged `Cargo.toml`, which is line 24 of the
    author's `Cargo.toml.orig`, and `src/lib.rs` lines 95-96 and 118-123). The signing code
    ships inside `token` either way, so a second crate would add a crate and keep no code out.
  - **What was checked.** On 2026-11-28, in a scratch copy with the line added to `token` alone:
    `cargo tree` shows the library has no dependencies of its own, `cargo deny --locked check`
    passes, the three wasm builds pass, and `cargo metadata` shows no build-script or proc-macro
    target. Signing is deterministic when `sign` gets `None` for its noise argument (SIG-10).
    Detail is in the [notes](../../purnell-maneuver-notes.md).
  - **Settled in the design section.** Whether `token` also offers a two-step form (signed bytes
    out, signature in) for a key held in a key service: deferred, with the reasons in DS-6.
- **D-7. The token names its key, and the signature covers the name.** The caller gives a gate each
  public key together with a key id it chooses (SIG-17). The sealing side writes the id of its
  signing key into the token, inside the signed bytes. `present` reads the id, finds that one key
  among the caller's keys and verifies once. An id the caller did not supply denies as "unknown
  key" (SIG-5), before any signature work (SIG-6).
  - **Why not try each key.** A verify against the wrong key costs as much as one against the
    right key: 51 to 71 µs either way across the measured runs (1 KiB message, one desktop CPU).
    Trying each of N keys costs up to N verifies, and a forged token always pays all N, so an
    attacker gets N verifies per request. A named key costs one verify, or none for an unknown id.
    Trying each key also cannot tell "unknown key" from "bad signature", which SIG-5 and SIG-6 keep
    apart.
  - **How it meets SIG-7.** The version still fixes the algorithm. The id names a key, never an
    algorithm, and carries no key bytes. It can pick only among keys the caller supplied, and the
    signature covers it. That cover matters when a caller lists one key under two ids: without it,
    swapping the id would still verify, which is an edit that is not denied (SIG-1) and a second
    spelling of one token (SIG-8).
  - **How it meets SIG-14.** During a switch, a gate holds the old and the new key under different
    ids, and each token names the one that signed it. The cap on the number of keys stays. It now
    bounds the key list, which is checked before any signature work (SIG-12, DS-5), not the
    verifies per request, which are at most one.
  - **Prior art.** Comparable formats name the key: the JWS `kid` header
    ([RFC 7515 §4.1.4](https://www.rfc-editor.org/rfc/rfc7515#section-4.1.4)), PASETO's footer
    `kid`, whose ids must be independent of the keys and whose lookup must fail closed
    ([PASETO, Key-ID Support](https://github.com/paseto-standard/paseto-spec/blob/master/docs/02-Implementation-Guide/01-Payload-Processing.md)),
    Biscuit's `rootKeyId`
    ([specification](https://github.com/eclipse-biscuit/biscuit/blob/main/SPECIFICATIONS.md)) and a
    macaroon's public identifier
    ([libmacaroons](https://github.com/rescrv/libmacaroons/blob/master/README)). Timings are in the
    [notes](../../purnell-maneuver-notes.md).

## Requirements

Each requirement has an ID, so tests and the design can point at it.

### What signing must do

- **SIG-1. An edited token is denied.** Changing, adding or removing any byte of a signed token,
  the signature included, makes it deny.
- **SIG-2. A hand-written token is denied.** A token the sealing side did not sign is denied, even
  when every caveat in it is canonical. The test
  `known_gap_until_signing_a_hand_written_canonical_token_is_allowed` changes to expect a denial,
  and gets a new name.
- **SIG-3. An expired token is denied.** A token whose latest-valid time is before the time the
  caller passes in is denied. A token with no latest-valid time cannot be sealed.
- **SIG-4. Only a verified token can reach a decision.** The only way to get a `Caveats` handle is a
  token whose signature and expiry passed. No public function can return `Allowed`, or answer
  `token::lists`, from an unverified token.
- **SIG-5. Each failure has its own named denial.** New `Denial` cases cover at least an unsigned
  old token, an unknown key, a bad signature and an expired token. Nothing panics or returns a text
  message.
- **SIG-6. A fixed order of checks.** Before verification, `present` may read only these, each with
  a fixed format and a size limit: the length, the version, the key choice and the signature. No
  caveat or run id is read until the signature passes. The order of denials is: empty, too long,
  unknown version, unknown key, bad signature, expired. After that, `check` reads the request, then
  the caveats, as it does today.
- **SIG-7. The token never chooses how it is checked.** The version fixes the algorithm. A key
  choice in the token, if there is one, only picks among keys the caller supplied, and the
  signature covers it. A key of the wrong type or length is denied before any signature work. A
  public key must be a properly made key of prime order, and the caller supplies only such keys. A
  small-order or mixed-order key is outside the contract. The reason: of the speccheck vectors with a
  mixed-order key (2, 3, 4, 5, 8 and 9; see the table in the ed25519-speccheck README), only 3, 4
  and 5 verify with `ed25519-compact`, and 4 and 5 verify only because its check is cofactored. Only the trusted sealing side, which can sign anyway,
  could supply such a key.

  Terms. A key of prime order is a normal key, the kind honest key generation makes. Small-order
  and mixed-order keys are malformed points that honest key generation never makes. A cofactored
  check multiplies both sides of the signature equation by 8, so it also accepts some signatures
  made under a mixed-order key.
- **SIG-8. One valid spelling per signed token.** The scheme must reject a second spelling of a
  valid signature. The signature is written in a fixed-length encoding that is read strictly. It
  uses printable ASCII, contains no `;` or space, and fits in an HTTP header. Each sealed set still
  has exactly one token.
- **SIG-9. A signature cannot be reused elsewhere.** The signed bytes start with a fixed label
  naming this library and the token version, so a signature made for anything else does not verify.
- **SIG-17. A key id is a label, not a key.** The caller assigns each key an id (D-7). An id is not
  derived from the key bytes, so reading one is a plain lookup with no hashing, and it is not
  secret: every token carries it in plain text. It uses the run id's alphabet (`A-Z`, `a-z`, `0-9`,
  `-` and `_`), so it cannot break the token grammar. It is never empty, as a run id is never
  empty, and it has a byte limit the design section fixes. All three are checked before the id is
  read, and it is compared as exact bytes, never folded.
  A key list with two keys under one id is refused when the caller builds it, so a lookup finds at
  most one key.

### What it must keep

- **SIG-10. No I/O, no randomness.** Neither signing nor verifying reads a file, a network, a clock
  or a random source, or starts a thread. Keys and the current time come in from the caller.
  Signing is deterministic, so the same key and set always give the same token.
- **SIG-11. The same build rules.** Every core crate, including any new signing crate, follows the
  README's "Design rules". That means `no_std` with `alloc`, no panics in library code, no `unsafe`
  code, plain data in and out, and the three wasm builds in `.github/workflows/ci.yml`. Nothing in
  the core crates' dependency graph has a build script or a proc-macro.
- **SIG-12. Bounded cost.** Before any signature work, the token length, each key's length and the
  number of keys are checked: the token's length by `present`, and the keys when the caller builds
  the key list that `present` takes (DS-5). A signed token, signature included, stays within
  `MAX_TOKEN_BYTES` (8,192). `seal` counts the signature when it checks that limit, so it never
  makes a token that `present` would deny.
- **SIG-13. Tokens stay plain text.** A signed token is still printable ASCII that fits in an HTTP
  header. It is not encrypted, so the existing limit still applies: do not learn paths that contain
  secrets.

### What it must allow

- **SIG-14. Key replacement without an outage.** A gate can accept a new key and an old key at the
  same time, up to a small fixed number of keys. That lets the sealing side switch keys, then
  retire the old one.
- **SIG-15. Shared test vectors.** Signed tokens get vectors in `testdata/vectors/`, made with test
  keys that are marked as test-only. They include bad cases, such as an edited signature and a
  second spelling of one. The vectors include the Wycheproof Ed25519 set. A binding in another
  language can then check that it gives the same answers. The 29 vectors Wycheproof marks
  "acceptable" (small-order and mixed-order keys) are recorded with the result this library
  gives: the 8 small-order keys are rejected and the 21 mixed-order keys verify. SIG-7 puts those
  keys outside the contract, so these vectors, and speccheck 3 to 5, are informational: each keeps
  its observed result plus an `outside_contract` flag, and a binding may skip or report them
  without failing.

### What changes with it

- **SIG-16. Unsigned tokens are retired.** `v1` and `v2` tokens deny with a named case, and signed
  tokens use a new version. No tokens are in use yet, so there is no period where both are
  accepted. The same change updates the README, the `try` example, AGENTS.md, the page of what
  the library does, and the tests that use hand-written tokens.

## Non-goals

- **Revocation lists.** They need a list fetched from outside the library. Expiry (D-2) and key
  retirement are the only ways to stop a token.
- **Narrowing a sealed token.** See D-4.
- **Key generation, storage and distribution.** Making keys needs randomness, and where keys live
  is the deployment's job.
- **Encrypting tokens.** See SIG-13.

## Open questions

1. **Q-1. Which signature library?** Answered by D-5. The evidence follows.

   The nine tests a library had to pass, and where each comes from:

   1. No build script or proc-macro in the core crates' dependency graph (SIG-11).
   2. `cargo deny --locked check` passes (SIG-11).
   3. `no_std` with `alloc` builds on the three wasm targets (SIG-11).
   4. A second spelling of a valid signature is rejected, checked with the
      [ed25519-speccheck](https://github.com/novifinancial/ed25519-speccheck) vectors (SIG-8).
   5. Deterministic, with no randomness crate (SIG-10).
   6. A key of the wrong length gives a typed error (SIG-7).
   7. Signs and verifies raw bytes, so the label of SIG-9 can lead the signed bytes (SIG-9).
   8. A supply chain we can trust (no SIG item; from the README's design rules and `deny.toml`).
   9. Actively maintained (no SIG item; a basic bar for any dependency).

   Results, measured on 2026-11-26 with `default-features = false`, plus the features each
   library needs to build: `alloc` and `zeroize` for dalek, `alloc` for zebra and `datalog-macro`
   for biscuit-auth:

   | Library | Passed | Why the rest failed |
   |---|---|---|
   | `ed25519-compact` 2.6.1 | 9 of 9 | |
   | `ed25519-dalek` 3.0.0 | 7 of 9 | Build script in `curve25519-dalek`, plus proc-macro and build-script crates on x86_64, so tests 1 and 2 fail. |
   | `ed25519-zebra` 5.0.0 | 5 of 9 | The same build scripts, so tests 1 and 2 fail. Test 4 fails because it follows ZIP215, which accepts non-canonical R and A. Test 5 fails because `rand_core` is a required dependency. |
   | `biscuit-auth` 6.0.0 | 2 of 9 | It fails tests 1, 2, 3, 5, 7 and 8, and passes 6 and 9. Test 4 could not be run, because its public API cannot verify a bare signature. Reasons: 14 build scripts and 7 proc-macros in its graph (with `datalog-macro` on). It needs `std`. `rand`, `rand_core` and `getrandom` are required. An open advisory is in its graph. |

   `ed25519-dalek` is used by [libsignal](https://github.com/signalapp/libsignal/blob/main/Cargo.toml),
   [Arti](https://gitlab.torproject.org/tpo/core/arti/-/blob/main/crates/tor-llcrypto/Cargo.toml),
   [vodozemac](https://github.com/matrix-org/vodozemac/blob/main/Cargo.toml) and
   [ssh-key](https://github.com/RustCrypto/SSH/blob/master/ssh-key/Cargo.toml). We would take it
   only with a reviewed build-script exception.

   Wycheproof: all 210 vectors in `testvectors_v1/ed25519_test.json` (C2SP/wycheproof, at commit
   `65ca494`) were run through `PublicKey::from_slice` and `verify`. All 117 valid vectors verify
   and all 64 invalid ones are rejected. The 29 marked acceptable are all small-order or
   mixed-order public keys: 8 small-order keys are rejected and 21 mixed-order keys verify, which
   matches the SIG-7 contract.
2. **Q-2. Where does the crypto dependency go?** Answered by D-6. `token` had no dependencies on
   purpose, and only `token::format` knows the token bytes. Verifying in `present` gives `token`
   its first dependency. The other option was to keep signing out of `token`, with `seal` building
   the bytes to sign and a separate signer crate signing them. The library has no verify-only
   build, so that crate would keep no code out of `token`.
3. **Q-3. How does a gate pick a key?** Answered by D-7. One way: the gate tries each of its keys,
   up to the cap in SIG-14. The other: the token names one key, and the signature covers that
   name. Trying each key keeps the token from choosing anything, but SIG-7 already allows a signed
   choice among the caller's keys. Naming one key costs one verify per request instead of up to N,
   and it is the only one of the two that can tell "unknown key" from "bad signature" (SIG-5).

## Risks

These are accepted for this version:

- **A copied token works until it expires.** Signing proves who made a token, not who holds it.
  Anyone who copies one from a log or a hop can use it until its latest-valid time.
- **Retiring a key stops every token signed with it.** It is the only way to stop a token early.
- **A token works at any gate that trusts the same key.** Nothing ties a token to one deployment.
- **Post-quantum signatures are much larger.** If one is added later, the 8,192-byte limit may need
  to grow.

## Design

Facts about the code cite `main` at commit `a66ad34`. Facts about the signature library cite
`ed25519-compact` 2.6.1 as published on crates.io, by path inside the packaged crate. Each part
ends with the alternatives it turned down, and the table at the end points each requirement to the
part that meets it.

### DS-1. The token layout

Signed tokens use a new version tag, `v3`. The grammar, in the ABNF `format.rs` already uses
(`crates/token/src/format.rs:9-24`), where `SP` is one space:

```text
token       = v3-token
v3-token    = signed-part ";" signature
signed-part = "v3" ";" key-id ";" expires ";" run-id *( ";" caveat )
key-id      = 1*32( ALPHA / DIGIT / "-" / "_" )
expires     = "0" / ( %x31-39 0*19DIGIT )   ; a u64: at most 18446744073709551615
run-id      = 1*64( ALPHA / DIGIT / "-" / "_" )
signature   = 128( DIGIT / %x61-66 )        ; 64 bytes as lowercase hex
caveat      = kind SP body                  ; unchanged from v1 and v2
```

For example, with the 128 hex digits shortened to `<signature>`:

```text
v3;seal-2026-11;1798761600;run-1;http GET https example.com /orders;<signature>
```

- **Fields, in order.** The version, the key id (DS-5), the latest-valid time (DS-4), the run id,
  the caveats, and last the signature (DS-3). The separators are the ones the format has today:
  `;` between fields and between caveats, one space inside a caveat (`format.rs:122-123`). No field
  can hold a `;`.
- **The front and the back are fixed.** Before verification, `present` reads only the first two
  fields and the last 129 bytes (`;` plus 128 hex digits). It finds each by position, never by
  parsing the fields between them, so the expiry, the run id and the caveats stay unread until the
  signature passes (SIG-6).
- **The run id is required.** Every `v3` token names a run. A caller with no run to name passes a
  fixed id of its own. The token has one shape, so the reader never decides how to read it from
  what it finds, which is the reason `format.rs:55-60` gives for making `v2` a new version.
- **The caveats are unchanged.** The caveat grammar, the sort order and the strict read-back
  (`format.rs:387-433`) are reused as they are. The `Caveats` handle covers the caveat region only:
  everything after the run id's `;`, up to the signature's `;`. It holds no version, key id,
  expiry, run id or signature, so `check` still depends on nothing but the caveats and the request
  (`format.rs:180-184`). A token with no caveats ends `<run-id>;<signature>`, and its region is
  empty (`body: None`, as today).
- **Size limits.** The whole token, signature included, stays within `MAX_TOKEN_BYTES` (8,192,
  `format.rs:110`), checked first. The fixed parts cost at most 250 bytes: `v3;` (3), a key id
  (32), `;` (1), an expiry (20), `;` (1), a run id (64, `format.rs:118`), and `;` plus the signature
  (129). The one new field limit is `MAX_KEY_ID_BYTES = 32` (DS-5).

Turned down:

- **A standard token format (JWS, PASETO, Biscuit).** Each brings a base64 decoder and a JSON or
  Protobuf parser into a core that has no dependencies so that nothing parses on someone else's
  terms (`crates/token/Cargo.toml:12-13`), and each hides the caveats behind an encoding a person
  cannot read in a log. The format module already expects a standard format later
  (`format.rs:3-5`); this design keeps that a change inside one file.
- **The signature at the front, after the key id.** It could also be found by position, but the
  signed bytes would be two pieces with the signature cut out of the middle. At the end, the signed
  part is one prefix of the token.
- **The signature in a second header.** Hops can drop, repeat or reorder headers, and a pair of
  values is no longer one token per sealed set (SIG-8).
- **An optional run id**, written as an empty field or as a second signed version. Either gives the
  token two shapes, or a field whose emptiness changes what `present` returns. `v1` and `v2` are two
  versions only because the run id came later.

### DS-2. The signed bytes and their label

The signed bytes are a fixed 26-byte label followed by the signed part of the token, which is every
byte before the token's last `;`:

```text
signed-bytes = label signed-part
label        = "purnell-maneuver token v3" %x00
```

- **The label** names this library and the token version (SIG-9). It ends in a zero byte, which no
  token byte can be (every token byte is printable ASCII), so the label always ends at the same
  place and no token text can pass for it.
- **The signed part starts with `v3;` and the key id**, so the version and the key choice are both
  signed. Swapping the key id, even for another id the caller lists for the same key, fails the
  signature (D-7, SIG-1).
- **A later version gets its own label** (`... v4`), so a `v3` signature never verifies as anything
  else, even over the same bytes.
- **The library gets the signed bytes in full.** Ed25519 hashes the whole message itself, once for
  the nonce and once for the challenge (`src/ed25519.rs:384-396` in ed25519-compact 2.6.1), so
  there is no digest to hand it instead. Verifying uses `verify_incremental`, then absorbs the label
  and then the signed part (`src/ed25519.rs:258-260`, `:278-280`). That is the same computation as
  `verify` over the two joined (`:284-288`), without copying up to 8 KiB first. The signed bytes are
  at most 8,089 bytes: the label, plus a signed part of at most 8,192 minus 129.

Turned down:

- **Signing the token text with no label.** A signature the same key made for another purpose, over
  bytes that also read as a token, would verify. SIG-9 forbids that.
- **Ed25519ctx or Ed25519ph (RFC 8032 §5.1), whose context string does the labelling.**
  ed25519-compact offers only plain Ed25519: `sign` and `verify` take a message and nothing else
  (`src/ed25519.rs:284`, `:373`). A label inside the message gives the same separation with the
  library as it is.
- **Signing a hash of the token.** A hash step gains nothing: the input is at most 8 KiB, and
  Ed25519 hashes it anyway.

### DS-3. The signature encoding

The signature is the 64 bytes Ed25519 produces (`R` then `S`, `src/ed25519.rs:188`), written as 128
lowercase hex digits, two per byte, high half first.

- **Read strictly.** Exactly 128 bytes, each `0-9` or `a-f`. An uppercase digit, any other byte or
  any other length denies as `MalformedSignature` (DS-8), before any signature work.
- **One spelling.** Each byte has one lowercase hex spelling, so the encoding adds no second
  spelling. The library adds none at the curve level either: it rejects an `S` that is not below the
  group order (`src/ed25519.rs:243`, `src/edwards25519.rs:1486-1510`), and an `R` whose encoding is
  not canonical (`src/ed25519.rs:245`, through `src/edwards25519.rs:248-276`, which rejects a
  non-canonical `y` at `:251` and a negative zero `x` at `:274`). Those are the second spellings
  of a valid signature that SIG-8 names.
- **It fits a header.** It is printable ASCII and holds no `;` or space (SIG-8, SIG-13).

Turned down:

- **Base64url without padding (86 characters).** It saves 42 bytes, but 86 characters carry 516
  bits for 512, and a decoder that ignores the 4 spare bits accepts 16 spellings of one signature
  (RFC 4648 §3.5). Hex has no spare bits, and the repo already hand-writes hex decoding rather than
  take a crate for it (AGENTS.md:37-41).
- **Raw bytes.** Not printable, so not a header value (SIG-13).

### DS-4. Expiry

- **The field.** `expires` is the latest-valid time, in whole seconds since 1970-01-01T00:00:00Z
  not counting leap seconds (Unix time), as an unsigned 64-bit number. It is written exactly as
  Rust's `Display` writes a `u64`: decimal, no sign, no leading zero, and `0` on its own. Any other
  spelling, or a value above `u64::MAX`, is `MalformedToken`. It sits in the signed part, so it is
  read only after the signature passes.
- **The time source.** The caller passes the current time into `present` as a `u64` in the same
  unit (`now`). The library never reads a clock (D-2, SIG-10). Where `now` comes from, and how far
  gate clocks may drift, is the deployment's job.
- **The boundary.** A token is valid while `now <= expires`, and denies as `Expired` once
  `now > expires`. So a token still works during the second its latest-valid time names (SIG-3
  denies a time "before" the caller's time, and equal is not before).
- **Sealing.** The sealing call takes `expires` as a required argument, so no token is sealed
  without one (SIG-3). The library sets no lifetime limit: sealing has no clock either, so how far
  ahead to set it is the sealing side's choice.

Turned down:

- **Milliseconds.** Finer than any token lifetime needs, and three more bytes on every request.
  JWT's `exp` is in seconds too (RFC 7519 §4.1.4, with NumericDate in §2).
- **A leeway argument for clock drift.** A caller who wants one passes `now` minus its leeway, so
  the library needs no second time parameter.
- **A not-before or issued-at time.** No requirement asks for one, and each is a second field and a
  second comparison.
- **Fixed-width hex.** One spelling either way, but decimal Unix time is what a person reading a log
  can turn into a date with common tools.

### DS-5. Key ids and the key list

New types in `token`, re-exported from `gate`:

- **`KeyId`.** Built like `RunId` (`format.rs:140-161`). `KeyId::new(bytes)` accepts 1 to
  `MAX_KEY_ID_BYTES` (32) bytes, each `A-Z`, `a-z`, `0-9`, `-` or `_`, and otherwise returns
  `Denial::MalformedKeyId`: the same rule and the same name that deny a token carrying such an id,
  as `RunId::new` shares `MalformedRunId` today (`format.rs:143-145`). It is compared as exact
  bytes, never folded (SIG-17).
- **`TrustedKeys`.** The caller's key list, built once and passed to every `present` call.
  `TrustedKeys::new(&[(KeyId, &[u8])])` takes each id with its 32-byte Ed25519 public key and keeps
  its own copy of both. It refuses the list with a named `KeyListError` case:
  - `NoKeys`: an empty list. A gate with no keys would deny every token, which is a setup mistake,
    not a policy.
  - `TooManyKeys`: more than `MAX_TRUSTED_KEYS` (4) entries (SIG-14).
  - `DuplicateKeyId`: two entries with one id, so a lookup finds at most one key (SIG-17). One key
    listed under two ids is allowed, because the signature covers the id (D-7).
  - `MalformedKey`: a key that is not 32 bytes, or that the library's `PublicKey::validate` rejects
    because it is not a canonical encoding of a point, or is a point of small order.
    `PublicKey::from_slice` checks only the length (`src/ed25519.rs:28-36`); `validate` checks the
    rest (`:48-50`, `:54-60`). A mixed-order key passes; SIG-7 puts it outside the contract.
- **The limits.** `MAX_KEY_ID_BYTES = 32` holds a ULID (26), a 128-bit id in hex (32), or a dated
  name such as `seal-2026-11`. `MAX_TRUSTED_KEYS = 4` holds an old and a new key during a switch,
  with room to spare.
- **Where SIG-12's key checks run.** Each key's length and the number of keys are checked when the
  caller builds `TrustedKeys`. `present` takes only a built `TrustedKeys`, so on every call those
  checks have passed before any signature work, and `present` does not repeat them.

Turned down:

- **A 64-byte limit, the run id's.** A key id names one of at most four keys and never holds another
  system's id, so the extra 32 bytes buy nothing and ride on every request.
- **A key id derived from the key, such as a hash.** SIG-17 rules it out: the lookup would need
  hashing, and the id would be tied to the key bytes.
- **Keys passed as a plain list on each `present` call.** `present` would then check lengths,
  validity and duplicate ids on every request. A built type checks them once, and an unchecked list
  cannot be passed at all.
- **More than four keys.** A switch needs two. A larger cap only grows a list the caller can get
  wrong.

### DS-6. The signing key and the sealing call

- **`SigningKey`.** Built by `SigningKey::from_seed(id: KeyId, seed: &[u8])` from a 32-byte Ed25519
  seed. It derives the public key itself with `KeyPair::try_from_seed` (`src/ed25519.rs:433-449`),
  and refuses a seed that is not 32 bytes, or is all zeros, with `SigningKeyError::MalformedSeed`.
  It never takes a 64-byte secret key, whose public half the library does not check against the
  seed (`src/ed25519.rs:451-459`). That matters: `sign` hashes the stored public half into the
  challenge (`:376`, `:308-314`) but not into the nonce (`:384-394`), so one seed used with two
  different public halves signs one message with one nonce and two challenges, which gives away the
  secret scalar. Its `Debug` is written by hand and prints the key id only, because the library's
  `SecretKey` derives a `Debug` that prints the seed (`src/ed25519.rs:79`).
- **`token::encode_signed(key, expires, run, set)`.** Writes the signed part, signs the label and
  the signed part with `SecretKey::sign(message, None)`, and appends `;` and the hex signature. It
  returns `SealError::TokenTooLong` if the finished token, signature included, would be longer than
  `MAX_TOKEN_BYTES`: the caveat loop (today `format.rs:276-285`) stops once the signed part is
  longer than `MAX_TOKEN_BYTES - 129`. So it never makes a token that `present` denies for length
  (SIG-12). `seal::seal_signed` calls it and builds no token bytes itself (D-6).
- **The public half.** `SigningKey::public_key()` returns the key's 32-byte Ed25519 public
  half, derived from the seed. It is not secret. The sealing side hands those bytes to each
  gate, which passes them to `TrustedKeys::new` (DS-5) under the key's id, so a gate never
  holds the seed. It returns plain bytes, not the library's own key type, so the library
  stays out of the public API.
- **Deterministic.** With `None` for the noise, the nonce is a hash of the second half of the
  hashed seed and the message (`src/ed25519.rs:384-394`), which is RFC 8032's deterministic
  Ed25519. The same key, expiry, run and set always give the same token (SIG-10), and any RFC 8032
  library can recompute a vector's signature (SIG-15).
- **The library's features.** `default-features = false` (D-5) leaves out `random` (and with it
  `getrandom`), `std`, `pem` (and `ct-codecs`) and `x25519` (`Cargo.toml:48-63` and `:69-80` of the
  packaged crate). Do not turn on `self-verify`: it checks each new signature with `expect` inside
  `sign` (`src/ed25519.rs:399-405`), which is a panic path. Do not call `KeyPair::from_seed`, which
  also uses `expect` (`:426-428`).
- **The two-step form D-6 left open is deferred.** No caller holds a key in a key service today,
  and each public function adds to the surface `docs/what-it-does.md` lists in full. The format
  already allows it: a key service must sign the full signed bytes, not a digest, and DS-2 fixes
  those bytes. It can be added later as two functions, signed bytes out and a 64-byte signature
  in, with no change to any token byte or vector.

Turned down:

- **`sign_incremental`.** It requires a `Noise` value (`src/ed25519.rs:348`), so it is not
  RFC 8032's deterministic signing, and another library could not reproduce its tokens.
- **Noise from the caller, for resistance to fault attacks.** It makes signing non-deterministic,
  against SIG-10.
- **Verifying each new signature inside `encode_signed`.** It adds an error case no test can reach.
  Deterministic signing lets the vectors pin each token's exact bytes instead.

### DS-7. `present`: the order of checks

`present(token: &[u8], keys: &TrustedKeys, now: u64) -> Result<Presented, Denial>` runs these steps
in this order and stops at the first failure. Steps 1 to 6 do no signature work.

| Step | Reads | Fails as |
|---|---|---|
| 1 | the length is zero | `EmptyToken` |
| 2 | the length is over `MAX_TOKEN_BYTES` | `TokenTooLong` |
| 3 | the version: the bytes before the first `;`, or the whole token | `UnsignedToken` for `v1` or `v2`; `UnknownVersion` for anything else but `v3` |
| 4 | the key id: the bytes after `v3;` up to the next `;`, which must exist | `MalformedKeyId`: missing, empty, over 32 bytes, or a byte outside the alphabet |
| 5 | the key id, looked up in `keys` as exact bytes | `UnknownKey` |
| 6 | the last 129 bytes: `;` then 128 lowercase hex digits, starting after the key id's `;` | `MalformedSignature` |
| 7 | the signature over the label and the signed part, with the key from step 5 | `BadSignature`, for any error the library returns |
| 8 | the expiry: after the key id's `;`, up to the next `;` | `MalformedToken` |
| 9 | `now` against the expiry | `Expired`, when `now > expires` |
| 10 | the run id: the next field, up to a `;` or the end of the signed part | `MalformedRunId`, also when it is missing |
| 11 | the caveat region: the rest of the signed part, not read here | nothing: `check` reads it later |

- **Steps 1 to 3** are today's first checks (`format.rs:292-320`), with `v1` and `v2` moved to a
  named refusal. **Steps 4 to 6** read the only things SIG-6 allows before verification besides the
  length and the version: the key choice and the signature, each with a fixed format and a size
  limit. Step 6 requires the signature to start after the key id's `;`, so the two can never
  overlap in a short token.
- **SIG-6's six denials keep their order:** empty, too long, unknown version, unknown key, bad
  signature, expired. The three other token checks before the expiry sit at the step that reads
  the same field: `UnsignedToken` with the version, `MalformedKeyId` with the key id, and
  `MalformedSignature` with the signature, before the signature work.
- **Step 7** maps every library error to `BadSignature`, a non-canonical `S` or `R` included. A key
  error cannot happen there, because `TrustedKeys` holds only keys that passed `validate`.
- **After step 11**, `Presented` gives the caller the run id (`run()`, no longer an `Option`), the
  key id (`key_id()`) and the expiry (`expires_at()`), and gives `check` the `caveats()`. A
  `Caveats` handle exists only on this path, after steps 7 and 9 have passed, and its field stays
  private, so no other code can make one (SIG-4).
- **`gate::check` is unchanged** (`crates/gate/src/lib.rs:67-74`): it reads the request, then the
  caveats, and its denials follow these.

Turned down:

- **Checking the expiry before the signature.** It reads a field the signature has not yet covered,
  against SIG-6, and answers "expired" to a forged token.
- **`MalformedToken` for every format failure in steps 4 and 6.** SIG-5 asks for a name per failure,
  and a separate name tells an operator whether the key id or the signature was garbled.
- **Folding a malformed key id into `UnknownKey`.** It can never match a key, so the verdict would
  be the same, but `MalformedKeyId` is also what `KeyId::new` returns, and one rule should have one
  name in both places.

### DS-8. The new `Denial` names

Six new cases in `Denial` (`crates/token/src/denial.rs:12-70`), each named in `Denial::name`
(`:82-100`) and added to the list of refusals in `docs/what-it-does.md`:

| Case | Name | When |
|---|---|---|
| `UnsignedToken` | `unsigned_token` | a `v1` or `v2` token (SIG-16), step 3 |
| `MalformedKeyId` | `malformed_key_id` | step 4, and `KeyId::new` |
| `UnknownKey` | `unknown_key` | step 5 |
| `MalformedSignature` | `malformed_signature` | step 6 |
| `BadSignature` | `bad_signature` | step 7 |
| `Expired` | `expired` | step 9 |

The documentation of `UnknownVersion` changes to name `v3` as the version this build knows. The key
list and the signing key fail with their own enums, `KeyListError` and `SigningKeyError`, as sealing
does with `SealError` (`format.rs:244-252`), because they are a caller's setup errors, not refusals
of a token. Each is `#[non_exhaustive]`, as `SealError` is.

Turned down: **`UnknownVersion` for `v1` and `v2`.** SIG-5 asks for an unsigned old token to have
its own name, and that name tells an operator a client still sends the old format.

### DS-9. Retiring `v1` and `v2`

- **Signing lands first.** It adds `KeyId`, `SigningKey`, `token::encode_signed` and
  `seal::seal_signed`, which write `v3` tokens that no `present` accepts yet. Nothing is accepted
  that was not accepted before.
- **Verification lands as one change.** `present` takes `keys` and `now` and runs DS-7, `v1` and
  `v2` deny as `UnsignedToken`, and `token::encode`, `token::encode_for`, `seal::seal` and
  `seal::seal_for` are removed, so nothing writes an unsigned token. The test
  `known_gap_until_signing_a_hand_written_canonical_token_is_allowed`
  (`crates/gate/src/lib.rs:213`) flips to expect a denial, under a new name. The same change updates
  the files SIG-16 lists, the tests that use `v3` as an unknown version (`format.rs:624-625`), and
  the comments that say tokens are unsigned (`format.rs:97-99`, `crates/token/src/lib.rs:14-16`,
  `crates/gate/src/lib.rs:59-61`, `crates/seal/src/lib.rs:11-13`). No build accepts both an unsigned
  and a signed token.

Turned down: **land verification unwired, then flip.** One change would add the verifying code
without calling it from `present`, and a second would call it and retire `v1` and `v2` together.
The second change would still hold everything that decides behavior: the order of checks, the
retirement and the flipped test. The first change's tests could exercise the verifier only on its
own, not the order SIG-6 fixes, which needs the wired `present`. Splitting makes two reviews of one
decision and removes no risk.

### DS-10. The signed-token vectors

- **Keys.** Each key in the vector file is listed with its seed, its public key and its id, and
  every id starts with `test-only-`, so a key from the file is recognizable wherever it turns up
  (SIG-15).
  Signing is deterministic (DS-6), so each good case is an exact token.
- **Good cases.** An empty set, a set with both caveat kinds, one key listed under two ids, and
  `now` equal to `expires`.
- **Bad cases**, at least one per DS-7 step that can fail, and also: one signature byte changed, the
  signature in uppercase hex (a second spelling of the encoding), `S` replaced by `S` plus the
  group order (a second spelling of a valid signature), one caveat byte changed, one byte added at
  the end, the key id swapped for the other id of a key listed twice, `now` one second past
  `expires`, and a signature made over the signed part without the label.
- **Library vectors.** The Wycheproof and speccheck vectors keep the `outside_contract` flags SIG-15
  sets out.

Turned down: **keys made fresh for each test run.** Key generation needs randomness, which the core
has none of, and fresh keys give a binding no fixed token to compare against.

### Where each requirement is met

| Requirement | Met by |
|---|---|
| SIG-1. An edited token is denied | DS-2: the signature covers every byte before it, the key id included. DS-3: the signature has one spelling. DS-7 steps 3 to 7: an edit to the version, the key id or the signature denies before or at verification, and any other edit fails step 7 |
| SIG-2. A hand-written token is denied | DS-7 step 7: only a trusted key's signature passes. DS-9: the known-gap test flips |
| SIG-3. An expired token is denied | DS-4 (the field, the boundary, a required argument when sealing); DS-7 step 9 |
| SIG-4. Only a verified token can reach a decision | DS-7: a `Caveats` handle exists only after steps 7 and 9. DS-9: the unsigned writers are removed |
| SIG-5. Each failure has its own named denial | DS-8 |
| SIG-6. A fixed order of checks | DS-1 (fixed front and back); DS-7 |
| SIG-7. The token never chooses how it is checked | DS-1: `v3` fixes Ed25519, and no field names an algorithm. DS-2: the key id is signed. DS-5: keys are checked for length and validity when the list is built |
| SIG-8. One valid spelling per signed token | DS-3; DS-4 (one spelling of the expiry); DS-6 (deterministic, so one token per key, expiry, run and set) |
| SIG-9. A signature cannot be reused elsewhere | DS-2 |
| SIG-10. No I/O, no randomness | DS-4 (`now` comes from the caller); DS-6 (deterministic, `random` off) |
| SIG-11. The same build rules | DS-6 (the library's features, and the panic paths to avoid); D-5 and D-6 |
| SIG-12. Bounded cost | DS-1 (the size limits); DS-5 (key checks when the list is built); DS-6 (sealing counts the signature); DS-7 steps 1 and 2 |
| SIG-13. Tokens stay plain text | DS-1; DS-3 |
| SIG-14. Key replacement without an outage | DS-5 (up to four keys under distinct ids) |
| SIG-15. Shared test vectors | DS-6 (deterministic RFC 8032 signing); DS-10 |
| SIG-16. Unsigned tokens are retired | DS-8 (`UnsignedToken`); DS-9 |
| SIG-17. A key id is a label, not a key | DS-5; DS-7 steps 4 and 5 |
