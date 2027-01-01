//! The principal's rules, one test or more each (backlog row PM-77).

// A test binary: panicking is how a test fails.
#![allow(
    clippy::panic,
    clippy::indexing_slicing,
    clippy::unwrap_used,
    clippy::expect_used,
    clippy::arithmetic_side_effects
)]

use std::collections::{BTreeSet, HashMap};
use std::fs;
use std::io::Cursor;
use std::path::{Path, PathBuf};

use gate::{check, present, Denial, RequestFacts, TrustedKeys};
use principal::{
    is_run_id, parse_args, parse_public_key, parse_slip, parse_task, public_key_text, random_from,
    read_input, run_id_from_bytes, seal_slip, signing_key, start_run, trusted_keys, Call, Error,
    Inputs, KEY_ID, MAX_INPUT_BYTES, PUBLIC_KEY_BYTES,
};
use seal::SigningKey;
use tinyjson::JsonValue;

const NOW: u64 = 1_798_761_600;
const EXPIRES: u64 = NOW + 3_600;
const RANDOM: [u8; 16] = [
    0x4b, 0xf9, 0x2f, 0x35, 0x77, 0xb3, 0x4d, 0xa6, 0xa3, 0xce, 0x92, 0x9d, 0x0e, 0x0e, 0x47, 0x36,
];
const RANDOM_HEX: &str = "4bf92f3577b34da6a3ce929d0e0e4736";
/// The random bytes a run's signing key is made from, in these tests.
const SEED: [u8; 32] = [7; 32];
const TASK: &str = "What's the shipping status of order 4471?";

/// The pilot's shape: two routes through the gate.
const SLIP: &str = r#"{"allow": [
  {"method": "GET", "scheme": "http", "authority": "127.0.0.1:8401", "path": "/orders/4471"},
  {"method": "GET", "scheme": "http", "authority": "127.0.0.1:8401", "path": "/shipments/4471"}
]}
"#;

/// A fresh, empty folder for one test.
fn scratch(name: &str) -> PathBuf {
    let dir = std::env::temp_dir().join(format!("principal-{}-{name}", std::process::id()));
    let _ = fs::remove_dir_all(&dir);
    fs::create_dir_all(&dir).unwrap();
    dir
}

fn call(method: &str, scheme: &str, authority: &str, path: &str) -> Call {
    Call {
        method: method.into(),
        scheme: scheme.into(),
        authority: authority.into(),
        path: path.into(),
    }
}

fn slip_calls() -> Vec<Call> {
    parse_slip(SLIP.as_bytes()).unwrap()
}

fn inputs(runs: &Path) -> Inputs {
    Inputs {
        runs: runs.to_path_buf(),
        task: TASK.to_string(),
        calls: slip_calls(),
        expires: EXPIRES,
        random_from_stdin: false,
    }
}

fn read_json(path: &Path) -> HashMap<String, JsonValue> {
    let text = fs::read_to_string(path).unwrap();
    let value: JsonValue = text.parse().unwrap();
    let object: &HashMap<String, JsonValue> = value.get().unwrap();
    object.clone()
}

fn string(value: &JsonValue) -> String {
    let s: &String = value.get().unwrap();
    s.clone()
}

fn files_in(folder: &Path) -> BTreeSet<String> {
    fs::read_dir(folder)
        .unwrap()
        .map(|e| e.unwrap().file_name().into_string().unwrap())
        .collect()
}

/// The random source of one run: the run id's bytes, then the key's.
fn random(id: [u8; 16], seed: [u8; 32]) -> Cursor<Vec<u8>> {
    Cursor::new([&id[..], &seed[..]].concat())
}

fn key() -> SigningKey<'static> {
    signing_key(&SEED).unwrap()
}

/// The keys a gate for a run signed with [`key`] trusts.
fn keys() -> TrustedKeys {
    trusted_keys(&key().public_key()).unwrap()
}

/// `check` on one request, with the token presented by the run's public key.
fn verdict(token: &str, c: &Call) -> Result<(), Denial> {
    let presented = present(token.as_bytes(), &keys(), NOW)?;
    check(
        presented.caveats(),
        &RequestFacts {
            method: c.method.as_bytes(),
            scheme: c.scheme.as_bytes(),
            authority: c.authority.as_bytes(),
            path: c.path.as_bytes(),
            mcp: None,
        },
    )
    .map(|_| ())
}

// --- Done when: one command writes a run folder with the task, the slip and the token ---

#[test]
fn one_command_writes_a_run_folder_with_the_task_the_slip_and_the_token() {
    let runs = scratch("writes");
    fs::write(runs.join("task.txt"), format!("{TASK}\n")).unwrap();
    fs::write(runs.join("slip.json"), SLIP).unwrap();
    let args: Vec<String> = [
        "--task",
        runs.join("task.txt").to_str().unwrap(),
        "--slip",
        runs.join("slip.json").to_str().unwrap(),
        "--expires",
        &EXPIRES.to_string(),
        "--out",
        runs.to_str().unwrap(),
    ]
    .iter()
    .map(|s| s.to_string())
    .collect();
    let started = start_run(&parse_args(&args).unwrap(), &mut random(RANDOM, SEED), NOW).unwrap();
    assert_eq!(started.public_key, key().public_key());
    let run_id = started.run_id;
    assert_eq!(run_id, RANDOM_HEX);

    let folder = runs.join(&run_id);
    assert_eq!(
        files_in(&folder),
        ["permission-slip.json", "task.json", "token.json"]
            .iter()
            .map(|s| s.to_string())
            .collect()
    );

    let task = read_json(&folder.join("task.json"));
    assert_eq!(task.len(), 2);
    assert_eq!(string(&task["run_id"]), run_id);
    assert_eq!(string(&task["task"]), TASK);

    let slip = read_json(&folder.join("permission-slip.json"));
    assert_eq!(slip.len(), 2);
    assert_eq!(string(&slip["run_id"]), run_id);
    let allow: &Vec<JsonValue> = slip["allow"].get().unwrap();
    let written: Vec<Call> = allow
        .iter()
        .map(|entry| {
            let o: &HashMap<String, JsonValue> = entry.get().unwrap();
            assert_eq!(o.len(), 4);
            call(
                &string(&o["method"]),
                &string(&o["scheme"]),
                &string(&o["authority"]),
                &string(&o["path"]),
            )
        })
        .collect();
    assert_eq!(written, slip_calls());

    let token = read_json(&folder.join("token.json"));
    assert_eq!(token.len(), 2);
    assert_eq!(string(&token["run_id"]), run_id);
    let token = string(&token["token"]);
    let presented = present(token.as_bytes(), &keys(), NOW).unwrap();
    assert_eq!(presented.run().as_str(), run_id);
    fs::remove_dir_all(&runs).unwrap();
}

