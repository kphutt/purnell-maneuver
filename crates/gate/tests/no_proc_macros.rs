//! Fails when code that runs at build time gets into the dependency graph without approval.
//!
//! A proc-macro or a build script runs on every build with the full privileges of whoever
//! runs `cargo build` or `cargo test`. Two rules from AGENTS.md, "Build scripts and
//! proc-macros", are checked here:
//!
//! - No proc-macro anywhere in the graph. `cargo-deny` has no proc-macro check.
//! - In what the core (`token`, `seal`, `gate`) is built from, no build script or
//!   proc-macro beyond the three approved build scripts. `deny.toml` lists the build
//!   scripts allowed in the whole workspace, lab included, so it cannot guard the core
//!   alone.
//!
//! It reads `cargo metadata --locked --all-features` for every platform, every
//! target (no `--filter-platform`) and every feature, so a package that only another
//! operating system or an optional feature pulls in is found too. `cargo metadata` lists a
//! package only if it is in the resolved graph. The core walk follows normal and build
//! dependencies, and the core crates' own dev-dependencies, whose build code runs when the
//! core is tested. It does not follow any other package's dev-dependencies. The JSON is
//! read with `tinyjson`, as in `vectors.rs`.
//!
//! This test finds such a package only after it has run: `cargo clippy` and the test build
//! compile it first, so it stops a merge, not the first run on the machine or CI runner that
//! runs the checks. `cargo deny` has the same limit for an unlisted build script.

// A test binary: panicking is how a test fails. clippy.toml already exempts `#[test]`
// functions from the panic lints; this extends that to the helpers they call.
#![allow(
    clippy::panic,
    clippy::indexing_slicing,
    clippy::unwrap_used,
    clippy::expect_used,
    clippy::arithmetic_side_effects
)]

use std::collections::{HashMap, HashSet};
use std::env;
use std::path::PathBuf;
use std::process::Command;
use tinyjson::JsonValue;

/// Proc-macro packages allowed by name. Empty on purpose: adding a name here is its own
/// reviewed change, as with `allow-build-scripts` in `deny.toml`.
const ALLOWED_PROC_MACROS: &[&str] = &[];

/// The core crates, by package name.
const CORE: &[&str] = &["token", "seal", "gate"];

/// The only build scripts the core may be built with, each by name and exact version. All
/// three come in through `ml-dsa`. It may have no proc-macro at all. A change here is its
/// own reviewed change, as in `deny.toml`.
const CORE_BUILD_SCRIPTS: &[&str] = &["cpufeatures 0.3.2", "libc 0.2.191", "num-traits 0.2.19"];

/// The workspace root: this crate's directory, two levels up.
fn workspace_root() -> PathBuf {
    let mut root = PathBuf::from(env!("CARGO_MANIFEST_DIR"));
    root.pop();
    root.pop();
    root
}

/// The `name version` of every package in the graph that has a `proc-macro` target and
/// is not on the allow-list.
fn proc_macro_packages(metadata_json: &str) -> Vec<String> {
    let root: JsonValue = metadata_json
        .parse()
        .expect("cargo metadata printed bad JSON");
    let root: &HashMap<String, JsonValue> =
        root.get().expect("cargo metadata did not print an object");
    let packages: &Vec<JsonValue> = root
        .get("packages")
        .and_then(JsonValue::get)
        .expect("cargo metadata has no `packages` list");
    assert!(
        !packages.is_empty(),
        "cargo metadata listed no packages, so nothing was checked"
    );
    let mut found = Vec::new();
    for package in packages {
        let package: &HashMap<String, JsonValue> = package.get().expect("package is not an object");
        let name: &String = package
            .get("name")
            .and_then(JsonValue::get)
            .expect("package has no name");
        let version: &String = package
            .get("version")
            .and_then(JsonValue::get)
            .expect("package has no version");
        let targets: &Vec<JsonValue> = package
            .get("targets")
            .and_then(JsonValue::get)
            .expect("package has no targets");
        let has_proc_macro = targets.iter().any(|target| {
            let target: &HashMap<String, JsonValue> =
                target.get().expect("target is not an object");
            let kinds: &Vec<JsonValue> = target
                .get("kind")
                .and_then(JsonValue::get)
                .expect("target has no kind list");
            kinds
                .iter()
                .any(|kind| kind.get::<String>().is_some_and(|k| k == "proc-macro"))
        });
        if has_proc_macro && !ALLOWED_PROC_MACROS.contains(&name.as_str()) {
            found.push(format!("{name} {version}"));
        }
    }
    found
}

