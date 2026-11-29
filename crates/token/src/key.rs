//! The key that signs `v3` tokens. It signs whatever bytes it is handed; only the format
//! module knows which bytes those are.

use ed25519_compact::{KeyPair, SecretKey, Seed};

use crate::KeyId;

/// The bytes in an Ed25519 seed, the only form a signing key is built from.
const SEED_BYTES: usize = Seed::BYTES;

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

    /// The public half, for tests that check a signature with the library itself.
    #[cfg(test)]
    pub(crate) fn public_key(&self) -> ed25519_compact::PublicKey {
        self.secret.public_key()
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

#[cfg(test)]
mod tests {
    use super::*;
    use alloc::format;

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
        assert_eq!(key.public_key(), derived);
        assert_eq!(key.secret_for_tests().public_key(), derived);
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
