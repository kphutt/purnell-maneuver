//! Runs Wycheproof's ML-DSA-65 cases against the signature library itself, for checking and
//! for signing from a seed. See `testdata/wycheproof/README.md` for where the files come
//! from. This crate's own key rules are tested in `src/signature.rs`: a few of these cases
//! use public keys that it refuses.

// A test binary: panicking is how a test fails. clippy.toml already exempts `#[test]`
// functions from the panic lints; this extends that to the helpers they call.
#![allow(
    clippy::panic,
    clippy::indexing_slicing,
    clippy::unwrap_used,
    clippy::expect_used,
    clippy::arithmetic_side_effects
)]

mod support;

use ml_dsa::{EncodedVerifyingKey, ExpandedSigningKey, MlDsa65, Signature, VerifyingKey};
use support::{array, choice, list, number, obj, parse, text, unhex};

const VERIFY: &str = include_str!("../../../testdata/wycheproof/mldsa_65_verify_test.json");
const SIGN: &str = include_str!("../../../testdata/wycheproof/mldsa_65_sign_seed_test.json");

/// The bytes of an optional hex field, empty if it is absent.
fn optional(case: &support::Object, key: &str) -> Vec<u8> {
    case.get(key)
        .map_or_else(Vec::new, |_| unhex(text(case, key)))
}

#[test]
fn verify_cases() {
    let file = parse(VERIFY);
    let root = obj(&file);
    let (mut valid, mut invalid, mut wrong_key_length) = (0, 0, 0);
    for group in list(root, "testGroups") {
        let group = obj(group);
        let public = unhex(text(group, "publicKey"));
        let key = EncodedVerifyingKey::<MlDsa65>::try_from(public.as_slice())
            .ok()
            .map(|encoded| VerifyingKey::<MlDsa65>::decode(&encoded));
        for case in list(group, "tests") {
            let case = obj(case);
            let signature = unhex(text(case, "sig"));
            let accepted = key.as_ref().is_some_and(|key| {
                Signature::<MlDsa65>::try_from(signature.as_slice()).is_ok_and(|signature| {
                    key.verify_with_context(
                        &unhex(text(case, "msg")),
                        &optional(case, "ctx"),
                        &signature,
                    )
                })
            });
            let expected = choice(case, "result", "valid", "invalid");
            assert_eq!(accepted, expected, "tcId {}", number(case, "tcId"));
            valid += usize::from(expected);
            invalid += usize::from(!expected);
            wrong_key_length += usize::from(key.is_none());
        }
    }
    assert_eq!(number(root, "numberOfTests"), 210);
    assert_eq!((valid, invalid, wrong_key_length), (79, 131, 4));
}

#[test]
fn sign_from_seed_cases() {
    let file = parse(SIGN);
    let root = obj(&file);
    // Signed from the message, from `mu` alone, with given randomness, and refused for the
    // seed's length or the context's.
    let (mut from_message, mut from_mu, mut randomized) = (0, 0, 0);
    let (mut bad_seed, mut bad_context) = (0, 0);
    for group in list(root, "testGroups") {
        let group = obj(group);
        let seed = <[u8; 32]>::try_from(unhex(text(group, "privateSeed")));
        let key = seed
            .ok()
            .map(|seed| ExpandedSigningKey::<MlDsa65>::from_seed(&seed.into()));
        for case in list(group, "tests") {
            let case = obj(case);
            let id = number(case, "tcId");
            let valid = choice(case, "result", "valid", "invalid");
            let Some(key) = &key else {
                assert!(
                    !valid,
                    "tcId {id}: a valid case with a seed of the wrong length"
                );
                bad_seed += 1;
                continue;
            };
            assert_eq!(
                key.verifying_key().encode().as_slice(),
                unhex(text(group, "publicKey")),
                "tcId {id}: public key"
            );
            let context = optional(case, "ctx");
            let signature = if case.get("msg").is_none() {
                from_mu += 1;
                key.sign_mu_deterministic(&array(&unhex(text(case, "mu"))))
            } else if case.get("rnd").is_some() {
                randomized += 1;
                let length = [0, u8::try_from(context.len()).unwrap()];
                key.sign_internal(
                    &[&length, &context, &unhex(text(case, "msg"))],
                    &array(&unhex(text(case, "rnd"))),
                )
            } else {
                match key.sign_deterministic(&unhex(text(case, "msg")), &context) {
                    Ok(signature) => {
                        from_message += 1;
                        signature
                    }
                    Err(_) => {
                        assert!(!valid && context.len() > 255, "tcId {id}: refused");
                        bad_context += 1;
                        continue;
                    }
                }
            };
            assert!(valid, "tcId {id}: an invalid case was signed");
            assert_eq!(
                signature.encode().as_slice(),
                unhex(text(case, "sig")),
                "tcId {id}"
            );
        }
    }
    assert_eq!(number(root, "numberOfTests"), 105);
    assert_eq!(
        (from_message, from_mu, randomized, bad_seed, bad_context),
        (83, 17, 1, 3, 1)
    );
    println!(
        "{from_message} from a message, {from_mu} from mu, {randomized} randomized, \
         {bad_seed} bad seeds, {bad_context} bad contexts"
    );
}

// --- the readers both ML-DSA test binaries use ---------------------------------------

#[test]
#[should_panic(expected = "not a whole number")]
fn a_fraction_is_refused() {
    number(obj(&parse(r#"{"n": 1.5}"#)), "n");
}

#[test]
#[should_panic(expected = "not a whole number")]
fn a_negative_number_is_refused() {
    number(obj(&parse(r#"{"n": -1}"#)), "n");
}

#[test]
#[should_panic(expected = "not a whole number")]
fn a_number_out_of_range_is_refused() {
    number(obj(&parse(r#"{"n": 1e300}"#)), "n");
}

#[test]
#[should_panic(expected = "not hex")]
fn a_sign_among_the_hex_digits_is_refused() {
    unhex("+f");
}

#[test]
#[should_panic(expected = "unknown value")]
fn a_result_that_is_neither_valid_nor_invalid_is_refused() {
    let case = parse(r#"{"result": "acceptable"}"#);
    choice(obj(&case), "result", "valid", "invalid");
}
