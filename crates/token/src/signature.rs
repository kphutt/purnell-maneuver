//! Everything that knows the signature algorithm: ML-DSA-65 (FIPS 204), its sizes, its two
//! keys and how a signature is written as text. The rest of the crate uses these names and
//! never the library.
//!
//! The same seed and message always give the same signature: signing draws no fresh
//! randomness, which the core has none of. Neither half wipes its memory. The library can
//! wipe its own copy of the key, but the caller's seed, which makes the same key, would stay.

use alloc::boxed::Box;
use alloc::string::String;

use ml_dsa::signature::Verifier as _;
use ml_dsa::{EncodedVerifyingKey, ExpandedSigningKey, MlDsa65, Signature, VerifyingKey};

/// The algorithm's name in the text form of a public key. It is never in a token.
pub const NAME: &str = "ml-dsa-65";

/// The bytes in a public key.
pub const PUBLIC_KEY_BYTES: usize = 1952;

/// The bytes in a signature.
pub const SIGNATURE_BYTES: usize = 3309;

/// The characters a signature takes as text: base64url (RFC 4648), no padding.
pub const SIGNATURE_CHARS: usize = 4412;

/// The bytes in a seed, the only form a signing key is built from.
const SEED_BYTES: usize = 32;

/// The bytes at the start of a public key that only seed its public matrix. The rest is the
/// part a signature is checked against.
const PUBLIC_KEY_PREFIX_BYTES: usize = 32;

/// The base64url alphabet, in value order.
const ALPHABET: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_";

// Three bytes are four characters with no bit left over, so each signature has one spelling.
const _: () =
    assert!(SIGNATURE_BYTES.is_multiple_of(3) && SIGNATURE_BYTES / 3 * 4 == SIGNATURE_CHARS);

/// The library could not make a signature.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(crate) struct SigningFailed;

/// The signing half, expanded from a seed. Its `Debug` prints no key byte. The expanded key
/// is large, so it is boxed: moving it around by value costs stack.
pub(crate) struct Secret(Box<ExpandedSigningKey<MlDsa65>>);

impl Secret {
    /// The key for a 32-byte seed, or `None` for any other length or an all-zero seed.
    pub(crate) fn from_seed(seed: &[u8]) -> Option<Secret> {
        let seed: [u8; SEED_BYTES] = seed.try_into().ok()?;
        if seed == [0; SEED_BYTES] {
            return None;
        }
        Some(Secret(Box::new(ExpandedSigningKey::from_seed(
            &seed.into(),
        ))))
    }

    /// The public half, derived from the seed.
    pub(crate) fn public_key(&self) -> [u8; PUBLIC_KEY_BYTES] {
        self.0.verifying_key().encode().into()
    }

    /// Signs `message` with deterministic ML-DSA and an empty context string.
    pub(crate) fn sign(&self, message: &[u8]) -> Result<[u8; SIGNATURE_BYTES], SigningFailed> {
        let signature = self
            .0
            .sign_deterministic(message, &[])
            .map_err(|_| SigningFailed)?;
        Ok(signature.encode().into())
    }
}

impl core::fmt::Debug for Secret {
    fn fmt(&self, formatter: &mut core::fmt::Formatter<'_>) -> core::fmt::Result {
        formatter.debug_struct("Secret").finish_non_exhaustive()
    }
}

/// The public half, ready to check signatures. Its `Debug` leaves the key out: the library's
/// prints the whole expanded key.
#[derive(Clone, PartialEq)]
pub(crate) struct Verifier(VerifyingKey<MlDsa65>);

/// Two keys are equal when their parts, all of them integers, are.
impl Eq for Verifier {}

impl core::fmt::Debug for Verifier {
    fn fmt(&self, formatter: &mut core::fmt::Formatter<'_>) -> core::fmt::Result {
        formatter.debug_struct("Verifier").finish_non_exhaustive()
    }
}

impl Verifier {
    /// The key for 1,952 public key bytes, or `None` for any other length or for a key
    /// whose last 1,920 bytes are all one value, as a buffer never filled in has. Anyone can
    /// make a signature that passes when that value is `0x00` or `0xff`.
    ///
    /// This catches that accident only. Every other string of that length is taken, and
    /// some of those are also keys anyone can sign for, such as zeros with a single `0x01`.
    pub(crate) fn from_bytes(bytes: &[u8]) -> Option<Verifier> {
        let encoded = EncodedVerifyingKey::<MlDsa65>::try_from(bytes).ok()?;
        let mut rest = bytes.iter().skip(PUBLIC_KEY_PREFIX_BYTES);
        let first = rest.next();
        if rest.all(|byte| Some(byte) == first) {
            return None;
        }
        Some(Verifier(VerifyingKey::decode(&encoded)))
    }

