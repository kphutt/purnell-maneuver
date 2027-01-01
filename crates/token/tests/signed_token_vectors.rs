//! Makes `testdata/vectors/signed_tokens.json`, the shared signed-token vectors (DS-10 in
//! `docs/design/token-signing.md`), and fails if the committed file is not exactly what
//! this test makes.
//!
//! Every good token is written by the library itself (`learn`, then `encode_signed`) with a
//! test-only key whose seed is published in the file. ML-DSA-65 signing here is deterministic,
//! so each token is exact, and a reader in another language can check the signature bytes with
//! any FIPS 204 library. Every bad case differs from a good case in exactly one thing: its
//! token (edited in a single way), its `now`, or its trusted list, so that one difference is
//! the only thing that can be the reason it is denied. The exceptions are the tokens signed
//! with no label, the old one or another key, which are made straight through `ml_dsa`, the
//! token over the size limit, which is only letters, and the `v3` token, which is kept from
//! the last build that signed with Ed25519.
//!
//! The expected answers are written here by hand, not read back from the library, so a change
//! in what the library answers shows up as a failing `gate` test (`vectors.rs` reads the
//! file) and not as a quietly rewritten file.
//!
//! To rewrite the file after changing a case, run
//! `UPDATE_SIGNED_TOKEN_VECTORS=1 cargo test -p token --test signed_token_vectors`
//! and review the diff. That run fails on purpose, since it compared nothing: run the test
//! again without the variable. Only the value `1` rewrites, and any other run only compares.

// A test binary: panicking is how a test fails.
#![allow(
    clippy::panic,
    clippy::indexing_slicing,
    clippy::unwrap_used,
    clippy::expect_used,
    clippy::arithmetic_side_effects
)]

#[path = "support/tokens.rs"]
mod tokens;

use token::{
    canonicalize, encode_signed, learn, KeyId, McpFacts, RequestFacts, RunId, SigningKey, Target,
    PUBLIC_KEY_BYTES,
};
use tokens::{base64url, Signer, LABEL};

const FILE: &str = include_str!("../../../testdata/vectors/signed_tokens.json");
const FILE_PATH: &str = concat!(
    env!("CARGO_MANIFEST_DIR"),
    "/../../testdata/vectors/signed_tokens.json"
);

/// Two published seeds: the secret keys of RFC 8032 section 7.1, tests 1 and 2.
const SEED_A: &str = "9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60";
const SEED_B: &str = "4ccd089b28ff96da9db6c346ec114e0f5b8a319f35aba624da8cf6ed4fb8a6fb";

/// A `v3` token the last build with Ed25519 sealed, and its signature, valid then.
const V3_SIGNED_PART: &str =
    "v3;test-only-signed-a;4102444800;run-1;http GET https api.example.com /orders";
const V3_SIGNATURE: &str = concat!(
    "1d00e2555e2052f4956c674a5fa8e2381a36d8f8c5b2e2cda9325066f6f2f4f4",
    "fcd6cd82ad17d5a32233ac87854da81a7930d53e3bcfb56815196f6f23e0eb0f"
);

/// The characters a signature takes: 3,309 bytes as unpadded base64url.
const SIGNATURE_CHARS: usize = 4412;

const ID_A: &str = "test-only-signed-a";
/// The same key as `ID_A`, listed under a second id.
const ID_A2: &str = "test-only-signed-a2";
const ID_B: &str = "test-only-signed-b";

const EXPIRES: u64 = 4_102_444_800;
const NOW: u64 = 1_798_761_600;

fn unhex(text: &str) -> Vec<u8> {
    (0..text.len() / 2)
        .map(|at| u8::from_str_radix(&text[2 * at..2 * at + 2], 16).unwrap())
        .collect()
}

fn hex(bytes: &[u8]) -> String {
    bytes.iter().map(|byte| format!("{byte:02x}")).collect()
}

fn http_target(path: &str) -> Target {
    canonicalize(&RequestFacts {
        method: b"GET",
        scheme: b"https",
        authority: b"api.example.com",
        path: path.as_bytes(),
        mcp: None,
    })
    .unwrap()
}

