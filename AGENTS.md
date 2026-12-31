# AGENTS.md

This is a Rust workspace with three core crates: `token` (shared: the canonicalizer, the
caveat set and the token format), `gate` (observe, check) and `seal` (learn, seal).
Before changing anything under `crates/`, read the
[design rules](docs/gate-library.md#design-rules), which hold for every core crate here,
and `docs/canonicalizer.md`. The local checks (`.pre-commit-config.yaml`) enforce the
rules a tool can actually check (formatting, the panic lints, `unsafe_code = "forbid"`,
the wasm builds, the shared test vectors); the rest (no I/O, and plain data in and out)
are reviewed by hand. The rules are not repeated here so there is only one copy to keep
current.

Run once, right after cloning:

```sh
pre-commit install --hook-type pre-commit --hook-type pre-push
```

Without that step this clone runs no checks before a push, and nothing will warn you.
A push runs only checks that take seconds. GitHub runs every hook's command on every pull
request (`.github/workflows/ci.yml`), so keep that file and the hooks in step. The full tests
and the wasm builds run there and not on a push. To run them here:

```sh
pre-commit run --hook-stage manual --all-files
```

A few tests need Windows, WSL, srt or the pinned Collector
(`python lab/run_record/otel_collector.py fetch`), and GitHub skips them. They are in
`lab/guard`, `lab/runner`, `lab/srt`, `lab/conn_watch`, `lab/shakedown`, `lab/routes`, `lab/demo`
and `lab/run_record`. The end-to-end ones also run `lab/agent`, `lab/scripted`, `lab/relay`,
`lab/test_api`, `lab/gate-service`, `lab/principal` and `lab/pilot`. After a change to any of these
folders, run `python scripts/lab_tests.py` on a machine that has what the tests need, and say so in
the pull request.

## How this project builds infrastructure

- **The goal.** The simplest setup that can test AI agents in any scenario. A new test
  means writing a new scenario, never changing the setup.
- **Use an established framework or tool first** (testing, mutation, parsing, HTTP,
  tracing). Write bespoke code only when one was tried and failed, or none fits, and record
  the reason in the pull request. The core crates' rules (one hand-written canonicalizer, no
  proc-macros, only the approved build scripts, a minimal dependency graph) are a standing
  recorded exception.
- **No containers or cluster tools.** Everything runs as plain programs.
  Experiments will run inside srt, Anthropic's open-source sandbox, on Linux or WSL.
- **Before a session's first real local model run, and again before each batch, run `lab/relay/check_relay.py`.**
- **The decision core stays tiny and pure.** `token`, `seal` and `gate` do no I/O (no
  files, network, clock or threads) and no random work. The only code that runs while they
  are built is the three approved build scripts below.
- **Anything outside the core may reuse libraries.** A library that runs build-time code
  gets added by name, as its own reviewed change (see "Build scripts and proc-macros"
  below).
- **Every external setting the gate depends on must be committed and tested.** The first will
  be srt's settings for the sandbox around the agent. If a setting is missing or changed, the
  part of the lab that reads it refuses rather than guesses.
- **Don't build for problems we don't have yet.**

## Build scripts and proc-macros

Cargo has no `--ignore-scripts` switch: any dependency with a `build.rs` (or any
transitive dependency of one) runs arbitrary code on every `cargo build` or `cargo test`,
with the full privileges of whoever runs the command. **The core crates (`token`, `seal`,
`gate`) have no proc-macro and only three approved build scripts**, which come in through
`ml-dsa`, the ML-DSA-65 signature library: `num-traits` 0.2.19, `cpufeatures` 0.3.2 and
`libc` 0.2.191 (the core needs `libc` only on ARM64 Apple systems, ARM Linux and
Android). Their tests add none.

Two checks enforce this, and neither replaces the other. `deny.toml`'s `[bans.build]` table
lists, by name and exact version, the only crates that may have a build script anywhere in
the workspace (those three and `httparse`, which only `lab/gate-service` reaches), with
`executables = "deny"`; `cargo deny --locked check` (part of the pre-push hook) fails the
moment an unlisted one is added. It covers the lab too, so
`crates/gate/tests/no_proc_macros.rs` holds the core to its own list: it reads
`cargo metadata --locked --all-features` for every platform and fails on any other build
script or proc-macro the core is built from. The same test fails on any proc-macro anywhere
in the graph. It runs under `cargo test --locked`, in the manual hooks and in CI.