    /// True when `signature` is this key's signature over `message` with an empty context.
    /// Signature bytes that do not decode are `false`, like a wrong signature.
    pub(crate) fn verify(&self, message: &[u8], signature: &[u8; SIGNATURE_BYTES]) -> bool {
        #[cfg(test)]
        checks::add_one();
        let Ok(signature) = Signature::<MlDsa65>::try_from(signature.as_slice()) else {
            return false;
        };
        self.0.verify(message, &signature).is_ok()
    }
}

/// Counts the signature checks this thread has started, so a test can show how many a token
/// costs. Not in any build but the test one.
#[cfg(test)]
pub(crate) mod checks {
    extern crate std;

    use core::cell::Cell;

    std::thread_local! {
        static STARTED: Cell<usize> = const { Cell::new(0) };
    }

    pub(super) fn add_one() {
        STARTED.with(|started| started.set(started.get().saturating_add(1)));
    }

    /// The checks `work` starts on this thread, and what it returns.
    pub(crate) fn during<T>(work: impl FnOnce() -> T) -> (usize, T) {
        STARTED.with(|started| started.set(0));
        let result = work();
        (STARTED.with(Cell::get), result)
    }
}

/// Appends the 4,412 characters of `signature` to `text`.
pub(crate) fn write_signature(text: &mut String, signature: &[u8; SIGNATURE_BYTES]) {
    let (triples, _) = signature.as_chunks::<3>();
    for &[first, second, third] in triples {
        let bits = u32::from_be_bytes([0, first, second, third]);
        for shift in [18u32, 12, 6, 0] {
            let value = (bits.wrapping_shr(shift) & 0x3f) as usize;
            text.push(char::from(ALPHABET.get(value).copied().unwrap_or_default()));
        }
    }
}

/// The signature that `text` spells, or `None` unless it is exactly 4,412 characters of the
/// base64url alphabet.
pub(crate) fn read_signature(text: &[u8]) -> Option<[u8; SIGNATURE_BYTES]> {
    if text.len() != SIGNATURE_CHARS {
        return None;
    }
    let mut signature = [0u8; SIGNATURE_BYTES];
    let (quads, _) = text.as_chunks::<4>();
    let (triples, _) = signature.as_chunks_mut::<3>();
    for (triple, quad) in triples.iter_mut().zip(quads) {
        let mut bits = 0u32;
        for &character in quad {
            let value = ALPHABET.iter().position(|&known| known == character)?;
            bits = (bits << 6) | value as u32;
        }
        let [_, first, second, third] = bits.to_be_bytes();
        *triple = [first, second, third];
    }
    Some(signature)
}

/// The key rules and the text form of this crate. The library's own published vectors are
/// in `tests/mldsa_wycheproof.rs` and `tests/mldsa_acvp.rs`.
#[cfg(test)]
mod tests {
    #![allow(clippy::indexing_slicing, clippy::arithmetic_side_effects)]

    extern crate std;

    use super::*;
    use alloc::format;
    use alloc::vec;
    use alloc::vec::Vec;
    use std::println;

    const SEED: [u8; 32] = [7; 32];

    fn secret(seed: u8) -> Secret {
        Secret::from_seed(&[seed; 32]).unwrap()
    }

    fn verifier(secret: &Secret) -> Verifier {
        Verifier::from_bytes(&secret.public_key()).unwrap()
    }

    /// A small fixed generator (xorshift64), so the random inputs are the same on every run.
    struct Random(u64);

    impl Random {
        fn next(&mut self) -> u64 {
            self.0 ^= self.0 << 13;
            self.0 ^= self.0 >> 7;
            self.0 ^= self.0 << 17;
            self.0
        }

        fn fill(&mut self, bytes: &mut [u8]) {
            for byte in bytes {
                *byte = self.next() as u8;
            }
        }
    }