fn mcp_target(name: &str) -> Target {
    canonicalize(&RequestFacts {
        method: b"POST",
        scheme: b"https",
        authority: b"mcp.example.com",
        path: b"/mcp",
        mcp: Some(McpFacts {
            method: b"tools/call",
            name: name.as_bytes(),
        }),
    })
    .unwrap()
}

fn seal(seed: &str, id: &str, expires: u64, targets: &[Target]) -> String {
    let key = SigningKey::from_seed(KeyId::new(id.as_bytes()).unwrap(), &unhex(seed)).unwrap();
    encode_signed(
        &key,
        expires,
        RunId::new(b"run-1").unwrap(),
        &learn(targets),
    )
    .unwrap()
}

/// The token without its signature (ending in the last `;`), and the signature's characters.
fn split_signature(token: &str) -> (&str, &str) {
    token.split_at(token.len() - SIGNATURE_CHARS)
}

/// Swaps the character at `index` of the signature for another of the alphabet.
fn change_signature_character(token: &str, index: usize) -> String {
    let (head, signature) = split_signature(token);
    let other = if &signature[index..=index] == "A" {
        "B"
    } else {
        "A"
    };
    format!(
        "{head}{}{other}{}",
        &signature[..index],
        &signature[index + 1..]
    )
}

/// A trusted key with these 32 bytes first and zeros in the 1,920 after them.
fn blank_key(first: u8) -> String {
    format!(
        "{}{}",
        hex(&[first; 32]),
        "00".repeat(PUBLIC_KEY_BYTES - 32)
    )
}

fn json_string(text: &str) -> String {
    assert!(
        text.bytes()
            .all(|byte| (0x20..0x7f).contains(&byte) && byte != b'"' && byte != b'\\'),
        "{text:?} needs escaping; keep vector text plain"
    );
    format!("\"{text}\"")
}

struct Case {
    name: &'static str,
    note: &'static str,
    trusted: &'static str,
    now: u64,
    token: Token,
    request: &'static str,
    expected: &'static str,
}

enum Token {
    Exact(String),
    /// This many copies of the letter `a`, so a token over the size limit is not kilobytes
    /// of JSON.
    Repeat(usize),
}

/// The requests the cases ask about, by name.
fn request_json(name: &str) -> &'static str {
    match name {
        "orders" => {
            r#"{"method": "GET", "scheme": "https", "authority": "api.example.com", "path": "/orders"}"#
        }
        "other" => {
            r#"{"method": "GET", "scheme": "https", "authority": "api.example.com", "path": "/other"}"#
        }
        "mcp_get_document" => {
            r#"{"method": "POST", "scheme": "https", "authority": "mcp.example.com", "path": "/mcp", "mcp": {"method": "tools/call", "name": "get_document"}}"#
        }
        other => panic!("no request named {other}"),
    }
}

/// A case that asks about `/orders` at `NOW`, the common shape; the few that differ
/// override a field.
fn case(
    name: &'static str,
    note: &'static str,
    trusted: &'static str,
    token: String,
    expected: &'static str,
) -> Case {
    Case {
        name,
        note,
        trusted,
        now: NOW,
        token: Token::Exact(token),
        request: "orders",
        expected,
    }
}

