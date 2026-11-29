//! Runs every case in `testdata/vectors/compare_secrets.json` against
//! `gate::compare_secrets`, and every case in `testdata/vectors/signed_tokens.json`
//! against `gate::present` and `gate::check`.
//!
//! The signed-token file (SIG-15, DS-10 in `docs/design/token-signing.md`) holds exact
//! tokens, so this reader signs nothing: it builds the gate's key list, presents the token
//! at the case's `now`, and checks the case's request. A case with `outside_contract` set
//! uses a key SIG-7 puts outside the contract. A binding in another language may skip or
//! report such a case without failing; this reader runs it like any other, since it records
//! what this library gives. The file is made by
//! `crates/token/tests/signed_token_vectors.rs`.
//!
//! This is a plain-Rust integration test (a file under `tests/`), which cargo always
//! compiles as its own, ordinary `std` binary — separate from the `no_std` `gate`
//! library it links against. That is what lets this test use a JSON-reading
//! dependency (`tinyjson`) as a dev-dependency without the `gate` crate itself
//! gaining a `std` dependency: `cargo build` never compiles dev-dependencies, only
//! `cargo test` does.
//!
//! JSON reading uses `tinyjson` (no build script, no proc-macro, no non-dev
//! dependencies of its own) rather than `serde`/`serde_json`, and hex decoding is a
//! few lines below rather than the `hex` crate, so this test-only dependency tree
//! stays free of build scripts and proc-macros too: see AGENTS.md.
//!
//! `unwrap`/`expect`/`panic!` are used freely below: a test fails by panicking, so the
//! panic lints from `[workspace.lints.clippy]` are allowed at the top of this file
//! (`cargo clippy --all-targets` lints it like every other test). A
//! malformed *file* (bad JSON, an unknown "format", a case missing "name" or
//! "expected") panics immediately, since that means the shared test data itself is
//! broken. A malformed or mismatching *case value* (bad hex, a comparison that doesn't
//! match "expected") is collected into `failures` instead, so one run reports every
//! broken case at once rather than stopping at the first.

// A test binary: panicking is how a test fails. clippy.toml already exempts `#[test]`
// functions from the panic lints; this extends that to the helpers they call.
#![allow(
    clippy::panic,
    clippy::indexing_slicing,
    clippy::unwrap_used,
    clippy::expect_used,
    clippy::arithmetic_side_effects
)]

use gate::{
    check, compare_secrets, present, Comparison, GateError, KeyId, KeyListError, McpFacts,
    RequestFacts, TrustedKeys,
};
use std::collections::HashMap;
use tinyjson::JsonValue;

/// The `"format"` value this test reader knows how to read. Bump this, and
/// `Expected::parse` below, in the same change that changes the shape of a case
/// (adding/removing/renaming a field, changing what a value means) -- never change the
/// shape without bumping the number. A reader given a format it doesn't know fails
/// loudly instead of silently misreading the new shape.
const KNOWN_FORMAT: f64 = 1.0;

/// The `"format"` of `signed_tokens.json` this reader knows, kept apart from the one above
/// because the two files change shape on their own.
const SIGNED_KNOWN_FORMAT: f64 = 1.0;

/// Mirrors the JSON `"expected"` string as a real enum instead of matching a string by
/// hand every time it's used.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum Expected {
    Equal,
    NotEqual,
    /// Mirrors `gate::GateError::InputTooLong`. Named after the Rust error variant
    /// (`error_` prefix, `snake_case` of the variant name) so a non-Rust binding can
    /// read this the same way without knowing Rust enum syntax.
    ErrorInputTooLong,
}

impl Expected {
    fn parse(raw: &str) -> Option<Self> {
        match raw {
            "equal" => Some(Expected::Equal),
            "not_equal" => Some(Expected::NotEqual),
            "error_input_too_long" => Some(Expected::ErrorInputTooLong),
            _ => None,
        }
    }
}

/// A generated input: `len` bytes, each equal to `repeat_byte`. Exists so an
/// over-the-limit case (thousands of bytes) doesn't have to paste kilobytes of hex
/// into the JSON file; a case sets exactly one of `{a,b}_hex`/`{a,b}_gen` per side.
struct Generated {
    repeat_byte: String,
    len: usize,
}

