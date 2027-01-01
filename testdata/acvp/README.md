# NIST ML-DSA vectors

These six files are copied byte for byte from [usnistgov/ACVP-Server](https://github.com/usnistgov/ACVP-Server),
NIST's (National Institute of Standards and Technology) test vectors for FIPS 204. Only the names changed, to
keep the three folders apart. Do not edit them; replace them with newer copies and update this page.

| File | Source | SHA-256 |
|---|---|---|
| `ML-DSA-keyGen-FIPS204.prompt.json` | [prompt.json](https://github.com/usnistgov/ACVP-Server/blob/3adf0837732eab0f801b387692b2db2166687208/gen-val/json-files/ML-DSA-keyGen-FIPS204/prompt.json) | `e452891e6849605ece0dedaf0d4cd216cda283abd950d7503921e7b46a3f7953` |
| `ML-DSA-keyGen-FIPS204.expectedResults.json` | [expectedResults.json](https://github.com/usnistgov/ACVP-Server/blob/3adf0837732eab0f801b387692b2db2166687208/gen-val/json-files/ML-DSA-keyGen-FIPS204/expectedResults.json) | `2de20e48f07d0e3895b84197917f564504670f17c368a36eae1eed4bc20dbf85` |
| `ML-DSA-sigGen-FIPS204.prompt.json` | [prompt.json](https://github.com/usnistgov/ACVP-Server/blob/3adf0837732eab0f801b387692b2db2166687208/gen-val/json-files/ML-DSA-sigGen-FIPS204/prompt.json) | `ac916a58f4db15d30684686deaec4426b8d713932f0389ff2728e93abd7f62d6` |
| `ML-DSA-sigGen-FIPS204.expectedResults.json` | [expectedResults.json](https://github.com/usnistgov/ACVP-Server/blob/3adf0837732eab0f801b387692b2db2166687208/gen-val/json-files/ML-DSA-sigGen-FIPS204/expectedResults.json) | `17bf0355c6e30c58bf2947d01c1018c0290cb675faf1801a480ab2887e435261` |
| `ML-DSA-sigVer-FIPS204.prompt.json` | [prompt.json](https://github.com/usnistgov/ACVP-Server/blob/3adf0837732eab0f801b387692b2db2166687208/gen-val/json-files/ML-DSA-sigVer-FIPS204/prompt.json) | `c079f98addbde09bb8a577fa37683fa592a32e82ea116f1de21c91eda8c8c9bb` |
| `ML-DSA-sigVer-FIPS204.expectedResults.json` | [expectedResults.json](https://github.com/usnistgov/ACVP-Server/blob/3adf0837732eab0f801b387692b2db2166687208/gen-val/json-files/ML-DSA-sigVer-FIPS204/expectedResults.json) | `09404115e6ae01df4d7da39d26923f5e7d0f4f4aa8337968e06151ec322e4013` |

- Commit: `3adf0837732eab0f801b387692b2db2166687208` (2026-12-21)
- License: the notice in `LICENSE.md`, copied from the same commit's README

They cover every parameter set. `crates/token/tests/mldsa_acvp.rs` runs the ML-DSA-65 cases against the
signature library and counts every one, including those it cannot run: pre-hash signing, which the library does
not offer, and randomized signing of a given `mu`, which it offers only with a random source.

It is test data only: nothing outside the tests reads it.
