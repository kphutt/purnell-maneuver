//! Runs NIST's ML-DSA-65 vectors against the signature library itself: key generation,
//! signing and checking. See `testdata/acvp/README.md` for where the files come from. This
//! crate's own key rules are tested in `src/signature.rs`.
//!
//! Every ML-DSA-65 case is counted by its group. Two kinds cannot be run through the
//! library as this crate builds it: pre-hash signing (HashML-DSA), which it does not offer,
//! and randomized signing of a given `mu`, which needs its random source.

// A test binary: panicking is how a test fails. clippy.toml already exempts `#[test]`
// functions from the panic lints; this extends that to the helpers they call.
#![allow(
    clippy::panic,
    clippy::indexing_slicing,
    clippy::unwrap_used,
    clippy::expect_used,
    clippy::arithmetic_side_effects,
    // The vectors give expanded secret keys, which the library keeps only as deprecated.
    deprecated
)]

mod support;

use ml_dsa::{ExpandedSigningKey, ExpandedSigningKeyBytes, MlDsa65, Signature, VerifyingKey};
use support::{array, choice, list, number, obj, parse, text, unhex, Object};
use tinyjson::JsonValue;

macro_rules! vectors {
    ($kind:literal) => {
        (
            include_str!(concat!(
                "../../../testdata/acvp/ML-DSA-",
                $kind,
                "-FIPS204.prompt.json"
            )),
            include_str!(concat!(
                "../../../testdata/acvp/ML-DSA-",
                $kind,
                "-FIPS204.expectedResults.json"
            )),
        )
    };
}

/// One ML-DSA-65 group: its settings, and each case beside its expected result.
struct Group<'a> {
    id: usize,
    settings: &'a Object,
    cases: Vec<(&'a Object, &'a Object)>,
}

fn groups<'a>(prompt: &'a JsonValue, expected: &'a JsonValue) -> Vec<Group<'a>> {
    let answers = list(obj(expected), "testGroups");
    let mut found = Vec::new();
    for group in list(obj(prompt), "testGroups") {
        let settings = obj(group);
        match text(settings, "parameterSet") {
            "ML-DSA-65" => {}
            "ML-DSA-44" | "ML-DSA-87" => continue,
            other => panic!("unknown parameter set {other}"),
        }
        let id = number(settings, "tgId");
        let answer = answers
            .iter()
            .map(obj)
            .find(|answer| number(answer, "tgId") == id)
            .expect("a group with no expected results");
        let (cases, results) = (list(settings, "tests"), list(answer, "tests"));
        assert_eq!(cases.len(), results.len(), "tgId {id}");
        let cases = cases
            .iter()
            .zip(results)
            .map(|(case, result)| {
                let (case, result) = (obj(case), obj(result));
                assert_eq!(number(case, "tcId"), number(result, "tcId"), "tgId {id}");
                (case, result)
            })
            .collect();
        found.push(Group {
            id,
            settings,
            cases,
        });
    }
    found
}

fn flag(object: &Object, key: &str) -> bool {
    *object[key].get::<bool>().expect("not true or false")
}

#[test]
fn key_generation_cases() {
    let (prompt, expected) = vectors!("keyGen");
    let (prompt, expected) = (parse(prompt), parse(expected));
    let mut run = 0;
    for group in groups(&prompt, &expected) {
        for (case, result) in &group.cases {
            let id = number(case, "tcId");
            let seed = array(&unhex(text(case, "seed")));
            let key = ExpandedSigningKey::<MlDsa65>::from_seed(&seed);
            assert_eq!(
                key.verifying_key().encode().as_slice(),
                unhex(text(result, "pk")),
                "tcId {id}: public key"
            );
            assert_eq!(
                key.to_expanded().as_slice(),
                unhex(text(result, "sk")),
                "tcId {id}: secret key"
            );
            run += 1;
        }
    }
    assert_eq!(run, 25);
}

#[test]
fn signing_cases() {
    let (prompt, expected) = vectors!("sigGen");
    let (prompt, expected) = (parse(prompt), parse(expected));
    let (mut run, mut not_run) = (Vec::new(), Vec::new());
    for group in groups(&prompt, &expected) {
        let settings = group.settings;
        let deterministic = flag(settings, "deterministic");
        let external = choice(settings, "signatureInterface", "external", "internal");
        let pre_hash = external && choice(settings, "preHash", "preHash", "pure");
        let external_mu = !external && flag(settings, "externalMu");
        if pre_hash || (external_mu && !deterministic) {
            not_run.push((group.id, group.cases.len()));
            continue;
        }
        for (case, result) in &group.cases {
            let id = number(case, "tcId");
            let secret: ExpandedSigningKeyBytes<MlDsa65> = array(&unhex(text(case, "sk")));
            let key = ExpandedSigningKey::<MlDsa65>::from_expanded(&secret);
            let randomness = if deterministic {
                [0; 32].into()
            } else {
                array(&unhex(text(case, "rnd")))
            };
            let signature = if external_mu {
                key.sign_mu_deterministic(&array(&unhex(text(case, "mu"))))
            } else if !external {
                key.sign_internal(&[&unhex(text(case, "message"))], &randomness)
            } else {
                let context = unhex(text(case, "context"));
                let message = unhex(text(case, "message"));
                if deterministic {
                    key.sign_deterministic(&message, &context).unwrap()
                } else {
                    let length = [0, u8::try_from(context.len()).unwrap()];
                    key.sign_internal(&[&length, &context, &message], &randomness)
                }
            };
            assert_eq!(
                signature.encode().as_slice(),
                unhex(text(result, "signature")),
                "tcId {id}"
            );
        }
        run.push((group.id, group.cases.len()));
    }
    assert_eq!(run, [(3, 15), (9, 15), (10, 15), (15, 15), (22, 15)]);
    assert_eq!(not_run, [(4, 15), (16, 15), (21, 15)]);
}

#[test]
fn verify_cases() {
    let (prompt, expected) = vectors!("sigVer");
    let (prompt, expected) = (parse(prompt), parse(expected));
    let (mut run, mut not_run) = (Vec::new(), Vec::new());
    let mut passed = 0;
    for group in groups(&prompt, &expected) {
        let settings = group.settings;
        let external = choice(settings, "signatureInterface", "external", "internal");
        if external && choice(settings, "preHash", "preHash", "pure") {
            not_run.push((group.id, group.cases.len()));
            continue;
        }
        let external_mu = !external && flag(settings, "externalMu");
        for (case, result) in &group.cases {
            let id = number(case, "tcId");
            let public = array(&unhex(text(case, "pk")));
            let key = VerifyingKey::<MlDsa65>::decode(&public);
            let signature = unhex(text(case, "signature"));
            let accepted =
                Signature::<MlDsa65>::try_from(signature.as_slice()).is_ok_and(|signature| {
                    if external_mu {
                        key.verify_mu(&array(&unhex(text(case, "mu"))), &signature)
                    } else if external {
                        key.verify_with_context(
                            &unhex(text(case, "message")),
                            &unhex(text(case, "context")),
                            &signature,
                        )
                    } else {
                        key.verify_internal(&unhex(text(case, "message")), &signature)
                    }
                });
            assert_eq!(accepted, flag(result, "testPassed"), "tcId {id}");
            passed += usize::from(accepted);
        }
        run.push((group.id, group.cases.len()));
    }
    assert_eq!(run, [(3, 15), (9, 15), (10, 15)]);
    assert_eq!(not_run, [(4, 15)]);
    assert!(passed > 0 && passed < 45, "{passed} of 45 passed");
    println!("{passed} of 45 expected to pass");
}
