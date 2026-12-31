# The signature library trial

This page holds the trial behind decision D-5 in [Token signing](../design/token-signing.md): which
Ed25519 library the `token` crate uses. The SIG ids are that page's requirements.

2026-12-31: tokens are now signed with ML-DSA-65, using the `ml-dsa` crate, and the Ed25519 library is gone. This
page stays as the record of the trial. [Token signing](../design/token-signing.md#why-we-moved) says why.

A library had to pass nine tests:

| Test | What it checks | From |
|---|---|---|
| 1 | No build script or proc-macro in the core crates' dependency graph | SIG-11 |
| 2 | `cargo deny --locked check` passes | SIG-11 |
| 3 | `no_std` with `alloc` builds on the three wasm targets | SIG-11 |
| 4 | A second spelling of a valid signature is rejected, checked with the [ed25519-speccheck](https://github.com/novifinancial/ed25519-speccheck) vectors | SIG-8 |
| 5 | Deterministic, with no randomness crate | SIG-10 |
| 6 | A key of the wrong length gives a typed error | SIG-7 |
| 7 | Signs and verifies raw bytes, so the label can lead the signed bytes | SIG-9 |
| 8 | A supply chain we can trust | the README's design rules and `deny.toml` |
| 9 | Actively maintained | a basic bar for any dependency |

Results, measured on 2026-11-26 with `default-features = false`, plus the features each library
needs to build: `alloc` and `zeroize` for dalek, `alloc` for zebra and `datalog-macro` for
biscuit-auth.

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
`65ca494`) were run through `PublicKey::from_slice` and `verify`. All 117 valid vectors verify and
all 64 invalid ones are rejected. The 29 marked acceptable all use small-order or
mixed-order public keys, with the results under [Keys outside the contract](../design/token-signing.md#keys-outside-the-contract).