    #[test]
    fn the_names_are_the_parameter_set() {
        assert_eq!(NAME, "ml-dsa-65");
        let key = secret(1);
        assert_eq!(key.public_key().len(), PUBLIC_KEY_BYTES);
        assert_eq!(key.sign(b"").unwrap().len(), SIGNATURE_BYTES);
    }

    // --- the secret key ----------------------------------------------------------

    #[test]
    fn a_seed_must_be_32_bytes_and_not_all_zero() {
        let bytes = [7u8; 65];
        for length in [0, 1, 31, 33, 64, 65] {
            assert!(Secret::from_seed(&bytes[..length]).is_none(), "{length}");
        }
        assert!(Secret::from_seed(&[0; 32]).is_none());
        assert!(Secret::from_seed(&SEED).is_some());
        // One nonzero byte, in either end, is enough.
        for position in [0, 31] {
            let mut seed = [0u8; 32];
            seed[position] = 1;
            assert!(Secret::from_seed(&seed).is_some(), "{position}");
        }
    }

    #[test]
    fn a_debug_of_a_secret_key_prints_no_key_byte() {
        let secret = secret(0xa5);
        assert_eq!(format!("{secret:?}"), "Secret { .. }");
        assert_eq!(format!("{secret:#?}"), "Secret { .. }");
        // The library's own type prints none either.
        assert_eq!(format!("{:?}", secret.0), "ExpandedSigningKey { .. }");
    }

    #[test]
    fn signing_is_deterministic_with_an_empty_context() {
        let signature = secret(7).sign(b"message").unwrap();
        assert_eq!(secret(7).sign(b"message").unwrap(), signature);
        assert_ne!(secret(8).sign(b"message").unwrap(), signature);
        assert_ne!(secret(7).sign(b"messagf").unwrap(), signature);
        let library = VerifyingKey::<MlDsa65>::decode(&secret(7).public_key().into());
        let decoded = Signature::<MlDsa65>::try_from(signature.as_slice()).unwrap();
        assert!(library.verify_with_context(b"message", &[], &decoded));
        assert!(!library.verify_with_context(b"message", b"context", &decoded));
    }

    fn unhex(hex: &str) -> Vec<u8> {
        assert!(hex.len().is_multiple_of(2) && hex.bytes().all(|b| b.is_ascii_hexdigit()));
        (0..hex.len())
            .step_by(2)
            .map(|i| u8::from_str_radix(&hex[i..i + 2], 16).unwrap())
            .collect()
    }

    /// A seed with 32 different bytes, so their order matters, and what another
    /// implementation makes of it (`testdata/ml-dsa/README.md`).
    #[test]
    fn the_wrapper_gives_the_known_answer() {
        let file: tinyjson::JsonValue = include_str!("../../../testdata/ml-dsa/known_answer.json")
            .parse()
            .unwrap();
        let file: &std::collections::HashMap<String, tinyjson::JsonValue> = file.get().unwrap();
        let field = |name: &str| file[name].get::<String>().unwrap().as_str();
        let message = field("message").as_bytes();
        let public = unhex(field("public"));

        let key = Secret::from_seed(&unhex(field("seed"))).unwrap();
        assert_eq!(key.public_key().as_slice(), public);
        let signature = key.sign(message).unwrap();
        assert_eq!(spelled(&signature), field("signature"));
        let read = read_signature(field("signature").as_bytes()).unwrap();
        assert_eq!(read, signature);
        assert!(Verifier::from_bytes(&public)
            .unwrap()
            .verify(message, &read));
    }

    // --- the public key ----------------------------------------------------------

    #[test]
    fn a_public_key_must_be_1952_bytes() {
        let good = secret(7).public_key();
        let long = [&good[..], &[1u8]].concat();
        for bytes in [&good[..0], &good[..32], &good[..1951], &long[..]] {
            assert!(Verifier::from_bytes(bytes).is_none(), "{}", bytes.len());
        }
        assert!(Verifier::from_bytes(&good).is_some());
    }