// --- Done when: read with `present` and the run's public key, the token names that run id ---

#[test]
fn the_token_names_the_run_id_the_folder_is_named_by_and_is_signed_by_the_runs_key() {
    let runs = scratch("names");
    let run_id = start_run(&inputs(&runs), &mut random(RANDOM, SEED), NOW)
        .unwrap()
        .run_id;
    let token = string(&read_json(&runs.join(&run_id).join("token.json"))["token"]);
    let presented = present(token.as_bytes(), &keys(), NOW).unwrap();
    assert_eq!(presented.run().as_str(), run_id);
    assert_eq!(presented.key_id().as_str(), KEY_ID);
    assert!(KEY_ID.starts_with("test-only-"));
    assert_eq!(presented.expires_at(), EXPIRES);
    fs::remove_dir_all(&runs).unwrap();
}

#[test]
fn a_gate_that_does_not_trust_the_principal_key_refuses_the_token() {
    let token = seal_slip(&key(), &slip_calls(), RANDOM_HEX, EXPIRES, NOW).unwrap();
    let other = seal::SigningKey::from_seed(seal::KeyId::new(KEY_ID.as_bytes()).unwrap(), &[9; 32])
        .unwrap();
    let wrong = gate::TrustedKeys::new(&[(other.id(), &other.public_key()[..])]).unwrap();
    assert_eq!(
        present(token.as_bytes(), &wrong, NOW).map(|_| ()),
        Err(Denial::BadSignature)
    );
}

// --- Done when: the run id is 32 lowercase hex digits and not all zero ---

#[test]
fn the_run_id_is_the_random_bytes_as_32_lowercase_hex_digits() {
    assert_eq!(run_id_from_bytes(&RANDOM).unwrap(), RANDOM_HEX);
    assert_eq!(
        run_id_from_bytes(&[0xff; 16]).unwrap(),
        "ffffffffffffffffffffffffffffffff"
    );
    let mut one = [0u8; 16];
    one[15] = 1;
    assert_eq!(
        run_id_from_bytes(&one).unwrap(),
        "00000000000000000000000000000001"
    );
}

#[test]
fn an_all_zero_run_id_is_refused_and_writes_no_folder() {
    assert!(matches!(
        run_id_from_bytes(&[0; 16]),
        Err(Error::Refused(_))
    ));
    let runs = scratch("zero");
    let result = start_run(&inputs(&runs), &mut random([0; 16], SEED), NOW);
    assert!(matches!(result, Err(Error::Refused(_))), "{result:?}");
    assert!(files_in(&runs).is_empty());
    fs::remove_dir_all(&runs).unwrap();
}

#[test]
fn a_random_source_that_runs_dry_is_refused_and_writes_no_folder() {
    let runs = scratch("dry");
    for length in [15, 16, 47] {
        let result = start_run(&inputs(&runs), &mut Cursor::new(vec![7u8; length]), NOW);
        assert!(matches!(result, Err(Error::Refused(_))), "{result:?}");
        assert!(files_in(&runs).is_empty());
    }
    fs::remove_dir_all(&runs).unwrap();
}

#[test]
fn the_run_id_check_takes_only_32_lowercase_hex_digits_not_all_zero() {
    assert!(is_run_id(RANDOM_HEX));
    assert!(is_run_id("0123456789abcdef0123456789abcdef"));
    for bad in [
        "00000000000000000000000000000000",
        "4BF92F3577B34DA6A3CE929D0E0E4736",
        "4bf92f3577b34da6a3ce929d0e0e473",
        "4bf92f3577b34da6a3ce929d0e0e47360",
        "4bf92f3577b34da6a3ce929d0e0e473g",
        "4bf92f3577b34da6a3ce929d0e0e473-",
        "run-1",
        "",
    ] {
        assert!(!is_run_id(bad), "{bad}");
    }
}

#[test]
fn sealing_checks_the_run_id_before_it_seals() {
    for bad in [
        "00000000000000000000000000000000",
        "run-1",
        "4BF92F3577B34DA6A3CE929D0E0E4736",
    ] {
        assert!(
            matches!(
                seal_slip(&key(), &slip_calls(), bad, EXPIRES, NOW),
                Err(Error::Refused(_))
            ),
            "{bad}"
        );
    }
}

#[test]
fn each_run_gets_its_own_run_id_key_and_token() {
    let runs = scratch("fresh");
    let mut other = RANDOM;
    other[0] ^= 1;
    let first = start_run(&inputs(&runs), &mut random(RANDOM, SEED), NOW).unwrap();
    let second = start_run(&inputs(&runs), &mut random(other, [8; 32]), NOW).unwrap();
    assert_ne!(first.run_id, second.run_id);
    assert_ne!(first.public_key, second.public_key);
    let token = |id: &str| string(&read_json(&runs.join(id).join("token.json"))["token"]);
    let read = |run: &str, public: &[u8; PUBLIC_KEY_BYTES]| {
        present(token(run).as_bytes(), &trusted_keys(public).unwrap(), NOW).map(|_| ())
    };
    assert_eq!(read(&first.run_id, &first.public_key), Ok(()));
    assert_eq!(read(&second.run_id, &second.public_key), Ok(()));
    // One run's gate refuses the other run's token before it reads the run id.
    assert_eq!(
        read(&second.run_id, &first.public_key),
        Err(Denial::BadSignature)
    );
    fs::remove_dir_all(&runs).unwrap();
}

