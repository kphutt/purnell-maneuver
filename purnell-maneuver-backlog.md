# purnell-maneuver backlog

The next planned work for this repo. Closed work is in [purnell-maneuver-archive.md](purnell-maneuver-archive.md). The reasoning
behind it is in [purnell-maneuver-notes.md](purnell-maneuver-notes.md).

## Links

- **Repo:** https://github.com/kphutt/purnell-maneuver
- **Live site:** none, this is a library
- **Board:** this file
- **Ask for work:** [open an issue](https://github.com/kphutt/purnell-maneuver/issues/new/choose)
- **Archive:** [purnell-maneuver-archive.md](purnell-maneuver-archive.md)
- **Notes:** [purnell-maneuver-notes.md](purnell-maneuver-notes.md)

## Overview

**Goal:** a small, well-tested library that limits which HTTP and MCP destinations an AI agent or other automated client can reach.

**Next:** set up the automatic pull request reviewer for this repo (B-23), the top row of Ready to build. The signing work (B-24 to B-30, and B-8) waits on it, because the signature library choice cannot merge until then.

## How this file works

<!-- backlog-rules v2. -->

- **One writer.** Only the backlog step changes this file, the archive and the notes. It runs from `main` after merges, as its own small pull request, one at a time. Feature pull requests never edit these three files.
- **Closing.** A pull request names the item it finishes with a `Closes: B-12` line in its body, or `Closes: none`. After merge, the backlog step moves the row to the archive with the pull request and the commit. A commit cannot contain its own hash, so the row it adds says `The commit that adds this row` until a later commit adds the link.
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
Board: https://github.com/kphutt/purnell-maneuver/blob/main/purnell-maneuver-archive.md#b-nn
Follow up: Sign tokens, so a token proves who wrote it.
```

- **Title:** `type(scope): summary` in the present tense.
- **One line:** what this is, in plain English.
- **Bullets:** what the commit does.
- **Closes:** the backlog item it closes, or `none`.
- **Board:** a link to that item in the archive. Leave it out when `Closes` is `none`.
- **Follow up:** the next step. Leave it out when there is none.

This repo has no tagged releases. To point at an exact state, link to its commit.

## In progress

| # | Item | Who | Effort | Description | Next step | Done when |
|---|---|---|---|---|---|---|
| | Nothing in progress | | | | | |

## Blocked

| # | Item | Who | Effort | Description | Next step | Done when | Since |
|---|---|---|---|---|---|---|---|
| B-24 | Choose the signature library (Q-1) | agent | S | [Pull request 8](https://github.com/kphutt/purnell-maneuver/pull/8) answers Q-1 in `docs/design/token-signing.md` with D-5: use `ed25519-compact`, pinned, with `default-features = false`. It also adds the prime-order key rule to SIG-7 and the Wycheproof set to SIG-15 | Waiting on: the reviewer setup, so the pull request can merge. Then set its `Closes:` line to B-24 and merge it. Blocked by B-23. Blocks B-25, B-28. | `docs/design/token-signing.md` on `main` holds D-5 and marks Q-1 answered | 2026-11-27 |
| B-25 | Decide where the crypto dependency goes (Q-2) | agent | S | Q-2 asks which crate gets the signature library, since `token` has no dependencies on purpose. The [notes](purnell-maneuver-notes.md) recommend `token` alone, with `seal` signing through it | Waiting on: B-24 merged, since both edit `docs/design/token-signing.md`. Then write the notes' answer as a decision, checked against SIG-10 and SIG-11. Blocked by B-24. Blocks B-26, B-27. | The doc on `main` has a decision that answers Q-2: which crate verifies, which signs, and the dependency line each one gets, with the reason | 2026-11-28 |
| B-26 | Decide how a gate picks a key (Q-3) | agent | S | Q-3 weighs trying each key against a key name in the token. The [notes](purnell-maneuver-notes.md) measure both and recommend a signed key id the caller assigns, because SIG-5 and SIG-6 need an "unknown key" denial that trying each key cannot give | Waiting on: B-25 merged, which edits the same file. Then write the notes' answer as a decision. Blocked by B-25. Blocks B-27. | The doc on `main` has a decision that answers Q-3 and says how it meets SIG-7 and the key cap in SIG-14 | 2026-11-28 |
| B-27 | Write the signing design section | agent | M | The Design section of `docs/design/token-signing.md` says it is not written yet, and starts once the open questions are settled. It must include the alternatives considered | Waiting on: the answers to Q-2 and Q-3. Then write the signed token layout, the signed bytes and their label (SIG-9), the signature encoding (SIG-8), the expiry field (D-2), the order of checks (SIG-6) and the new `Denial` names (SIG-5). Blocked by B-25, B-26. Blocks B-29. | The Design section on `main` is written, names the alternatives it turned down, and each of SIG-1 to SIG-16 points to the part of it that meets it | 2026-11-28 |
| B-28 | Run the Wycheproof Ed25519 vectors against the chosen library | agent | M | D-5 names a failing Wycheproof or speccheck vector as a reason to switch libraries, and SIG-15 adds the Wycheproof set to the vectors. The run behind D-5 was made outside the repo, so nothing in the tests would catch a library update that breaks one | Waiting on: B-24. Then vendor the Wycheproof `ed25519_test.json` under `testdata/` with its license, as `testdata/wpt/` is, add `ed25519-compact` pinned with `default-features = false`, and add a test that runs every vector. Blocked by B-24. | `cargo test --locked` runs all 210 vectors: the 117 valid ones verify, the 64 invalid ones are rejected, and the 29 acceptable ones match their recorded result (8 rejected, 21 verify). `cargo deny --locked check` still passes | 2026-11-28 |

## Ready to build

| # | Item | Who | Effort | Description | Next step | Done when |
|---|---|---|---|---|---|---|
| B-23 | Set up the automatic pull request reviewer | agent | M | This repo has no review routine and no GitHub trigger that starts one, so the safe-merge command will not merge a pull request here. This blocks merging [pull request 8](https://github.com/kphutt/purnell-maneuver/pull/8) and [pull request 9](https://github.com/kphutt/purnell-maneuver/pull/9) | Create the review routine and its trigger for newly opened pull requests. The reviewer's GitHub app already has access to this repo ([notes](purnell-maneuver-notes.md)). Prove the setup with a throwaway pull request: the run must show as started by the trigger, not by hand. Then record the routine in the reviewer's settings kept outside this repo, and mark this repo as having a routine there. Blocks B-24. | A pull request opened on purnell-maneuver gets an auto-posted Litmus review |
| B-32 | Fail the checks on any proc-macro in the dependency graph | agent | S | The core crates allow zero proc-macros, but README.md's design rules say they are kept out by review, and AGENTS.md says to look for them with `cargo metadata` by hand | Add one check, run the same way by the local hooks and by CI, that reads `cargo metadata --locked` and fails on any `proc-macro` target outside an allow-list by name. The list starts empty, like `allow-build-scripts` | The check passes on `main`, and fails when a proc-macro crate is added as a dev-dependency (shown in the pull request) |
| B-22 | Move to Rust 1.100 and turn on Cargo's wait on new versions | agent | S | Cargo's built-in wait on new crate versions (`registry.global-min-publish-age`) is stable only from Rust 1.100.0, released 2026-11-12. The repo pins 1.98.1. `cargo install` ignores the setting | Raise `channel` in `rust-toolchain.toml` to 1.100 or later, then set `registry.global-min-publish-age = "7 days"` in a committed `.cargo/config.toml` | The toolchain is 1.100 or later, `.cargo/config.toml` sets 7 days, and the hooks and CI pass |
| B-47 | Make the signature-library trial repeatable | agent | M | The runs behind D-5 (the nine tests on four libraries, and the speccheck and Wycheproof runs) were made outside the repo. No one can rerun them from a clone to check the choice again | Add a script or a written procedure that reruns the deciding checks outside the workspace, so the rejected libraries' build scripts never enter this repo's dependency graph | Following it from a clean clone reproduces the results table under Q-1 in `docs/design/token-signing.md` |
| B-31 | Test the two type-level barriers with compile-fail doctests | agent | S | `check` cannot reach `Caveats`' private field (`E0616`) and outside code cannot build a `Target` (`E0603`), but both are checked only by hand, from notes in `crates/token/src/format.rs` and `crates/token/src/target.rs`. Those notes say a compile-fail test crate would bring in a proc-macro, but rustdoc's own `compile_fail` blocks need no dependency | Turn each note into a `compile_fail` doctest on the public item. Stable rustdoc does not check the error code, so keep each snippet valid apart from the one forbidden line | `cargo test --locked` runs both doctests, and making the field or the variant public turns each one into a failure (shown in the pull request) |
| B-39 | List the request facts a caveat cannot express | agent | M | `docs/what-it-does.md` (not yet) says nothing lists the facts a server adapter sees beyond a caveat's fields, such as a method-override header. An adapter rule to refuse them needs that list first | List each such fact by name in "Reading a request" in `docs/canonicalizer.md`, with what a destination might do with it | `docs/canonicalizer.md` names the list, and the matching gap row in `docs/what-it-does.md` points to it |
| B-9 | A request reader | agent | M | Turn one real platform's request into `RequestFacts` without tidying it. `docs/what-it-does.md` (known limits) also says a reader must refuse an MCP call with no name, and `CONNECT` or `Upgrade` unless the tunnel is meant to be allowed | Write the reader for Envoy's external authorization request, the kind of check B-10 runs behind. Its fields are in the [notes](purnell-maneuver-notes.md) | The reader denies when two copies of a fact disagree, and refuses an MCP call with no name, `CONNECT` and `Upgrade` by default |
| B-10 | Add a check service | agent | M | Add a service that runs the gate behind an external authorization check | Design it as its own crate | It builds and passes the workspace checks |
| B-17 | Make `try --explain` check the token first | agent | S | `try --explain` and plain `try` can report different denials for the same bad token | Run the token check before the explanation | `try --explain` reports the same denial as plain `try` for every bad token in the flow vectors |
| B-20 | Add MCP requests to the `try` example | agent | S | MCP is a headline feature, but the example always sends a request with no MCP headers | Add options for the `Mcp-Method` and `Mcp-Name` values | The README shows one allowed and one denied MCP check, and its output matches the example |
| B-18 | Add a Rust usage example to the docs | agent | S | The docs have no short Rust example and no dependency line | Write a short learn, seal and check example, and the dependency line | The example compiles and its output matches the docs |
| B-33 | Say how to install pre-commit and gitleaks | agent | S | The hooks in `.pre-commit-config.yaml` call `gitleaks` from the system, and CI pins gitleaks 8.30.1. README.md's "Build and test" names only `cargo-deny`, so a new clone's first push fails on a missing tool | Add the install lines for pre-commit and gitleaks 8.30.1 next to the `cargo-deny` one, and a note that both pins move together, as the cargo-deny note does | A fresh clone that follows README.md passes `pre-commit run --all-files --hook-stage pre-push` |
| B-36 | Take the status out of the README's backlog link | agent | S | README.md's "Docs" list says the backlog starts with signed tokens, but the next item is the reviewer setup. Status belongs in the backlog alone | Reword the link so it says what the file is, not what comes next | README.md's backlog link makes no claim about which item is next |
| B-37 | Move the commit and pull request format into AGENTS.md | agent | S | The commit format lives in this file, and AGENTS.md's "Merging" points here for it. This file also names a backlog step that no file describes, and there is no pull request template | Write the commit format, the `Closes:` line and the backlog step into AGENTS.md, and add `.github/pull_request_template.md` ending in `Closes: none`. The next backlog pull request then drops this file's "Commit format" section | AGENTS.md holds the commit format, the `Closes:` line and the backlog step, the template exists, and AGENTS.md no longer points to this file for the format |
| B-21 | Make the "what it does" page short and easy to follow | agent | M | `docs/what-it-does.md` is about 25 KB, dense with test names, and uses terms before it explains them | Rewrite it as plain lists a newcomer can read in a few minutes, with the test evidence moved below or to its own page | A first-time reader can say what the library does and does not do after one read, and `what_it_does.rs` still passes |
| B-12 | Mutation tests | agent | M | Check that the tests catch a deliberately broken rule | Run `cargo mutants --workspace` | Each survivor is fixed or recorded as equivalent |
| B-13 | Finish the Kani proofs that `ascii_to_string` slows | agent | M | The three whole-request invariant proofs and `a_written_mcp_value_reads_back_unchanged` do not finish. The header of `crates/token/src/canonical_kani.rs` puts the cost in `ascii_to_string` building a `String` from symbolic bytes | Stub `ascii_to_string` | Each of the four proofs verifies or lists why it cannot, and the proofs row in `docs/what-it-does.md` says so |
| B-34 | Run the Kani rule-layer proofs on GitHub | agent | M | The header of `crates/token/src/canonical_kani.rs` says the rule-layer proofs are what a regression gate should run, but AGENTS.md makes them a manual Linux-only check. Nothing runs them when `canonical.rs` changes | Time each rule-layer proof that finishes on a Linux runner. Add a separate workflow job, not part of the required `Verify` check, with Kani pinned, that runs them on pull requests that change `crates/token/src/canonical*.rs` and once a week | The job runs every finishing rule-layer proof and passes, and a deliberately broken rule makes it fail (shown in the pull request) |
| B-11 | Language bindings | agent | L | The library is Rust only | Start with Python. `pyo3` uses proc-macros and may pull in a build script, so add each build-script crate to `deny.toml` by name, as AGENTS.md says, and keep the binding outside `crates/` | One binding passes the shared vectors |
| B-49 | Decide whether to publish the crates | maintainer | ? | Publishing to crates.io would make a merge ship to other people. The names `token`, `seal` and `gate` are taken there ([notes](purnell-maneuver-notes.md)) | The maintainer picks one: publish after signed tokens ship (B-8) as `purnell-maneuver-token`, `purnell-maneuver-seal` and `purnell-maneuver-gate` (recommended), publish now under those names, or stay unpublished | The choice is recorded in the notes, and a yes adds a row for the release workflow |

## Needs definition

| # | Item | Who | Effort | Description | Next step | Done when |
|---|---|---|---|---|---|---|
| B-29 | Sign tokens on the sealing side | agent | M | Add the function that signs a caveat set, a run id and a latest-valid time with a caller's key, deterministically (SIG-10). Where it lives is Q-2 | Missing: the design section, which fixes the bytes to sign. Blocked by B-27. Blocks B-8. | The same key and set always give the same token, the signature counts toward `MAX_TOKEN_BYTES` (SIG-12), and the signed bytes start with the label (SIG-9) |
| B-8 | Verify signed tokens and retire unsigned ones | agent | L | A token proves nothing about who wrote it today. Verification in `token::present` (D-3), the new `Denial` cases and the retirement of `v1` and `v2` go in one change, because SIG-16 allows no period where both are accepted | Missing: the design section and the signing side. The same change updates the README, the `try` example, AGENTS.md and `docs/what-it-does.md`, as SIG-16 says. Blocked by B-29. Blocks B-30. | The known-gap test (a hand-written canonical token is allowed) flips to a denial under a new name, `v1` and `v2` deny with a named case, and SIG-1, 3, 4, 6, 7 and 12 each have a passing test |
| B-30 | Shared vectors for signed tokens | agent | M | SIG-15 asks for signed-token vectors in `testdata/vectors/`, made with keys marked test-only, including an edited signature and a second spelling of one. A binding in another language checks its answers against them | Missing: the signed format, which B-8 builds. Blocked by B-8. | `crates/gate/tests/vectors.rs` reads the new file, and every good and bad case gives its recorded answer |
| B-38 | Run the backlog check in the gate | agent | ? | The backlogs kit's check script wants a two- or three-letter ID prefix and no Effort column, and this file uses `B-` and has Effort. The kit's next format is due soon, and this file moves to it once, in its own pull request | Missing: the kit's next format on its main branch. When it lands, migrate this file and the archive in one pull request | The check runs in the local hooks and in CI and passes on `main` |
| B-40 | Record which listener a request arrived on | agent | ? | `docs/what-it-does.md` (not yet) says one gate in front of two listeners can allow a destination learned on the wrong one, and suggests recording the socket's local port as its own fact | Missing: whether the listener port joins the existing caveat kinds or needs a new kind. A reader can take the port from Envoy's `destination` address ([notes](purnell-maneuver-notes.md)), once B-9 builds one | A destination learned on one listener is denied on the other |
| B-41 | Path templates | agent | ? | `docs/what-it-does.md` (not yet) says `/orders/7` and `/orders/8` each need their own caveat, and a template kind could cover both | Missing: the template rules, and the proof the page asks for that the kind is a tightening | Missing until the rules exist |
| B-44 | Import destinations from an API specification | agent | ? | `docs/what-it-does.md` (not yet) plans taking the operations a specification declares through the same canonicalizer, and reviewing them like a learned set | Missing: which specification format first, and where the code lives, since the core does no I/O. A templated path such as `/orders/{id}` needs a template kind, so this waits on B-41 | Missing until the design exists |
| B-42 | Query facts an API opts into | agent | ? | The query is dropped, so an API that picks its action from the query string cannot be limited per action. `docs/what-it-does.md` (not yet) plans query facts a deployment opts into, by name, for one API | Missing: which query facts, how they are named, and the canonical form of each | Missing until the rules exist |
| B-43 | Tokens that carry a reference to their set | agent | ? | A token carries its whole list and must stay under its byte limit. `docs/what-it-does.md` (not yet) plans a token that carries a reference, with the set fetched another way | Missing: the design. One candidate: the token signs a SHA-512 digest of the set, the caller fetches the set and passes it in, and `present` checks the digest. `ed25519-compact` already exports SHA-512 | Missing until the design exists |
| B-35 | Make the IPv6 spelling proof finish | agent | ? | `every_ipv6_address_has_exactly_one_accepted_spelling` in `crates/token/src/canonical_kani.rs` does not finish: `write_ipv6` calls `format!` eight times. Its comment rules out fixing fewer groups, because then it no longer covers every address | Missing: a way to cut the formatting cost that keeps the claim about every address, such as a proved hand-written hex writer | The proof verifies, and the proofs row in `docs/what-it-does.md` says so |
| B-45 | A TypeScript binding | agent | ? | `docs/what-it-does.md` (not yet) plans Python and TypeScript bindings, and B-11 starts with Python. `wasm-bindgen` uses proc-macros, which AGENTS.md says need checking by name | Missing: the first binding (B-11), so this one can follow its layout | Missing until B-11 sets the pattern |

## Research

Ideas to try. Each one ends in tests or a written result, not a feature. Same columns as above.

| # | Item | Who | Effort | Description | Next step | Done when |
|---|---|---|---|---|---|---|
| B-19 | Search for a way past the check | agent | M | The tests and fuzzing try inputs without learning from a near-miss | Run agents that start from a token listing one path, share what they find on one board, and try to get any other request allowed | Each way past the check becomes a failing test and a fix, or the run records every spelling it tried |
| B-46 | Measure the cost of filling in the default port | agent | M | `docs/what-it-does.md` (not yet) says whether to keep the default-port rewrite is undecided, and its cost is not known. Dropping it brings false refusals of its own | Count, over the WHATWG URL test data and other real request samples, how many requests each choice would refuse | A written result gives both counts and a recommendation |

## What I'd do next

1. Set up the automatic pull request reviewer (B-23). Its GitHub app already has access here.
2. Merge the signature library choice (B-24), then answer Q-2 and Q-3 (B-25, B-26) and write the design (B-27).
3. Add the first request reader (B-9).
4. Add a check service (B-10).