    #[test]
    fn a_public_key_whose_last_1920_bytes_are_one_value_is_refused() {
        assert!(Verifier::from_bytes(&[0; PUBLIC_KEY_BYTES]).is_none());
        let mut key = [0u8; PUBLIC_KEY_BYTES];
        key[..32].fill(0xff);
        assert!(Verifier::from_bytes(&key).is_none());
        key[..32].fill(0);
        key[31] = 1;
        assert!(Verifier::from_bytes(&key).is_none());
        for value in [1, 0x7f, 0xff] {
            assert!(Verifier::from_bytes(&[value; PUBLIC_KEY_BYTES]).is_none());
            let mut key = [value; PUBLIC_KEY_BYTES];
            key[..32].fill(0);
            assert!(Verifier::from_bytes(&key).is_none(), "{value}");
        }
        // The check's limit: one other byte is enough to be taken as a key, though anyone can
        // make a signature that passes under this one too.
        for position in [32, PUBLIC_KEY_BYTES - 1] {
            let mut key = [0u8; PUBLIC_KEY_BYTES];
            key[position] = 1;
            assert!(Verifier::from_bytes(&key).is_some(), "{position}");
        }
    }

    #[test]
    fn two_public_keys_are_equal_when_their_bytes_are() {
        assert_eq!(verifier(&secret(1)), verifier(&secret(1)).clone());
        assert_ne!(verifier(&secret(1)), verifier(&secret(2)));
        assert_eq!(format!("{:?}", verifier(&secret(1))), "Verifier { .. }");
    }

    // --- checking ----------------------------------------------------------------

    #[test]
    fn a_signature_verifies_under_its_own_key_and_message_only() {
        let key = secret(1);
        let signature = key.sign(b"message").unwrap();
        let trusted = verifier(&key);
        assert!(trusted.verify(b"message", &signature));
        assert!(!trusted.verify(b"messag", &signature));
        assert!(!trusted.verify(b"message!", &signature));
        assert!(!verifier(&secret(2)).verify(b"message", &signature));
    }

    /// A signature that does not decode answers the same `false` as a wrong one, which the
    /// token format turns into `BadSignature`.
    #[test]
    fn a_signature_that_does_not_decode_does_not_verify() {
        let key = secret(1);
        let good = key.sign(b"message").unwrap();
        // The last bytes count the hints, and no count may be above 55.
        let mut bad_hints = good;
        bad_hints[SIGNATURE_BYTES - 6..].fill(0xff);
        // All-zero `z` bytes decode to coefficients above the norm bound.
        let mut large_z = good;
        large_z[48..48 + 3200].fill(0);
        for signature in [
            bad_hints,
            large_z,
            [0; SIGNATURE_BYTES],
            [0xff; SIGNATURE_BYTES],
        ] {
            assert!(Signature::<MlDsa65>::try_from(signature.as_slice()).is_err());
            assert!(!verifier(&key).verify(b"message", &signature));
        }
    }

    #[test]
    fn random_and_nearly_right_signatures_never_pass_or_panic() {
        let key = secret(1);
        let trusted = verifier(&key);
        let good = key.sign(b"message").unwrap();
        let mut random = Random(0x9e37_79b9_7f4a_7c15);
        for round in 0..1000 {
            let mut noise = [0u8; SIGNATURE_BYTES];
            random.fill(&mut noise);
            assert!(!trusted.verify(b"message", &noise), "noise {round}");
            let mut near = good;
            let position = random.next() as usize % SIGNATURE_BYTES;
            near[position] ^= (random.next() % 255) as u8 + 1;
            assert!(
                !trusted.verify(b"message", &near),
                "near {round} at {position}"
            );
        }
    }

    // --- the text form -----------------------------------------------------------

    fn spelled(signature: &[u8; SIGNATURE_BYTES]) -> String {
        let mut text = String::new();
        write_signature(&mut text, signature);
        text
    }

    fn counting() -> [u8; SIGNATURE_BYTES] {
        core::array::from_fn(|i| i as u8)
    }

    /// The two ends of the expected text are from Python's `base64.urlsafe_b64encode`.
    #[test]
    fn a_signature_is_written_as_unpadded_base64url() {
        let text = spelled(&counting());
        assert_eq!(text.len(), SIGNATURE_CHARS);
        assert_eq!(&text[..32], "AAECAwQFBgcICQoLDA0ODxAREhMUFRYX");
        assert_eq!(&text[SIGNATURE_CHARS - 16..], "4eLj5OXm5-jp6uvs");
        let mut all_ones = String::from("v4;");
        write_signature(&mut all_ones, &[0xff; SIGNATURE_BYTES]);
        assert_eq!(all_ones, format!("v4;{}", "_".repeat(SIGNATURE_CHARS)));
    }

