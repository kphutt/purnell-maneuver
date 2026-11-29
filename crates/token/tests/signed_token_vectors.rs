//! Makes `testdata/vectors/signed_tokens.json`, the shared signed-token vectors (DS-10 in
//! `docs/design/token-signing.md`), and fails if the committed file is not exactly what
//! this test makes.
//!
//! Every good token is written by the library itself (`learn`, then `encode_signed`) with a
//! test-only key whose seed is published in the file. Ed25519 signing is deterministic
//! (RFC 8032), so each token is exact, and a reader in another language can check the
//! signature bytes with any RFC 8032 library. Every bad case differs from a good case in
//! exactly one thing: its token (edited in a single way), its `now`, or its trusted list, so
//! that one difference is the only thing that can be the reason it is denied. There are
//! two exceptions: the token signed without the label, which is made straight through
//! `ed25519_compact`, and the token over the size limit, which is only letters.
//!
//! The expected answers are written here by hand, not read back from the library, so a change
//! in what the library answers shows up as a failing `gate` test (`vectors.rs` reads the
//! file) and not as a quietly rewritten file.
//!
//! To rewrite the file after changing a case, run
//! `UPDATE_SIGNED_TOKEN_VECTORS=1 cargo test -p token --test signed_token_vectors`
//! and review the diff. Without the variable this test only compares.

// A test binary: panicking is how a test fails.
#![allow(
    clippy::panic,
    clippy::indexing_slicing,
    clippy::unwrap_used,
    clippy::expect_used,
    clippy::arithmetic_side_effects
)]

use ed25519_compact::{KeyPair, Seed};
use token::{
    canonicalize, encode_signed, learn, KeyId, McpFacts, RequestFacts, RunId, SigningKey, Target,
};

const FILE: &str = include_str!("../../../testdata/vectors/signed_tokens.json");
const FILE_PATH: &str = concat!(
    env!("CARGO_MANIFEST_DIR"),
    "/../../testdata/vectors/signed_tokens.json"
);

/// RFC 8032 section 7.1, test 1: this seed gives this public key and, for the empty
/// message, `RFC_TEST_1_SIGNATURE_OF_NOTHING`.
const SEED_A: &str = "9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60";
const PUBLIC_A: &str = "d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a";
const RFC_TEST_1_SIGNATURE_OF_NOTHING: &str = concat!(
    "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e06522490155",
    "5fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b"
);
/// RFC 8032 section 7.1, test 2.
const SEED_B: &str = "4ccd089b28ff96da9db6c346ec114e0f5b8a319f35aba624da8cf6ed4fb8a6fb";
const PUBLIC_B: &str = "3d4017c3e843895a92b70aa74d1b7ebc9c982ccf2ec4968cc0cd55f12af4660c";

const ID_A: &str = "test-only-signed-a";
/// The same key as `ID_A`, listed under a second id.
const ID_A2: &str = "test-only-signed-a2";
const ID_B: &str = "test-only-signed-b";

const EXPIRES: u64 = 4_102_444_800;
const NOW: u64 = 1_798_761_600;

/// The group order `L` of Ed25519, little endian.
const GROUP_ORDER: [u8; 32] = [
    0xed, 0xd3, 0xf5, 0x5c, 0x1a, 0x63, 0x12, 0x58, 0xd6, 0x9c, 0xf7, 0xa2, 0xde, 0xf9, 0xde, 0x14,
    0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0x10,
];

/// The identity point, and the point of order two: two of the eight small-order points.
const SMALL_ORDER_IDENTITY: &str =
    "0100000000000000000000000000000000000000000000000000000000000000";
const SMALL_ORDER_TWO: &str = "ecffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff7f";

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

/// The token without its signature (ending in the last `;`), and the 128 signature digits.
fn split_signature(token: &str) -> (&str, &str) {
    let at = token.len() - 128;
    (&token[..at], &token[at..])
}