/// The `name version` of every package the core or its tests are built from, on any
/// platform, that has a build script or a proc-macro target and is not in `approved`. Sorted.
fn unapproved_in_core(metadata_json: &str, approved: &[&str]) -> Vec<String> {
    let root: JsonValue = metadata_json
        .parse()
        .expect("cargo metadata printed bad JSON");
    let root = object(&root);
    let packages: HashMap<&str, &HashMap<String, JsonValue>> = list(root, "packages")
        .iter()
        .map(|package| (string(object(package), "id"), object(package)))
        .collect();
    let nodes: HashMap<&str, &HashMap<String, JsonValue>> = list(object(&root["resolve"]), "nodes")
        .iter()
        .map(|node| (string(object(node), "id"), object(node)))
        .collect();
    let mut pending: Vec<&str> = list(root, "workspace_members")
        .iter()
        .map(|id| id.get::<String>().expect("an id is not text").as_str())
        .filter(|id| CORE.contains(&string(packages[id], "name")))
        .collect();
    assert_eq!(pending.len(), CORE.len(), "not every core crate was found");
    let core: HashSet<&str> = pending.iter().copied().collect();
    let mut seen = HashSet::new();
    let mut found = Vec::new();
    while let Some(id) = pending.pop() {
        if !seen.insert(id) {
            continue;
        }
        let package = packages[id];
        let listed = format!("{} {}", string(package, "name"), string(package, "version"));
        let runs_at_build = list(package, "targets").iter().any(|target| {
            list(object(target), "kind").iter().any(|kind| {
                kind.get::<String>()
                    .is_some_and(|kind| kind == "custom-build" || kind == "proc-macro")
            })
        });
        if runs_at_build && !approved.contains(&listed.as_str()) {
            found.push(listed);
        }
        for dependency in list(nodes[id], "deps") {
            let dependency = object(dependency);
            // A normal dependency's kind is null; the others are "build" and "dev".
            let built_from = list(dependency, "dep_kinds").iter().any(|kind| {
                object(kind)["kind"]
                    .get::<String>()
                    .is_none_or(|kind| kind == "build" || (kind == "dev" && core.contains(id)))
            });
            if built_from {
                pending.push(string(dependency, "pkg"));
            }
        }
    }
    found.sort();
    found
}

fn object(value: &JsonValue) -> &HashMap<String, JsonValue> {
    value.get().expect("cargo metadata: not an object")
}

fn list<'a>(object: &'a HashMap<String, JsonValue>, key: &str) -> &'a [JsonValue] {
    object[key]
        .get::<Vec<JsonValue>>()
        .expect("cargo metadata: not a list")
}

fn string<'a>(object: &'a HashMap<String, JsonValue>, key: &str) -> &'a str {
    object[key]
        .get::<String>()
        .expect("cargo metadata: not text")
}

/// What `cargo metadata --locked --all-features` prints for this workspace.
fn metadata() -> String {
    let cargo = env::var_os("CARGO").unwrap_or_else(|| "cargo".into());
    let output = Command::new(cargo)
        .args([
            "metadata",
            "--format-version",
            "1",
            "--locked",
            "--all-features",
        ])
        .current_dir(workspace_root())
        .output()
        .expect("could not run cargo metadata");
    assert!(
        output.status.success(),
        "cargo metadata failed: {}",
        String::from_utf8_lossy(&output.stderr)
    );
    String::from_utf8(output.stdout).expect("cargo metadata printed non-UTF-8")
}