    /// The 48 bytes that spell each of the 64 characters once, in value order: Python's
    /// `base64.urlsafe_b64decode` of the alphabet.
    #[test]
    fn all_64_characters_are_written_and_read_in_value_order() {
        let start: [u8; 48] = [
            0x00, 0x10, 0x83, 0x10, 0x51, 0x87, 0x20, 0x92, 0x8b, 0x30, 0xd3, 0x8f, 0x41, 0x14,
            0x93, 0x51, 0x55, 0x97, 0x61, 0x96, 0x9b, 0x71, 0xd7, 0x9f, 0x82, 0x18, 0xa3, 0x92,
            0x59, 0xa7, 0xa2, 0x9a, 0xab, 0xb2, 0xdb, 0xaf, 0xc3, 0x1c, 0xb3, 0xd3, 0x5d, 0xb7,
            0xe3, 0x9e, 0xbb, 0xf3, 0xdf, 0xbf,
        ];
        let expected = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_";
        let mut signature = [0u8; SIGNATURE_BYTES];
        signature[..48].copy_from_slice(&start);
        let text = format!("{expected}{}", "A".repeat(SIGNATURE_CHARS - 64));
        assert_eq!(spelled(&signature), text);
        assert_eq!(read_signature(text.as_bytes()), Some(signature));
    }

    #[test]
    fn a_written_signature_reads_back() {
        let signed = secret(1).sign(b"message").unwrap();
        for signature in [
            counting(),
            signed,
            [0; SIGNATURE_BYTES],
            [0xff; SIGNATURE_BYTES],
        ] {
            assert_eq!(
                read_signature(spelled(&signature).as_bytes()),
                Some(signature)
            );
        }
    }

    #[test]
    fn only_exactly_4412_characters_are_read() {
        let text = vec![b'A'; SIGNATURE_CHARS + 4];
        for length in [0, 4, 4408, 4411, 4413, 4416] {
            assert!(read_signature(&text[..length]).is_none(), "{length}");
        }
        assert!(read_signature(&text[..SIGNATURE_CHARS]).is_some());
    }

    #[test]
    fn only_the_base64url_alphabet_is_read() {
        let mut text: Vec<u8> = vec![b'A'; SIGNATURE_CHARS];
        for position in [0, 1, 2206, SIGNATURE_CHARS - 1] {
            for byte in 0..=u8::MAX {
                text[position] = byte;
                let expected = byte.is_ascii_alphanumeric() || byte == b'-' || byte == b'_';
                assert_eq!(
                    read_signature(&text).is_some(),
                    expected,
                    "{byte} at {position}"
                );
            }
            text[position] = b'A';
        }
    }

    // --- stack and speed ---------------------------------------------------------

    /// The longest message a token can have signed: a 26-byte label and the 3,587 bytes
    /// left of a full token after `;` and the signature.
    const LONGEST_MESSAGE_BYTES: usize = 26 + crate::MAX_TOKEN_BYTES - 1 - SIGNATURE_CHARS;

    fn sign_and_verify_once() {
        let key = secret(1);
        let message = [b'm'; LONGEST_MESSAGE_BYTES];
        let signature = key.sign(&message).unwrap();
        let mut text = String::new();
        write_signature(&mut text, &signature);
        let read = read_signature(text.as_bytes()).unwrap();
        assert!(verifier(&key).verify(&message, &read));
    }

    /// What a decision point does: read a public key and check a signature, on a thread
    /// with 256 KiB of stack. A stack overflow aborts the test binary, so this cannot pass
    /// by accident.
    #[cfg(not(target_family = "wasm"))]
    #[test]
    fn checking_a_signature_fits_a_256_kib_stack() {
        let secret = secret(1);
        let public = secret.public_key();
        let message = [b'm'; LONGEST_MESSAGE_BYTES];
        let signature = secret.sign(&message).unwrap();
        std::thread::Builder::new()
            .stack_size(256 * 1024)
            .spawn(move || {
                let verifier = Verifier::from_bytes(&public).unwrap();
                assert!(verifier.verify(&message, &signature));
            })
            .unwrap()
            .join()
            .unwrap();
    }

