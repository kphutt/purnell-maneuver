# Wycheproof test vectors

Wycheproof's ML-DSA-65 test data, copied byte for byte from
[C2SP/wycheproof](https://github.com/C2SP/wycheproof) at commit
`65ca494727a52944c204441c860b039e6786b99b` (2026-11-11). Do not edit the files; replace them with newer copies
and update this page. The license is Apache-2.0: [`LICENSE`](LICENSE), copied from the same commit.

They are test data only. `crates/token/tests/mldsa_wycheproof.rs` runs them against the signature library and
counts every case.

| File | Source | SHA-256 |
|---|---|---|
| `mldsa_65_sign_seed_test.json` | [testvectors_v1/mldsa_65_sign_seed_test.json](https://github.com/C2SP/wycheproof/blob/65ca494727a52944c204441c860b039e6786b99b/testvectors_v1/mldsa_65_sign_seed_test.json) | `e26b2bb9ab8d45ed570ba6828c7e40b6fa3e1545bb8bc2c449c77531760133e0` |
| `mldsa_65_verify_test.json` | [testvectors_v1/mldsa_65_verify_test.json](https://github.com/C2SP/wycheproof/blob/65ca494727a52944c204441c860b039e6786b99b/testvectors_v1/mldsa_65_verify_test.json) | `1ca235f61928421a173a171780beb00264ae9155dc33c52a11e1766cc7979034` |