/// Decodes a hex string such as `"68656c6c6f"` into raw bytes. A hand-written decoder
/// instead of the `hex` crate: this file is test-only, but every dependency still
/// widens the supply-chain surface, so a few lines beat a crate for something this
/// small.
fn decode_hex(hex: &str, context: &str) -> Result<Vec<u8>, String> {
    if !hex.len().is_multiple_of(2) {
        return Err(format!("{context}: hex string {hex:?} has an odd length"));
    }
    (0..hex.len())
        .step_by(2)
        .map(|i| {
            let pair = hex
                .get(i..i + 2)
                .ok_or_else(|| format!("{context}: {hex:?} is not valid ASCII hex"))?;
            u8::from_str_radix(pair, 16)
                .map_err(|e| format!("{context}: {pair:?} in {hex:?} is not valid hex: {e}"))
        })
        .collect()
}

/// Reads a string field from a JSON object, or `None` if it's absent or not a string.
fn field_str(obj: &HashMap<String, JsonValue>, key: &str) -> Option<String> {
    obj.get(key).and_then(JsonValue::get::<String>).cloned()
}

/// Reads an object field from a JSON object, or `None` if it's absent or not an
/// object.
fn field_object<'a>(
    obj: &'a HashMap<String, JsonValue>,
    key: &str,
) -> Option<&'a HashMap<String, JsonValue>> {
    obj.get(key)
        .and_then(JsonValue::get::<HashMap<String, JsonValue>>)
}

fn parse_generated(obj: &HashMap<String, JsonValue>, context: &str) -> Result<Generated, String> {
    let repeat_byte = field_str(obj, "repeat_byte")
        .ok_or_else(|| format!("{context}: missing or non-string \"repeat_byte\""))?;
    let len = obj
        .get("len")
        .and_then(JsonValue::get::<f64>)
        .ok_or_else(|| format!("{context}: missing or non-number \"len\""))?;
    Ok(Generated {
        repeat_byte,
        len: *len as usize,
    })
}

/// Resolves one side (`a` or `b`) of a case to its raw bytes, from whichever of its
/// `_hex`/`_gen` fields is set.
fn resolve_side(
    case: &HashMap<String, JsonValue>,
    side: &str,
    case_name: &str,
) -> Result<Vec<u8>, String> {
    let hex_field = field_str(case, &format!("{side}_hex"));
    let gen_field = field_object(case, &format!("{side}_gen"));

    match (hex_field, gen_field) {
        (Some(hex), None) => decode_hex(&hex, &format!("case {case_name:?}: {side}_hex")),
        (None, Some(gen_obj)) => {
            let context = format!("case {case_name:?}: {side}_gen");
            let gen = parse_generated(gen_obj, &context)?;
            let byte = decode_hex(&gen.repeat_byte, &format!("{context}.repeat_byte"))?;
            let &[byte] = byte.as_slice() else {
                return Err(format!(
                    "{context}.repeat_byte must decode to exactly one byte, got {}",
                    byte.len()
                ));
            };
            Ok(vec![byte; gen.len])
        }
        (Some(_), Some(_)) => Err(format!(
            "case {case_name:?}: both {side}_hex and {side}_gen are set; a case must set exactly one"
        )),
        (None, None) => Err(format!(
            "case {case_name:?}: neither {side}_hex nor {side}_gen is set; a case must set exactly one"
        )),
    }
}

