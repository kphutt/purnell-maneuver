# Wycheproof test vectors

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

## ML-DSA-65

Two more files, copied byte for byte from the same commit, under the same license. Do not edit them; replace
them with newer copies and update this page. `crates/token/tests/mldsa_wycheproof.rs` runs them against the
signature library and counts every case.

| File | Source | SHA-256 |
|---|---|---|
| `mldsa_65_sign_seed_test.json` | [testvectors_v1/mldsa_65_sign_seed_test.json](https://github.com/C2SP/wycheproof/blob/65ca494727a52944c204441c860b039e6786b99b/testvectors_v1/mldsa_65_sign_seed_test.json) | `e26b2bb9ab8d45ed570ba6828c7e40b6fa3e1545bb8bc2c449c77531760133e0` |
| `mldsa_65_verify_test.json` | [testvectors_v1/mldsa_65_verify_test.json](https://github.com/C2SP/wycheproof/blob/65ca494727a52944c204441c860b039e6786b99b/testvectors_v1/mldsa_65_verify_test.json) | `1ca235f61928421a173a171780beb00264ae9155dc33c52a11e1766cc7979034` |