// One push per case keeps each case next to the values only it uses.
#[allow(clippy::vec_init_then_push)]
fn cases() -> Vec<Case> {
    let orders = http_target("/orders");
    let both = [orders.clone(), mcp_target("get_document")];
    let good = seal(SEED_A, ID_A, EXPIRES, std::slice::from_ref(&orders));
    let both_kinds = seal(SEED_A, ID_A, EXPIRES, &both);
    let (good_head, good_signature) = split_signature(&good);
    let mut cases = Vec::new();

    // Good tokens: each is signed by a listed key and unexpired, so the answer comes from the
    // caveats.
    cases.push(case(
        "good_empty_set",
        "A valid token that lists nothing: the signature passes and no request is listed.",
        "a",
        seal(SEED_A, ID_A, EXPIRES, &[]),
        "not_listed",
    ));
    cases.push(case(
        "good_one_destination",
        "The exact token the library writes for one listed destination. Its signature is the deterministic ML-DSA-65 signature of the label and the signed part, so another library can recompute it.",
        "a",
        good.clone(),
        "allowed",
    ));
    cases.push(case(
        "good_both_kinds_asks_the_http_destination",
        "One set holding an http destination and an mcp destination. The http request is listed.",
        "a",
        both_kinds.clone(),
        "allowed",
    ));
    cases.push(Case {
        request: "mcp_get_document",
        ..case(
            "good_both_kinds_asks_the_mcp_destination",
            "The same token as above. The mcp request is listed too.",
            "a",
            both_kinds.clone(),
            "allowed",
        )
    });
    cases.push(Case {
        request: "other",
        ..case(
            "good_both_kinds_asks_an_unlisted_destination",
            "The same token as above, asked about a destination it does not list.",
            "a",
            both_kinds,
            "not_listed",
        )
    });
    cases.push(case(
        "good_key_listed_under_two_ids_first_id",
        "One key listed under two ids. A token naming the first id is allowed.",
        "a_twice",
        good.clone(),
        "allowed",
    ));
    cases.push(case(
        "good_key_listed_under_two_ids_second_id",
        "The same key, and a token that names its second id. The id is signed, so this is a different token with a different signature.",
        "a_twice",
        seal(SEED_A, ID_A2, EXPIRES, std::slice::from_ref(&orders)),
        "allowed",
    ));
    cases.push(case(
        "good_signed_by_the_second_listed_key",
        "A gate that lists two keys accepts a token from either.",
        "a_and_b",
        seal(SEED_B, ID_B, EXPIRES, std::slice::from_ref(&orders)),
        "allowed",
    ));
    cases.push(case(
        "good_now_equals_expires",
        "A token is valid through the second it names, so now equal to expires is allowed.",
        "a",
        seal(SEED_A, ID_A, NOW, std::slice::from_ref(&orders)),
        "allowed",
    ));

    // Bad cases: each is one of the good cases above with one thing changed (the token, `now`
    // or the trusted list), except the two the module docs name.
    cases.push(Case {
        now: NOW + 1,
        ..case(
            "bad_now_one_second_past_expires",
            "The token above, presented one second after the time it names.",
            "a",
            seal(SEED_A, ID_A, NOW, std::slice::from_ref(&orders)),
            "expired",
        )
    });
    cases.push(case(
        "bad_signature_first_character_edited",
        "The first character of the signature is another one of the alphabet.",
        "a",
        change_signature_character(&good, 0),
        "bad_signature",
    ));
    cases.push(case(
        "bad_signature_last_character_edited",
        "The last character of the signature is another one of the alphabet.",
        "a",
        change_signature_character(&good, SIGNATURE_CHARS - 1),
        "bad_signature",
    ));
    for (name, note, last) in [
        (
            "bad_signature_ends_in_padding",
            "The last character of the signature is '=', which unpadded base64url never writes.",
            '=',
        ),
        (
            "bad_signature_with_a_plus",
            "The last character of the signature is '+', from plain base64 and not base64url.",
            '+',
        ),
        (
            "bad_signature_with_a_slash",
            "The last character of the signature is '/', from plain base64 and not base64url.",
            '/',
        ),
    ] {
        cases.push(case(
            name,
            note,
            "a",
            format!("{}{last}", &good[..good.len() - 1]),
            "malformed_signature",
        ));
    }
    cases.push(case(
        "bad_signature_one_character_short",
        "The last character of the signature is gone.",
        "a",
        good[..good.len() - 1].to_string(),
        "malformed_signature",
    ));
    cases.push(case(
        "bad_extra_separator_before_the_signature",
        "A second ';' before the signature. It counts as part of what was signed, so the signature no longer passes.",
        "a",
        format!("{good_head};{good_signature}"),
        "bad_signature",
    ));
    cases.push(case(
        "bad_one_caveat_byte_edited",
        "The last byte of the destination changes from s to z, and the old signature stays.",
        "a",
        good.replacen("/orders", "/orderz", 1),
        "bad_signature",
    ));
    cases.push(case(
        "bad_one_byte_added_at_the_end",
        "One byte after the signature moves where the signature field is read from.",
        "a",
        format!("{good}x"),
        "malformed_signature",
    ));
    cases.push(case(
        "bad_key_id_swapped_for_the_other_id_of_the_same_key",
        "The key is listed under two ids and the signature covers the id, so swapping one id for the other breaks the signature.",
        "a_twice",
        good.replacen(ID_A, ID_A2, 1),
        "bad_signature",
    ));
    cases.push(case(
        "bad_signed_by_a_key_the_gate_does_not_list",
        "A valid token from key B, which this gate does not list.",
        "a",
        seal(SEED_B, ID_B, EXPIRES, std::slice::from_ref(&orders)),
        "unknown_key",
    ));
    let signer = Signer::new(&unhex(SEED_A));
    let good_part = good_head.strip_suffix(';').unwrap();
    assert_eq!(
        signer.token(LABEL, good_part),
        good,
        "the library signs the same bytes"
    );
    cases.push(case(
        "bad_other_keys_signature_under_the_first_id",
        "Key B's signature over the very bytes that name key A: the id picks the key, and this is not its signature.",
        "a_and_b",
        Signer::new(&unhex(SEED_B)).token(LABEL, good_part),
        "bad_signature",
    ));
    cases.push(case(
        "bad_signature_made_without_the_label",
        "The signature covers the signed part but not the label that starts every v4 signature, so it cannot be reused from another protocol.",
        "a",
        signer.token(b"", good_part),
        "bad_signature",
    ));
    cases.push(case(
        "bad_signature_made_with_the_v3_label",
        "The signature covers the label of the version before, 'purnell-maneuver token v3' and a zero byte.",
        "a",
        signer.token(b"purnell-maneuver token v3\x00", good_part),
        "bad_signature",
    ));
    let mut padded = unhex(V3_SIGNATURE);
    padded.resize(SIGNATURE_CHARS / 4 * 3, 0);
    cases.push(case(
        "bad_ed25519_signature_padded_to_the_length",
        "An Ed25519 signature with zero bytes after it, up to the length of an ML-DSA-65 one.",
        "a",
        format!("{good_head}{}", base64url(&padded)),
        "bad_signature",
    ));
    cases.push(case(
        "bad_retired_v3_token",
        "A v3 token, signed with Ed25519 by the build before this version and accepted by it. The version alone refuses it.",
        "a",
        format!("{V3_SIGNED_PART};{V3_SIGNATURE}"),
        "retired_version",
    ));
    cases.push(case(
        "bad_v4_token_renamed_to_v3",
        "The version changes from v4 to v3 and nothing else does.",
        "a",
        good.replacen("v4", "v3", 1),
        "retired_version",
    ));
    cases.push(Case {
        token: Token::Repeat(8001),
        ..case(
            "bad_token_one_byte_over_the_limit",
            "8,001 bytes of the letter a: over the 8,000 limit, so denied before anything is read.",
            "a",
            String::new(),
            "token_too_long",
        )
    });

    // Trusted keys the gate refuses when the list is built: with these, anyone could make a
    // signature that passes.
    for (name, note, trusted) in [
        (
            "bad_trusted_key_is_blank",
            "A trusted key of 1,952 zero bytes.",
            "blank_key",
        ),
        (
            "bad_trusted_key_is_blank_after_32_bytes",
            "A trusted key whose last 1,920 bytes are zero and whose first 32 are not.",
            "blank_after_32_bytes",
        ),
        (
            "bad_trusted_key_is_all_ff",
            "A trusted key of 1,952 bytes, every one 0xff.",
            "all_ff_key",
        ),
    ] {
        cases.push(case(
            name,
            note,
            trusted,
            good.clone(),
            "error_malformed_key",
        ));
    }
    cases
}

