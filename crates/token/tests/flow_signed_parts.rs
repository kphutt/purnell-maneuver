//! Runs the `signed_parts` of `testdata/vectors/flow.json`: tokens whose answer comes
//! from after the signature check (the expiry, the run id, the caveats), so they need a
//! good signature over bytes `seal` never writes.
//!
//! Each case gives a signed part. This test signs it with the file's test key the way any
//! ML-DSA-65 library would, straight through `ml_dsa` (`support/tokens.rs`) rather than
//! through the `token` crate's own signer: a 26-byte label (the 25 characters
//! `purnell-maneuver token v4`, then a zero byte), then the signed part, deterministic and
//! with an empty context. It
//! appends `;` and the signature in base64url, presents the token with that key as the one
//! trusted key at the file's `now`, and checks it against the request
//! `GET https api.example.com /orders`. Writing the signer here, from the grammar, is
//! what makes it an independent check of the signed bytes: a label the library and this
//! test disagreed on would fail every case.
//!
//! It lives under `token` and not beside the other flow readers in `gate` because only
//! `token` depends on the signature library, and `gate` and `seal` reach it only through
//! `token`, so its version is pinned in one file.
//!
//! The cases in `flow.json` are written by hand, and none holds a signature. The one value
//! a program has to make is the test key's public half: run
//! `UPDATE_FLOW_VECTORS=1 cargo test -p token --test flow_signed_parts` to rewrite it from
//! the seed. That run then fails on purpose, since it checked no case: run the test again
//! without the variable. Only the value `1` rewrites.

// A test binary: panicking is how a test fails.
#![allow(
    clippy::panic,
    clippy::indexing_slicing,
    clippy::unwrap_used,
    clippy::expect_used,
    clippy::arithmetic_side_effects
)]

use std::collections::HashMap;

#[path = "support/tokens.rs"]
mod tokens;

use tinyjson::JsonValue;
use token::{canonicalize, lists, present, KeyId, RequestFacts, TrustedKeys};
use tokens::{Signer, LABEL};

type Object = HashMap<String, JsonValue>;

const FLOW_JSON: &str = include_str!("../../../testdata/vectors/flow.json");

const FLOW_PATH: &str = concat!(
    env!("CARGO_MANIFEST_DIR"),
    "/../../testdata/vectors/flow.json"
);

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
    let signer = Signer::new(&hex(string(key, "seed_hex")));
    let public = signer.public_key();
    let recorded = string(key, "public_key_hex");
    if std::env::var_os("UPDATE_FLOW_VECTORS").is_some_and(|value| value == "1") {
        let made: String = public.iter().map(|byte| format!("{byte:02x}")).collect();
        assert_eq!(FLOW_JSON.matches(recorded).count(), 1);
        std::fs::write(FLOW_PATH, FLOW_JSON.replacen(recorded, &made, 1)).unwrap();
        panic!(
            "flow.json was rewritten and no case was checked: rerun without UPDATE_FLOW_VECTORS"
        );
    }
    assert_eq!(public, hex(recorded));
    let keys = TrustedKeys::new(&[(KeyId::new(id.as_bytes()).unwrap(), &public[..])]).unwrap();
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
        let token = signer.token(LABEL, signed_part);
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