/// Flips the lowest bit of signature byte `index`, and changes nothing else.
fn flip_signature_bit(token: &str, index: usize) -> String {
    let (head, signature) = split_signature(token);
    let mut bytes = unhex(signature);
    bytes[index] ^= 1;
    format!("{head}{}", hex(&bytes))
}

/// Replaces `S` (the last 32 signature bytes) with `S + L`: a second spelling of one
/// signature, which a strict verifier refuses.
fn add_group_order_to_s(token: &str) -> String {
    let (head, signature) = split_signature(token);
    let mut bytes = unhex(signature);
    let mut carry = 0u16;
    for (at, order) in GROUP_ORDER.iter().enumerate() {
        let sum = u16::from(bytes[32 + at]) + u16::from(*order) + carry;
        bytes[32 + at] = sum as u8;
        carry = sum >> 8;
    }
    assert_eq!(carry, 0, "S + L must still fit in 32 bytes");
    format!("{head}{}", hex(&bytes))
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
    outside_contract: bool,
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
        outside_contract: false,
    }
}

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
        "The exact token the library writes for one listed destination. Its signature is the RFC 8032 signature of the label and the signed part, so another library can recompute it.",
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
        "bad_signature_first_byte_edited",
        "One bit of the first signature byte (part of R) is flipped.",
        "a",
        flip_signature_bit(&good, 0),
        "bad_signature",
    ));
    cases.push(case(
        "bad_signature_last_byte_edited",
        "One bit of the last signature byte (part of S) is flipped.",
        "a",
        flip_signature_bit(&good, 63),
        "bad_signature",
    ));
    cases.push(case(
        "bad_signature_in_uppercase",
        "The right signature spelled in uppercase hex: a second spelling of the encoding, refused before any signature work.",
        "a",
        format!("{good_head}{}", good_signature.to_ascii_uppercase()),
        "malformed_signature",
    ));
    cases.push(case(
        "bad_signature_s_plus_group_order",
        "S is replaced by S plus the group order L. The same point equation holds, so a loose verifier accepts it; this one refuses a second spelling of a valid signature.",
        "a",
        add_group_order_to_s(&good),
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
        "bad_other_keys_signature_under_the_first_id",
        "A valid signature by key B, under key A's id: the id picks the key, and this is not its signature.",
        "a_and_b",
        seal(SEED_B, ID_B, EXPIRES, std::slice::from_ref(&orders)).replacen(ID_B, ID_A, 1),
        "bad_signature",
    ));
    cases.push(case(
        "bad_signed_by_a_key_the_gate_does_not_list",
        "A valid token from key B, which this gate does not list.",
        "a",
        seal(SEED_B, ID_B, EXPIRES, std::slice::from_ref(&orders)),
        "unknown_key",
    ));
    let pair = KeyPair::from_seed(Seed::from_slice(&unhex(SEED_A)).unwrap());
    let unlabelled = pair.sk.sign(good_head.as_bytes(), None);
    cases.push(case(
        "bad_signature_made_without_the_label",
        "The signature covers the signed part but not the label that starts every v3 signature, so it cannot be reused from another protocol.",
        "a",
        format!("{good_head}{}", hex(&unlabelled[..])),
        "bad_signature",
    ));
    cases.push(Case {
        token: Token::Repeat(8193),
        ..case(
            "bad_token_one_byte_over_the_limit",
            "8,193 bytes of the letter a: over the 8,192 limit, so denied before anything is read.",
            "a",
            String::new(),
            "token_too_long",
        )
    });

    // Keys outside the contract (SIG-7). The observed result is kept; a binding may skip these
    // or report them without failing.
    for (name, note, trusted) in [
        (
            "outside_contract_small_order_key_identity",
            "The identity point as a trusted key. SIG-7 puts small-order keys outside the contract. This library refuses them when the key list is built.",
            "small_order_identity",
        ),
        (
            "outside_contract_small_order_key_order_two",
            "A point of order 2 as a trusted key; refused when the key list is built.",
            "small_order_two",
        ),
    ] {
        cases.push(Case {
            outside_contract: true,
            ..case(name, note, trusted, good.clone(), "error_malformed_key")
        });
    }
    cases
}

