//! The keys of `v3` tokens: the one that signs them, and the list a gate checks them
//! against. Each signs or verifies whatever bytes it is handed; only the format module
//! knows which bytes those are.

use alloc::string::{String, ToString};
use alloc::vec::Vec;

use ed25519_compact::{KeyPair, PublicKey, SecretKey, Seed, Signature};

use crate::KeyId;

/// The bytes in an Ed25519 seed, the only form a signing key is built from.
const SEED_BYTES: usize = Seed::BYTES;

/// The bytes in an Ed25519 public key.
const PUBLIC_KEY_BYTES: usize = PublicKey::BYTES;

/// The most keys a [`TrustedKeys`] list may hold: an old and a new key during a switch,
/// with room to spare. Checked when the list is built, before any key is read.
pub const MAX_TRUSTED_KEYS: usize = 4;

/// Why a signing key could not be built.
///
/// `#[non_exhaustive]` so a later version can add a case without breaking callers.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
#[non_exhaustive]
pub enum SigningKeyError {
    /// The seed is not exactly 32 bytes, or is all zeros. A 64-byte secret key is not a
    /// seed and is refused too.
    MalformedSeed,
}

/// An Ed25519 signing key and the id `v3` tokens name it by.
///
/// Built only from a 32-byte seed: the public half is derived from that seed here, never
/// taken from the caller. A 64-byte secret key carries a public half that nothing checks
/// against its seed, and signing one message under one seed with two different public
/// halves gives away the secret scalar, so this type has no way to take one.
///
/// Its `Debug` prints the key id and nothing else. The signature library's own key types
/// print the seed, so this one is written by hand.
pub struct SigningKey<'a> {
    id: KeyId<'a>,
    secret: SecretKey,
}

impl<'a> SigningKey<'a> {
    /// Builds a signing key named `id` from a 32-byte Ed25519 seed.
    ///
    /// Gives [`SigningKeyError::MalformedSeed`] for a seed of any other length, a 64-byte
    /// secret key included, and for an all-zero seed. Making a seed needs randomness,
    /// which this library has none of, so the caller brings it.
    pub fn from_seed(id: KeyId<'a>, seed: &[u8]) -> Result<SigningKey<'a>, SigningKeyError> {
        if seed.len() != SEED_BYTES {
            return Err(SigningKeyError::MalformedSeed);
        }
        let seed = Seed::from_slice(seed).map_err(|_| SigningKeyError::MalformedSeed)?;
        // `try_from_seed`, not `from_seed`: the latter panics on an all-zero seed.
        let pair = KeyPair::try_from_seed(seed).map_err(|_| SigningKeyError::MalformedSeed)?;
        Ok(SigningKey {
            id,
            secret: pair.sk,
        })
    }

    /// The id tokens signed with this key carry.
    pub fn id(&self) -> KeyId<'a> {
        self.id
    }

    /// Signs `message` with deterministic Ed25519 (RFC 8032): no noise, so the same key
    /// and message always give the same 64 bytes.
    pub(crate) fn sign(&self, message: &[u8]) -> [u8; 64] {
        *self.secret.sign(message, None)
    }

    /// The 32-byte Ed25519 public half of this key, derived from the seed.
    ///
    /// It is not secret. The sealing side hands these bytes to each gate, which lists
    /// them in its [`TrustedKeys`] under this key's id, so the gate can check tokens
    /// without ever holding the seed.
    pub fn public_key(&self) -> [u8; PUBLIC_KEY_BYTES] {
        *self.secret.public_key()
    }

    /// The library's own key type, for the test that shows its `Debug` prints the seed.
    #[cfg(test)]
    pub(crate) fn secret_for_tests(&self) -> &SecretKey {
        &self.secret
    }
}

impl core::fmt::Debug for SigningKey<'_> {
    /// Prints the key id only, never a byte of the key.
    fn fmt(&self, formatter: &mut core::fmt::Formatter<'_>) -> core::fmt::Result {
        formatter
            .debug_struct("SigningKey")
            .field("id", &self.id.as_str())
            .finish_non_exhaustive()
    }
}

