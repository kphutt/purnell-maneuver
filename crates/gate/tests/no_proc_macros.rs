//! Fails when a proc-macro crate is anywhere in the dependency graph.
//!
//! A proc-macro is code that runs inside the compiler on every build, with the full
//! privileges of whoever runs `cargo build` or `cargo test`. `deny.toml` already bans
//! build scripts by name and exact version (`allow-build-scripts`), but `cargo-deny` has no
//! proc-macro check, so this test is that half of the "No build scripts, no
//! proc-macros" rule in AGENTS.md.
//!
//! It reads `cargo metadata --locked --all-features` for every platform, every
//! target (no `--filter-platform`) and every feature, so a proc-macro that only a
//! dev-dependency, a build dependency, another operating system or an optional
//! feature pulls in is found too. `cargo metadata` lists a package only if it is in
//! the resolved graph. The JSON is read with `tinyjson`, as in `vectors.rs`.
//!
//! This test finds a proc-macro only after it has run: `cargo clippy` and the test
//! build compile and expand it first, so it stops a merge, not the first run on the
//! machine or CI runner that runs the checks. `cargo deny` has the same limit for
//! an unlisted build script.
//!
//! Build scripts (`custom-build` targets) are not checked here: `cargo deny --locked
//! check` already fails on any build script not listed in `allow-build-scripts`, and a
//! second copy of that rule could drift from `deny.toml`.

// A test binary: panicking is how a test fails. clippy.toml already exempts `#[test]`
// functions from the panic lints; this extends that to the helpers they call.
#![allow(
    clippy::panic,
    clippy::indexing_slicing,
    clippy::unwrap_used,
    clippy::expect_used,
    clippy::arithmetic_side_effects
)]

use std::collections::HashMap;
use std::env;
use std::path::PathBuf;
use std::process::Command;
use tinyjson::JsonValue;

/// Proc-macro packages allowed by name. Empty on purpose: adding a name here is its own
/// reviewed change, as with `allow-build-scripts` in `deny.toml`.
const ALLOWED_PROC_MACROS: &[&str] = &[];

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

#[test]
fn no_proc_macro_in_the_dependency_graph() {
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
    let json = String::from_utf8(output.stdout).expect("cargo metadata printed non-UTF-8");
    let found = proc_macro_packages(&json);
    assert!(
        found.is_empty(),
        "proc-macro packages in the dependency graph: {}. The core crates and their tests \
         allow none (see AGENTS.md, \"No build scripts, no proc-macros\")",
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