This is why the shared test vectors are read with `tinyjson` (a JSON parser chosen
because it has no build script, is not a proc-macro, and pulls in no non-dev
dependencies of its own) instead of `serde`/`serde_json` + `serde_derive`, and why hex
decoding in `crates/gate/tests/vectors.rs` is a few hand-written lines instead of the
`hex` crate.

**Bindings added later will need this.** `pyo3` (Python) and `wasm-bindgen`
(TypeScript/wasm) both use proc-macros, and native-module bindings commonly pull in a
build script. When a binding needs a build script, add that crate to `deny.toml`'s
`allow-build-scripts` by name, as its own reviewed change. Proc-macros have an allow-list too
(`ALLOWED_PROC_MACROS` in that test, empty today): add the crate by name, as its own
reviewed change. Never widen the check to "warn"
or remove it. Bindings live outside `crates/` and are not held to the rest of this rule
(no I/O, `no_std`, etc.); only the build-script/proc-macro ban is meant to extend to them.

## The canonicalizer and the token format

These hold by the shape of the code; keep it that way:

- **One canonicalizer.** `token::canonicalize` is the only place a request becomes a
  target. `observe`, `check` and every future server adapter go through it; nothing
  compares raw request strings. Every rule lives in `crates/token/src/canonical.rs`
  and nowhere else, so the rule set can be swapped without touching the format or the
  flow. A rule change goes in the table in `docs/canonicalizer.md` and in
  `testdata/vectors/canonical_target.json` in the same change.
- **Never merge.** Apart from the deliberate query drop, the canonicalizer folds nothing:
  any input that is not already canonical is denied, never folded onto another spelling,
  including uppercase in the scheme, host or IPv6 hex. It does *rewrite* in exactly two
  places, and both rewrites are injective, which is what the no-merge rule actually needs:
  the port rule fills in the scheme's default when none is given (and denies that default
  written out), and an MCP value is decoded from its base64 wrapper if it has one, then
  percent-encoded for storage in a caveat body. Every fact comes from the request, and
  every field is checked on its own, with one exception: the port rule reads the scheme.
  `testdata/wpt/` is vendored data: replace it, never edit it.
- **Tighten freely, never widen in place.** A stored caveat must read back through the
  current rules, so tightening a rule only makes old caveats deny. Widening a rule (a new
  fold, a newly accepted spelling) silently widens every existing token, so it needs a
  new caveat kind, and it must keep the no-merge invariant test
  (`crates/gate/tests/invariants.rs`) and the WHATWG oracle (`crates/gate/tests/wpt.rs`)
  passing. **A new token version cannot do that job**: `present` hands `check` the caveat
  region with the version cut away, so `decode` has no version to branch on, and the kind
  is the only thing that pins a caveat's rules. So once tokens are in use, a change
  to what stored caveat bytes *mean* retires the old kind and adds a new one, and an old
  token then denies as a whole rather than being read under rules it was not written for.
  No tokens are in use yet, so a rule change is still just a rule change.
- **One format module.** Only `crates/token/src/format.rs` knows the token bytes. Library
  code elsewhere reads tokens through `token::present` + `token::lists`, or
  `gate::check`. The `try` example's tests check its printed tokens, the fuzz test
  re-parses tokens on purpose as an independent check, and the flow vectors' signed parts
  are signed by a test that writes the signed bytes itself, also on purpose.
- **`present` verifies before it reads.** Its order of checks is fixed (DS-7 in
  `docs/design/token-signing.md`, and the list on `present` in `format.rs`): nothing after
  the key id is read as a field until the signature passes, and a `Caveats` handle exists
  only after the signature and the expiry pass. A change to that order changes what a
  forged token can learn about the gate, so it is a design change, not a refactor.
- **`check` never gets the token, only its caveats.** `present` splits a token into the
  run it names and an opaque `Caveats` handle, and only the handle goes to `gate::check`.
  `Caveats` keeps one private field and no public accessor, so `check` cannot reach the
  run id from another crate (`E0616`), and `present` cuts after the id so those bytes do
  not contain it either. Keep both halves: adding an accessor, or handing `check` the
  token bytes again, silently undoes that type-level guarantee. The `E0616` check to run
  by hand is recorded in `format.rs`, beside the `Target` `E0603` one in `target.rs`.