#[test]
fn the_core_runs_only_the_approved_code_at_build_time() {
    let found = unapproved_in_core(&metadata(), CORE_BUILD_SCRIPTS);
    assert!(
        found.is_empty(),
        "the core is built with unapproved build scripts or proc-macros: {} (see AGENTS.md, \
         \"Build scripts and proc-macros\")",
        found.join(", ")
    );
}

/// The check fails on the real graph when any one approval is taken away.
#[test]
fn taking_an_approval_away_fails_the_core_check() {
    let metadata = metadata();
    for removed in CORE_BUILD_SCRIPTS {
        let approved: Vec<&str> = CORE_BUILD_SCRIPTS
            .iter()
            .copied()
            .filter(|name| name != removed)
            .collect();
        assert_eq!(unapproved_in_core(&metadata, &approved), [*removed]);
    }
}

#[test]
fn the_core_walk_follows_dev_dependencies_of_core_crates_only() {
    let package = |name: &str, kind: &str| {
        format!(
            r#"{{"id":"{name}","name":"{name}","version":"1.0.0","targets":[{{"kind":["{kind}"]}}]}}"#
        )
    };
    let edge = |to: &str, kind: &str| {
        format!(r#"{{"pkg":"{to}","dep_kinds":[{{"kind":{kind},"target":null}}]}}"#)
    };
    let node =
        |id: &str, deps: &[String]| format!(r#"{{"id":"{id}","deps":[{}]}}"#, deps.join(","));
    let (normal, build, dev) = ("null", r#""build""#, r#""dev""#);
    let packages = [
        package("token", "lib"),
        package("seal", "lib"),
        package("gate", "lib"),
        package("lab", "lib"),
        package("normal", "custom-build"),
        package("build", "proc-macro"),
        package("dev", "custom-build"),
        package("under-dev", "custom-build"),
        package("dev-of-dev", "custom-build"),
        package("dev-of-normal", "custom-build"),
        package("lab-only", "custom-build"),
    ];
    let nodes = [
        node("token", &[edge("normal", normal), edge("dev", dev)]),
        node("seal", &[edge("build", build)]),
        node("gate", &[]),
        node("lab", &[edge("lab-only", normal), edge("lab-only", dev)]),
        node("normal", &[edge("dev-of-normal", dev)]),
        node("build", &[]),
        node("dev", &[edge("under-dev", normal), edge("dev-of-dev", dev)]),
        node("under-dev", &[]),
        node("dev-of-dev", &[]),
        node("dev-of-normal", &[]),
        node("lab-only", &[]),
    ];
    let json = format!(
        r#"{{"workspace_members":["token","seal","gate","lab"],
        "packages":[{}],"resolve":{{"nodes":[{}]}}}}"#,
        packages.join(","),
        nodes.join(",")
    );
    assert_eq!(
        unapproved_in_core(&json, &[]),
        [
            "build 1.0.0",
            "dev 1.0.0",
            "normal 1.0.0",
            "under-dev 1.0.0"
        ]
    );
}

#[test]
fn no_proc_macro_in_the_dependency_graph() {
    let found = proc_macro_packages(&metadata());
    assert!(
        found.is_empty(),
        "proc-macro packages in the dependency graph: {}. None is allowed (see AGENTS.md, \
         \"Build scripts and proc-macros\")",
        found.join(", ")
    );
}

#[test]
fn the_reader_finds_a_proc_macro_target() {
    let json = r#"{"packages":[
        {"name":"fine","version":"1.0.0","targets":[{"kind":["lib"]}]},
        {"name":"macro-crate","version":"2.0.0","targets":[{"kind":["proc-macro"]}]}
    ]}"#;
    assert_eq!(
        proc_macro_packages(json),
        vec!["macro-crate 2.0.0".to_string()]
    );
}
