# scripts

- `check_backlog.py` checks the three backlog files.
- `check_backlog_bites.py` shows that `check_backlog.py` refuses a broken row, on a copy. `test_check_backlog_bites.py` tests it.
- `lab_tests.py` runs every Python test under `lab/`, one process per folder and up to four at once, in the pre-push hook and in CI. `test_lab_tests.py` tests it. It times every test and holds each one to its budget, from `time_budget.py` (tested by `test_time_budget.py`): 100 ms for a unit test, 1 s for an integration test, which starts a process, binds a socket, or needs WSL, srt or a model. A unit test is judged on the CPU time its process spent on it, and also fails above 1 s of wall-clock time; an integration test is judged on wall-clock time. So a unit test that mostly waits, on a sleep, the disk, a lock or a child process, passes up to 1 s of wall-clock time. Timing is noisy, so a new test fails only above twice its budget. Mark one with `integration = True` on its class or a `test_integration_` name prefix. `time_budget_allowlist.json` names the tests over budget today; it may only shrink, so delete an entry when its test is fixed.
- `mutants.py` runs mutation tests on the code a diff changes. `test_mutants.py` tests its rules.

## Mutation tests

A mutation test breaks one piece of code on purpose, such as `==` turned into `!=`, and runs
the tests. If a test fails, the tests caught it. If they all pass, the broken code survived,
and the tests do not pin that line.

```sh
python scripts/mutants.py --diff origin/main
```

That mutates only the lines changed since the merge base with `origin/main`, working tree
included. Add paths after the base to narrow it, such as `lab/principal`. It prints at most 10
lines and writes everything else to `target/mutants/<time>/`. Read `summary.json` there for
every mutant, and the tool's own logs beside it.

