# ML-DSA-65 known answer

`known_answer.json` holds one seed, message, public key and signature, made with the `fips204` crate 0.5.2, a
second implementation of FIPS 204. `crates/token/src/signature.rs` checks its own wrapper against them.

- `seed`: the 32 bytes `00` to `1f`, in hex.
- `message`: the bytes signed, as text.
- `public`: `ml_dsa_65::KG::keygen_from_seed(seed)`, in hex.
- `signature`: `try_sign_with_seed(&[0; 32], message, &[])` (the deterministic form, empty context), written
  as unpadded base64url by Python's `base64.urlsafe_b64encode`.

The same `keygen_from_seed` gave the public key that Wycheproof publishes for the seed `a2` to `c1`
(`testdata/wycheproof/mldsa_65_sign_seed_test.json`).