    /// The whole round trip, key expansion and signing included, in 256 KiB of stack. It
    /// is a release check: an `opt-level = 1` test build needs 272 KiB for it. Run it with
    /// `cargo test --release --locked -p token --lib fits_a_256_kib_stack`
    #[cfg(not(target_family = "wasm"))]
    #[cfg_attr(debug_assertions, ignore = "a release check: run with --release")]
    #[test]
    fn a_round_trip_fits_a_256_kib_stack() {
        std::thread::Builder::new()
            .stack_size(256 * 1024)
            .spawn(sign_and_verify_once)
            .unwrap()
            .join()
            .unwrap();
    }

    fn report(name: &str, mut nanos: Vec<u128>) {
        nanos.sort_unstable();
        let at = |percent: usize| nanos[(nanos.len() - 1) * percent / 100] as f64 / 1000.0;
        println!(
            "{name}: median {:.0} us, 99th percentile {:.0} us, max {:.0} us, {} runs",
            at(50),
            at(99),
            at(100),
            nanos.len()
        );
    }

    fn timed<T>(nanos: &mut Vec<u128>, work: impl FnOnce() -> T) -> T {
        let start = std::time::Instant::now();
        let result = std::hint::black_box(work());
        nanos.push(start.elapsed().as_nanos());
        result
    }

    /// Times key expansion, signing and checking on the longest message, with valid and
    /// forged signatures apart. Run it in release:
    ///
    /// ```sh
    /// cargo test --release --locked -p token --lib signature::tests::speed -- --ignored --nocapture
    /// ```
    #[test]
    #[ignore = "a measurement, not a check: it prints times"]
    fn speed() {
        let (mut expand, mut read, mut sign) = (Vec::new(), Vec::new(), Vec::new());
        let (mut valid, mut forged) = (Vec::new(), Vec::new());
        let mut random = Random(0x2545_f491_4f6c_dd1d);
        let mut message = [0u8; LONGEST_MESSAGE_BYTES];
        for _ in 0..2000 {
            let mut seed = [0u8; 32];
            random.fill(&mut seed);
            random.fill(&mut message);
            let key = timed(&mut expand, || Secret::from_seed(&seed).unwrap());
            let public = key.public_key();
            let trusted = timed(&mut read, || Verifier::from_bytes(&public).unwrap());
            let mut signature = timed(&mut sign, || key.sign(&message).unwrap());
            assert!(timed(&mut valid, || trusted.verify(&message, &signature)));
            // The first byte is part of the challenge hash, so the signature still decodes.
            signature[0] ^= 1;
            assert!(!timed(&mut forged, || trusted.verify(&message, &signature)));
        }
        report("secret from seed", expand);
        report("public key from bytes", read);
        report("sign", sign);
        report("verify valid", valid);
        report("verify forged", forged);
    }

    /// Signs and checks once with the stack `PURNELL_STACK_KIB` names (512 if unset). The
    /// smallest size that does not overflow is the measure:
    ///
    /// ```sh
    /// PURNELL_STACK_KIB=256 cargo test --release --locked -p token --lib \
    ///     signature::tests::stack -- --ignored --exact --nocapture
    /// ```
    ///
    /// wasm has no threads, so there the stack is set when linking:
    ///
    /// ```sh
    /// RUSTFLAGS="-C link-arg=-zstack-size=262144" \
    /// CARGO_TARGET_WASM32_WASIP1_RUNNER="node $PWD/scripts/wasi_run.mjs" \
    /// cargo test --release --locked -p token --lib --target wasm32-wasip1 \
    ///     signature::tests::stack -- --ignored --exact
    /// ```
    ///
    /// Measured on x86-64 Windows, in 16 KiB steps: the whole round trip needs 208 KiB in a
    /// release build and 272 KiB at `opt-level = 1`. In wasm, release, it fits 192 KiB and
    /// not 176 KiB.
    #[test]
    #[ignore = "a measurement, not a check: a stack that is too small aborts the run"]
    fn stack() {
        #[cfg(not(target_family = "wasm"))]
        {
            let kib: usize =
                std::env::var("PURNELL_STACK_KIB").map_or(512, |value| value.parse().unwrap());
            assert!(kib > 0, "PURNELL_STACK_KIB must be above 0");
            let bytes = kib
                .checked_mul(1024)
                .expect("PURNELL_STACK_KIB is too large");
            std::thread::Builder::new()
                .stack_size(bytes)
                .spawn(sign_and_verify_once)
                .unwrap()
                .join()
                .unwrap();
            println!("signed and verified on a {kib} KiB stack");
        }
        #[cfg(target_family = "wasm")]
        sign_and_verify_once();
    }
}