/// Why a key list could not be built.
///
/// These are a caller's setup errors, not refusals of a token, so they are their own
/// enum rather than [`Denial`](crate::Denial) cases. `#[non_exhaustive]` so a later
/// version can add a case without breaking callers.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
#[non_exhaustive]
pub enum KeyListError {
    /// The list is empty. A gate with no keys would deny every token, which is a setup
    /// mistake, not a policy.
    NoKeys,
    /// The list has more than [`MAX_TRUSTED_KEYS`] entries.
    TooManyKeys,
    /// Two entries share one key id, so a lookup could find two keys. One key listed
    /// under two ids is allowed: the signature covers the id.
    DuplicateKeyId,
    /// A key is not 32 bytes, is not the canonical encoding of a point, or is a point of
    /// small order.
    MalformedKey,
}

/// One entry of a [`TrustedKeys`] list: an id and the key it names, both owned.
#[derive(Debug, Clone, PartialEq, Eq)]
struct TrustedKey {
    id: String,
    key: PublicKey,
}

/// The public keys a gate accepts `v3` tokens from, each under the id tokens name it by.
///
/// Built once and passed to every `present` call. Every check on the list runs here,
/// when it is built: its size, each key's length and validity, and that no id repeats.
/// So `present`, which takes only a built list, never repeats them, and an unchecked
/// list cannot be passed at all.
///
/// A key must be a properly made Ed25519 key of prime order, the kind honest key
/// generation makes. Small-order keys are refused here. A mixed-order key is accepted
/// by the signature library's own check, but is outside what this library promises:
/// only the sealing side, which can sign anyway, could supply one.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct TrustedKeys {
    keys: Vec<TrustedKey>,
}