#[test]
fn shared_vectors_pass() {
    let value: JsonValue = VECTORS_JSON
        .parse()
        .expect("testdata/vectors/compare_secrets.json must be valid JSON");
    let root: &HashMap<String, JsonValue> = value
        .get()
        .expect("testdata/vectors/compare_secrets.json must be a JSON object");

    let format = root
        .get("format")
        .and_then(JsonValue::get::<f64>)
        .expect("testdata/vectors/compare_secrets.json must have a numeric \"format\" field");
    assert_eq!(
        *format, KNOWN_FORMAT,
        "testdata/vectors/compare_secrets.json has \"format\": {format}, but this test reader \
         only knows format {KNOWN_FORMAT}; update crates/gate/tests/vectors.rs to read the new \
         format (and bump KNOWN_FORMAT) before changing the file's format",
    );

    let cases = root
        .get("cases")
        .and_then(JsonValue::get::<Vec<JsonValue>>)
        .expect("testdata/vectors/compare_secrets.json must have an array \"cases\" field");
    assert!(
        !cases.is_empty(),
        "expected at least one shared test vector"
    );

    // Collect every failing case instead of stopping at the first, so one failed run
    // names everything that's broken rather than making the fix-run-fix loop
    // rediscover the next failure one at a time.
    let mut failures = Vec::new();
    for case_value in cases {
        let case: &HashMap<String, JsonValue> = case_value
            .get()
            .expect("every entry in \"cases\" must be a JSON object");
        let name = field_str(case, "name")
            .unwrap_or_else(|| panic!("a case in \"cases\" is missing a string \"name\" field"));
        let expected_raw = field_str(case, "expected")
            .unwrap_or_else(|| panic!("case {name:?}: missing or non-string \"expected\" field"));
        let expected = Expected::parse(&expected_raw).unwrap_or_else(|| {
            panic!("case {name:?}: unrecognized \"expected\" value {expected_raw:?}")
        });

        let a = match resolve_side(case, "a", &name) {
            Ok(bytes) => bytes,
            Err(msg) => {
                failures.push(msg);
                continue;
            }
        };
        let b = match resolve_side(case, "b", &name) {
            Ok(bytes) => bytes,
            Err(msg) => {
                failures.push(msg);
                continue;
            }
        };

        let actual = compare_secrets(&a, &b);
        let matches = matches!(
            (expected, actual),
            (Expected::Equal, Ok(Comparison::Equal))
                | (Expected::NotEqual, Ok(Comparison::NotEqual))
                | (Expected::ErrorInputTooLong, Err(GateError::InputTooLong))
        );
        if !matches {
            failures.push(format!(
                "case {name:?}: expected {expected:?}, got {actual:?}"
            ));
        }
    }

    assert!(
        failures.is_empty(),
        "{} of the shared vector cases failed:\n{}",
        failures.len(),
        failures.join("\n")
    );
}

const VECTORS_JSON: &str = include_str!("../../../testdata/vectors/compare_secrets.json");

const SIGNED_TOKENS_JSON: &str = include_str!("../../../testdata/vectors/signed_tokens.json");

type Object = HashMap<String, JsonValue>;

fn object_of(value: &JsonValue) -> &Object {
    value
        .get::<Object>()
        .unwrap_or_else(|| panic!("expected a JSON object, got {value:?}"))
}

fn required_str<'a>(object: &'a Object, key: &str) -> &'a str {
    object
        .get(key)
        .and_then(JsonValue::get::<String>)
        .unwrap_or_else(|| panic!("missing string {key:?} in {object:?}"))
}

fn required_array<'a>(object: &'a Object, key: &str) -> &'a Vec<JsonValue> {
    object
        .get(key)
        .and_then(JsonValue::get::<Vec<JsonValue>>)
        .unwrap_or_else(|| panic!("missing array {key:?}"))
}

fn required_number(object: &Object, key: &str) -> u64 {
    *object
        .get(key)
        .and_then(JsonValue::get::<f64>)
        .unwrap_or_else(|| panic!("missing number {key:?}")) as u64
}

/// The snake_case name `signed_tokens.json` gives a refused key list: `error_` and the
/// snake_case of the `KeyListError` variant.
fn key_list_error_name(error: KeyListError) -> &'static str {
    match error {
        KeyListError::NoKeys => "error_no_keys",
        KeyListError::TooManyKeys => "error_too_many_keys",
        KeyListError::DuplicateKeyId => "error_duplicate_key_id",
        KeyListError::MalformedKey => "error_malformed_key",
        // `KeyListError` is non-exhaustive: a new case must be named here to be recorded.
        other => panic!("{other:?} has no name in signed_tokens.json yet"),
    }
}

