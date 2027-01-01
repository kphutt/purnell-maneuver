//! Signs token text the way any ML-DSA-65 library would, straight through `ml_dsa` and with
//! its own base64url, so a token made here checks the `token` crate's signer and reader.

use ml_dsa::{ExpandedSigningKey, MlDsa65};

/// The label every `v4` signature covers first (DS-2), written out here rather than read
/// from the library.
pub const LABEL: &[u8] = b"purnell-maneuver token v4\x00";

pub struct Signer(Box<ExpandedSigningKey<MlDsa65>>);

impl Signer {
    pub fn new(seed: &[u8]) -> Signer {
        let seed: [u8; 32] = seed.try_into().expect("a 32-byte seed");
        Signer(Box::new(ExpandedSigningKey::from_seed(&seed.into())))
    }

    pub fn public_key(&self) -> Vec<u8> {
        self.0.verifying_key().encode().to_vec()
    }

    /// `signed_part`, a `;` and the signature over `label` then `signed_part`.
    pub fn token(&self, label: &[u8], signed_part: &str) -> String {
        let message = [label, signed_part.as_bytes()].concat();
        let signature = self.0.sign_deterministic(&message, &[]).unwrap();
        format!("{signed_part};{}", base64url(&signature.encode()))
    }
}

/// Bytes as base64url with no padding (RFC 4648), one six-bit group at a time.
pub fn base64url(bytes: &[u8]) -> String {
    let alphabet: Vec<char> = ('A'..='Z')
        .chain('a'..='z')
        .chain('0'..='9')
        .chain(['-', '_'])
        .collect();
    let bits: Vec<usize> = bytes
        .iter()
        .flat_map(|byte| (0..8).rev().map(move |at| usize::from(byte >> at & 1)))
        .collect();
    bits.chunks(6)
        .map(|group| alphabet[(0..6).fold(0, |value, at| value * 2 + group.get(at).unwrap_or(&0))])
        .collect()
}