fn render() -> String {
    // The signing library has to agree with RFC 8032 before any file is written from it.
    let pair = KeyPair::from_seed(Seed::from_slice(&unhex(SEED_A)).unwrap());
    assert_eq!(hex(&pair.pk[..]), PUBLIC_A, "RFC 8032 test 1 public key");
    assert_eq!(
        hex(&pair.sk.sign(b"", None)[..]),
        RFC_TEST_1_SIGNATURE_OF_NOTHING,
        "RFC 8032 test 1 signature"
    );
    let pair_b = KeyPair::from_seed(Seed::from_slice(&unhex(SEED_B)).unwrap());
    assert_eq!(hex(&pair_b.pk[..]), PUBLIC_B, "RFC 8032 test 2 public key");

    let mut out = String::new();
    out.push_str("{\n  \"format\": 1,\n");
    out.push_str(&format!(
        "  \"about\": {},\n",
        json_string(
            "Signed v3 tokens. Each case presents 'token' to a gate that trusts the keys in its 'trusted' list at time 'now', then checks 'request' against the caveats. 'expected' is 'allowed', the snake_case of a Denial, or, for a key list that cannot be built, 'error_' and the snake_case of the KeyListError. Every good token is exact: signing is deterministic Ed25519 (RFC 8032), so a reader can recompute each signature over the 26-byte label 'purnell-maneuver token v3' plus a zero byte, then the signed part (every byte before the last ';'). Every bad case differs from a good case in exactly one thing: the token (one edit to its signature, signed part or key id), 'now', or the trusted list. There are two exceptions: the token signed without the label, which has a new signature over different bytes, and the over-the-limit token, which is 'token_repeat' letters and no edit of any token. 'token_repeat' stands for that many letter a. Every key here is for tests only, its seed is published, and its id starts with 'test-only-'. A case with 'outside_contract' true uses a key SIG-7 puts outside the contract: it keeps the result this library gives, and a binding may skip or report it without failing. The denials that need no valid signature are in flow.json."
        )
    ));
    out.push_str("  \"keys\": [\n");
    let keys = [
        (
            ID_A,
            SEED_A,
            PUBLIC_A,
            "RFC 8032 section 7.1 test 1. The seed is published.",
        ),
        (
            ID_A2,
            SEED_A,
            PUBLIC_A,
            "The same key as the one above, under a second id.",
        ),
        (
            ID_B,
            SEED_B,
            PUBLIC_B,
            "RFC 8032 section 7.1 test 2. The seed is published.",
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
        ("a", vec![entry(ID_A, PUBLIC_A)]),
        (
            "a_twice",
            vec![entry(ID_A, PUBLIC_A), entry(ID_A2, PUBLIC_A)],
        ),
        (
            "a_and_b",
            vec![entry(ID_A, PUBLIC_A), entry(ID_B, PUBLIC_B)],
        ),
        (
            "small_order_identity",
            vec![entry(ID_A, SMALL_ORDER_IDENTITY)],
        ),
        ("small_order_two", vec![entry(ID_A, SMALL_ORDER_TWO)]),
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
            let flag = if case.outside_contract {
                ", \"outside_contract\": true"
            } else {
                ""
            };
            format!(
                "    {{\"name\": {}, \"note\": {}, \"trusted\": {}, \"now\": {}, {token}, \"request\": {}, \"expected\": {}{flag}}}",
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
    if std::env::var_os("UPDATE_SIGNED_TOKEN_VECTORS").is_some() {
        std::fs::write(FILE_PATH, &made).unwrap();
        return;
    }
    assert!(
        made == FILE,
        "testdata/vectors/signed_tokens.json is not what this test makes; run \
         UPDATE_SIGNED_TOKEN_VECTORS=1 cargo test -p token --test signed_token_vectors, then \
         review the diff"
    );
}
