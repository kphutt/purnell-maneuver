//! Keeps `docs/signed-tokens-demo.md` accurate.
//!
//! That page shows commands for the `try` example with the output each one prints. Output
//! typed into a page goes stale without anyone noticing, so this test runs every command
//! on the page and fails if what it prints differs from what the page shows.
//!
//! A command is a line in a ```console block that starts with `$ `, written as
//! `cargo run --quiet --locked --example try -- ARGS`. The lines after it, up to the end
//! of the block, are its expected output. Arguments are split on spaces, except that
//! single quotes keep what is inside them as one argument, the way a shell would.
//!
//! This is hand-written on purpose: snapshot-test crates bring in build scripts, which
//! the core crates and their tests keep out (see AGENTS.md, "Build scripts and proc-macros").

// A test binary: panicking is how a test fails. clippy.toml already exempts `#[test]`
// functions from the panic lints; this extends that to the helpers they call.
#![allow(
    clippy::panic,
    clippy::indexing_slicing,
    clippy::unwrap_used,
    clippy::expect_used,
    clippy::arithmetic_side_effects
)]

use std::fs;
use std::path::PathBuf;
use std::process::Command;

const PAGE: &str = "docs/signed-tokens-demo.md";
const PREFIX: &str = "$ cargo run --quiet --locked --example try -- ";

struct Shown {
    args: Vec<String>,
    output: String,
}

fn workspace_root() -> PathBuf {
    let mut root = PathBuf::from(env!("CARGO_MANIFEST_DIR"));
    root.pop();
    root.pop();
    root
}

/// Splits on spaces, keeping single-quoted text together and dropping the quotes.
fn split_args(text: &str) -> Vec<String> {
    let mut args = Vec::new();
    let mut current = String::new();
    let mut quoted = false;
    let mut started = false;
    for letter in text.chars() {
        match letter {
            '\'' => {
                quoted = !quoted;
                started = true;
            }
            ' ' if !quoted => {
                if started {
                    args.push(std::mem::take(&mut current));
                    started = false;
                }
            }
            other => {
                current.push(other);
                started = true;
            }
        }
    }
    assert!(!quoted, "unbalanced quote in {text:?}");
    if started {
        args.push(current);
    }
    args
}

/// Every command in a `console` block on the page, with the output shown under it.
fn shown_commands(page: &str) -> Vec<Shown> {
    let mut found = Vec::new();
    let mut in_block = false;
    let mut open: Option<(Vec<String>, Vec<String>)> = None;
    for line in page.lines() {
        if line.starts_with("```") {
            if in_block {
                if let Some((args, output)) = open.take() {
                    found.push(Shown {
                        args,
                        output: output.join("\n"),
                    });
                }
            }
            in_block = line.trim() == "```console";
            continue;
        }
        if !in_block {
            continue;
        }
        if let Some(rest) = line.strip_prefix(PREFIX) {
            if let Some((args, output)) = open.take() {
                found.push(Shown {
                    args,
                    output: output.join("\n"),
                });
            }
            open = Some((split_args(rest), Vec::new()));
        } else if let Some((_, output)) = open.as_mut() {
            output.push(line.to_owned());
        } else {
            panic!("{PAGE}: a console block line is not a command: {line:?}");
        }
    }
    found
}

fn run(args: &[String]) -> String {
    let cargo = std::env::var("CARGO").unwrap_or_else(|_| "cargo".to_owned());
    let result = Command::new(cargo)
        .args([
            "run",
            "--quiet",
            "--locked",
            "-p",
            "gate",
            "--example",
            "try",
            "--",
        ])
        .args(args)
        .current_dir(workspace_root())
        .output()
        .expect("cargo runs");
    let stderr = String::from_utf8_lossy(&result.stderr);
    assert!(
        stderr.is_empty(),
        "`try {args:?}` wrote to stderr: {stderr}"
    );
    String::from_utf8(result.stdout)
        .expect("the example prints UTF-8")
        .trim_end()
        .replace("\r\n", "\n")
}

#[test]
fn the_page_shows_what_each_command_prints() {
    let page = fs::read_to_string(workspace_root().join(PAGE))
        .unwrap_or_else(|why| panic!("cannot read {PAGE}: {why}"));
    let shown = shown_commands(&page);
    // Seal, check, one byte changed, a key id changed, then seal, check and check again for the expiry.
    assert_eq!(shown.len(), 7, "{PAGE} should show seven commands");

    for command in &shown {
        let printed = run(&command.args);
        assert_eq!(
            printed.trim_end(),
            command.output.trim_end(),
            "{PAGE}: the output shown under `try {}` is not what it prints",
            command.args.join(" ")
        );
    }
}

#[test]
fn the_page_shows_the_outcomes_it_promises() {
    let page = fs::read_to_string(workspace_root().join(PAGE))
        .unwrap_or_else(|why| panic!("cannot read {PAGE}: {why}"));
    let outputs: Vec<String> = shown_commands(&page)
        .into_iter()
        .map(|command| command.output)
        .collect();
    for needed in [
        "Allowed",
        "Denied: BadSignature",
        "Denied: UnknownKey",
        "Denied: Expired",
    ] {
        assert!(
            outputs.iter().any(|output| output == needed),
            "{PAGE} shows no command that prints {needed:?}"
        );
    }
    assert!(
        outputs
            .iter()
            .any(|output| output.starts_with("token: v3;")),
        "{PAGE} shows no sealed token"
    );
}

#[test]
fn the_page_says_the_demo_key_is_public() {
    let page = fs::read_to_string(workspace_root().join(PAGE))
        .unwrap_or_else(|why| panic!("cannot read {PAGE}: {why}"));
    assert!(
        page.contains("The demo's signing seed is public, so these tokens prove nothing."),
        "{PAGE} must say the demo's signing seed is public and its tokens prove nothing"
    );
}