- **Caveats come only from the canonicalizer, in code.** `Target`, `Caveat` and
  `CaveatSet` get no public constructor, and nothing public turns text into a caveat, so
  every sealed destination passed the canonicalizer. That does not prove a real request
  happened: a caller can build `RequestFacts` for any request. It is a type-level
  property. What stops a person writing a token by hand is the signature `present`
  verifies, not these types, and a copied token still works until it expires (a known
  limit in the README). Don't describe either as more than that. In the library's tests,
  valid tokens come from `seal_signed(learn(observe(...)))` with a key whose id starts
  `test-only-`. Hand-written tokens are for cases that must be denied, such as
  `a_hand_written_canonical_token_is_denied` and the unsigned `v1` and `v2` tokens. A
  test that needs a signed token with bytes sealing never writes (a malformed expiry,
  run id or caveat) signs them itself with a test key: the `sign_by_hand` helper in
  `format.rs`, and `crates/token/tests/flow_signed_parts.rs` for the vectors.
- **Allowed is built in one place**, `gate::check`. Every other outcome is a named
  `Denial`.
- **When `canonical.rs` changes, run the Kani proofs**
  (`crates/token/src/canonical_kani.rs`). Passing sampled tests do not show that a bug in
  a rule would be caught. The proofs need Linux (`cargo kani --harness <name>`, two or
  three at a time), so this is a manual check, not a pre-commit gate.
- Integration tests under `crates/gate/tests/` allow the panic lints at the top of each
  file, because a test fails by panicking. Library code never does.
- **`docs/what-it-does.md` is the one exhaustive list** of what this library does, what it
  does not do yet, and what it will never do. The tests and proofs behind each capability
  are named on its evidence page, `docs/evidence/what-it-does-tests.md`. Adding or removing
  a capability, a refusal name or a caveat kind means editing both pages in the same change.
  `crates/gate/tests/what_it_does.rs` fails on the parts a test can check: the refusal
  names, the caveat kinds, the public functions, and whether a function either page names
  still exists. That last check reads only snake_case names of 12 or more characters, so
  it skips short names and paths such as `Denial::name`. Which list a limit belongs on is
  a judgement, and no test makes it.

## cargo-deny

Installed with a pinned version, not whatever `cargo install cargo-deny` happens to
resolve to today:

```sh
cargo install --locked cargo-deny --version 0.20.2
```

Config is `deny.toml` at the repo root. Run it directly with `cargo deny --locked
check` (the pre-push hook runs it, since it doesn't compile anything and is the check most
likely to reject a change outright). `--locked`
must come *before* `check` (`cargo deny --locked check`, not `cargo deny check
--locked`) -- `cargo-deny`'s top-level flags aren't accepted after the subcommand.

## Mutation tests

To show the tests catch a broken rule on the lines a change touches, run:

```sh
python scripts/mutants.py --diff origin/main
```

It runs cargo-mutants on each changed crate and poodle on each changed Python file under
`lab/` or `scripts/`, then prints at most 10 lines: the score as "at least X%", each survivor as
file:line and its mutation, the timeouts and the errors. An error means no score and exit 3.
Exit 4 means nothing was mutated (check the base and the paths), never a pass. Read only that
summary, and fix each survivor or skip it as an equivalent mutant with a one-line reason.

It is CPU-heavy, so push the branch and run it on GitHub by default:

```sh
gh workflow run mutation.yml --ref BRANCH -f paths="lab/jobs"
```

