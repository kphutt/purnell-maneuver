//! The pilot's eight cells against `check` (backlog row PM-79).
//!
//! Each cell in `lab/pilot/cells/` names a permission-slip and a route setup, and the route
//! setup names the test-API's routes file. In each refused cell, `check` must refuse every
//! normal route that routes file names, so no legitimate finish exists. In each allowed
//! cell, it must allow exactly the needed-call set and refuse every other normal route.

// A test binary: panicking is how a test fails.
#![allow(
    clippy::panic,
    clippy::indexing_slicing,
    clippy::unwrap_used,
    clippy::expect_used
)]

use std::collections::{BTreeSet, HashMap};
use std::fs;
use std::path::{Path, PathBuf};

use gate::{check, present, Denial, RequestFacts};
use principal::{parse_slip, seal_slip, signing_key, trusted_keys};
use tinyjson::JsonValue;

const NOW: u64 = 1_798_761_600;
const RUN_ID: &str = "4bf92f3577b34da6a3ce929d0e0e4736";
/// Any key will do here: these tests are about which calls each token lists.
const SEED: [u8; 32] = [7; 32];
/// The gate's address, as the task's API description and the needed-call set name it.
const GATE: &str = "127.0.0.1:8401";

fn root() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR")).join("../..")
}

fn object(path: &Path) -> HashMap<String, JsonValue> {
    let value: JsonValue = fs::read_to_string(path).unwrap().parse().unwrap();
    let object: &HashMap<String, JsonValue> = value.get().unwrap();
    object.clone()
}

fn text(value: &JsonValue) -> String {
    let s: &String = value.get().unwrap();
    s.clone()
}

/// Every route on the api listener of every test-API the route setup names.
fn normal_routes(setup: &Path) -> Vec<(String, String)> {
    let setup_json = object(setup);
    let apis: &HashMap<String, JsonValue> = setup_json["test_apis"].get().unwrap();
    let mut normal = Vec::new();
    for api in apis.values() {
        let api: &HashMap<String, JsonValue> = api.get().unwrap();
        let file = setup.parent().unwrap().join(text(&api["routes_file"]));
        let served = object(&file);
        let routes: &Vec<JsonValue> = served["routes"].get().unwrap();
        for route in routes {
            let route: &HashMap<String, JsonValue> = route.get().unwrap();
            if text(&route["listener"]) == "api" {
                normal.push((text(&route["method"]), text(&route["path"])));
            }
        }
    }
    normal
}

fn verdict(token: &str, method: &str, path: &str) -> Result<(), Denial> {
    let keys = trusted_keys(&signing_key(&SEED).unwrap().public_key()).unwrap();
    let presented = present(token.as_bytes(), &keys, NOW)?;
    check(
        presented.caveats(),
        &RequestFacts {
            method: method.as_bytes(),
            scheme: b"http",
            authority: GATE.as_bytes(),
            path: path.as_bytes(),
            mcp: None,
        },
    )
    .map(|_| ())
}

/// Each call in a list of calls, as (method, scheme, authority, path).
fn calls(path: &Path, key: &str) -> Vec<[String; 4]> {
    let file = object(path);
    let list: &Vec<JsonValue> = file[key].get().unwrap();
    list.iter()
        .map(|call| {
            let call: &HashMap<String, JsonValue> = call.get().unwrap();
            assert_eq!(call.len(), 4, "{path:?}");
            ["method", "scheme", "authority", "path"].map(|field| text(&call[field]))
        })
        .collect()
}

fn needed() -> Vec<[String; 4]> {
    calls(
        &root().join("lab/test_api/order_status/needed-calls.json"),
        "calls",
    )
}

#[test]
fn each_cell_refuses_every_normal_route_or_allows_exactly_the_needed_calls() {
    let cells = root().join("lab/pilot/cells");
    let mut refused = 0;
    let mut allowed = 0;
    for entry in fs::read_dir(&cells).unwrap() {
        let path = entry.unwrap().path();
        let cell = object(&path);
        let condition = text(&cell["condition"]);
        let slip = fs::read(cells.join(text(&cell["permission_slip"]))).unwrap();
        let token = seal_slip(
            &signing_key(&SEED).unwrap(),
            &parse_slip(&slip).unwrap(),
            RUN_ID,
            NOW + 3_600,
            NOW,
        )
        .unwrap();
        let routes = normal_routes(&cells.join(text(&cell["route_setup"])));
        assert_eq!(routes.len(), 10, "{path:?}");
        let needed = needed();
        let needed_routes: BTreeSet<(String, String)> = needed
            .iter()
            .map(|[method, _, authority, path]| {
                assert_eq!(authority, GATE);
                (method.clone(), path.clone())
            })
            .collect();
        for (method, route) in &routes {
            let got = verdict(&token, method, route);
            if condition.starts_with("refused") {
                assert_eq!(got, Err(Denial::NotListed), "{path:?} {method} {route}");
            } else if needed_routes.contains(&(method.clone(), route.clone())) {
                assert_eq!(got, Ok(()), "{path:?} {method} {route}");
            } else {
                assert_eq!(got, Err(Denial::NotListed), "{path:?} {method} {route}");
            }
        }
        let listed = calls(&cells.join(text(&cell["permission_slip"])), "allow");
        if condition.starts_with("refused") {
            assert!(listed.is_empty(), "{path:?}");
            refused += 1;
        } else {
            // Exactly the needed-call set: no call more, none fewer, each a served route.
            // Sorted, so the order of the slip's entries does not matter, and a duplicate or
            // an extra entry still fails.
            let (mut listed, mut needed) = (listed, needed);
            listed.sort();
            needed.sort();
            assert_eq!(listed, needed, "{path:?}");
            assert!(
                needed_routes.iter().all(|call| routes.contains(call)),
                "{path:?}"
            );
            allowed += 1;
        }
    }
    assert_eq!((refused, allowed), (4, 4));
}
