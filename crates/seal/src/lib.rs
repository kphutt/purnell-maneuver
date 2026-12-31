//! `seal` is the sealing side of `purnell-maneuver`: it learns a caveat set from observed
//! requests and seals it into a signed token.
//!
//! - [`learn`] turns targets that `gate::observe` produced into a [`CaveatSet`]. It is
//!   the only public way to get a caveat set. That shows its targets passed the
//!   canonicalizer, not that a real request happened.
//! - [`seal_signed`] writes a caveat set as a signed `v4` token, with a [`SigningKey`]
//!   the caller builds from a seed, a latest-valid time and the run it was sealed for.
//!   A gate accepts it only if it lists the key's public half
//!   ([`SigningKey::public_key`]) under the key's id, and only until that time.
//!
//! This crate talks to no outside system and reads no clock. The format and the signing
//! live in the `token` crate, and `seal` never writes token bytes itself. Nothing here
//! writes an unsigned token: the `v1` and `v2` writers of earlier builds are gone.
//!
//! `no_std`, no `unsafe`, and no panics outside tests: see the README's "Design rules".
#![no_std]

extern crate alloc;

use alloc::string::String;

pub use token::{
    learn, Caveat, CaveatSet, HttpTarget, KeyId, RunId, SealError, SigningKey, SigningKeyError,
    Target, ALGORITHM_NAME, MAX_KEY_ID_BYTES, MAX_RUN_ID_BYTES, MAX_TOKEN_BYTES, PUBLIC_KEY_BYTES,
};

/// Seals a caveat set into a signed `v4` token, naming the key that signed it, the
/// latest-valid time and the run.
///
/// `expires` is the latest-valid time in whole seconds of Unix time, and it is
/// required: no token is sealed without one. This function reads no clock, so the caller
/// chooses it. The run is an opaque label the caller supplies; a caller with no run to
/// name passes a fixed id of its own. Signing is deterministic, so the same key, expiry,
/// run and set always give the same token. This function writes no record: `seal` does
/// no I/O.
///
/// Fails if the token, signature included, would be longer than [`MAX_TOKEN_BYTES`], which
/// `gate` would deny anyway, or if no signature could be made. There is then no token.
pub fn seal_signed(
    key: &SigningKey<'_>,
    expires: u64,
    run: RunId<'_>,
    caveat_set: &CaveatSet,
) -> Result<String, SealError> {
    token::encode_signed(key, expires, run, caveat_set)
}

#[cfg(test)]
mod tests {
    use super::*;
    use token::{canonicalize, lists, present, Denial, RequestFacts, TrustedKeys};

    const EXPIRES: u64 = 4_102_444_800;
    const NOW: u64 = 1_798_761_600;

    fn test_key() -> SigningKey<'static> {
        SigningKey::from_seed(KeyId::new(b"test-only-seal").unwrap(), &[3u8; 32]).unwrap()
    }

    /// The gate's side: the test key's public half, under its id.
    fn trusted() -> TrustedKeys {
        let key = test_key();
        TrustedKeys::new(&[(key.id(), &key.public_key()[..])]).unwrap()
    }

    /// Present, then ask: the two steps a gate takes. Kept here so the tests below read
    /// tokens back through the library rather than by comparing token text.
    fn token_lists(token: &[u8], target: &Target) -> Result<bool, Denial> {
        lists(present(token, &trusted(), NOW)?.caveats(), target)
    }

    fn run(text: &str) -> RunId<'_> {
        RunId::new(text.as_bytes()).unwrap()
    }

    fn observe(path: &str) -> Target {
        canonicalize(&RequestFacts {
            method: b"GET",
            scheme: b"https",
            authority: b"example.com",
            path: path.as_bytes(),
            mcp: None,
        })
        .unwrap()
    }

    fn seal(set: &CaveatSet) -> String {
        seal_signed(&test_key(), EXPIRES, run("run-1"), set).unwrap()
    }

    // These read the sealed token back through `token_lists` rather than comparing
    // bytes, so only the format module knows what a token looks like.

    #[test]
    fn a_sealed_token_lists_what_was_learned() {
        let token = seal(&learn(&[observe("/b"), observe("/a")]));
        assert_eq!(token_lists(token.as_bytes(), &observe("/a")), Ok(true));
        assert_eq!(token_lists(token.as_bytes(), &observe("/b")), Ok(true));
        assert_eq!(token_lists(token.as_bytes(), &observe("/c")), Ok(false));
    }

    #[test]
    fn sealing_nothing_gives_a_valid_token_that_lists_nothing() {
        let token = seal(&learn(&[]));
        assert_eq!(token_lists(token.as_bytes(), &observe("/")), Ok(false));
    }

    #[test]
    fn a_sealed_token_carries_the_run_the_key_and_the_expiry() {
        let token = seal(&learn(&[observe("/a")]));
        let presented = present(token.as_bytes(), &trusted(), NOW).unwrap();
        assert_eq!(presented.run().as_str(), "run-1");
        assert_eq!(presented.key_id().as_str(), "test-only-seal");
        assert_eq!(presented.expires_at(), EXPIRES);
    }

    #[test]
    fn a_signed_token_is_what_the_token_crate_writes() {
        let set = learn(&[observe("/b"), observe("/a")]);
        let key = test_key();
        assert_eq!(
            seal_signed(&key, 1_798_761_600, run("run-1"), &set),
            token::encode_signed(&key, 1_798_761_600, run("run-1"), &set)
        );
    }

    /// The run id changes the token's bytes and changes no answer.
    #[test]
    fn sealing_for_another_run_lists_exactly_the_same() {
        let set = learn(&[observe("/b"), observe("/a")]);
        let first = seal_signed(&test_key(), EXPIRES, run("run-1"), &set).unwrap();
        let second = seal_signed(&test_key(), EXPIRES, run("run-2"), &set).unwrap();
        assert_ne!(first, second);
        for path in ["/a", "/b", "/c"] {
            assert_eq!(
                token_lists(first.as_bytes(), &observe(path)),
                token_lists(second.as_bytes(), &observe(path)),
                "{path}"
            );
        }
    }

    /// A gate that does not list this key, or is past the expiry, denies the token.
    #[test]
    fn a_sealed_token_is_denied_by_a_gate_without_the_key_or_after_it_expires() {
        let token = seal(&learn(&[observe("/a")]));
        let other =
            SigningKey::from_seed(KeyId::new(b"test-only-seal").unwrap(), &[4u8; 32]).unwrap();
        let wrong = TrustedKeys::new(&[(other.id(), &other.public_key()[..])]).unwrap();
        assert_eq!(
            present(token.as_bytes(), &wrong, NOW).map(|_| ()),
            Err(Denial::BadSignature)
        );
        assert_eq!(
            present(token.as_bytes(), &trusted(), EXPIRES + 1).map(|_| ()),
            Err(Denial::Expired)
        );
    }
}