Each changed Rust crate gets one run of [cargo-mutants](https://mutants.rs/) on its changed
lines, with its own tests run through [nextest](https://nexte.st/). Its settings are in
`.cargo/mutants.toml` and the `[profile.mutants]` build profile in `Cargo.toml`. Each changed
Python file under `lab/` or `scripts/` (not a `test_*.py` file) gets one run of
[poodle](https://pypi.org/project/poodle/) on its changed lines, with the `test_*.py` files in its
own folder run by unittest. poodle and its dependencies are pinned in `scripts/mutants-py/`.

`--jobs N` sets how many builds or test runs go at once (default 2). A run is CPU-heavy: run one
at a time, never beside other heavy work.

`--shard K/N` runs only shard K of N, counting from 0, so a run too long for a time cap splits
into N runs: `--shard 0/2`, then `--shard 1/2` (for N of 3: `0/3`, `1/3`, `2/3`). Each shard holds every N-th mutant
(cargo-mutants' own `--shard` with `--sharding round-robin`, and the same split of poodle's
list in `in_diff`), so the shards share the slow mutants evenly. Each shard is scored on its
own; the code is fully checked only when every shard has run.

`--rerun SUMMARY` makes a re-run cheap after a review round. Give it the `summary.json` of an
earlier run, and each Python file tests only that run's mutants that were not killed, plus every
mutant on a line changed since the run (found by comparing the file with the copy the run kept
in `sources/` beside its summary). Kills on unchanged lines carry over, so the score still
covers the whole file; this assumes the tests were only added to, not weakened. A new or
changed source line gets all its mutants. Rust crates run in full. A run that did not score every file in full (a red baseline, or a `--shard`
run) cannot be a base for `--rerun`, and `--rerun` cannot be combined with `--shard`; both stop with
exit 2. A file whose earlier result was a tool failure runs in full.
Each summary records the lines it mutated in each Python file (`diff_lines`). A rerun with a wider
diff, such as another base, mutates every diff line the earlier run did not cover, and a summary
without that record is refused.

### On GitHub

`.github/workflows/mutation.yml` runs the same command on a Linux runner with 4 jobs. Start it by
hand on a pushed branch, with or without paths:

```sh
gh workflow run mutation.yml --ref BRANCH -f paths="lab/jobs lab/principal"
```

The run fails on every exit code but 0, and its summary page names the code. The full output is
kept as the `mutants` artifact for 14 days. The branch must hold the workflow file.

Three paths have tests that only Windows runs, so mutate them on Windows: `lab/guard`,
`lab/runner/setup_facts.py` and `scripts/lab_tests.py`. The runner has no srt, no GPU and no model
either, so tests that need one are skipped there. A mutant that survives on one system and not the
other is a finding: a test on one of them is missing or skipped.

### Install

```sh
cargo install --locked cargo-mutants --version 27.1.0
cargo install --locked cargo-nextest --version 0.9.152
```

The Python side needs [uv](https://docs.astral.sh/uv/). On first use, `mutants.py` runs
`uv run --locked`, which installs the exact wheels and hashes in `scripts/mutants-py/uv.lock`
into `target/mutants-py-venv-<platform>/`. That project allows wheels only (`no-build`), and a version must
be 7 days old before `uv lock` picks it (`exclude-newer`).

### How it scores

- The unmutated tests run first. If they fail, nothing is scored and the run exits 3.
- Only an exit code that means a test failed counts as a catch: 100 from nextest, and 1 from
  the unittest runner inside `mutants.py`. Any other exit is an error.
- A catch whose test output shows a fault in the machine is an error too: a port already in
  use, too many open files, a full disk or no memory. So is a build that fails without a
  compiler error in the source. Each error is rerun once. If any remain, no score is printed
  and the run exits 3.
  A test that asserts on a fault phrase cannot score a catch, on the Python or the Rust side:
  its own failure text reads as a machine fault, so keep such phrases out of assertion messages.
- A timeout is never a catch. A test run may take 5 times the baseline's time, and at least
  45 seconds. Each timed-out mutant is retested once with three times both limits.
- A mutant with no result counts as not killed, so the score reads "at least X%".
- A mutant that does not compile is unviable. It is counted, not scored.

Exit codes: 0 every scored mutant was killed, 1 a mutant survived, timed out or has no result,
2 a usage error, 3 an error or a red baseline, 4 nothing was mutated and scored. Exit 4
means the diff selected no crate or file, or no mutant on its lines could be scored, so check
the base and the paths. The diff is read in one fixed form whatever git config says: no user
or system config is read, and the command line sets every diff option the repo's own config
could change. Each hunk must add up to the counts in its header, or the run stops with exit 3.
A path git has to quote (a non-ASCII byte, a quote, a backslash or a control character) also
stops the run with exit 3 and names the path, rather than skipping the file. So does a
changed Python file holding a lone carriage return, a vertical tab, a form feed, \x1c to \x1e,
\x85, U+2028 or U+2029. Python or poodle counts lines at those characters and git does not, so
the mutants would land on the wrong lines. Write them as escapes instead.

### A survivor

Fix it with a test that fails on that mutation. If the mutation cannot change behaviour (an
equivalent mutant), skip it by its exact name in `.cargo/mutants.toml`'s `exclude_re`, with a
one-line reason above it. In Python, put poodle's `# nomut: <Mutator>` on the line (such as
`# nomut: String`), which skips only that kind of mutant there, or `# pragma: no mutate` to skip
them all, with the reason in a comment just above. Never skip a whole file or function.

### Why poodle, and the two small additions

The maintainer's rule is an established tool first. For Python, mutmut 3 does not run on
Windows (it asks for WSL), mutmut 2 and cosmic-ray need a source build of themselves or a
dependency, which the wheels-only rule refuses. poodle 1.4.0 installs from wheels and runs any
test command. Two gaps remain, each closed through poodle's own extension points:

- poodle has no diff filter. `in_diff` in `mutants.py` is a poodle mutator (its `add_mutators`
  hook) that runs poodle's own mutators and keeps only the changed lines.
- poodle counts every failing test exit as a catch and keeps no output for it. So its test
  command is `mutants.py --unittest DIR`, which runs unittest and exits 3, not 1, when a test
  failed because of the machine. poodle then reports it as an error with the output attached.

### Cost

A Rust mutant costs one incremental build of its crate plus one test run. The run's
`outcomes.json` holds each phase's time. A Python mutant costs one unittest run of its folder.