impl TrustedKeys {
    /// Builds a key list from each id with its 32-byte Ed25519 public key, keeping its own
    /// copy of both.
    ///
    /// Refuses the list, with the named case, when it is empty
    /// ([`KeyListError::NoKeys`]), has more than [`MAX_TRUSTED_KEYS`] entries
    /// ([`KeyListError::TooManyKeys`]), holds a key that is not a valid public key
    /// ([`KeyListError::MalformedKey`]), or lists one id twice
    /// ([`KeyListError::DuplicateKeyId`]). The size is checked before any key is read.
    pub fn new(entries: &[(KeyId<'_>, &[u8])]) -> Result<TrustedKeys, KeyListError> {
        if entries.is_empty() {
            return Err(KeyListError::NoKeys);
        }
        if entries.len() > MAX_TRUSTED_KEYS {
            return Err(KeyListError::TooManyKeys);
        }
        let mut keys: Vec<TrustedKey> = Vec::with_capacity(entries.len());
        for (id, bytes) in entries {
            // `from_slice` checks only the length; `validate` checks that the bytes
            // are the canonical encoding of a point that is not of small order.
            let key = PublicKey::from_slice(bytes).map_err(|_| KeyListError::MalformedKey)?;
            key.validate().map_err(|_| KeyListError::MalformedKey)?;
            if keys.iter().any(|known| known.id == id.as_str()) {
                return Err(KeyListError::DuplicateKeyId);
            }
            keys.push(TrustedKey {
                id: id.as_str().to_string(),
                key,
            });
        }
        Ok(TrustedKeys { keys })
    }

    /// The key listed under `id`, compared as exact bytes, or `None`. A list holds at
    /// most one key per id, so this finds at most one.
    pub(crate) fn find(&self, id: KeyId<'_>) -> Option<TrustingKey<'_>> {
        self.keys
            .iter()
            .find(|known| known.id == id.as_str())
            .map(|known| TrustingKey { key: &known.key })
    }
}

/// A key found in a [`TrustedKeys`] list, ready to check one signature.
pub(crate) struct TrustingKey<'a> {
    key: &'a PublicKey,
}

impl TrustingKey<'_> {
    /// True when `signature` is this key's Ed25519 signature over `label` followed by
    /// `signed_part`. The two are absorbed in turn, which is the same computation as
    /// verifying the two joined, without copying them into one buffer first. Any error
    /// the library returns, a non-canonical `S` or `R` included, is a `false`.
    pub(crate) fn verifies(&self, signature: [u8; 64], label: &[u8], signed_part: &[u8]) -> bool {
        let Ok(mut state) = self.key.verify_incremental(&Signature::new(signature)) else {
            return false;
        };
        state.absorb(label);
        state.absorb(signed_part);
        state.verify().is_ok()
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use alloc::format;
    use alloc::vec;

    fn id(text: &str) -> KeyId<'_> {
        KeyId::new(text.as_bytes()).unwrap()
    }

    #[test]
    fn a_seed_of_any_length_but_32_is_refused() {
        for length in [0, 1, 31, 33, 64, 65] {
            let seed = [7u8; 65];
            assert_eq!(
                SigningKey::from_seed(id("test-only-a"), &seed[..length]).map(|_| ()),
                Err(SigningKeyError::MalformedSeed),
                "{length} bytes"
            );
        }
        assert!(SigningKey::from_seed(id("test-only-a"), &[7u8; 32]).is_ok());
    }

    #[test]
    fn a_64_byte_secret_key_is_refused_even_when_it_is_a_real_one() {
        let key = SigningKey::from_seed(id("test-only-a"), &[7u8; 32]).unwrap();
        let secret_key: &[u8] = key.secret_for_tests().as_ref();
        assert_eq!(secret_key.len(), 64);
        assert_eq!(
            SigningKey::from_seed(id("test-only-a"), secret_key).map(|_| ()),
            Err(SigningKeyError::MalformedSeed)
        );
    }

    #[test]
    fn an_all_zero_seed_is_refused_rather_than_panicking() {
        assert_eq!(
            SigningKey::from_seed(id("test-only-a"), &[0u8; 32]).map(|_| ()),
            Err(SigningKeyError::MalformedSeed)
        );
    }

    #[test]
    fn the_public_half_is_derived_from_the_seed() {
        let key = SigningKey::from_seed(id("test-only-a"), &[7u8; 32]).unwrap();
        let derived = KeyPair::try_from_seed(Seed::new([7u8; 32])).unwrap().pk;
        assert_eq!(key.public_key(), *derived);
        assert_eq!(key.secret_for_tests().public_key(), derived);
        // Another seed gives another public half.
        let other = SigningKey::from_seed(id("test-only-a"), &[8u8; 32]).unwrap();
        assert_ne!(other.public_key(), key.public_key());
    }

    // --- the key list -------------------------------------------------------------

    fn public(seed: u8) -> [u8; 32] {
        SigningKey::from_seed(id("test-only-a"), &[seed; 32])
            .unwrap()
            .public_key()
    }

    #[test]
    fn an_empty_key_list_is_refused() {
        assert_eq!(TrustedKeys::new(&[]), Err(KeyListError::NoKeys));
    }

    /// SIG-12 and SIG-14: up to four keys, and the count is checked before any key is
    /// read, so a fifth entry is refused even when every key in it is malformed.
    #[test]
    fn more_than_four_keys_are_refused_before_any_key_is_read() {
        let keys: Vec<[u8; 32]> = (1..=5).map(public).collect();
        let ids = [
            "test-only-1",
            "test-only-2",
            "test-only-3",
            "test-only-4",
            "test-only-5",
        ];
        let entries: Vec<(KeyId<'_>, &[u8])> = ids
            .iter()
            .zip(&keys)
            .map(|(text, key)| (id(text), key.as_slice()))
            .collect();
        assert_eq!(MAX_TRUSTED_KEYS, 4);
        assert!(TrustedKeys::new(&entries[..4]).is_ok());
        assert_eq!(TrustedKeys::new(&entries), Err(KeyListError::TooManyKeys));
        let malformed: Vec<(KeyId<'_>, &[u8])> =
            ids.iter().map(|text| (id(text), &[][..])).collect();
        assert_eq!(TrustedKeys::new(&malformed), Err(KeyListError::TooManyKeys));
        assert_eq!(
            TrustedKeys::new(&malformed[..4]),
            Err(KeyListError::MalformedKey)
        );
    }

    #[test]
    fn two_keys_under_one_id_are_refused_and_one_key_under_two_ids_is_not() {
        let (a, b) = (public(1), public(2));
        assert_eq!(
            TrustedKeys::new(&[(id("test-only-a"), &a[..]), (id("test-only-a"), &b[..])]),
            Err(KeyListError::DuplicateKeyId)
        );
        assert_eq!(
            TrustedKeys::new(&[
                (id("test-only-a"), &a[..]),
                (id("test-only-b"), &b[..]),
                (id("test-only-a"), &a[..]),
            ]),
            Err(KeyListError::DuplicateKeyId)
        );
        // Ids are exact bytes, so these two are different ids.
        assert!(
            TrustedKeys::new(&[(id("test-only-a"), &a[..]), (id("test-only-A"), &b[..])]).is_ok()
        );
        assert!(
            TrustedKeys::new(&[(id("test-only-a"), &a[..]), (id("test-only-b"), &a[..])]).is_ok()
        );
    }

    /// SIG-7: a key of the wrong length, a non-canonical encoding and a small-order point
    /// are refused when the list is built, so `present` never does signature work with
    /// one.
    #[test]
    fn a_malformed_key_is_refused() {
        let good = public(1);
        let mut wrong_lengths = vec![
            good[..31].to_vec(),
            [&good[..], &[0u8]].concat(),
            [good, good].concat(),
        ];
        wrong_lengths.push(Vec::new());
        // The identity point, encoded canonically: small order.
        let mut identity = [0u8; 32];
        identity[0] = 1;
        // A y of 2^255 - 1 is above the field prime, so it is not a canonical encoding.
        let non_canonical = [0xffu8; 32];
        // A canonical y of 2, which is not on the curve.
        let mut off_curve = [0u8; 32];
        off_curve[0] = 2;
        let mut bad: Vec<Vec<u8>> = wrong_lengths;
        bad.push(identity.to_vec());
        bad.push(non_canonical.to_vec());
        bad.push(off_curve.to_vec());
        for key in &bad {
            assert_eq!(
                TrustedKeys::new(&[(id("test-only-a"), key.as_slice())]),
                Err(KeyListError::MalformedKey),
                "{key:02x?}"
            );
            // In second place too, after a good key.
            assert_eq!(
                TrustedKeys::new(&[
                    (id("test-only-b"), &good[..]),
                    (id("test-only-a"), key.as_slice())
                ]),
                Err(KeyListError::MalformedKey),
                "{key:02x?}"
            );
        }
        assert!(TrustedKeys::new(&[(id("test-only-a"), &good[..])]).is_ok());
    }

    #[test]
    fn a_key_is_found_by_its_exact_id_only() {
        let (a, b) = (public(1), public(2));
        let keys =
            TrustedKeys::new(&[(id("test-only-a"), &a[..]), (id("test-only-b"), &b[..])]).unwrap();
        let found = |text: &str| keys.find(id(text)).map(|key| **key.key);
        assert_eq!(found("test-only-a"), Some(a));
        assert_eq!(found("test-only-b"), Some(b));
        assert_eq!(found("test-only-A"), None);
        assert_eq!(found("test-only-c"), None);
        assert_eq!(found("test-only-"), None);
    }

    #[test]
    fn a_found_key_verifies_its_own_signature_over_the_label_and_the_part_only() {
        let key = SigningKey::from_seed(id("test-only-a"), &[1u8; 32]).unwrap();
        let other = SigningKey::from_seed(id("test-only-b"), &[2u8; 32]).unwrap();
        let (a, b) = (key.public_key(), other.public_key());
        let keys =
            TrustedKeys::new(&[(id("test-only-a"), &a[..]), (id("test-only-b"), &b[..])]).unwrap();
        let signature = key.sign(b"labelpart");
        let trusted = keys.find(id("test-only-a")).unwrap();
        assert!(trusted.verifies(signature, b"label", b"part"));
        // Split anywhere, it is the same message.
        assert!(trusted.verifies(signature, b"lab", b"elpart"));
        assert!(trusted.verifies(signature, b"", b"labelpart"));
        // Any other message, or another key, does not verify.
        assert!(!trusted.verifies(signature, b"", b"part"));
        assert!(!trusted.verifies(signature, b"label", b""));
        assert!(!trusted.verifies(signature, b"label", b"parts"));
        assert!(!keys
            .find(id("test-only-b"))
            .unwrap()
            .verifies(signature, b"label", b"part"));
        let mut edited = signature;
        edited[0] ^= 1;
        assert!(!trusted.verifies(edited, b"label", b"part"));
        // An S at or above the group order is a library error, and is a `false`.
        let mut high_s = signature;
        high_s[63] = 0xff;
        assert!(!trusted.verifies(high_s, b"label", b"part"));
    }

    #[test]
    fn a_debug_of_a_signing_key_prints_the_id_and_no_seed_byte() {
        // 0xa5 is 165: the seed would show up as either spelling.
        let key = SigningKey::from_seed(id("test-only-debug"), &[0xa5u8; 32]).unwrap();
        let printed = format!("{key:?}");
        assert_eq!(printed, "SigningKey { id: \"test-only-debug\", .. }");
        assert!(
            !printed.contains("165") && !printed.contains("a5"),
            "{printed}"
        );
        // The library's own type does print the seed, which is why this one is hand-written.
        let library = format!("{:?}", key.secret_for_tests());
        assert!(library.contains("165"), "{library}");
        let alternate = format!("{key:#?}");
        assert!(!alternate.contains("165"), "{alternate}");
    }
}