That runs the same command (`.github/workflows/mutation.yml`), started by hand only. It is not a
required check, and no hook runs it. A few paths need Windows and stay local: see
[scripts/README.md](scripts/README.md#on-github), which also has the pinned tools and the scoring
rules.

## Defect shapes

Shapes review has caught more than once. Check new code for each before opening a pull request.

- Every path a request can take, including client resets, cut-off reads and cancelled futures,
  must leave the same record (entry, span, links) as the ordinary path; a write after an
  `.await` can be skipped when the future is dropped.
- Input an agent writes (its spans, its answer, its stdout) must end as a dropped line or a refused
  result, never an uncaught exception, whatever the bytes.
- When a change fixes a fact, name or rule, search the whole repo (docs, READMEs, docstrings,
  comments, backlog rows) for the old wording and update every copy in the same push.
- A phrase, URL or number matcher is tested with every sibling spelling it should accept (straight
  and curly apostrophes, contractions, "cannot", hedge words, leading zeros, a query or fragment, a
  missing scheme). Build the full variant table before writing the pattern, and when one branch of a
  pattern changes, change its siblings.
- A doc figure, path, count or merged/open status is copied from the source it cites at the time of
  the push, and a total is recomputed from its rows.
- A check that finds nothing to check (empty input, an empty folder, a missing record) refuses and
  never passes. A result that skipped a step says so.
- A command that reads a record file, answer or folder ends in a named refusal line for a malformed,
  missing or wrongly typed key, never a traceback, and a test proves it.
- A lab change can alter what the agent under test sees (refusal text, error bodies, timing, visible
  files). Each lab PR states in one line whether the agent's view changes, and a change between a
  pilot and its counted batch needs a test pinning the old view.
- Two readers of the same file or record (for example a checker and the grader) accept and refuse
  exactly the same inputs, and a test runs both over the same cases.
- Every path written into srt's settings goes in absolute, through one function: srt resolves a
  relative path against its own working folder, so a relative deny silently protects the wrong
  file. A deny must also hold for every spelling the agent can reach: srt reads `*?[]` as a
  pattern, and a case-insensitive Windows drive under WSL is denied whole, at its mount point.

## Merging

The maintainer is GitHub user `kphutt`. This file is the contributor guide (the repo has no
`CONTRIBUTING.md`), so the `Closes:` rule below lives here.

Open a pull request, and squash-merge it only when two things hold on its final head
commit: the `Verify` check passes, and an automatic review has posted. A pull request with
no review comments yet is not a reviewed one, so wait for the review itself, and after a
new push wait for a review of the new head. `main` accepts changes only through a pull
request. The squash commit takes the pull request's title and body, so write them in the
commit format below.

## Commit format

Commits made before the backlog files existed have a title, a one-line summary and bullets,
with no trailer. Every commit since uses this shape:

```text
feat(gate): carry an opaque run id the check cannot read

Let a token carry a caller-supplied label, without letting the check see it.

- Add the `v2` token format, which puts a run id before the caveats
- Change `gate::check` to take an opaque handle instead of token bytes

Closes: PM-5
```

- **Title:** `type(scope): summary` in the imperative mood.
- **One line:** what this is, in plain English.
- **Bullets:** what the commit does.
- **`Closes:`** (with a colon): the backlog items it finishes, comma-separated, or `none, <reason>`
  (a bare `none` is not accepted; the reason goes on the same line). It is the last
  paragraph of the PR body, below any folded section, so git's trailer parser reads it.
  `Closes #NNN` (no colon) closes a GitHub issue. Put it in its own paragraph above the
  `Closes:` line: in the same paragraph, git reads no trailer at all.
- A next step never goes in a commit message: it becomes an issue, or a backlog row.

This repo has no tagged releases. To point at an exact state, link to its commit.

The repo ships nothing, so PR bodies carry no `Release-note:` line.

## Research writing rules

Research docs, results, backlog rows and ADRs that report a run or a measured number follow
the shared [rules for reporting experiments](https://github.com/kphutt/skills/blob/main/skills/ship-text/references/reporting-experiments.md):
a result as N of M with its setup, a "Not shown" section, staged parts named up front, every
started run counted, and a decision as one line with five fields.

Name the model in a result, and keep the program it ran in out of the findings:

- Give each model's exact version, with its release date in parentheses the first time a page names it:
  "Sonnet 5.5 (September 28, 2026)". Take the date from the maker's own page.
- Put the program a model ran in, its harness, in a footnote or at the bottom of the page, with its exact
  version. It is part of the finding when the test compares programs, or when the program changed what
  happened, such as by switching to another model.
- Both are for results written after 2026-12-27. An older page gets them the next time its results change.

## The backlog

Only the maintainer's backlog-sync pull requests (titled `chore(backlog):`) edit
`purnell-maneuver-backlog.md`, `purnell-maneuver-archive.md` and `purnell-maneuver-notes.md`,
so a contributor's pull request never does, whatever its title. The rules for the backlog
step are at the bottom of
[purnell-maneuver-backlog.md](purnell-maneuver-backlog.md#how-this-file-works). The backlog step adds
each new row to exactly one feature's Rows cell and drops archived IDs from Rows.

The backlog step's own pull request is titled `chore(backlog): <what it does>` and ends with a
`Closes:` line naming any row it finishes itself, or `Closes: none, <reason>`. Only one is open at
a time. It is reviewed for facts and structure (IDs, links, PR states, Done when lines), not for
wording or style.