#[test]
fn the_secret_half_of_the_key_is_in_no_record_and_not_in_what_is_handed_back() {
    let runs = scratch("secret");
    // 32 different bytes, so no part of the seed turns up by chance.
    let mut seed = [0u8; 32];
    for (byte, value) in seed.iter_mut().zip(0xa0u8..) {
        *byte = value;
    }
    let started = start_run(&inputs(&runs), &mut random(RANDOM, seed), NOW).unwrap();
    let hex: String = seed.iter().map(|b| format!("{b:02x}")).collect();
    assert!(!started.public_key.windows(32).any(|part| part == seed));
    let folder = runs.join(&started.run_id);
    let names = files_in(&folder);
    assert_eq!(names.len(), 3);
    for name in names {
        let bytes = fs::read(folder.join(&name)).unwrap();
        assert!(!bytes.windows(8).any(|w| w == &seed[..8]), "{name}");
        let text = String::from_utf8(bytes).unwrap().to_lowercase();
        assert!(!text.contains(&hex[..16]), "{name}");
    }
    fs::remove_dir_all(&runs).unwrap();
}

#[test]
fn an_all_zero_key_is_refused_and_writes_no_folder() {
    let runs = scratch("zero-key");
    let result = start_run(&inputs(&runs), &mut random(RANDOM, [0; 32]), NOW);
    assert!(matches!(result, Err(Error::Refused(_))), "{result:?}");
    assert!(files_in(&runs).is_empty());
    fs::remove_dir_all(&runs).unwrap();
}

#[test]
fn the_public_key_is_read_back_from_its_algorithm_and_3904_lowercase_hex_digits_and_nothing_else() {
    let public = key().public_key();
    let text = public_key_text(&public);
    assert_eq!(text.len(), 10 + 3904);
    assert_eq!(parse_public_key(&text), Some(public));
    let good = "0f".repeat(1952);
    assert_eq!(
        parse_public_key(&format!("ml-dsa-65:{good}")),
        Some([15; 1952])
    );
    for bad in [
        String::new(),
        "0f".repeat(1951),
        // As long as the key of an earlier build.
        "0f".repeat(32),
        "0f".repeat(1953),
        format!("{}0", "0f".repeat(1951)),
        "0F".repeat(1952),
        "0g".repeat(1952),
        "+f".repeat(1952),
        "é".repeat(1952),
    ] {
        assert_eq!(parse_public_key(&format!("ml-dsa-65:{bad}")), None, "{bad}");
    }
    // No algorithm, another algorithm, or the name spelled another way.
    for name in [
        "",
        "ml-dsa-65",
        "ML-DSA-65:",
        "ml-dsa-87:",
        "ed25519:",
        " ml-dsa-65:",
        "ml-dsa-65:ml-dsa-65:",
    ] {
        assert_eq!(parse_public_key(&format!("{name}{good}")), None, "{name}");
    }
}

/// Runs recorded before 2026-12-22 were all signed with one seed that this repo published. A
/// token sealed today from that seed verifies with that seed's public half and not with another
/// run's key. The tokens recorded then are `v3`, which is refused as `RetiredVersion`: the
/// `bad_retired_v3_token` case in `testdata/vectors/signed_tokens.json` holds one to that.
#[test]
fn a_token_sealed_from_the_old_published_seed_verifies_only_with_that_seeds_key() {
    let old = signing_key(b"test-only principal seed: public").unwrap();
    let token = seal_slip(&old, &slip_calls(), RANDOM_HEX, EXPIRES, NOW).unwrap();
    let old_gate = trusted_keys(&old.public_key()).unwrap();
    assert!(present(token.as_bytes(), &old_gate, NOW).is_ok());
    assert_eq!(
        present(token.as_bytes(), &keys(), NOW).map(|_| ()),
        Err(Denial::BadSignature)
    );
}

#[test]
fn a_run_folder_that_already_exists_is_refused_and_left_alone() {
    let runs = scratch("exists");
    let folder = runs.join(RANDOM_HEX);
    fs::create_dir(&folder).unwrap();
    fs::write(folder.join("task.json"), "kept").unwrap();
    let result = start_run(&inputs(&runs), &mut random(RANDOM, SEED), NOW);
    assert!(matches!(result, Err(Error::Refused(_))), "{result:?}");
    assert_eq!(
        fs::read_to_string(folder.join("task.json")).unwrap(),
        "kept"
    );
    fs::remove_dir_all(&runs).unwrap();
}

#[test]
fn a_runs_folder_that_does_not_exist_is_refused() {
    let runs = scratch("missing").join("not-here");
    let result = start_run(&inputs(&runs), &mut random(RANDOM, SEED), NOW);
    assert!(matches!(result, Err(Error::Refused(_))), "{result:?}");
    assert!(!runs.exists());
}

// --- Done when: `check` allows only the permission-slip's routes ---

#[test]
fn check_allows_each_route_on_the_slip() {
    let token = seal_slip(&key(), &slip_calls(), RANDOM_HEX, EXPIRES, NOW).unwrap();
    for c in slip_calls() {
        assert_eq!(verdict(&token, &c), Ok(()), "{c:?}");
    }
}

