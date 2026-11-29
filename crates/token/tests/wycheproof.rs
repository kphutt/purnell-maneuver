//! Wycheproof's Ed25519 vectors, run against the chosen signature library.
//!
//! `testdata/wycheproof/ed25519_test.json` is vendored, unchanged, from C2SP/wycheproof (see
//! `testdata/wycheproof/README.md` for the commit and the license). Every vector goes through
//! `ed25519_compact::PublicKey::from_slice` and `verify`, and an answer that differs from the
//! one expected here fails the test and names the vector's `tcId`.
//!
//! - The 117 vectors Wycheproof marks `valid` must verify.
//! - The 64 marked `invalid` must be rejected, either at `from_slice` or at `verify`.
//! - The 29 marked `acceptable` have small-order or mixed-order public keys. SIG-7 in
//!   `docs/design/token-signing.md` puts those keys outside the contract, so each one keeps the
//!   result this library gives (`ACCEPTABLE`), flagged `outside_contract`. The flag lives here
//!   and not in the vendored file, which is never edited.

// A test binary: panicking is how a test fails.
#![allow(
    clippy::panic,
    clippy::indexing_slicing,
    clippy::unwrap_used,
    clippy::expect_used,
    clippy::arithmetic_side_effects
)]

use ed25519_compact::{PublicKey, Signature};
use std::collections::HashMap;
use tinyjson::JsonValue;

const FILE: &str = include_str!("../../../testdata/wycheproof/ed25519_test.json");

/// One acceptable vector: its `tcId`, whether the library verifies it, and the flag that
/// says SIG-7 puts it outside the contract.
struct Acceptable {
    tc_id: u32,
    verifies: bool,
    outside_contract: bool,
}

const fn acc(tc_id: u32, verifies: bool) -> Acceptable {
    Acceptable {
        tc_id,
        verifies,
        outside_contract: true,
    }
}

/// The only two reasons Wycheproof marks an Ed25519 vector `acceptable` that SIG-7 puts outside
/// the contract. An acceptable vector with any other flag has not been reviewed.
const OUTSIDE_CONTRACT_FLAGS: [&str; 2] = ["SmallOrderPublicKey", "MixedOrderPublicKey"];

/// The recorded result for every `acceptable` vector. 152 is the identity key and 153 to 159
/// are the seven other small-order points: 8 keys, all rejected. 160 to 180 add a torsion
/// point to a prime-order key (mixed order): 21 keys, all verify.
const ACCEPTABLE: [Acceptable; 29] = [
    acc(152, false),
    acc(153, false),
    acc(154, false),
    acc(155, false),
    acc(156, false),
    acc(157, false),
    acc(158, false),
    acc(159, false),
    acc(160, true),
    acc(161, true),
    acc(162, true),
    acc(163, true),
    acc(164, true),
    acc(165, true),
    acc(166, true),
    acc(167, true),
    acc(168, true),
    acc(169, true),
    acc(170, true),
    acc(171, true),
    acc(172, true),
    acc(173, true),
    acc(174, true),
    acc(175, true),
    acc(176, true),
    acc(177, true),
    acc(178, true),
    acc(179, true),
    acc(180, true),
];

type Obj = HashMap<String, JsonValue>;

fn obj(v: &JsonValue) -> &Obj {
    v.get::<Obj>().expect("expected a JSON object")
}

fn text<'a>(o: &'a Obj, key: &str) -> &'a str {
    o.get(key)
        .and_then(JsonValue::get::<String>)
        .unwrap_or_else(|| panic!("missing string field {key}"))
}

fn unhex(s: &str) -> Vec<u8> {
    assert!(s.len().is_multiple_of(2), "odd-length hex");
    (0..s.len() / 2)
        .map(|i| u8::from_str_radix(&s[2 * i..2 * i + 2], 16).expect("hex digit"))
        .collect()
}

/// True when the library accepts this key, message and signature.
fn verifies(pk: &[u8], msg: &[u8], sig: &[u8]) -> bool {
    let Ok(pk) = PublicKey::from_slice(pk) else {
        return false;
    };
    let Ok(sig) = Signature::from_slice(sig) else {
        return false;
    };
    pk.verify(msg, &sig).is_ok()
}

#[test]
fn every_wycheproof_ed25519_vector_gives_its_recorded_result() {
    let root: JsonValue = FILE.parse().expect("vendored file is JSON");
    let root = obj(&root);
    let groups = root["testGroups"]
        .get::<Vec<JsonValue>>()
        .expect("testGroups");

    let (mut total, mut valid, mut invalid, mut acceptable) = (0, 0, 0, 0);
    let (mut acc_rejected, mut acc_verified) = (0, 0);
    let mut failures: Vec<String> = Vec::new();

    for group in groups {
        let group = obj(group);
        let key = obj(&group["publicKey"]);
        let pk = unhex(text(key, "pk"));
        for t in group["tests"].get::<Vec<JsonValue>>().expect("tests") {
            let t = obj(t);
            let tc_id = *t["tcId"].get::<f64>().expect("tcId") as u32;
            let got = verifies(&pk, &unhex(text(t, "msg")), &unhex(text(t, "sig")));
            total += 1;
            let want = match text(t, "result") {
                "valid" => {
                    valid += 1;
                    true
                }
                "invalid" => {
                    invalid += 1;
                    false
                }
                "acceptable" => {
                    acceptable += 1;
                    let rec = ACCEPTABLE
                        .iter()
                        .find(|a| a.tc_id == tc_id)
                        .unwrap_or_else(|| panic!("tcId {tc_id}: acceptable but not recorded"));
                    assert!(rec.outside_contract, "tcId {tc_id}: not flagged");
                    let flags = t["flags"].get::<Vec<JsonValue>>().expect("flags");
                    assert!(
                        flags.iter().any(|f| {
                            f.get::<String>()
                                .is_some_and(|f| OUTSIDE_CONTRACT_FLAGS.contains(&f.as_str()))
                        }),
                        "tcId {tc_id}: acceptable, but its flags name neither a small-order nor a mixed-order key"
                    );
                    if rec.verifies {
                        acc_verified += 1;
                    } else {
                        acc_rejected += 1;
                    }
                    rec.verifies
                }
                other => panic!("tcId {tc_id}: unknown result {other}"),
            };
            if got != want {
                failures.push(format!(
                    "tcId {tc_id} ({}): expected verify={want}, got verify={got}",
                    text(t, "comment")
                ));
            }
        }
    }

    assert!(
        failures.is_empty(),
        "vector mismatches:\n{}",
        failures.join("\n")
    );
    assert_eq!(total, 210, "total vectors");
    assert_eq!(valid, 117, "valid vectors");
    assert_eq!(invalid, 64, "invalid vectors");
    assert_eq!(acceptable, 29, "acceptable vectors");
    assert_eq!(acc_rejected, 8, "acceptable vectors rejected");
    assert_eq!(acc_verified, 21, "acceptable vectors that verify");
}
