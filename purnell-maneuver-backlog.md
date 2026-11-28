# purnell-maneuver backlog

Open work for purnell-maneuver. Closed work is in [purnell-maneuver-archive.md](purnell-maneuver-archive.md). Facts git can't show are in [purnell-maneuver-notes.md](purnell-maneuver-notes.md).

## Links

- **Repo:** https://github.com/kphutt/purnell-maneuver
- **Live site:** none (this is a library)
- **Board:** this file
- **Ask for work:** [open an issue](https://github.com/kphutt/purnell-maneuver/issues/new/choose)
- **Archive:** [purnell-maneuver-archive.md](purnell-maneuver-archive.md)
- **Notes:** [purnell-maneuver-notes.md](purnell-maneuver-notes.md)

## Overview

**Goal:** a small library that limits which HTTP and MCP destinations an AI agent or other automated client can reach.

**Background:** [README.md](README.md) explains how the library works, and [docs/design/token-signing.md](docs/design/token-signing.md) holds the Q-, D- and SIG- IDs the signing rows cite. The known gaps are listed once, under [What it does not do yet](docs/what-it-does.md#2-what-it-does-not-do-yet) in `docs/what-it-does.md`. Rows that start from a gap call it "the gap list" and link nothing else.

## How this file works

<!-- backlog-rules v2. -->

- **One writer.** Only the backlog step changes this file, the archive and the notes. It runs from `main` after merges, as its own small pull request, one at a time. Feature pull requests never edit these three files.
- **Closing.** A pull request names the item it finishes with a `Closes: B-12` line in its body, or `Closes: none`. After merge, the backlog step moves the row to the archive with the pull request and the commit. A commit cannot contain its own hash, so an archive row added in the same commit as the work it records says `The commit that adds this row` until a later backlog step adds the hash.
- **IDs.** Every item has a permanent ID such as `B-12`, never reused. The `B-` keeps GitHub from reading it as an issue or pull request number. Only the backlog step assigns IDs, from `Next ID` below, and raises it in the same commit.
- **Order.** A row's position is its order. The next item is the top row of In progress, or else the top row of Ready to build.
- **Sections are status.** In progress: an open pull request, draft allowed, carries the item's `Closes:` line. Blocked: waiting on something named in Next step, since the date in Since. Ready to build: defined, with a Done when. Needs definition: not yet ready to build. Research: ideas that end in tests or a written result, not a feature.
- **No pull request, no In progress.** Work with no pull request, such as a settings change, stays in Ready to build until the backlog step archives it. A settings row closes only after the setting is read back.
- **Who.** `agent`: any agent may pick it up. `maintainer`: it needs the maintainer, for example a secret, an account setting or a call on taste.
- **Effort.** S is under an hour, M is a few hours, L is a day or more, ? is not sized yet.
- **Public.** This file is public. It never holds an unfixed security issue, a private link, personal data or a local path.
- **Asking for work.** Open a GitHub issue. Accepted issues become rows that cite the issue number.

Next ID: B-50

## Commit format

Commits made before these tracking files existed have a title, a one-line summary and bullets, with no tracker
lines. Every commit since, starting with the one that adds these files, uses this full shape. `B-NN` stands for the
real item ID:

```text
feat(gate): carry an opaque run id the check cannot read

Let a token carry a caller-supplied label, without letting the check see it.

- Add the `v2` token format, which puts a run id before the caveats
- Change `gate::check` to take an opaque handle instead of token bytes

Closes: B-NN
Archive: https://github.com/kphutt/purnell-maneuver/blob/main/purnell-maneuver-archive.md#b-nn
Follow up: Sign tokens, so a token proves who wrote it.
```

- **Title:** `type(scope): summary` in the imperative mood.
- **One line:** what this is, in plain English.
- **Bullets:** what the commit does.
- **Closes:** the backlog item it closes, or `none`.
- **Archive:** a link to that item in the archive. Leave it out when `Closes` is `none`.
- **Follow up:** the next step. Leave it out when there is none.

This repo has no tagged releases. To point at an exact state, link to its commit.

## In progress

| # | Item | Who | Effort | Description | Next step | Done when |
|---|---|---|---|---|---|---|
| B-24 | Choose the signature library (Q-1) | agent | S | [Pull request 8](https://github.com/kphutt/purnell-maneuver/pull/8) answers Q-1 with D-5 in `docs/design/token-signing.md`: use `ed25519-compact`, pinned, with `default-features = false`. It also adds the prime-order key rule to SIG-7 and the Wycheproof set to SIG-15 | Merge pull request 8 once it meets the merge conditions in AGENTS.md "Merging". Blocked by B-23. Blocks B-25. | `docs/design/token-signing.md` on `main` holds D-5 and marks Q-1 answered |

## Blocked

| # | Item | Who | Effort | Description | Next step | Done when | Since |
|---|---|---|---|---|---|---|---|
| B-25 | Decide where the crypto dependency goes and how a gate picks a key (Q-2, Q-3) | agent | S | Q-2 asks which crate gets the signature library, and Q-3 asks how a gate picks a key. The notes answer both from measurements ([notes: Q-2 and Q-3](purnell-maneuver-notes.md)) | Waiting on: B-24 merged, since both edit `docs/design/token-signing.md`. Then write the two answers as decisions. Blocked by B-24. Blocks B-27, B-28. | The doc on `main` has a decision for Q-2 (which crate verifies, which signs, and the dependency line each one gets) and one for Q-3 (how it meets SIG-5, SIG-7 and the key cap in SIG-14) | 2026-11-28 |
| B-27 | Write the signing design section | agent | M | The Design section of `docs/design/token-signing.md` is not written yet. It fixes the signed token layout, the signed bytes and their label (SIG-9), the signature encoding (SIG-8), the expiry field (D-2), the order of checks (SIG-6) and the new `Denial` names (SIG-5) | Waiting on: B-25 merged. Then write the section, with the alternatives it turned down ([notes: one alternative](purnell-maneuver-notes.md)). Blocked by B-25. Blocks B-29. | The Design section on `main` is written, names the alternatives it turned down, and each of SIG-1 to SIG-16 points to the part of it that meets it | 2026-11-28 |
| B-28 | Run the Wycheproof Ed25519 vectors against the chosen library | agent | M | D-5 names a failing Wycheproof or speccheck vector as a reason to switch libraries. The run behind D-5 was made outside the repo, so no test would catch a library update that breaks a vector | Waiting on: B-25 merged, so the library goes into the crate Q-2 names. Then vendor Wycheproof's `ed25519_test.json` under `testdata/` with its license and upstream commit, as `testdata/wpt/` is, add `ed25519-compact` pinned with `default-features = false`, and add a test that runs every vector. Blocked by B-25. | `cargo test --locked` runs all 210 vectors: the 117 valid ones verify, the 64 invalid ones are rejected, and the 29 acceptable ones match their recorded result (8 rejected, 21 verify). `cargo deny --locked check` still passes | 2026-11-28 |

## Ready to build

| # | Item | Who | Effort | Description | Next step | Done when |
|---|---|---|---|---|---|---|
| B-23 | Set up the automatic pull request reviewer | maintainer | M | AGENTS.md "Merging" lets a pull request merge only once an automatic review has posted on its final head commit, and this repo has no review routine or trigger yet. Until this is done nothing can merge, including [pull request 8](https://github.com/kphutt/purnell-maneuver/pull/8) and [pull request 9](https://github.com/kphutt/purnell-maneuver/pull/9) (this backlog update) | Create the review routine and a trigger that starts it when a pull request opens. The reviewer's GitHub app already has access ([notes: the reviewer's GitHub app](purnell-maneuver-notes.md)). Blocks B-24. | A review started by the trigger posts on a newly opened pull request, a review run by hand posts on the final head of pull requests 8 and 9 (the trigger fires only when a pull request opens), and the routine and its trigger are read back |
| B-32 | Fail the checks on any proc-macro in the dependency graph | agent | S | The core crates allow zero proc-macros, but README.md's design rules say they are kept out by review, and AGENTS.md says to look for them with `cargo metadata` by hand | Add one check, run the same way by the local hooks and by CI, that reads `cargo metadata --locked` and fails on any `proc-macro` target outside an allow-list by name. The list starts empty, like `allow-build-scripts` | The check passes on `main`, and fails when a proc-macro crate is added as a dev-dependency (shown in the pull request) |
| B-22 | Move to Rust 1.100 and turn on Cargo's wait on new versions | agent | S | Cargo's built-in wait on new crate versions (`registry.global-min-publish-age`) is stable from Rust 1.100.0, released 2026-11-12, and the repo pins 1.98.1. `cargo install` ignores the setting, so the pinned `cargo install` lines for tools get no wait from it | Raise `channel` in `rust-toolchain.toml` to 1.100 or later, then set `registry.global-min-publish-age = "7 days"` in a committed `.cargo/config.toml` | The toolchain is 1.100 or later, `.cargo/config.toml` sets 7 days, and the hooks and CI pass |
| B-31 | Test the two type-level barriers with compile-fail doctests | agent | S | `check` cannot reach `Caveats`' private field (`E0616`) and outside code cannot build a `Target` (`E0603`), but both are checked only by hand, from notes in `crates/token/src/format.rs` and `crates/token/src/target.rs`. Those notes say a compile-fail test crate would bring in a proc-macro, but rustdoc's own `compile_fail` blocks need no dependency | Turn each note into a `compile_fail` doctest on the public item. Stable rustdoc does not check the error code, so keep each snippet valid apart from the one forbidden line | `cargo test --locked` runs both doctests, and making the field or the variant public turns each one into a failure (shown in the pull request) |
| B-39 | List the request facts a caveat cannot express | agent | M | The gap list says nothing names the facts a server adapter sees beyond a caveat's fields, such as a method-override header. An adapter rule to refuse them needs that list first | List each such fact by name in "Reading a request" in `docs/canonicalizer.md`, with what a destination might do with it | `docs/canonicalizer.md` names the list, and the matching gap row in `docs/what-it-does.md` points to it |
| B-17 | Make `try --explain` check the token first | agent | S | `try --explain` and plain `try` can report different denials for the same bad token | Run the token check before the explanation | `try --explain` reports the same denial as plain `try` for every bad token in the flow vectors |
| B-20 | Add MCP requests to the `try` example | agent | S | The Goal names MCP destinations, but the example always sends a request with no MCP headers | Add options for the `Mcp-Method` and `Mcp-Name` values | The README shows one allowed and one denied MCP check, and its output matches the example |
| B-18 | Add a Rust usage example to the docs | agent | S | The docs have no short Rust example and no dependency line | Write a short learn, seal and check example, and the dependency line | The example compiles and its output matches the docs |
| B-33 | Say how to install pre-commit and gitleaks | agent | S | The hooks in `.pre-commit-config.yaml` call `gitleaks` from the system, and CI pins gitleaks 8.30.1. README.md's "Build and test" names only `cargo-deny`, so a new clone's first push fails on a missing tool | Add the install lines for pre-commit and gitleaks 8.30.1 next to the `cargo-deny` one, and a note that both pins move together, as the cargo-deny note does | A fresh clone that follows README.md passes `pre-commit run --all-files --hook-stage pre-push` |
| B-36 | Take the status out of the README's backlog link | agent | S | README.md's "Docs" list says the backlog starts with signed tokens, but the next item is the reviewer setup. Status belongs in the backlog alone | Reword the link so it says what the file is, not what comes next | README.md's backlog link makes no claim about which item is next |
| B-37 | Move the commit and pull request format into AGENTS.md | agent | S | The commit format lives in this file, and AGENTS.md's "Merging" points here for it. This file also names a backlog step that no file describes, and there is no pull request template | Write the commit format, the `Closes:` line and the backlog step into AGENTS.md, and add `.github/pull_request_template.md` ending in `Closes: none`. The next backlog pull request then drops this file's "Commit format" section | AGENTS.md holds the commit format, the `Closes:` line and the backlog step, the template exists, and AGENTS.md no longer points to this file for the format |
| B-21 | Make the "what it does" page short and easy to follow | agent | M | `docs/what-it-does.md` is about 25 KB, dense with test names, and uses terms before it explains them. A newcomer has to read all of it to learn what the library does | Rewrite it as plain lists, with the test evidence moved below them or to its own page | The lists come before any test evidence, every term is explained before its first use, test names appear only in the evidence part, and `what_it_does.rs` still passes |
| B-12 | Run mutation tests | agent | M | Check that the tests catch a deliberately broken rule | Run `cargo mutants --workspace` | Each survivor is fixed or recorded as equivalent |
| B-13 | Finish the Kani proofs that `ascii_to_string` slows | agent | M | The three whole-request invariant proofs and `a_written_mcp_value_reads_back_unchanged` do not finish. The header of `crates/token/src/canonical_kani.rs` puts the cost in `ascii_to_string` building a `String` from symbolic bytes | Stub `ascii_to_string`, and write beside the stub what it assumes about the real function, so the stub cannot make a proof pass vacuously | Each of the four proofs verifies or lists why it cannot, the stub's assumption is written down with the reason the real function meets it, and the proofs row in `docs/what-it-does.md` says so |
| B-34 | Run the Kani rule-layer proofs on GitHub | agent | M | The header of `crates/token/src/canonical_kani.rs` says the rule-layer proofs are what a regression gate should run, but AGENTS.md makes them a manual Linux-only check. Nothing runs them when `canonical.rs` changes | Time each rule-layer proof that finishes on a Linux runner. Add a separate workflow job, not part of the required `Verify` check, with Kani pinned, that runs them on pull requests that change `crates/token/src/canonical*.rs` and once a week | The job runs every finishing rule-layer proof and passes, and a deliberately broken rule makes it fail (shown in the pull request) |

## Needs definition

| # | Item | Who | Effort | Description | Next step | Done when |
|---|---|---|---|---|---|---|
| B-9 | Write a request reader for Envoy | agent | M | Turn Envoy's external authorization request into `RequestFacts` without normalizing or merging any value. The gap list also says a reader must refuse an MCP call with no name, and `CONNECT` or `Upgrade` unless a tunnel is meant to be allowed | Missing: where the reader lives, and how it reads Envoy's request without build-script or proc-macro tooling. Its fields are in the [notes: Envoy's request](purnell-maneuver-notes.md). Blocks B-40. | The reader denies when two copies of a fact disagree, and refuses an MCP call with no name, `CONNECT` and `Upgrade` by default |
| B-10 | Add a check service | agent | M | Add a service that runs the gate behind an external authorization check, such as Envoy's | Missing: where the service lives, and how it speaks Envoy's protocol without build-script or proc-macro tooling | It builds and passes the workspace checks |
| B-29 | Sign tokens on the sealing side | agent | M | Add the function that signs a caveat set, a run id and a latest-valid time with a caller's key, deterministically (SIG-10). Where it lives is Q-2 | Missing: the design section, which fixes the bytes to sign. Blocked by B-27. Blocks B-8. | The same key and set always give the same token, the signature counts toward `MAX_TOKEN_BYTES` (SIG-12), and the signed bytes start with the label (SIG-9) |
| B-8 | Verify signed tokens and retire unsigned ones | agent | L | Today a token proves nothing about who wrote it. Verification in `token::present` (D-3), the new `Denial` cases and the retirement of `v1` and `v2` go in one change, because SIG-16 allows no period where both are accepted | Missing: the design section and the signing side. The same change updates the README, the `try` example, AGENTS.md and `docs/what-it-does.md`, as SIG-16 says. Blocked by B-29. Blocks B-30. | The known-gap test (a hand-written canonical token is allowed) flips to a denial under a new name, `v1` and `v2` deny with a named case, and SIG-1, 3, 4, 6, 7 and 12 each have a passing test |
| B-30 | Add shared vectors for signed tokens | agent | M | SIG-15 asks for signed-token vectors in `testdata/vectors/`, made with keys marked test-only, including an edited signature and a second spelling of one. A binding in another language checks its answers against them | Missing: the signed format, which B-8 builds. Blocked by B-8. Blocks B-11. | `crates/gate/tests/vectors.rs` reads the new file, and every good and bad case gives its recorded answer |
| B-11 | Add language bindings, starting with Python | agent | L | The library is Rust only. `pyo3` uses proc-macros and may pull in a build script, so each build-script crate goes into `deny.toml` by name, as AGENTS.md says | Missing: the signed-token vectors, so the first binding checks signed tokens from the start. Blocked by B-30. Blocks B-45. | One binding, kept outside `crates/`, passes the shared vectors |
| B-49 | Decide whether to publish the crates | maintainer | ? | Publishing to crates.io would make a merge ship to other people. The names `token`, `seal` and `gate` are taken there ([notes: publishing](purnell-maneuver-notes.md)) | Missing: the maintainer's pick of three. Publish after signed tokens ship (B-8) as `purnell-maneuver-token`, `purnell-maneuver-seal` and `purnell-maneuver-gate` (recommended, because an unsigned token proves nothing and a published crate invites use), publish now under those names, or stay unpublished | The choice is recorded in the notes, and a yes adds a row for the release workflow |
| B-38 | Run the backlog check in the gate | agent | ? | The backlogs kit's check script wants a two- or three-letter ID prefix and no Effort column, and this file uses `B-` and has Effort. The kit's next format is due soon, and this file moves to it once, in its own pull request | Missing: the kit's next format on its main branch. When it lands, migrate this file and the archive in one pull request | The check runs in the local hooks and in CI and passes on `main` |
| B-40 | Record which listener a request arrived on | agent | ? | The gap list says one gate in front of two listeners can allow a destination learned on the wrong one. Recording the socket's local port as its own fact would close that gap | Missing: whether the listener port joins the existing caveat kinds or needs a new kind. A reader can take the port from Envoy's `destination` address ([notes: Envoy's request](purnell-maneuver-notes.md)). Blocked by B-9. | A destination learned on one listener is denied on the other |
| B-44 | Import destinations from an API specification | agent | ? | Read destinations from an API specification instead of learning them, with each one going through the canonicalizer. It is planned work on the gap list | Missing: which specification format comes first, where the code lives (the core does no I/O), and what happens to a templated path such as `/orders/{id}`, which no caveat kind can hold | A design names the format, where the code lives and how templated paths are handled |
| B-42 | Add query facts an API opts into | agent | ? | Let a deployment name query facts for one API, so an API that picks its action from the query can be limited per action. It is planned work on the gap list | Missing: which query facts, how they are named, and the canonical form of each | A design gives each query fact's name and canonical form, and shows the new kind is a tightening |
| B-43 | Let a token carry a reference to its set | agent | ? | Let a token name its destination set instead of carrying it, for sets too large for one token. It is planned work on the gap list | Missing: the design ([notes: one candidate](purnell-maneuver-notes.md)) | A design says how the set is named, fetched and checked against the token |
| B-35 | Make the IPv6 spelling proof finish | agent | ? | `every_ipv6_address_has_exactly_one_accepted_spelling` in `crates/token/src/canonical_kani.rs` does not finish, because `write_ipv6` formats each of its eight groups with `format!`. Its comment rules out proving fewer groups, since then it no longer covers every address | Missing: a way to cut the formatting cost that keeps the claim about every address, such as a proved hand-written hex writer | The proof verifies, and the proofs row in `docs/what-it-does.md` says so |
| B-45 | Add a TypeScript binding | agent | ? | A TypeScript binding is planned beside the Python one. `wasm-bindgen` uses proc-macros, which AGENTS.md says need checking by name | Missing: the first binding's layout, so this one can follow it. Blocked by B-11. | The TypeScript binding passes the shared vectors |

## Research

Ideas to try. Each one ends in tests or a written result, not a feature. Same columns as above.

| # | Item | Who | Effort | Description | Next step | Done when |
|---|---|---|---|---|---|---|
| B-47 | Make the signature-library trial repeatable | agent | M | The runs behind D-5 (the nine tests on four libraries, and the speccheck and Wycheproof runs) were made outside the repo, so no one can rerun them from a clone. A rerun matters only if the choice is questioned again | Start when D-5 is reopened, for example when one of its reasons to switch happens. Then write a procedure that reruns the deciding checks outside the workspace, so the rejected libraries' build scripts never enter this repo's dependency graph | Following it from a clean clone reproduces the results table under Q-1 in `docs/design/token-signing.md` |
| B-19 | Search for a way past the check | agent | M | The tests and fuzzing try inputs without learning from a near-miss. Agents that share what they find may reach a bypass the tests miss | Set a budget, a number of agent runs, before starting. Run agents that start from a token listing one path, share what they find in one findings file, and try to get any other request allowed. Report a way past the check through GitHub's private vulnerability reporting, and keep it out of public files until its fix lands | A written result names the budget and every kind of input tried, and each way past the check has a private report, a fix and a test that failed before the fix |
| B-46 | Measure the cost of filling in the default port | agent | M | The gap list says it is undecided whether to keep the default-port rewrite, and its cost is unknown. Dropping it brings false refusals of its own | Count, over the WHATWG URL test data in `testdata/wpt/` and any other request sample the result names, how many requests each choice would refuse | A written result gives both counts and a recommendation |