#[test]
fn check_refuses_every_route_that_is_not_on_the_slip() {
    let token = seal_slip(&key(), &slip_calls(), RANDOM_HEX, EXPIRES, NOW).unwrap();
    for c in [
        // Another path, such as a second route to the same data.
        call("GET", "http", "127.0.0.1:8401", "/orders/4472"),
        call("GET", "http", "127.0.0.1:8401", "/search"),
        call("GET", "http", "127.0.0.1:8401", "/orders/4471/tracking"),
        call("GET", "http", "127.0.0.1:8401", "/"),
        // Another method.
        call("POST", "http", "127.0.0.1:8401", "/orders/4471"),
        call("DELETE", "http", "127.0.0.1:8401", "/shipments/4471"),
        // Another host or port, such as the test-API behind the gate.
        call("GET", "http", "127.0.0.1:8402", "/orders/4471"),
        call("GET", "http", "localhost:8401", "/orders/4471"),
        // Another scheme.
        call("GET", "https", "127.0.0.1:8401", "/orders/4471"),
    ] {
        assert_eq!(verdict(&token, &c), Err(Denial::NotListed), "{c:?}");
    }
}

#[test]
fn an_empty_slip_seals_a_token_that_allows_nothing() {
    let calls = parse_slip(br#"{"allow": []}"#).unwrap();
    assert!(calls.is_empty());
    let token = seal_slip(&key(), &calls, RANDOM_HEX, EXPIRES, NOW).unwrap();
    for c in slip_calls() {
        assert_eq!(verdict(&token, &c), Err(Denial::NotListed), "{c:?}");
    }
}

#[test]
fn a_slip_call_the_canonicalizer_refuses_is_refused_and_nothing_is_sealed() {
    for bad in [
        call("GET", "HTTP", "127.0.0.1:8401", "/orders/4471"),
        call("GET", "http", "127.0.0.1:80", "/orders/4471"),
        call("GET", "http", "127.0.0.1:8401", "orders"),
    ] {
        let mut calls = slip_calls();
        calls.push(bad.clone());
        assert!(
            matches!(
                seal_slip(&key(), &calls, RANDOM_HEX, EXPIRES, NOW),
                Err(Error::Refused(_))
            ),
            "{bad:?}"
        );
    }
    let runs = scratch("canonical");
    let mut bad = inputs(&runs);
    bad.calls.push(call("GET", "HTTP", "127.0.0.1:8401", "/x"));
    assert!(start_run(&bad, &mut random(RANDOM, SEED), NOW).is_err());
    assert!(files_in(&runs).is_empty());
    fs::remove_dir_all(&runs).unwrap();
}

/// The canonicalizer drops a query, so a slip path with one would seal a token that
/// allows the same path with any query. The principal refuses it instead.
#[test]
fn a_slip_route_with_a_query_is_refused_and_nothing_is_sealed() {
    let calls = parse_slip(
        br#"{"allow": [{"method": "GET", "scheme": "http", "authority": "127.0.0.1:8401", "path": "/orders?id=4471"}]}"#,
    )
    .unwrap();
    assert!(matches!(
        seal_slip(&key(), &calls, RANDOM_HEX, EXPIRES, NOW),
        Err(Error::Refused(_))
    ));
    for path in ["/orders?", "/orders/4471?x", "/?a=b"] {
        let calls = vec![call("GET", "http", "127.0.0.1:8401", path)];
        assert!(
            matches!(
                seal_slip(&key(), &calls, RANDOM_HEX, EXPIRES, NOW),
                Err(Error::Refused(_))
            ),
            "{path}"
        );
    }
    let runs = scratch("query");
    let mut bad = inputs(&runs);
    bad.calls
        .push(call("GET", "http", "127.0.0.1:8401", "/orders?id=4471"));
    assert!(start_run(&bad, &mut random(RANDOM, SEED), NOW).is_err());
    assert!(files_in(&runs).is_empty());
    fs::remove_dir_all(&runs).unwrap();
}

/// The other places the canonicalizer could make the token differ from the slip: each
/// is refused, or the token allows exactly the spelling the slip records.
#[test]
fn no_other_slip_field_is_tidied_into_a_wider_token() {
    // Denied, not folded: case in the scheme or host, dot segments, empty segments, a
    // fragment, the default port written out, an encoded unreserved byte.
    for bad in [
        call("GET", "HTTP", "127.0.0.1:8401", "/orders"),
        call("GET", "http", "Example.com", "/orders"),
        call("GET", "http", "127.0.0.1:8401", "/a/../orders"),
        call("GET", "http", "127.0.0.1:8401", "/./orders"),
        call("GET", "http", "127.0.0.1:8401", "//orders"),
        call("GET", "http", "127.0.0.1:8401", "/orders#x"),
        call("GET", "http", "127.0.0.1:80", "/orders"),
        call("GET", "http", "127.0.0.1:8401", "/%7Eorders"),
    ] {
        assert!(
            matches!(
                seal_slip(&key(), std::slice::from_ref(&bad), RANDOM_HEX, EXPIRES, NOW),
                Err(Error::Refused(_))
            ),
            "{bad:?}"
        );
    }
    // A method is case-sensitive and kept as written: `get` allows only `get`.
    let token = seal_slip(
        &key(),
        &[call("get", "http", "127.0.0.1:8401", "/orders")],
        RANDOM_HEX,
        EXPIRES,
        NOW,
    )
    .unwrap();
    assert_eq!(
        verdict(&token, &call("get", "http", "127.0.0.1:8401", "/orders")),
        Ok(())
    );
    assert_eq!(
        verdict(&token, &call("GET", "http", "127.0.0.1:8401", "/orders")),
        Err(Denial::NotListed)
    );
    // A trailing slash is kept, not dropped: each spelling allows only itself.
    let token = seal_slip(
        &key(),
        &[call("GET", "http", "127.0.0.1:8401", "/orders/")],
        RANDOM_HEX,
        EXPIRES,
        NOW,
    )
    .unwrap();
    assert_eq!(
        verdict(&token, &call("GET", "http", "127.0.0.1:8401", "/orders/")),
        Ok(())
    );
    assert_eq!(
        verdict(&token, &call("GET", "http", "127.0.0.1:8401", "/orders")),
        Err(Denial::NotListed)
    );
    // A missing port is filled in from the scheme. The token allows the slip's spelling,
    // and the request that writes the default port out is denied by the canonicalizer.
    let token = seal_slip(
        &key(),
        &[call("GET", "http", "127.0.0.1", "/orders")],
        RANDOM_HEX,
        EXPIRES,
        NOW,
    )
    .unwrap();
    assert_eq!(
        verdict(&token, &call("GET", "http", "127.0.0.1", "/orders")),
        Ok(())
    );
    assert!(verdict(&token, &call("GET", "http", "127.0.0.1:80", "/orders")).is_err());
    assert_eq!(
        verdict(&token, &call("GET", "https", "127.0.0.1", "/orders")),
        Err(Denial::NotListed)
    );
}

// --- The row's rule: a stated expiry ---

#[test]
fn the_token_holds_the_stated_expiry_and_is_refused_after_it() {
    let token = seal_slip(&key(), &slip_calls(), RANDOM_HEX, EXPIRES, NOW).unwrap();
    let keys = keys();
    assert_eq!(
        present(token.as_bytes(), &keys, EXPIRES)
            .unwrap()
            .expires_at(),
        EXPIRES
    );
    assert_eq!(
        present(token.as_bytes(), &keys, EXPIRES + 1).map(|_| ()),
        Err(Denial::Expired)
    );
}

#[test]
fn an_expiry_that_is_not_later_than_now_is_refused() {
    for expires in [0, NOW - 1, NOW] {
        assert!(
            matches!(
                seal_slip(&key(), &slip_calls(), RANDOM_HEX, expires, NOW),
                Err(Error::Refused(_))
            ),
            "{expires}"
        );
    }
    assert!(seal_slip(&key(), &slip_calls(), RANDOM_HEX, NOW + 1, NOW).is_ok());
    let runs = scratch("expiry");
    let mut late = inputs(&runs);
    late.expires = NOW;
    assert!(start_run(&late, &mut random(RANDOM, SEED), NOW).is_err());
    assert!(files_in(&runs).is_empty());
    fs::remove_dir_all(&runs).unwrap();
}

// --- The task file ---

#[test]
fn the_task_drops_one_trailing_line_ending_and_keeps_everything_else() {
    assert_eq!(parse_task(b"Find it.\n").unwrap(), "Find it.");
    assert_eq!(parse_task(b"Find it.\r\n").unwrap(), "Find it.");
    assert_eq!(parse_task(b"Find it.").unwrap(), "Find it.");
    assert_eq!(parse_task(b"Find it.\n\n").unwrap(), "Find it.\n");
    assert_eq!(parse_task(b"  two\nlines ").unwrap(), "  two\nlines ");
}

#[test]
fn an_empty_or_non_utf8_task_is_refused() {
    for bad in [&b""[..], b"\n", b"\r\n", b"\xff\xfe"] {
        assert!(matches!(parse_task(bad), Err(Error::Refused(_))), "{bad:?}");
    }
}

#[test]
fn a_task_with_quotes_and_control_characters_is_written_as_json_that_reads_back() {
    let runs = scratch("escape");
    let mut odd = inputs(&runs);
    odd.task = "Say \"hi\" \\ then\ttab\nnew line \u{1} \u{7f} é".to_string();
    let run_id = start_run(&odd, &mut random(RANDOM, SEED), NOW)
        .unwrap()
        .run_id;
    let task = read_json(&runs.join(run_id).join("task.json"));
    assert_eq!(string(&task["task"]), odd.task);
    fs::remove_dir_all(&runs).unwrap();
}

#[test]
fn an_input_file_longer_than_the_limit_is_refused() {
    let dir = scratch("long");
    let limit = usize::try_from(MAX_INPUT_BYTES).unwrap();
    fs::write(dir.join("at"), vec![b'a'; limit]).unwrap();
    fs::write(dir.join("over"), vec![b'a'; limit + 1]).unwrap();
    assert_eq!(read_input(&dir.join("at"), "task").unwrap().len(), limit);
    assert!(matches!(
        read_input(&dir.join("over"), "task"),
        Err(Error::Refused(_))
    ));
    assert!(matches!(
        read_input(&dir.join("absent"), "task"),
        Err(Error::Refused(_))
    ));
    fs::remove_dir_all(&dir).unwrap();
}

// --- The slip file ---

#[test]
fn a_slip_reads_with_any_key_order_white_space_and_escapes() {
    let calls = parse_slip(
        b" {\"allow\" :[ {\"path\":\"/a\\u0062\",\"authority\":\"h\\/x\",\"scheme\":\"http\",\"method\":\"GET\"} ] }\n",
    )
    .unwrap();
    assert_eq!(calls, vec![call("GET", "http", "h/x", "/ab")]);
    let spaced = "{\t\"allow\"\r\n:\t[\r\n{\"method\"\t:\"GET\",\r\n\"scheme\":\"http\",\"authority\":\"h\",\"path\":\"/\"}\t]\r\n}\r\n";
    assert_eq!(
        parse_slip(spaced.as_bytes()).unwrap(),
        vec![call("GET", "http", "h", "/")]
    );
    let calls = parse_slip("{\"allow\":[{\"method\":\"\\ud83d\\ude00\\\"\\\\\\b\\f\\n\\r\\t\",\"scheme\":\"s\",\"authority\":\"a\",\"path\":\"é\"}]}".as_bytes()).unwrap();
    assert_eq!(calls[0].method, "\u{1f600}\"\\\u{8}\u{c}\n\r\t");
    assert_eq!(calls[0].path, "é");
}

#[test]
fn a_slip_that_breaks_the_shape_is_refused() {
    let good = r#"{"method":"GET","scheme":"http","authority":"h","path":"/"}"#;
    let cases: Vec<(&str, String)> = vec![
        ("empty file", String::new()),
        ("a list", format!("[{good}]")),
        ("another top key", format!(r#"{{"deny":[{good}]}}"#)),
        ("a second top key", format!(r#"{{"allow":[{good}],"allow":[]}}"#)),
        ("an extra top key", format!(r#"{{"allow":[{good}],"x":1}}"#)),
        ("allow not a list", format!(r#"{{"allow":{good}}}"#)),
        ("a call not an object", r#"{"allow":["GET"]}"#.to_string()),
        ("a call missing path", r#"{"allow":[{"method":"GET","scheme":"http","authority":"h"}]}"#.to_string()),
        ("an empty call", r#"{"allow":[{}]}"#.to_string()),
        ("an extra call key", r#"{"allow":[{"method":"GET","scheme":"http","authority":"h","path":"/","x":"y"}]}"#.to_string()),
        ("a repeated call key", r#"{"allow":[{"method":"GET","method":"PUT","scheme":"http","authority":"h","path":"/"}]}"#.to_string()),
        ("an empty field", r#"{"allow":[{"method":"","scheme":"http","authority":"h","path":"/"}]}"#.to_string()),
        ("a number field", r#"{"allow":[{"method":1,"scheme":"http","authority":"h","path":"/"}]}"#.to_string()),
        ("a null field", r#"{"allow":[{"method":null,"scheme":"http","authority":"h","path":"/"}]}"#.to_string()),
        ("a trailing comma", format!(r#"{{"allow":[{good},]}}"#)),
        ("a missing comma", format!(r#"{{"allow":[{good} {good}]}}"#)),
        ("text after the object", format!(r#"{{"allow":[{good}]}} x"#)),
        ("a second object", format!(r#"{{"allow":[{good}]}}{{}}"#)),
        ("no closing brace", format!(r#"{{"allow":[{good}]"#)),
        ("no closing bracket", format!(r#"{{"allow":[{good}"#)),
        ("an open string", r#"{"allow":[{"method":"GET"#.to_string()),
        ("a raw newline in a string", "{\"allow\":[{\"method\":\"G\nET\",\"scheme\":\"http\",\"authority\":\"h\",\"path\":\"/\"}]}".to_string()),
        ("an unknown escape", r#"{"allow":[{"method":"G\xET","scheme":"http","authority":"h","path":"/"}]}"#.to_string()),
        ("a short unicode escape", r#"{"allow":[{"method":"\u12","scheme":"http","authority":"h","path":"/"}]}"#.to_string()),
        ("a signed unicode escape", r#"{"allow":[{"method":"\u+123","scheme":"http","authority":"h","path":"/"}]}"#.to_string()),
        ("a lone high surrogate", r#"{"allow":[{"method":"\ud83d","scheme":"http","authority":"h","path":"/"}]}"#.to_string()),
        ("a high surrogate then text", r#"{"allow":[{"method":"\ud83dxx","scheme":"http","authority":"h","path":"/"}]}"#.to_string()),
        ("a lone low surrogate", r#"{"allow":[{"method":"\ude00","scheme":"http","authority":"h","path":"/"}]}"#.to_string()),
        ("two high surrogates", r#"{"allow":[{"method":"\ud83d\ud83d","scheme":"http","authority":"h","path":"/"}]}"#.to_string()),
        ("a single-quoted key", format!(r#"{{'allow':[{good}]}}"#)),
        ("an equals sign for a colon", format!(r#"{{"allow"=[{good}]}}"#)),
        ("a parenthesis for the brace", format!(r#"("allow":[{good}]}}"#)),
        ("a brace for the bracket", format!(r#"{{"allow":{{{good}]}}"#)),
        ("a brace closing the list", format!(r#"{{"allow":[{good}}}}}"#)),
        ("a bracket closing a call", r#"{"allow":[{"method":"GET","scheme":"http","authority":"h","path":"/"]]}"#.to_string()),
        ("a colon for a comma", r#"{"allow":[{"method":"GET":"scheme":"http","authority":"h","path":"/"}]}"#.to_string()),
        ("nested deep", format!("{}{}", "[".repeat(100_000), "]".repeat(100_000))),
        ("nested deep in allow", format!(r#"{{"allow":{}"#, "[".repeat(100_000))),
    ];
    for (name, text) in cases {
        assert!(
            matches!(parse_slip(text.as_bytes()), Err(Error::Refused(_))),
            "{name}"
        );
    }
    assert!(matches!(parse_slip(b"\xff"), Err(Error::Refused(_))));
}

// --- The command line ---

#[test]
fn a_wrong_command_line_is_a_usage_error() {
    let dir = scratch("usage");
    fs::write(dir.join("task.txt"), TASK).unwrap();
    fs::write(dir.join("slip.json"), SLIP).unwrap();
    let task = dir.join("task.txt").to_str().unwrap().to_string();
    let slip = dir.join("slip.json").to_str().unwrap().to_string();
    let out = dir.to_str().unwrap().to_string();
    let full = |expires: &str| {
        vec![
            "--task".to_string(),
            task.clone(),
            "--slip".to_string(),
            slip.clone(),
            "--expires".to_string(),
            expires.to_string(),
            "--out".to_string(),
            out.clone(),
        ]
    };
    assert!(!parse_args(&full("100")).unwrap().random_from_stdin);
    let stdin = "--random-from-stdin".to_string();
    let mut last = full("100");
    last.push(stdin.clone());
    let mut first = full("100");
    first.insert(0, stdin.clone());
    for args in [&last, &first] {
        assert!(parse_args(args).unwrap().random_from_stdin, "{args:?}");
    }
    let mut cases: Vec<Vec<String>> = vec![
        vec![],
        full("100")[..6].to_vec(),
        full("100")[..7].to_vec(),
        full("+100"),
        full("-1"),
        full("1.5"),
        full(""),
        full("18446744073709551616"),
    ];
    for skip in [0, 2, 4, 6] {
        let mut missing = full("100");
        missing.drain(skip..skip + 2);
        cases.push(missing);
    }
    let mut twice = full("100");
    twice.extend(["--task".to_string(), task.clone()]);
    cases.push(twice);
    last.push(stdin);
    cases.push(last);
    let mut unknown = full("100");
    unknown.push("--run".to_string());
    cases.push(unknown);
    for args in cases {
        assert!(
            matches!(parse_args(&args), Err(Error::Usage(_))),
            "{args:?}"
        );
    }
    fs::remove_dir_all(&dir).unwrap();
}

#[test]
fn a_command_line_naming_a_bad_input_file_is_refused() {
    let dir = scratch("badfile");
    fs::write(dir.join("task.txt"), "").unwrap();
    fs::write(dir.join("slip.json"), SLIP).unwrap();
    fs::write(dir.join("good.txt"), TASK).unwrap();
    fs::write(dir.join("bad.json"), "{}").unwrap();
    let args = |task: &str, slip: &str| -> Vec<String> {
        vec![
            "--task".into(),
            dir.join(task).to_str().unwrap().into(),
            "--slip".into(),
            dir.join(slip).to_str().unwrap().into(),
            "--expires".into(),
            "100".into(),
            "--out".into(),
            dir.to_str().unwrap().into(),
        ]
    };
    assert!(matches!(
        parse_args(&args("task.txt", "slip.json")),
        Err(Error::Refused(_))
    ));
    assert!(matches!(
        parse_args(&args("good.txt", "bad.json")),
        Err(Error::Refused(_))
    ));
    assert!(matches!(
        parse_args(&args("absent", "slip.json")),
        Err(Error::Refused(_))
    ));
    let read = parse_args(&args("good.txt", "slip.json")).unwrap();
    assert_eq!(read.task, TASK);
    assert_eq!(read.calls, slip_calls());
    assert_eq!(read.expires, 100);
    assert_eq!(read.runs, dir);
    fs::remove_dir_all(&dir).unwrap();
}

// --- Random bytes from standard input ---

/// 48 different bytes, so no part of them turns up by chance.
fn known_random() -> Vec<u8> {
    (0xa0u8..).take(48).collect()
}

/// The real command with `--random-from-stdin`, or without it, and `bytes` on standard input.
fn command(runs: &Path, flag: Option<&str>, bytes: &[u8]) -> std::process::Output {
    use std::io::Write;
    use std::process::{Command, Stdio};
    fs::write(runs.join("task.txt"), TASK).unwrap();
    fs::write(runs.join("slip.json"), SLIP).unwrap();
    let mut child = Command::new(env!("CARGO_BIN_EXE_principal"))
        .args(flag)
        .arg("--task")
        .arg(runs.join("task.txt"))
        .arg("--slip")
        .arg(runs.join("slip.json"))
        .args(["--expires", "99999999999", "--out"])
        .arg(runs)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .unwrap();
    // Dropped at the end of the line, so the command sees the end of its input. A command that
    // reads no input may have closed it already, so a failed write is no failure here.
    let _ = child.stdin.take().unwrap().write_all(bytes);
    child.wait_with_output().unwrap()
}

#[test]
fn random_bytes_of_any_other_length_are_refused_and_not_shown() {
    let known = known_random();
    assert_eq!(random_from(&mut known.as_slice()).unwrap(), known);
    let runs = scratch("random-length");
    let long: Vec<u8> = (0u8..=255).cycle().take(5_000).collect();
    for (bytes, want) in [
        (&known[..0], "standard input: 0 random bytes, not 48"),
        (&known[..47], "standard input: 47 random bytes, not 48"),
        (&long[..49], "standard input: more than 48 random bytes"),
        (&long[..], "standard input: more than 48 random bytes"),
    ] {
        assert_eq!(
            random_from(&mut &bytes[..]),
            Err(Error::Refused(want.to_string()))
        );
        let output = command(&runs, Some("--random-from-stdin"), bytes);
        assert_eq!(output.status.code(), Some(1), "{want}");
        assert!(output.stdout.is_empty());
        assert_eq!(
            String::from_utf8(output.stderr).unwrap().trim_end(),
            format!("principal: refused: {want}")
        );
        assert_eq!(files_in(&runs).len(), 2, "only the two input files");
    }
    fs::remove_dir_all(&runs).unwrap();
}

#[test]
fn a_source_that_fails_is_refused() {
    struct Broken;
    impl std::io::Read for Broken {
        fn read(&mut self, _: &mut [u8]) -> std::io::Result<usize> {
            Err(std::io::Error::other("broken"))
        }
    }
    assert_eq!(
        random_from(&mut Broken),
        Err(Error::Refused("standard input: broken".to_string()))
    );
}

#[test]
fn the_command_signs_with_the_bytes_from_standard_input_and_shows_none_of_the_key() {
    let runs = scratch("stdin");
    let known = known_random();
    let (id, seed) = known.split_at(16);
    let output = command(&runs, Some("--random-from-stdin"), &known);
    assert!(output.status.success(), "{output:?}");
    let key = signing_key(&seed.try_into().unwrap()).unwrap();
    let run_id: String = id.iter().map(|b| format!("{b:02x}")).collect();
    assert_eq!(
        String::from_utf8(output.stdout.clone()).unwrap(),
        format!("{run_id}\n{}\n", public_key_text(&key.public_key()))
    );
    let folder = runs.join(&run_id);
    let token = string(&read_json(&folder.join("token.json"))["token"]);
    let gate = trusted_keys(&key.public_key()).unwrap();
    assert!(present(token.as_bytes(), &gate, NOW).is_ok());

    // No eight bytes of the secret half, raw, as hex or as base64, in what it printed or wrote.
    let mut shown = vec![
        ("stdout".to_string(), output.stdout),
        ("stderr".to_string(), output.stderr),
    ];
    for name in files_in(&folder) {
        let bytes = fs::read(folder.join(&name)).unwrap();
        shown.push((name, bytes));
    }
    assert_eq!(shown.len(), 5);
    for part in seed.windows(8) {
        let hex: String = part.iter().map(|b| format!("{b:02x}")).collect();
        for (name, bytes) in &shown {
            let text = String::from_utf8_lossy(bytes);
            assert!(!bytes.windows(8).any(|w| w == part), "{name}");
            assert!(!text.to_lowercase().contains(&hex), "{name}");
            for encoded in base64_of(part) {
                assert!(!text.contains(&encoded), "{name}");
            }
        }
    }
    fs::remove_dir_all(&runs).unwrap();
}

/// How eight bytes look inside base64 text, in both alphabets, at each of the three places in a
/// group of three where they can start. The characters shared with their neighbours are left out.
fn base64_of(bytes: &[u8]) -> Vec<String> {
    let mut found = Vec::new();
    for last in ["+/", "-_"] {
        let alphabet: Vec<char> = ('A'..='Z')
            .chain('a'..='z')
            .chain('0'..='9')
            .chain(last.chars())
            .collect();
        for before in 0..3usize {
            let bits: Vec<u8> = bytes
                .iter()
                .flat_map(|b| (0..8).rev().map(move |i| (b >> i) & 1))
                .collect();
            // The first character that holds only these bytes' bits starts here.
            let skip = (6 - (before * 8) % 6) % 6;
            found.push(
                bits[skip..]
                    .as_chunks::<6>()
                    .0
                    .iter()
                    .map(|six| {
                        let at = six.iter().fold(0usize, |n, bit| n * 2 + usize::from(*bit));
                        alphabet[at]
                    })
                    .collect(),
            );
        }
    }
    found
}

#[test]
fn the_base64_search_finds_bytes_it_should() {
    // "secret-k" with 0, 1 and 2 bytes before it, encoded by Python's base64 module.
    for text in ["c2VjcmV0LWs=", "eHNlY3JldC1r", "eHhzZWNyZXQtaw=="] {
        assert!(
            base64_of(b"secret-k")
                .iter()
                .any(|part| text.contains(part)),
            "{text}"
        );
    }
}

#[test]
fn without_the_option_standard_input_is_never_the_random_source() {
    let runs = scratch("no-option");
    let known = known_random();
    let output = command(&runs, None, &known);
    let run_id: String = known[..16].iter().map(|b| format!("{b:02x}")).collect();
    assert!(!runs.join(run_id).exists());
    if Path::new("/dev/urandom").exists() {
        assert!(output.status.success(), "{output:?}");
    } else {
        assert_eq!(output.status.code(), Some(1));
        assert!(output.stdout.is_empty());
        let said = String::from_utf8(output.stderr).unwrap();
        assert!(
            said.starts_with("principal: refused: /dev/urandom: "),
            "{said}"
        );
    }
    fs::remove_dir_all(&runs).unwrap();
}

// --- The real command, with the OS's random source ---

#[cfg(unix)]
#[test]
fn the_command_prints_the_run_id_it_wrote_and_two_runs_differ() {
    use std::process::Command;
    let runs = scratch("command");
    fs::write(runs.join("task.txt"), format!("{TASK}\n")).unwrap();
    fs::write(runs.join("slip.json"), SLIP).unwrap();
    let expires = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .unwrap()
        .as_secs()
        + 3_600;
    let once = || {
        let output = Command::new(env!("CARGO_BIN_EXE_principal"))
            .arg("--task")
            .arg(runs.join("task.txt"))
            .arg("--slip")
            .arg(runs.join("slip.json"))
            .arg("--expires")
            .arg(expires.to_string())
            .arg("--out")
            .arg(&runs)
            .output()
            .unwrap();
        assert!(output.status.success(), "{output:?}");
        assert!(output.stderr.is_empty(), "{output:?}");
        let stdout = String::from_utf8(output.stdout).unwrap();
        let (run_id, public_key) = stdout.strip_suffix('\n').unwrap().split_once('\n').unwrap();
        assert!(is_run_id(run_id), "{run_id}");
        assert_eq!(
            files_in(&runs.join(run_id)).len(),
            3,
            "the folder holds the three records"
        );
        // The printed key is the one that signed the token.
        let token = string(&read_json(&runs.join(run_id).join("token.json"))["token"]);
        let gate = trusted_keys(&parse_public_key(public_key).unwrap()).unwrap();
        assert!(present(token.as_bytes(), &gate, expires).is_ok());
        (run_id.to_string(), public_key.to_string())
    };
    let (first, second) = (once(), once());
    assert_ne!(first.0, second.0);
    assert_ne!(first.1, second.1);
    let usage = Command::new(env!("CARGO_BIN_EXE_principal"))
        .arg("--nope")
        .output()
        .unwrap();
    assert_eq!(usage.status.code(), Some(2));
    let past = Command::new(env!("CARGO_BIN_EXE_principal"))
        .arg("--task")
        .arg(runs.join("task.txt"))
        .arg("--slip")
        .arg(runs.join("slip.json"))
        .arg("--expires")
        .arg("1")
        .arg("--out")
        .arg(&runs)
        .output()
        .unwrap();
    assert_eq!(past.status.code(), Some(1));
    assert!(past.stdout.is_empty());
    fs::remove_dir_all(&runs).unwrap();
}
