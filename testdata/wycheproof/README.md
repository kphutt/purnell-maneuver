# Wycheproof Ed25519 test vectors

`ed25519_test.json` is Wycheproof's Ed25519 test data, copied byte for byte from
[C2SP/wycheproof](https://github.com/C2SP/wycheproof). Do not edit it; replace it with a newer
copy instead, and update this file.

| | |
|---|---|
| Source | [`testvectors_v1/ed25519_test.json`](https://github.com/C2SP/wycheproof/blob/65ca494727a52944c204441c860b039e6786b99b/testvectors_v1/ed25519_test.json) |
| Commit | `65ca494727a52944c204441c860b039e6786b99b` (2026-11-11) |
| SHA-256 | `ea80ffebac085e21cb9d3e903e7fa2b448d96702da5b31f061d0b83b430b74b3` |
| License | Apache-2.0: [`LICENSE`](LICENSE), copied from the same commit |

It is test data only. `crates/token/tests/wycheproof.rs` reads it with `tinyjson` and runs every
vector through `ed25519-compact`. The `outside_contract` flags on the acceptable vectors live in
that test, never in this file.