/// Builds the gate's key list from one `trusted_lists` entry.
fn trusted_keys(entries: &[JsonValue], context: &str) -> Result<TrustedKeys, KeyListError> {
    let decoded: Vec<(String, Vec<u8>)> = entries
        .iter()
        .map(|entry| {
            let entry = object_of(entry);
            let id = required_str(entry, "id").to_owned();
            let key = decode_hex(required_str(entry, "public_key_hex"), context)
                .unwrap_or_else(|message| panic!("{message}"));
            (id, key)
        })
        .collect();
    let borrowed: Vec<(KeyId<'_>, &[u8])> = decoded
        .iter()
        .map(|(id, key)| (KeyId::new(id.as_bytes()).expect("a valid key id"), &key[..]))
        .collect();
    TrustedKeys::new(&borrowed)
}

fn request_bytes(request: &Object, key: &str) -> Vec<u8> {
    required_str(request, key).as_bytes().to_vec()
}

#[test]
fn signed_token_vectors_pass() {
    let value: JsonValue = SIGNED_TOKENS_JSON
        .parse()
        .expect("testdata/vectors/signed_tokens.json must be valid JSON");
    let root = object_of(&value);
    let format = required_number(root, "format");
    assert_eq!(
        format as f64, SIGNED_KNOWN_FORMAT,
        "testdata/vectors/signed_tokens.json has \"format\": {format}, but this reader only \
         knows format {SIGNED_KNOWN_FORMAT}; update crates/gate/tests/vectors.rs first"
    );

    // Every key the file lists is for tests only (SIG-15), and says so in its id.
    let keys = required_array(root, "keys");
    assert!(!keys.is_empty(), "expected at least one test key");
    for key in keys {
        let id = required_str(object_of(key), "id");
        assert!(
            id.starts_with("test-only-"),
            "key id {id:?} is not test-only"
        );
    }
    let lists = object_of(
        root.get("trusted_lists")
            .expect("a \"trusted_lists\" object"),
    );

    let cases = required_array(root, "cases");
    assert!(cases.len() > 20, "expected the signed-token cases");
    let mut failures = Vec::new();
    let mut outside_contract = 0usize;
    for case in cases {
        let case = object_of(case);
        let name = required_str(case, "name");
        let expected = required_str(case, "expected");
        if matches!(case.get("outside_contract"), Some(JsonValue::Boolean(true))) {
            outside_contract += 1;
        }
        let token: Vec<u8> = match (case.get("token"), case.get("token_repeat")) {
            (Some(token), None) => token
                .get::<String>()
                .unwrap_or_else(|| panic!("case {name:?}: \"token\" must be a string"))
                .as_bytes()
                .to_vec(),
            (None, Some(_)) => vec![b'a'; required_number(case, "token_repeat") as usize],
            _ => panic!("case {name:?}: set exactly one of \"token\" and \"token_repeat\""),
        };
        let list = required_array(lists, required_str(case, "trusted"));
        let request = object_of(case.get("request").expect("a \"request\" object"));
        let mcp = request.get("mcp").map(|mcp| {
            let mcp = object_of(mcp);
            (request_bytes(mcp, "method"), request_bytes(mcp, "name"))
        });
        let method = request_bytes(request, "method");
        let scheme = request_bytes(request, "scheme");
        let authority = request_bytes(request, "authority");
        let path = request_bytes(request, "path");
        let facts = RequestFacts {
            method: &method,
            scheme: &scheme,
            authority: &authority,
            path: &path,
            mcp: mcp.as_ref().map(|(method, name)| McpFacts { method, name }),
        };

        let actual = match trusted_keys(list, &format!("case {name:?}")) {
            Err(error) => key_list_error_name(error),
            Ok(keys) => match present(&token, &keys, required_number(case, "now")) {
                Err(denial) => denial.name(),
                Ok(presented) => match check(presented.caveats(), &facts) {
                    Ok(_) => "allowed",
                    Err(denial) => denial.name(),
                },
            },
        };
        if actual != expected {
            failures.push(format!("case {name:?}: expected {expected}, got {actual}"));
        }
    }
    assert!(outside_contract > 0, "expected the outside_contract cases");
    assert!(
        failures.is_empty(),
        "{} of the signed-token cases failed:\n{}",
        failures.len(),
        failures.join("\n")
    );
}
