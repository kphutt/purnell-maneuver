//! Runs the `signed_parts` of `testdata/vectors/flow.json`: tokens whose answer comes
//! from after the signature check (the expiry, the run id, the caveats), so they need a
//! good signature over bytes `seal` never writes.
//!
//! Each case gives a signed part. This test signs it with the file's test key the way
//! any Ed25519 library would, straight through `ed25519_compact` rather than through
//! the `token` crate's own signer: the 26-byte label `purnell-maneuver token v3` and a
//! zero byte, then the signed part, with RFC 8032's deterministic signing. It appends
//! `;` and the signature as 128 lowercase hex digits, presents the token with that key
//! as the one trusted key at the file's `now`, and checks it against the request
//! `GET https api.example.com /orders`. Writing the signer here, from the grammar, is
//! what makes it an independent check of the signed bytes: a label the library and this
//! test disagreed on would fail every case.
//!
//! It lives under `token` and not beside the other flow readers in `gate` because only
//! `token` depends on the signature library, and `gate` and `seal` reach it only through
//! `token`, so its version is pinned in one file.

// A test binary: panicking is how a test fails.
#![allow(
    clippy::panic,
    clippy::indexing_slicing,
    clippy::unwrap_used,
    clippy::expect_used,
    clippy::arithmetic_side_effects
)]

use std::collections::HashMap;

use ed25519_compact::{KeyPair, Seed};
use tinyjson::JsonValue;
use token::{canonicalize, lists, present, KeyId, RequestFacts, TrustedKeys};

type Object = HashMap<String, JsonValue>;

const FLOW_JSON: &str = include_str!("../../../testdata/vectors/flow.json");

/// The label every `v3` signature covers first (DS-2), written out here rather than read
/// from the library.
const LABEL: &[u8] = b"purnell-maneuver token v3\x00";

fn object(value: &JsonValue) -> &Object {
    value
        .get::<Object>()
        .unwrap_or_else(|| panic!("expected a JSON object, got {value:?}"))
}

fn string<'a>(object: &'a Object, key: &str) -> &'a str {
    object
        .get(key)
        .and_then(JsonValue::get::<String>)
        .unwrap_or_else(|| panic!("missing string {key:?} in {object:?}"))
}

fn number(object: &Object, key: &str) -> u64 {
    *object
        .get(key)
        .and_then(JsonValue::get::<f64>)
        .unwrap_or_else(|| panic!("missing number {key:?}")) as u64
}

fn hex(text: &str) -> Vec<u8> {
    assert!(text.len().is_multiple_of(2), "odd-length hex {text:?}");
    (0..text.len())
        .step_by(2)
        .map(|at| u8::from_str_radix(&text[at..at + 2], 16).expect("hex"))
        .collect()
}

#[test]
fn flow_signed_parts_pass() {
    let root: JsonValue = FLOW_JSON.parse().expect("flow.json is valid JSON");
    let root = object(&root);
    let key = object(&root["test_key"]);
    let id = string(key, "id");
    assert!(id.starts_with("test-only-"));
    let pair = KeyPair::try_from_seed(Seed::from_slice(&hex(string(key, "seed_hex"))).unwrap())
        .expect("a usable seed");
    assert_eq!(pair.pk.to_vec(), hex(string(key, "public_key_hex")));
    let keys = TrustedKeys::new(&[(KeyId::new(id.as_bytes()).unwrap(), &pair.pk[..])]).unwrap();
    let now = number(key, "now");
    let orders = canonicalize(&RequestFacts {
        method: b"GET",
        scheme: b"https",
        authority: b"api.example.com",
        path: b"/orders",
        mcp: None,
    })
    .unwrap();

    let cases = root["signed_parts"]
        .get::<Vec<JsonValue>>()
        .expect("an array \"signed_parts\"");
    assert!(cases.len() > 10, "expected the signed-part cases");
    let mut failures = Vec::new();
    for case in cases {
        let case = object(case);
        let name = string(case, "name");
        let signed_part = string(case, "signed_part");
        let expected = string(case, "expected");
        let message = [LABEL, signed_part.as_bytes()].concat();
        let signature = pair.sk.sign(&message, None);
        let mut token = format!("{signed_part};");
        for byte in signature.iter() {
            token.push_str(&format!("{byte:02x}"));
        }
        let actual = match present(token.as_bytes(), &keys, now) {
            Err(denial) => denial.name(),
            Ok(presented) => match lists(presented.caveats(), &orders) {
                Ok(true) => "allowed",
                Ok(false) => "not_listed",
                Err(denial) => denial.name(),
            },
        };
        if actual != expected {
            failures.push(format!("{name:?}: expected {expected}, got {actual}"));
        }
    }
    assert!(
        failures.is_empty(),
        "{} failing cases:\n{}",
        failures.len(),
        failures.join("\n")
    );
}