fn render() -> String {
    // `tests/mldsa_wycheproof.rs` and `tests/mldsa_acvp.rs` hold the signing library to
    // published answers.
    let public_a = hex(&Signer::new(&unhex(SEED_A)).public_key());
    let public_b = hex(&Signer::new(&unhex(SEED_B)).public_key());

    let mut out = String::new();
    out.push_str("{\n  \"format\": 1,\n");
    out.push_str(&format!(
        "  \"about\": {},\n",
        json_string(
            "Signed v4 tokens. Each case presents 'token' to a gate that trusts the keys in its 'trusted' list at time 'now', then checks 'request' against the caveats. 'expected' is 'allowed', the snake_case of a Denial, or, for a key list that cannot be built, 'error_' and the snake_case of the KeyListError. Every good token is exact: signing is deterministic ML-DSA-65 (FIPS 204) with an empty context string, written as unpadded base64url, so a reader can recompute each signature over a 26-byte label (the 25 characters 'purnell-maneuver token v4', then a zero byte), then the signed part (every byte before the last ';'). Every bad case differs from a good case in exactly one thing: the token (one edit to its signature, signed part or key id), 'now', or the trusted list. The exceptions are the tokens signed without the label or with the old one, which have new signatures over different bytes, the over-the-limit token, which is 'token_repeat' letters, and the retired v3 token, which an earlier build signed. 'token_repeat' stands for that many letter a. Every key here is for tests only, its seed is published, and its id starts with 'test-only-'. The denials that need no valid signature are in flow.json."
        )
    ));
    out.push_str("  \"keys\": [\n");
    let keys = [
        (
            ID_A,
            SEED_A,
            &public_a,
            "The seed is published: the secret key of RFC 8032 section 7.1 test 1.",
        ),
        (
            ID_A2,
            SEED_A,
            &public_a,
            "The same key as the one above, under a second id.",
        ),
        (
            ID_B,
            SEED_B,
            &public_b,
            "The seed is published: the secret key of RFC 8032 section 7.1 test 2.",
        ),
    ];
    let rendered: Vec<String> = keys
        .iter()
        .map(|(id, seed, public, note)| {
            assert!(id.starts_with("test-only-"));
            format!(
                "    {{\"id\": {}, \"seed_hex\": {}, \"public_key_hex\": {}, \"note\": {}}}",
                json_string(id),
                json_string(seed),
                json_string(public),
                json_string(note)
            )
        })
        .collect();
    out.push_str(&rendered.join(",\n"));
    out.push_str("\n  ],\n  \"trusted_lists\": {\n");
    let entry = |id: &str, public: &str| {
        format!(
            "{{\"id\": {}, \"public_key_hex\": {}}}",
            json_string(id),
            json_string(public)
        )
    };
    let lists = [
        ("a", vec![entry(ID_A, &public_a)]),
        (
            "a_twice",
            vec![entry(ID_A, &public_a), entry(ID_A2, &public_a)],
        ),
        (
            "a_and_b",
            vec![entry(ID_A, &public_a), entry(ID_B, &public_b)],
        ),
        ("blank_key", vec![entry(ID_A, &blank_key(0))]),
        ("blank_after_32_bytes", vec![entry(ID_A, &blank_key(0xff))]),
        (
            "all_ff_key",
            vec![entry(ID_A, &"ff".repeat(PUBLIC_KEY_BYTES))],
        ),
    ];
    let rendered: Vec<String> = lists
        .iter()
        .map(|(name, entries)| format!("    {}: [{}]", json_string(name), entries.join(", ")))
        .collect();
    out.push_str(&rendered.join(",\n"));
    out.push_str("\n  },\n  \"cases\": [\n");
    let rendered: Vec<String> = cases()
        .iter()
        .map(|case| {
            let token = match &case.token {
                Token::Exact(token) => format!("\"token\": {}", json_string(token)),
                Token::Repeat(len) => format!("\"token_repeat\": {len}"),
            };
            format!(
                "    {{\"name\": {}, \"note\": {}, \"trusted\": {}, \"now\": {}, {token}, \"request\": {}, \"expected\": {}}}",
                json_string(case.name),
                json_string(case.note),
                json_string(case.trusted),
                case.now,
                request_json(case.request),
                json_string(case.expected),
            )
        })
        .collect();
    out.push_str(&rendered.join(",\n"));
    out.push_str("\n  ]\n}\n");
    out
}

#[test]
fn the_committed_signed_token_vectors_are_the_ones_this_test_makes() {
    let made = render();
    if std::env::var_os("UPDATE_SIGNED_TOKEN_VECTORS").is_some_and(|value| value == "1") {
        std::fs::write(FILE_PATH, &made).unwrap();
        panic!(
            "signed_tokens.json was rewritten and not checked: rerun without \
             UPDATE_SIGNED_TOKEN_VECTORS"
        );
    }
    assert!(
        made == FILE,
        "testdata/vectors/signed_tokens.json is not what this test makes; run \
         UPDATE_SIGNED_TOKEN_VECTORS=1 cargo test -p token --test signed_token_vectors, then \
         review the diff"
    );
}
