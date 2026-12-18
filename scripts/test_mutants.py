"""Tests for scripts/mutants.py: the scoring rules, each shown on a deliberately broken run.

Run with `python -m unittest discover -s scripts -p "test_*.py"`.
"""

from __future__ import annotations

import ast
import datetime
import errno
import io
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import textwrap
import tomllib
import types
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import mutants as mu  # noqa: E402

NAME = "crates/seal/src/lib.rs:46:5: replace seal_signed -> Result<String, SealError> with Ok(String::new())"
NAME_2 = "crates/seal/src/lib.rs:50:9: replace == with != in check"


def outcome(name: str, summary: str, test_status=None, log_path="log/a.log") -> dict:
    line = int(name.split(":")[1])
    phases = [{"phase": "Build", "process_status": "Success"}]
    if test_status is not None:
        phases.append({"phase": "Test", "process_status": test_status})
    return {
        "scenario": {"Mutant": {"name": name, "file": "crates/seal/src/lib.rs", "span": {"start": {"line": line}}}},
        "summary": summary,
        "log_path": log_path,
        "phase_results": phases,
    }


BASELINE_OK = {"scenario": "Baseline", "summary": "Success", "phase_results": []}
TEST_HEADER = "*** cargo nextest run --locked --package=seal@0.1.0\n"


def rust(outcomes: list[dict], log: str = "", planned=None):
    return mu.classify_rust("seal", {"outcomes": [BASELINE_OK, *outcomes]}, lambda _: log, planned or [])


def m(status: str, key: str = "k", line: int = 1) -> mu.Mutant:
    return mu.Mutant("rust", "seal", key, "f.rs", line, "replace x", status)


class Score(unittest.TestCase):
    def test_reads_at_least_and_rounds_down(self):
        label, killed, scored = mu.score([m(mu.KILLED, "a"), m(mu.KILLED, "b"), m(mu.SURVIVED, "c")])
        self.assertEqual((label, killed, scored), ("at least 66.6%", 2, 3))

    def test_a_mutant_with_no_result_counts_as_not_killed(self):
        label, _, scored = mu.score([m(mu.KILLED, "a"), m(mu.MISSING, "b")])
        self.assertEqual((label, scored), ("at least 50.0%", 2))

    def test_a_timeout_is_never_a_catch(self):
        label, killed, _ = mu.score([m(mu.KILLED, "a"), m(mu.TIMEOUT, "b")])
        self.assertEqual((label, killed), ("at least 50.0%", 1))

    def test_any_error_means_no_score(self):
        self.assertEqual(mu.score([m(mu.KILLED, "a"), m(mu.ERROR, "b")]), (None, 0, 0))

    def test_unviable_is_not_scored(self):
        self.assertEqual(mu.score([m(mu.KILLED, "a"), m(mu.UNVIABLE, "b")])[:2], ("at least 100.0%", 1))

    def test_exit_codes(self):
        self.assertEqual(mu.exit_code([m(mu.KILLED)], False), 0)
        self.assertEqual(mu.exit_code([m(mu.KILLED), m(mu.UNVIABLE, "u")], False), 0)
        for status in (mu.SURVIVED, mu.TIMEOUT, mu.MISSING):
            self.assertEqual(mu.exit_code([m(mu.KILLED), m(status, "x")], False), 1, status)
        self.assertEqual(mu.exit_code([m(mu.SURVIVED), m(mu.ERROR, "x")], False), 3)
        self.assertEqual(mu.exit_code([], True), 3)
        self.assertEqual(mu.exit_code([m(mu.ERROR)], False), 3)


class Summary(unittest.TestCase):
    def test_never_more_than_ten_lines(self):
        many = [m(mu.SURVIVED, str(i), i) for i in range(40)]
        lines = mu.summary_lines(many, ["rust seal"], [], "target/mutants/x/summary.json")
        self.assertLessEqual(len(lines), mu.MAX_LINES)
        self.assertIn("score: at least 0.0% (0 killed of 40; 0 with no result)", lines)
        self.assertTrue(any("more" in line for line in lines))
        self.assertTrue(lines[-1].startswith("full output: "))

    def test_counts_line_and_the_more_count(self):
        many = [m(mu.SURVIVED, str(i), i) for i in range(40)] + [m(mu.TIMEOUT, "t"), m(mu.UNVIABLE, "u")]
        lines = mu.summary_lines(many, ["rust seal"], [], "o")
        self.assertEqual(lines[2], "survived 40, timeouts 1 (retested once), errors 0, no result 0, unviable 1 (not scored)")
        self.assertEqual(lines[-2], "  ... and 36 more")
        self.assertEqual(sum(line.startswith("  survived") for line in lines), 5)

    def test_six_survivors_fit_without_a_more_line(self):
        lines = mu.summary_lines([m(mu.SURVIVED, str(i), i) for i in range(6)], ["rust seal"], [], "o")
        self.assertEqual(len(lines), mu.MAX_LINES)
        self.assertFalse(any("more" in line for line in lines))

    def test_only_unviable_mutants_have_no_score_and_exit_4(self):
        self.assertEqual(mu.score([m(mu.UNVIABLE)]), (None, 0, 0))
        lines = mu.summary_lines([m(mu.UNVIABLE)], ["rust seal"], [], "o")
        self.assertEqual(lines[1], "score: none, no mutant on the changed lines could be scored; exit 4")
        self.assertEqual(mu.exit_code([m(mu.UNVIABLE)], False), mu.NOTHING_SELECTED)

    def test_nothing_selected_says_why_and_exits_4(self):
        lines = mu.summary_lines([], [], [], "o")
        self.assertEqual(lines[0], "mutants on: nothing")
        self.assertTrue(lines[1].startswith("nothing to mutate: "))
        self.assertIn("check the base and the paths", lines[2])
        self.assertFalse(any(line.startswith("score") for line in lines))
        self.assertEqual(mu.exit_code([], False), mu.NOTHING_SELECTED)
        self.assertNotIn(mu.NOTHING_SELECTED, (0, 1, 2, 3))

    def test_errors_print_no_score(self):
        lines = mu.summary_lines([m(mu.KILLED, "a"), m(mu.ERROR, "b")], ["rust seal"], [], "o")
        self.assertIn("score: none, 1 error(s) remain after one rerun", lines)
        self.assertFalse(any("at least" in line for line in lines))

    def test_red_baseline_prints_no_score(self):
        lines = mu.summary_lines([], ["rust seal"], ["rust seal"], "o")
        self.assertFalse(any(line.startswith("score") for line in lines))
        self.assertIn("baseline not green", lines[1])

    def test_survivors_show_file_line_and_mutation(self):
        lines = mu.summary_lines([m(mu.SURVIVED, "a", 46)], ["rust seal"], [], "o")
        self.assertIn("  survived: f.rs:46 replace x", lines)


class ClassifyRust(unittest.TestCase):
    def test_a_test_failure_exit_is_a_catch(self):
        (got,), green = rust([outcome(NAME, "CaughtMutant", {"Failure": 100})], TEST_HEADER + "test x ... FAILED")
        self.assertTrue(green)
        self.assertEqual((got.status, got.line, got.file), (mu.KILLED, 46, "crates/seal/src/lib.rs"))

    def test_any_other_exit_is_an_error(self):
        (got,), _ = rust([outcome(NAME, "CaughtMutant", {"Failure": 101})])
        self.assertEqual(got.status, mu.ERROR)

    def test_an_environment_fault_in_the_test_output_is_an_error(self):
        log = TEST_HEADER + "thread 'binds' panicked: Os { code: 10048, kind: AddrInUse } (os error 10048)"
        (got,), _ = rust([outcome(NAME, "CaughtMutant", {"Failure": 100})], log)
        self.assertEqual(got.status, mu.ERROR)

    def test_a_fault_word_in_the_mutation_diff_is_not_read(self):
        log = "-    // address already in use\n" + TEST_HEADER + "test x ... FAILED"
        (got,), _ = rust([outcome(NAME, "CaughtMutant", {"Failure": 100})], log)
        self.assertEqual(got.status, mu.KILLED)

    def test_a_catch_with_no_readable_log_is_an_error(self):
        # Missing, unreadable, empty and no path all reach classify_rust as an empty log.
        for log in ("", "  " + chr(10)):
            with self.subTest(log=log):
                (got,), _ = rust([outcome(NAME, "CaughtMutant", {"Failure": 100})], log)
                self.assertEqual((got.status, got.detail),
                                 (mu.ERROR, "caught, but its test log is missing, unreadable or empty"))

    def test_no_baseline_outcome_is_not_green(self):
        _, green = mu.classify_rust("seal", {"outcomes": []}, lambda _: "", [])
        self.assertFalse(green)

    def test_an_unviable_build_with_an_environment_fault_is_an_error(self):
        log = "error[E0308]: mismatched types\n  --> crates/seal/src/lib.rs:46:5\nNo space left on device (os error 28)\n"
        (got,), _ = rust([outcome(NAME, "Unviable")], log)
        self.assertEqual(got.status, mu.ERROR)

    def test_missed_and_timeout(self):
        got, _ = rust([outcome(NAME, "MissedMutant", "Success"), outcome(NAME_2, "Timeout", "Timeout")])
        self.assertEqual([g.status for g in got], [mu.SURVIVED, mu.TIMEOUT])

    def test_unviable_needs_a_compiler_error_in_the_source(self):
        rustc = "error[E0308]: mismatched types\n  --> crates/seal/src/lib.rs:46:5\n"
        (got,), _ = rust([outcome(NAME, "Unviable")], rustc)
        self.assertEqual(got.status, mu.UNVIABLE)
        (got,), _ = rust([outcome(NAME, "Unviable")], "error: linking with `link.exe` failed: exit code: 1104\n")
        self.assertEqual(got.status, mu.ERROR)

    def test_a_planned_mutant_with_no_outcome_has_no_result(self):
        got, _ = rust([outcome(NAME, "CaughtMutant", {"Failure": 100})], TEST_HEADER, planned=[NAME, NAME_2])
        self.assertEqual({g.key: g.status for g in got}, {NAME: mu.KILLED, NAME_2: mu.MISSING})
        self.assertEqual([g.line for g in got if g.key == NAME_2], [50])

    def test_a_red_baseline_is_reported(self):
        red = {"scenario": "Baseline", "summary": "Failure", "phase_results": []}
        _, green = mu.classify_rust("seal", {"outcomes": [red]}, lambda _: "", [])
        self.assertFalse(green)

    def test_exact_regex_matches_only_its_name(self):
        pattern = mu.exact_regex(NAME)
        self.assertTrue(re.fullmatch(pattern, NAME))
        self.assertFalse(re.search(pattern, NAME + "x"))
        self.assertFalse(re.search(pattern, NAME.replace("46:5", "46:6")))
        self.assertEqual(mu.exact_regex("X-Y"), r"^X\-Y$")


class ClassifyPython(unittest.TestCase):
    @staticmethod
    def trial(line: int, code: str, desc=None) -> dict:
        mutant = {"lineno": line, "col_offset": 0, "end_lineno": line, "end_col_offset": 3,
                  "text": "x", "mutator_name": "Compare"}
        return {"mutant": mutant, "result": {"reason_code": code, "reason_desc": desc}}

    def test_reason_codes(self):
        report = {"mutant_trials": [
            self.trial(1, "Mutant Found"), self.trial(2, "Mutant Not Found"),
            self.trial(3, "Trial Exceeded Timeout"),
            self.trial(4, "Other, See Description", "E\n" + "=" * 300 + "\nenvironment fault: test_bind: OSError(98)"),
        ]}
        got = mu.classify_python("lab/x/x.py", report, [])
        self.assertEqual([g.status for g in got], [mu.KILLED, mu.SURVIVED, mu.TIMEOUT, mu.ERROR])
        self.assertEqual(got[3].detail, "environment fault: test_bind: OSError(98)")

    def test_a_planned_mutant_with_no_trial_has_no_result(self):
        got = mu.classify_python("lab/x/x.py", {"mutant_trials": [self.trial(1, "Mutant Found")]},
                                 [[1, 0, 1, 3, "x", "Compare"], [9, 0, 9, 3, "y", "Compare"]])
        self.assertEqual([(g.line, g.status) for g in got], [(1, mu.KILLED), (9, mu.MISSING)])


class Rerun(unittest.TestCase):
    def test_a_rerun_result_replaces_the_first(self):
        first = [m(mu.ERROR, "a"), m(mu.TIMEOUT, "b"), m(mu.KILLED, "c")]
        merged = mu.merge_rerun(first, [m(mu.KILLED, "a"), m(mu.SURVIVED, "b")])
        self.assertEqual([x.status for x in merged], [mu.KILLED, mu.SURVIVED, mu.KILLED])

    def test_a_rerun_with_no_result_keeps_the_error(self):
        merged = mu.merge_rerun([m(mu.ERROR, "a")], [m(mu.MISSING, "a")])
        self.assertEqual(merged[0].status, mu.ERROR)


class RunWithReruns(unittest.TestCase):
    """run_with_reruns against a fake tool that returns scripted results in order."""

    def run_fake(self, *results, shard=None):
        calls = []
        script = list(results)

        def fake(kind, *args, only=None, longer=False, shard=None):
            calls.append((only, longer, str(args[-2]), shard))
            return script.pop(0)

        real, mu.run_unit = mu.run_unit, fake
        try:
            extra = {"shard": shard} if shard else {}
            found, green = mu.run_with_reruns("rust", "seal", ("root", "seal", "diff", Path("out"), 2), **extra)
        finally:
            mu.run_unit = real
        return found, green, calls

    def test_a_first_run_names_no_mutants_unless_asked_and_a_tool_rerun_keeps_them(self):
        _, _, calls = self.run_fake(([m(mu.KILLED)], True, ""))
        self.assertEqual(calls, [(None, False, "out", None)])
        seen = []

        def fake(kind, *args, only=None, longer=False, shard=None):
            seen.append(only)
            return [], True, "boom" if len(seen) == 1 else ""

        with mock.patch.object(mu, "run_unit", fake):
            mu.run_with_reruns("rust", "seal", ("root", "seal", "diff", Path("out"), 2), only=["a"])
        self.assertEqual(seen, [["a"], ["a"]])

    def test_an_error_is_rerun_once_and_can_clear(self):
        found, green, calls = self.run_fake(([m(mu.ERROR, "a"), m(mu.KILLED, "b")], True, ""),
                                            ([m(mu.KILLED, "a")], True, ""))
        self.assertTrue(green)
        self.assertEqual([x.status for x in found], [mu.KILLED, mu.KILLED])
        self.assertEqual(calls[1][:2], (["a"], False))

    def test_an_error_that_stays_has_no_score(self):
        found, _, calls = self.run_fake(([m(mu.ERROR, "a")], True, ""), ([m(mu.ERROR, "a")], True, ""))
        self.assertEqual(len(calls), 2)
        self.assertIsNone(mu.score(found)[0])

    def test_a_timeout_is_retested_once_with_a_longer_limit(self):
        found, _, calls = self.run_fake(([m(mu.TIMEOUT, "a")], True, ""), ([m(mu.TIMEOUT, "a")], True, ""))
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[1][:2], (["a"], True))
        self.assertTrue(calls[1][2].endswith("-retest"))
        self.assertEqual(found[0].status, mu.TIMEOUT)

    def test_a_tool_failure_is_rerun_once_then_is_an_error(self):
        found, green, calls = self.run_fake(([], True, "crashed"), ([], True, "crashed"))
        self.assertTrue(green)
        self.assertEqual(len(calls), 2)
        self.assertEqual([x.status for x in found], [mu.ERROR])

    def test_a_red_baseline_scores_nothing(self):
        found, green, calls = self.run_fake(([], False, ""))
        self.assertEqual((found, green, len(calls)), ([], False, 1))

    def test_a_failed_tool_on_a_rerun_keeps_the_error(self):
        found, _, _ = self.run_fake(([m(mu.ERROR, "a")], True, ""), ([m(mu.KILLED, "a")], True, "crashed"))
        self.assertEqual(found[0].status, mu.ERROR)

    def test_a_shard_goes_to_the_first_run_and_its_rerun_only(self):
        _, _, calls = self.run_fake(([], True, "crashed"), ([m(mu.ERROR, "a"), m(mu.TIMEOUT, "b")], True, ""),
                                    ([m(mu.KILLED, "a")], True, ""), ([m(mu.KILLED, "b")], True, ""), shard=(1, 3))
        self.assertEqual([c[3] for c in calls], [(1, 3), (1, 3), None, None])

    def test_a_red_baseline_on_a_rerun_keeps_the_error(self):
        found, green, _ = self.run_fake(([m(mu.ERROR, "a")], True, ""), ([], False, ""))
        self.assertTrue(green)
        self.assertEqual(found[0].status, mu.ERROR)


class SharedRepo(unittest.TestCase):
    """A test on the one shared temp repo (shared_repo below). Each test reads its own folder
    by passing paths to the diff, and puts back any setting it adds."""

    STARTS_PROCESSES = True

    def setUp(self):
        self.root = shared_repo()
        self.config_file = self.root / ".git" / "config"

    def git(self, *args: str, config=()) -> str:
        flags = [part for key, value in config for part in ("-c", f"{key}={value}")]
        return subprocess.run(["git", *flags, *args], cwd=self.root, capture_output=True, text=True,
                              check=True).stdout

    def with_repo_config(self, key: str, value: str) -> None:
        """Add one setting to the repo's own config file until the test ends. Writing the
        file costs no git process."""
        saved = self.config_file.read_bytes()
        self.addCleanup(self.config_file.write_bytes, saved)
        section, _, name = key.rpartition(".")
        head, _, sub = section.partition(".")
        header = f'{head} "{sub}"' if sub else head
        with open(self.config_file, "a", encoding="utf-8") as f:
            f.write(f"[{header}]\n\t{name} = {value}\n")


class GitDiffIgnoresUserConfig(SharedRepo):
    """git_diff reads the same paths whatever the user's git config says."""

    CONFIGS = [("diff.mnemonicPrefix", "true"), ("diff.noprefix", "true"), ("color.diff", "always"),
               ("color.ui", "always"), ("diff.relative", "true"), ("diff.suppressBlankEmpty", "true"),
               ("diff.external", "false")]
    # lab/x/x.py has a blank line 2, and the working tree adds line 4.
    PATH = ["lab/x/x.py"]
    WANT = {"lab/x/x.py": {4}}

    def diff_with_env(self, env: dict) -> str:
        saved = {k: os.environ.get(k) for k in env}
        os.environ.update(env)
        try:
            return mu.git_diff(self.root, "HEAD", self.PATH)
        finally:
            for k, v in saved.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v

    def add_textconv(self) -> None:
        """A textconv driver that adds one header line, set in the repo itself."""
        script = self.root / "conv.py"
        script.write_text("import sys\nprint('header')\nprint(open(sys.argv[1]).read(), end='')\n", encoding="utf-8")
        self.with_repo_config("diff.hdr.textconv", f"{Path(sys.executable).as_posix()} {script.as_posix()}")
        attributes = self.root / ".git" / "info" / "attributes"
        attributes.parent.mkdir(exist_ok=True)
        attributes.write_text("*.py diff=hdr\n", encoding="utf-8")
        self.addCleanup(attributes.unlink)

    def test_the_settings_do_change_a_plain_diff(self):
        plain = self.git("diff", "--merge-base", "HEAD", "--", *self.PATH, config=[("diff.mnemonicPrefix", "true")])
        self.assertIn("+++ w/lab/x/x.py", plain)
        blank = self.git("diff", "--merge-base", "HEAD", "--", *self.PATH, config=[("diff.suppressBlankEmpty", "true")])
        self.assertIn("\n a = 1\n\n b = 2\n+c = 3\n", blank)
        self.add_textconv()
        # The driver shifts every line by one, so a plain diff names the wrong line.
        self.assertEqual(mu.changed_lines(self.git("diff", "--merge-base", "HEAD", "--", *self.PATH)),
                         {"lab/x/x.py": {5}})

    def test_repo_config_is_overridden(self):
        for key, value in self.CONFIGS:
            with self.subTest(config=key):
                saved = self.config_file.read_bytes()
                self.with_repo_config(key, value)
                try:
                    self.assertEqual(mu.changed_lines(mu.git_diff(self.root, "HEAD", self.PATH)), self.WANT)
                finally:
                    self.config_file.write_bytes(saved)

    def test_paths_are_from_the_top_even_from_a_subfolder(self):
        self.with_repo_config("diff.relative", "true")
        self.assertEqual(mu.changed_lines(mu.git_diff(self.root / "lab", "HEAD", ["x/x.py"])), self.WANT)

    def test_config_from_the_environment_is_not_read_at_all(self):
        # git stops on a setting it cannot parse, even one the command line overrides.
        env = {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "diff.noprefix", "GIT_CONFIG_VALUE_0": "maybe"}
        self.assertEqual(mu.changed_lines(self.diff_with_env(env)), self.WANT)

    def test_user_and_system_config_files_are_not_read(self):
        with tempfile.TemporaryDirectory() as home:
            bad = Path(home, ".gitconfig")
            bad.write_text("[[[ not a config file\n", encoding="utf-8")
            # git stops on a config file it cannot parse, so reading either one fails the diff.
            env = {"HOME": home, "XDG_CONFIG_HOME": home, "GIT_CONFIG_GLOBAL": str(bad), "GIT_CONFIG_SYSTEM": str(bad)}
            self.assertEqual(mu.changed_lines(self.diff_with_env(env)), self.WANT)
            del env["GIT_CONFIG_GLOBAL"], env["GIT_CONFIG_SYSTEM"]
            self.assertEqual(mu.changed_lines(self.diff_with_env(env)), self.WANT)

    def test_config_from_the_environment_is_dropped(self):
        for key, value in self.CONFIGS:
            with self.subTest(config=key):
                diff = self.diff_with_env({"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": key, "GIT_CONFIG_VALUE_0": value})
                self.assertEqual(mu.changed_lines(diff), self.WANT)

    def test_the_diff_algorithm_is_pinned(self):
        # myers with no indent heuristic. patience picks lines 5 to 7 of a.py, and the
        # heuristic (git's default) picks lines 4 to 6 of b.py.
        want = {"lab/alg/a.py": {4}, "lab/alg/b.py": {5, 6, 7}}
        self.assertEqual(mu.changed_lines(mu.git_diff(self.root, "HEAD", ["lab/alg"])), want)
        self.assertEqual(mu.changed_lines(self.git("diff", "HEAD", "--", "lab/alg", config=[
            ("diff.algorithm", "patience")]))["lab/alg/a.py"], {5, 6, 7})
        self.assertEqual(mu.changed_lines(self.git("diff", "HEAD", "--", "lab/alg", config=[
            ("diff.indentHeuristic", "true")]))["lab/alg/b.py"], {4, 5, 6})
        for key, value in (("diff.algorithm", "patience"), ("diff.algorithm", "histogram"),
                           ("diff.indentHeuristic", "true")):
            with self.subTest(config=key, value=value):
                saved = self.config_file.read_bytes()
                self.with_repo_config(key, value)
                try:
                    self.assertEqual(mu.changed_lines(mu.git_diff(self.root, "HEAD", ["lab/alg"])), want)
                finally:
                    self.config_file.write_bytes(saved)

    def test_a_textconv_driver_is_not_used(self):
        self.add_textconv()
        self.assertEqual(mu.changed_lines(mu.git_diff(self.root, "HEAD", self.PATH)), self.WANT)

    def test_a_renamed_file_counts_as_all_new(self):
        self.assertEqual(mu.changed_lines(mu.git_diff(self.root, "HEAD", ["lab/r"])), {"lab/r/new.py": set(range(1, 7))})


def temp_repo(base: dict[str, bytes], new: dict[str, bytes]) -> tempfile.TemporaryDirectory:
    """A git repo whose HEAD holds `base` and whose working tree holds `new`."""
    tmp = tempfile.TemporaryDirectory()
    root = Path(tmp.name)

    def git(*args: str) -> str:
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
                              cwd=root, capture_output=True, text=True, check=True).stdout

    git("init", "-q")
    for files in (base, new):
        for name, data in files.items():
            (root / name).parent.mkdir(parents=True, exist_ok=True)
            (root / name).write_bytes(data)
        if files is base:
            git("add", "-A")
            # Plumbing commands, so no commit hook or signing setting of the machine applies.
            git("update-ref", "HEAD", git("commit-tree", git("write-tree").strip(), "-m", "base").strip())
    return tmp


ODD_CHARACTERS = [("form feed", b"\x0c"), ("\\x1c", b"\x1c"), ("\\x1e", b"\x1e"),
                         ("\\x85", "\x85".encode()), ("U+2028", "\u2028".encode()),
                         ("U+2029", "\u2029".encode()), ("lone CR", b"\r")]


# The shared repo's files at HEAD, and the working tree's changes to them.
SHARED_BASE = {
    "lab/x/x.py": b"a = 1\n\nb = 2\n", "lab/x/test_x.py": b"\n", "lab/q/café.py": b"a = 1\n", "lab/h/h.py": b"a = 1\n",
    "lab/r/old.py": b"1\n2\n3\n4\n5\n6\n", "crates/seal/Cargo.toml": b"[package]\n",
    "crates/seal/src/lib.rs": b"fn a() {}\n", "docs/d.py": b"\n", "notes.txt": b"n\n",
    "other/gone.py": b"2\n", "other/deep/b.py": b"3\n", "other/deep/c.py": b"4\n",
    "lab/alg/a.py": b"a\nb\nc\na\nb\nc\nz\n", "lab/alg/b.py": b"}\n\n\n}\n",
}
SHARED_NEW = {
    "lab/x/x.py": b"a = 1\n\nb = 2\nc = 3\n", "lab/x/test_x.py": b"x = 1\n", "lab/q/café.py": b"a = 1\nb = 2\n",
    "lab/h/h.py": b"a = 1\n# x\ry\nb = 2\n", "crates/seal/src/lib.rs": b"fn a() {}\nfn b() {}\n",
    "docs/d.py": b"x = 1\n", "notes.txt": b"n\n\xe9\n", "other/untracked.py": b"5\n",
    # Edits where the diff algorithm and the indent heuristic pick different added lines.
    "lab/alg/a.py": b"a\nb\nc\nz\na\nb\nc\n", "lab/alg/b.py": b"}\n\n\n}\n\n\n}\n",
}
_shared: list[tempfile.TemporaryDirectory] = []


def shared_repo() -> Path:
    """One temp repo for every test that needs git, built on first use: git processes are
    the slow part of this suite, and the suite runs once per mutant."""
    if not _shared:
        base, new = dict(SHARED_BASE), dict(SHARED_NEW)
        for i, (_, ch) in enumerate(ODD_CHARACTERS):
            base[f"lab/odd/x{i}.py"] = b"a = 1\n# x" + ch + b"y\nb = 2\n"
            new[f"lab/odd/x{i}.py"] = base[f"lab/odd/x{i}.py"] + b"c = 3\n"
        tmp = temp_repo(base, new)
        root = Path(tmp.name)
        (root / "other" / "gone.py").unlink()  # tracked, gone from the working tree
        subprocess.run(["git", "mv", "lab/r/old.py", "lab/r/new.py"], cwd=root, capture_output=True, check=True)
        (root / "lab" / "r" / "new.py").write_bytes(b"1\n2\nthree\n4\n5\n6\n")
        _shared.append(tmp)
    return Path(_shared[0].name)


def tearDownModule():
    for tmp in _shared:
        tmp.cleanup()


class GitDiffBytes(SharedRepo):
    """Characters that str.splitlines() or text mode would split on stay inside their line."""

    def test_odd_characters_in_a_changed_hunk_still_add_up(self):
        got = mu.changed_lines(mu.git_diff(self.root, "HEAD", ["lab/odd"]))
        for i, (name, _) in enumerate(ODD_CHARACTERS):
            with self.subTest(name):
                self.assertEqual(got.get(f"lab/odd/x{i}.py"), {4})
        self.assertEqual(len(got), len(ODD_CHARACTERS))

    def test_a_quoted_path_stops_the_run_and_names_it(self):
        diff = mu.git_diff(self.root, "HEAD", ["lab/q"])
        with self.assertRaises(mu.DiffMismatch) as caught:
            mu.changed_lines(diff)
        self.assertIn('"a/lab/q/caf\\303\\251.py"', str(caught.exception))

    def test_a_repo_that_turns_off_path_quoting_still_quotes(self):
        self.with_repo_config("core.quotePath", "false")
        with self.assertRaises(mu.DiffMismatch):
            mu.changed_lines(mu.git_diff(self.root, "HEAD", ["lab/q"]))

    def test_bytes_that_are_not_utf_8_survive(self):
        self.assertIn("+\udce9\n", mu.git_diff(self.root, "HEAD", ["notes.txt"]))


class LineHazards(unittest.TestCase):
    """A Python file whose line numbers Python or poodle would count differently from git."""

    def test_each_hazard_is_named_with_its_line(self):
        for ch in mu.LINE_HAZARDS:
            with self.subTest(hex(ord(ch))):
                got = mu.line_hazard(("a = 1\n# x" + ch + "y\nb = 2\n").encode())
                self.assertIsNotNone(got)
                self.assertTrue(got.startswith("line 2 holds "), got)

    def test_plain_and_crlf_files_pass(self):
        self.assertIsNone(mu.line_hazard(b"a = 1\nb = '\\r \\x0c'\n"))
        self.assertIsNone(mu.line_hazard(b"a = 1\r\nb = 2\r\n"))

    def test_the_hazards_are_the_characters_that_shift_lines(self):
        # A lone CR moves ast's line numbers; the rest split poodle's splitlines() copy.
        import ast

        for ch in mu.LINE_HAZARDS:
            src = "a = 1\n# x" + ch + "y\nb = 2\n"
            ast_line = [n.lineno for n in ast.walk(ast.parse(src.encode())) if getattr(n, "id", "") == "b"][0]
            self.assertTrue(ast_line != 3 or len(src.splitlines()) != 3, hex(ord(ch)))
        self.assertEqual(len("a\x1fb\n".splitlines()), 1)  # \x1f is not a line break


class Diff(unittest.TestCase):
    def test_quoted_header_paths_are_refused(self):
        for header in ['--- "a/x\\303\\251.py"\n+++ "b/x\\303\\251.py"\n', '--- "a/q\\"x.py"\n+++ /dev/null\n']:
            with self.subTest(header):
                with self.assertRaises(mu.DiffMismatch) as caught:
                    mu.changed_lines(header + "@@ -1 +1 @@\n-a\n+b\n")
                self.assertIn("quoted the path", str(caught.exception))

    def test_a_space_in_a_name_drops_git_trailing_tab(self):
        diff = "--- a/a b.py\t\n+++ b/a b.py\t\n@@ -0,0 +1 @@\n+x\n"
        self.assertEqual(mu.changed_lines(diff), {"a b.py": {1}})

    def test_new_side_lines(self):
        diff = textwrap.dedent("""\
            diff --git a/lab/x/x.py b/lab/x/x.py
            --- a/lab/x/x.py
            +++ b/lab/x/x.py
            @@ -1,3 +1,3 @@
             keep
            -old
            +new
             keep
            @@ -10,0 +11,2 @@
            +added one
            +added two
            diff --git a/gone.py b/gone.py
            --- a/gone.py
            +++ /dev/null
            @@ -1 +0,0 @@
            -bye
            """)
        self.assertEqual(mu.changed_lines(diff), {"lab/x/x.py": {2, 11, 12}})

    def test_a_deleted_file_first_does_not_hide_later_files(self):
        diff = textwrap.dedent("""\
            --- a/gone.py
            +++ /dev/null
            @@ -1 +0,0 @@
            -bye
            --- a/lab/x/x.py
            +++ b/lab/x/x.py
            @@ -0,0 +1 @@
            +new
            """)
        self.assertEqual(mu.changed_lines(diff), {"lab/x/x.py": {1}})

    def test_the_deepest_crate_directory_wins(self):
        dirs = {"outer": "lab", "principal": "lab/principal"}
        self.assertEqual(mu.crate_for("lab/principal/src/lib.rs", dirs), "principal")
        self.assertEqual(mu.crate_for("lab/other/src/lib.rs", dirs), "outer")
        self.assertEqual(mu.crate_for("lab/principal/src/lib.rs", {"principal": "lab/principal", "outer": "lab"}),
                         "principal")

    def test_an_empty_line_in_a_hunk_is_blank_context(self):
        diff = "--- a/x.py\n+++ b/x.py\n@@ -1,3 +1,4 @@\n a = 1\n\n b = 2\n+c = 3\n"
        self.assertEqual(mu.changed_lines(diff), {"x.py": {4}})

    def test_counts_that_do_not_add_up_are_refused(self):
        head = "--- a/x.py\n+++ b/x.py\n"
        for name, body in [
            ("too few lines", "@@ -1,3 +1,4 @@\n a = 1\n b = 2\n+c = 3\n"),
            ("a line past the counts", "@@ -1,1 +1,2 @@\n a = 1\n+b = 2\n+c = 3\n"),
            ("a stray empty line", "@@ -1 +1 @@\n-a\n+b\n\n"),
            ("an unknown line in a hunk", "@@ -1,2 +1,2 @@\n a\n?b\n"),
        ]:
            with self.subTest(name):
                with self.assertRaises(mu.DiffMismatch):
                    mu.changed_lines(head + body)

    def test_no_newline_marker_is_allowed(self):
        diff = "--- a/x.py\n+++ b/x.py\n@@ -1 +1 @@\n-a\n\\ No newline at end of file\n+b\n\\ No newline at end of file\n"
        self.assertEqual(mu.changed_lines(diff), {"x.py": {1}})

    def test_targets(self):
        self.assertTrue(mu.is_python_target("lab/run_record/run_record.py"))
        self.assertTrue(mu.is_python_target("scripts/mutants.py"))
        self.assertFalse(mu.is_python_target("lab/run_record/test_run_record.py"))
        self.assertFalse(mu.is_python_target("docs/x.py"))
        dirs = {"gate": "crates/gate", "principal": "lab/principal"}
        self.assertEqual(mu.crate_for("lab/principal/src/lib.rs", dirs), "principal")
        self.assertIsNone(mu.crate_for("lab/principal/README.md", dirs))
        self.assertIsNone(mu.crate_for("crates/gatekeeper/src/lib.rs", dirs))


class EnvironmentFaults(unittest.TestCase):
    def test_which_exceptions_are_the_machine(self):
        self.assertTrue(mu.is_env_error(OSError(errno.EADDRINUSE, "in use")))
        self.assertTrue(mu.is_env_error(MemoryError()))
        self.assertFalse(mu.is_env_error(PermissionError(errno.EACCES, "denied")))
        self.assertFalse(mu.is_env_error(ValueError("bad")))
        self.assertFalse(mu.is_env_error(None))

        class WindowsFault(OSError):
            winerror = 10048

        self.assertTrue(mu.is_env_error(WindowsFault(None, "in use")))

    def test_sub_tests(self):
        self.assertEqual(self.run_dir("""
            import errno, unittest
            class T(unittest.TestCase):
                def test_ok(self):
                    with self.subTest(n=1):
                        pass
            """), 0)
        self.assertEqual(self.run_dir("""
            import errno, unittest
            class T(unittest.TestCase):
                def test_env(self):
                    with self.subTest(n=1):
                        raise OSError(errno.ENOSPC, "full")
            """), mu.UNITTEST_ENV_ERROR)

    def run_dir(self, body: str, name: str = "test_case.py") -> int:
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, name).write_text(textwrap.dedent(body), encoding="utf-8")
            with redirect_stderr(io.StringIO()):
                code = mu.run_unittest(tmp)
            for name in [n for n in sys.modules if n == "test_case"]:
                del sys.modules[name]
            return code

    def test_runner_exit_codes(self):
        self.assertEqual(self.run_dir("import unittest\nclass T(unittest.TestCase):\n def test_ok(self): pass\n"), 0)
        self.assertEqual(self.run_dir(
            "import unittest\nclass T(unittest.TestCase):\n def test_bad(self): self.assertEqual(1, 2)\n"), 1)
        self.assertEqual(self.run_dir(
            "import unittest\nclass T(unittest.TestCase):\n def test_raises(self): raise ValueError('x')\n"), 1)
        self.assertEqual(self.run_dir("""
            import unittest
            class T(unittest.TestCase):
                def test_sub(self):
                    with self.subTest(n=1):
                        raise ValueError("x")
            """), 1)
        # Only test_*.py files are tests.
        self.assertEqual(self.run_dir("import unittest\nclass T(unittest.TestCase):\n def test_bad(self): self.fail()\n",
                                      name="helper.py"), 0)

    def test_an_environment_fault_is_named_on_stderr(self):
        err = io.StringIO()
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "test_case.py").write_text("import errno, unittest\nclass T(unittest.TestCase):\n"
                                                 " def test_full(self): raise OSError(errno.ENOSPC, 'full')\n",
                                                 encoding="utf-8")
            with redirect_stderr(err):
                code = mu.run_unittest(tmp)
            sys.modules.pop("test_case", None)
        self.assertEqual(code, 3)
        fault = [line for line in err.getvalue().splitlines() if line.startswith("environment fault: ")]
        self.assertEqual(len(fault), 1)
        self.assertIn("test_full", fault[0])
        self.assertTrue(fault[0].endswith(f": {OSError(errno.ENOSPC, 'full')!r}"), fault[0])

    def test_a_direct_address_in_use_error_is_an_environment_fault(self):
        in_use = errno.EADDRINUSE  # a name that matches the pattern must stay out of a failure's source line
        self.assertEqual(self.run_dir(f"""
            import unittest
            class T(unittest.TestCase):
                def test_bind(self):
                    raise OSError({in_use}, "in use")
            """), mu.UNITTEST_ENV_ERROR)

    def test_a_wrapped_address_in_use_error_is_an_environment_fault(self):
        in_use = errno.EADDRINUSE
        said = "Address already " + "in use"  # what the OS says; kept out of a failure's source line
        self.assertEqual(self.run_dir(f"""
            import unittest
            class T(unittest.TestCase):
                def test_start(self):
                    try:
                        raise OSError({in_use}, {said!r})
                    except OSError as cause:
                        raise RuntimeError("server failed to start") from cause
            """), mu.UNITTEST_ENV_ERROR)

    def test_a_child_process_address_in_use_message_is_an_environment_fault(self):
        # A runner crash is recorded and asserted outside the except block: raised inside it, the
        # crash would carry the child's message as its context and read as a machine fault itself.
        crash, code = None, None
        try:
            code = self.run_dir("""
            import subprocess, sys, unittest
            class T(unittest.TestCase):
                def test_child(self):
                    r = subprocess.run(
                        [sys.executable, "-c",
                         "import sys; sys.stderr.write('[Errno 98] Address already ' + 'in use'); sys.exit(1)"],
                        capture_output=True, text=True)
                    self.assertEqual(r.returncode, 0, r.stderr)
            """)
        except Exception as exc:
            crash = type(exc).__name__
        self.assertIsNone(crash)
        self.assertEqual(code, mu.UNITTEST_ENV_ERROR)

    def test_a_failing_assertion_that_holds_a_fault_phrase_is_an_error(self):
        # Chosen on purpose: the runner reads the whole failure text, so a test whose own message
        # holds a fault phrase cannot score a catch. Telling it from a real machine fault would
        # need the message and the fault kept apart, which unittest does not do.
        self.assertEqual(self.run_dir("""
            import unittest
            class T(unittest.TestCase):
                def test_bad(self):
                    self.assertEqual(1, 2, "No space left " + "on device")
            """), mu.UNITTEST_ENV_ERROR)

    def test_a_plain_assertion_failure_is_still_a_catch(self):
        self.assertEqual(self.run_dir("""
            import unittest
            class T(unittest.TestCase):
                def test_bad(self):
                    self.assertEqual(1, 2, "values differ")
            """), 1)

    def test_a_port_that_cannot_bind_is_an_environment_fault(self):
        holder = socket.socket()
        holder.bind(("127.0.0.1", 0))
        holder.listen()
        port = holder.getsockname()[1]
        try:
            code = self.run_dir(f"""
                import socket, unittest
                class T(unittest.TestCase):
                    def test_bind(self):
                        s = socket.socket()
                        try:
                            s.bind(("127.0.0.1", {port}))
                        finally:
                            s.close()
                """)
        finally:
            holder.close()
        self.assertEqual(code, mu.UNITTEST_ENV_ERROR)


class Vocabulary(unittest.TestCase):
    """The words and numbers summary.json, the summary and the exit code are read by."""

    def test_status_words(self):
        self.assertEqual([mu.KILLED, mu.SURVIVED, mu.TIMEOUT, mu.ERROR, mu.UNVIABLE, mu.MISSING],
                         ["killed", "survived", "timeout", "error", "unviable", "missing"])

    def test_documented_numbers(self):
        self.assertEqual((mu.NOTHING_SELECTED, mu.UNITTEST_FAILED, mu.UNITTEST_ENV_ERROR, mu.MAX_LINES), (4, 1, 3, 10))

    def test_a_new_mutant_has_no_detail(self):
        self.assertEqual(mu.Mutant("rust", "seal", "k", "f.rs", 1, "w", mu.KILLED).detail, "")


class SummaryText(unittest.TestCase):
    """Each line of the printed summary, word for word, and the widths it is cut to."""

    def test_short_collapses_space_and_cuts_to_the_width(self):
        self.assertEqual(mu._short(" a \n b\t", 10), "a b")
        self.assertEqual(mu._short("x" * 10, 10), "x" * 10)
        self.assertEqual(mu._short("x" * 11, 10), "xxxxxxx...")

    def test_long_lines_are_cut_to_160(self):
        unit = "rust " + "u" * 200
        lines = mu.summary_lines([m(mu.SURVIVED, "a", 7)], [unit, "b"], [], "o")
        self.assertEqual(lines[0], ("mutants on: " + unit)[:157] + "...")
        long = mu.Mutant("rust", "seal", "k", "f.rs", 7, "w" * 300, mu.SURVIVED)
        lines = mu.summary_lines([long], ["rust seal"], [], "o")
        self.assertEqual(lines[3], "  " + ("survived: f.rs:7 " + "w" * 300)[:155] + "...")
        lines = mu.summary_lines([], ["rust seal"], ["rust " + "r" * 200], "o")
        self.assertEqual(lines[1], ("baseline not green, nothing scored: rust " + "r" * 200)[:157] + "...")

    def test_every_line_word_for_word(self):
        mutants = [m(mu.KILLED, "k"), m(mu.SURVIVED, "s", 2), m(mu.TIMEOUT, "t", 3), m(mu.MISSING, "n", 4),
                   m(mu.UNVIABLE, "u", 5)]
        self.assertEqual(mu.summary_lines(mutants, ["rust seal", "python x.py"], [], "out/summary.json"), [
            "mutants on: rust seal, python x.py",
            "score: at least 25.0% (1 killed of 4; 1 with no result)",
            "survived 1, timeouts 1 (retested once), errors 0, no result 1, unviable 1 (not scored)",
            "  survived: f.rs:2 replace x",
            "  timeout: f.rs:3 replace x",
            "  missing: f.rs:4 replace x",
            "full output: out/summary.json",
        ])
        self.assertEqual(mu.summary_lines([m(mu.ERROR, "e", 9)], ["rust seal"], [], "o"), [
            "mutants on: rust seal",
            "score: none, 1 error(s) remain after one rerun",
            "survived 0, timeouts 0 (retested once), errors 1, no result 0, unviable 0 (not scored)",
            "  error: f.rs:9 replace x",
            "full output: o",
        ])
        self.assertEqual(mu.summary_lines([], [], [], "o"), [
            "mutants on: nothing",
            "nothing to mutate: the diff changes no Rust crate source and no Python file",
            "under lab/ or scripts/ (check the base and the paths); exit 4",
            "full output: o",
        ])
        self.assertEqual(mu.summary_lines([], ["rust a", "rust b"], ["rust a", "rust b"], "o"),
                         ["mutants on: rust a, rust b", "baseline not green, nothing scored: rust a, rust b", "full output: o"])

    def test_seven_shown_leave_room_for_five_and_a_more_line(self):
        lines = mu.summary_lines([m(mu.SURVIVED, str(i), i) for i in range(7)], ["rust seal"], [], "o")
        self.assertEqual(len(lines), mu.MAX_LINES)
        self.assertEqual(lines[-2], "  ... and 2 more")
        self.assertEqual(lines[-3], "  survived: f.rs:4 replace x")


class DiffDetails(unittest.TestCase):
    def test_the_messages(self):
        head = "--- a/x.py\n+++ b/x.py\n"
        for body, message in [
            ("@@ -1,2 +1,2 @@\n a\n?b\n", "unexpected line inside hunk '@@ -1,2 +1,2 @@': '?b'"),
            ("@@ -1 +1 @@\n-a\n-b\n+c\n", "hunk '@@ -1 +1 @@' has more lines than its header counts"),
            ("@@ -1 +1 @@\n-a\n+b\n\n", "line outside any hunk, after '@@ -1 +1 @@': ''"),
            ("@@ -1,3 +1,4 @@\n a = 1\n", "hunk '@@ -1,3 +1,4 @@' ends before its header counts"),
        ]:
            with self.subTest(message):
                with self.assertRaises(mu.DiffMismatch) as caught:
                    mu.changed_lines(head + body)
                self.assertEqual(str(caught.exception), message)
        with self.assertRaises(mu.DiffMismatch) as caught:
            mu.changed_lines('--- "a/q\\"x.py"\n')
        self.assertEqual(str(caught.exception), 'git quoted the path "a/q\\"x.py", which this tool does not read; rename the file')

    def test_a_long_odd_line_is_cut_to_80_characters(self):
        raw = "?" + "b" * 100
        with self.assertRaises(mu.DiffMismatch) as caught:
            mu.changed_lines(f"--- a/x.py\n+++ b/x.py\n@@ -1,2 +1,2 @@\n a\n{raw}\n")
        self.assertTrue(str(caught.exception).endswith(repr(raw[:80])), str(caught.exception))

    def test_each_kind_of_line_outside_a_hunk_is_refused(self):
        for stray in ("+x", "-x", " x", ""):
            with self.subTest(stray=stray):
                with self.assertRaises(mu.DiffMismatch):
                    mu.changed_lines(f"--- a/x.py\n+++ b/x.py\n@@ -1 +1 @@\n-a\n+b\n{stray}\n")

    def test_names_without_a_prefix_and_names_ending_in_x(self):
        self.assertEqual(mu.changed_lines("--- x.py\n+++ x.py\n@@ -0,0 +1 @@\n+x\n"), {"x.py": {1}})
        self.assertEqual(mu.changed_lines("--- a/a bX\t\n+++ b/a bX\t\n@@ -0,0 +1 @@\n+x\n"), {"a bX": {1}})

    def test_a_file_with_only_deleted_lines_is_left_out(self):
        self.assertEqual(mu.changed_lines("--- a/x.py\n+++ b/x.py\n@@ -1,2 +1 @@\n a\n-b\n"), {})

    def test_hunk_line_numbers(self):
        diff = "--- a/x.py\n+++ b/x.py\n@@ -5,2 +7,3 @@\n a\n+b\n c\n@@ -20 +30 @@\n-d\n+e\n"
        self.assertEqual(mu.changed_lines(diff), {"x.py": {8, 30}})

    def test_targets_and_crates(self):
        self.assertFalse(mu.is_python_target("scripts/mutants-py/x.py"))
        self.assertFalse(mu.is_python_target("lab/x/x.pyc"))
        self.assertEqual(mu.crate_for("crates/fooX/src/lib.rs", {"foo": "crates/fooX"}), "foo")
        self.assertEqual(mu.crate_for("crates/foo/src/lib.rs", {"foo": "crates/foo/"}), "foo")


class LineHazardMessages(unittest.TestCase):
    NAMES = {"\r": "a lone carriage return", "\x0b": "a vertical tab", "\x0c": "a form feed", "\x1c": "\\x1c",
             "\x1d": "\\x1d", "\x1e": "\\x1e", "\x85": "\\x85", "\u2028": "U+2028", "\u2029": "U+2029"}

    def test_each_hazard_by_name(self):
        self.assertEqual(len(mu.LINE_HAZARDS), len(self.NAMES))
        for ch, name in self.NAMES.items():
            with self.subTest(name):
                got = mu.line_hazard(("a = 1\nb = 2\n# x" + ch + "y\n").encode())
                self.assertEqual(got, f"line 3 holds {name}, so Python's line numbers differ from git's")

    def test_bytes_that_are_not_utf_8(self):
        self.assertIsNone(mu.line_hazard(b"a = 1\n# \xff\n"))
        self.assertEqual(mu.line_hazard(b"# \xff\n\r"), "line 2 holds a lone carriage return, so Python's line numbers "
                                                        "differ from git's")


class ClassifyDetails(unittest.TestCase):
    def test_rust_details(self):
        cases = [
            (outcome(NAME, "Weird"), mu.ERROR, "cargo-mutants said Weird"),
            (outcome(NAME, "CaughtMutant", {"Failure": 101}), mu.ERROR, "test exit {'Failure': 101}, not a test failure"),
            (outcome(NAME, "CaughtMutant"), mu.ERROR, "test exit None, not a test failure"),
            (outcome(NAME, "MissedMutant", "Success"), mu.SURVIVED, ""),
            (outcome(NAME, "CaughtMutant", {"Failure": 100}), mu.KILLED, ""),
            (outcome(NAME, "Timeout"), mu.TIMEOUT, ""),
        ]
        for o, status, detail in cases:
            with self.subTest(detail):
                (got,), _ = rust([o], TEST_HEADER)
                self.assertEqual((got.status, got.detail), (status, detail))
        (got,), _ = rust([outcome(NAME, "CaughtMutant", {"Failure": 100})], TEST_HEADER + "os error 10048")
        self.assertEqual(got.detail, "environment fault in the test output")
        (got,), _ = rust([outcome(NAME, "Unviable")], "error[E0308]: mismatched types\n  --> src/lib.rs:1:1\n")
        self.assertEqual((got.status, got.detail), (mu.UNVIABLE, ""))
        (got,), _ = rust([outcome(NAME, "Unviable")], "error: linking failed\n")
        self.assertEqual(got.detail, "build failed without a compiler error in the source")

    def test_rust_names_and_the_last_test_phase(self):
        o = outcome(NAME, "CaughtMutant", {"Failure": 100})
        o["phase_results"].insert(1, {"phase": "Test", "process_status": {"Failure": 101}})
        (got,), _ = rust([o], TEST_HEADER)
        self.assertEqual((got.status, got.what), (mu.KILLED, "replace seal_signed -> Result<String, SealError> with Ok(String::new())"))
        (got,), _ = rust([{"scenario": {"Mutant": {}}, "summary": "MissedMutant"}])
        self.assertEqual((got.key, got.file, got.line, got.what), ("?", "?", 0, "?"))
        (got,), _ = rust([{"scenario": "Other", "summary": "MissedMutant"}])
        self.assertEqual((got.key, got.status), ("?", mu.SURVIVED))
        got, _ = rust([], planned=["weird"])
        self.assertEqual([(g.file, g.line, g.what, g.status, g.detail) for g in got], [("weird", 0, "weird", mu.MISSING, "no result")])
        got, _ = rust([], planned=["a.rs:x:1: y"])
        self.assertEqual([(g.file, g.line, g.what) for g in got], [("a.rs", 0, "y")])

    def test_only_the_last_test_run_in_the_log_is_read(self):
        # The phrase is built apart, so a failure's source line cannot hold it and read as a fault.
        DISK_FULL = "os error " + "28\n"
        second = "*** cargo nextest run --locked --package=seal@0.1.0 --retries 0\n"
        (got,), _ = rust([outcome(NAME, "CaughtMutant", {"Failure": 100})], TEST_HEADER + DISK_FULL + second + "FAILED")
        self.assertEqual(got.status, mu.KILLED)
        build = "*** cargo nextest run --no-run --package=seal@0.1.0\n"
        (got,), _ = rust([outcome(NAME, "CaughtMutant", {"Failure": 100})], TEST_HEADER + DISK_FULL + build + "ok")
        self.assertEqual(got.status, mu.ERROR)
        # With no test command in the log, all of it is read.
        (got,), _ = rust([outcome(NAME, "CaughtMutant", {"Failure": 100})], DISK_FULL)
        self.assertEqual(got.status, mu.ERROR)

    def test_python_details(self):
        long = "x" * 300
        report = {"mutant_trials": [
            ClassifyPython.trial(1, "Mutant Found"), ClassifyPython.trial(2, "Other, See Description", None),
            ClassifyPython.trial(3, "Other, See Description", long),
        ]}
        got = mu.classify_python("lab/x/x.py", report, [[9, 0, 9, 3, "y", "Number"]])
        self.assertEqual([(g.file, g.line, g.what, g.status, g.detail) for g in got], [
            ("lab/x/x.py", 1, "Compare -> 'x'", mu.KILLED, ""),
            ("lab/x/x.py", 2, "Compare -> 'x'", mu.ERROR, "Other, See Description:"),
            ("lab/x/x.py", 3, "Compare -> 'x'", mu.ERROR, ("Other, See Description: " + long)[:197] + "..."),
            ("lab/x/x.py", 9, "Number -> 'y'", mu.MISSING, "no result"),
        ])
        self.assertEqual(got[0].key, json.dumps([1, 0, 1, 3, "x", "Compare"]))


class RerunDetails(unittest.TestCase):
    def run_fake(self, *results):
        return RunWithReruns.run_fake(self, *results)

    def test_each_pass_writes_to_its_own_folder(self):
        _, _, calls = self.run_fake(([], True, "crashed"), ([m(mu.ERROR, "a"), m(mu.TIMEOUT, "b")], True, ""),
                                    ([m(mu.ERROR, "a")], True, ""), ([m(mu.TIMEOUT, "b")], True, ""))
        self.assertEqual([c[2] for c in calls], ["out", "out-rerun-tool", "out-rerun", "out-retest"])
        self.assertEqual([c[3] for c in calls], [None] * 4)

    def test_a_tool_that_fails_twice_is_one_error(self):
        found, _, _ = self.run_fake(([], True, "crashed"), ([], True, "crashed again"))
        self.assertEqual([vars(x) for x in found], [vars(mu.Mutant("rust", "seal", "tool", "seal", 0, "the tool failed twice",
                                                                   mu.ERROR, "crashed again"))])


class EnvironmentDetails(unittest.TestCase):
    def test_each_windows_error(self):
        class WindowsFault(OSError):
            winerror = None

        for code in (10048, 10049, 10013, 10055, 112, 8, 1455):
            with self.subTest(code=code):
                fault = WindowsFault(None, "x")
                fault.winerror = code
                self.assertTrue(mu.is_env_error(fault))
        fault = WindowsFault(None, "x")
        fault.winerror = 5
        self.assertFalse(mu.is_env_error(fault))

    def test_each_errno(self):
        for code in (errno.EADDRINUSE, errno.EADDRNOTAVAIL, errno.EMFILE, errno.ENFILE, errno.ENOSPC, errno.ENOMEM):
            self.assertTrue(mu.is_env_error(OSError(code, "x")), code)

    def test_fault_texts(self):
        for i, text in enumerate(("Address already in use", "AddrInUse", "os error 98", "os error 99", "os error 10048",
                     "os error 10049", "os error 10013", "os error 10055", "os error 24", "os error 23", "os error 28",
                     "os error 112", "os error 1455", "Too many open files", "No space left on device",
                     "There is not enough space on the disk", "memory allocation of 64 bytes failed",
                     "Cannot allocate memory", "The paging file is too small")):
            # The message is an index, not the text: a fault phrase in it would make the runner
            # score this test's own catch as a machine fault.
            self.assertTrue(mu.ENV_FAULT.search(text), f"fault text {i}")
        self.assertFalse(mu.ENV_FAULT.search("os error 2"))


class DiffEdges(unittest.TestCase):
    """changed_lines on diffs git would not write, which must still not pick wrong lines."""

    def test_a_diff_with_no_final_newline(self):
        self.assertEqual(mu.changed_lines("--- a/x.py\n+++ b/x.py\n@@ -0,0 +1 @@\n+x"), {"x.py": {1}})

    def test_a_hunk_short_on_one_side_only(self):
        for body in ("@@ -1,2 +1,0 @@\n-a\n", "@@ -1,0 +1,2 @@\n+a\n"):
            with self.subTest(body):
                with self.assertRaises(mu.DiffMismatch) as caught:
                    mu.changed_lines("--- a/x.py\n+++ b/x.py\n" + body)
                self.assertIn("ends before its header counts", str(caught.exception))

    def test_too_many_new_lines(self):
        with self.assertRaises(mu.DiffMismatch) as caught:
            mu.changed_lines("--- a/x.py\n+++ b/x.py\n@@ -1,2 +1 @@\n+a\n+b\n-c\n-d\n")
        self.assertIn("has more lines than its header counts", str(caught.exception))

    def test_added_lines_with_no_file_or_a_deleted_file_are_dropped(self):
        self.assertEqual(mu.changed_lines("@@ -0,0 +1 @@\n+x\n"), {})
        self.assertEqual(mu.changed_lines("--- a/x\n+++ /dev/null\n@@ -0,0 +1 @@\n+x\n"), {})

    def test_a_stray_line_before_any_hunk(self):
        raw = "+" + "y" * 100
        with self.assertRaises(mu.DiffMismatch) as caught:
            mu.changed_lines(f"--- a/x.py\n+++ b/x.py\n{raw}\n")
        self.assertEqual(str(caught.exception), f"line outside any hunk, after '': {raw[:80]!r}")

    def test_a_new_file_with_a_quoted_name(self):
        with self.assertRaises(mu.DiffMismatch):
            mu.changed_lines('--- /dev/null\n+++ "b/caf\\303\\251.py"\n@@ -0,0 +1 @@\n+x\n')


class MoreDetails(unittest.TestCase):
    def test_a_name_with_more_colons(self):
        name = "f.rs:1:1: replace a: b with c"
        (got,), _ = rust([outcome(name, "CaughtMutant", {"Failure": 100})], TEST_HEADER)
        self.assertEqual((got.tool, got.what, got.detail), ("rust", "replace a: b with c", ""))
        (got,), _ = rust([], planned=[name])
        self.assertEqual((got.tool, got.line, got.what), ("rust", 1, "replace a: b with c"))

    def test_python_tool_and_the_first_fault_line(self):
        desc = "environment fault: first\nenvironment fault: second\n"
        report = {"mutant_trials": [ClassifyPython.trial(1, "Other, See Description", desc)]}
        got = mu.classify_python("lab/x/x.py", report, [[9, 0, 9, 3, "y", "Number"]])
        self.assertEqual([(g.tool, g.detail) for g in got], [("python", "environment fault: first"), ("python", "no result")])

    def test_run_unit_picks_the_tool(self):
        calls = []

        def tool(name):
            def run(*args, **kwargs):
                calls.append((name, args, kwargs))
                return name
            return run

        with mock.patch.object(mu, "run_rust", tool("rust")), mock.patch.object(mu, "run_python", tool("python")):
            self.assertEqual(mu.run_unit("rust", 1, 2), "rust")
            self.assertEqual(mu.run_unit("python", 3, only=["k"], longer=True, shard=(0, 2)), "python")
        self.assertEqual(calls, [("rust", (1, 2), {"only": None, "longer": False, "shard": None}),
                                 ("python", (3,), {"only": ["k"], "longer": True, "shard": (0, 2)})])

    def test_git_outside_a_repo_fails_loudly(self):  # starts git, but only twice
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(subprocess.CalledProcessError):
                mu._git(Path(tmp), "rev-parse", "--show-toplevel")
            with self.assertRaises(subprocess.CalledProcessError):
                mu.copy_tree(Path(tmp), Path(tmp) / "t")


class FakeRun:
    """Stands in for subprocess.run: records each call and answers with the next reply."""

    def __init__(self, *replies):
        self.calls = []
        self.replies = list(replies)

    def __call__(self, cmd, **kwargs):
        self.calls.append((cmd, kwargs))
        reply = self.replies.pop(0)
        return reply(cmd, kwargs) if callable(reply) else reply


def done(code: int = 0, stdout: str = "", stderr: str = "") -> subprocess.CompletedProcess:
    return subprocess.CompletedProcess([], code, stdout, stderr)


NAME_3 = "crates/seal/src/lib.rs:60:1: replace check -> bool with true"


class RunRust(unittest.TestCase):
    """run_rust against a fake cargo-mutants."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.out = self.root / "o" / "seal"  # two folders that do not exist yet

    def run_rust(self, fake, only=None, longer=False, shard=None):
        with mock.patch.object(mu.subprocess, "run", fake):
            extra = {"shard": shard} if shard else {}
            return mu.run_rust(self.root, "seal", Path("d.patch"), self.out, 3, only, longer, **extra)

    def test_a_shard_uses_cargo_mutants_round_robin_sharding(self):
        fake = FakeRun(done(stdout="[]"))
        self.run_rust(fake, shard=(1, 3))
        self.assertEqual(fake.calls[0][0][6:], ["--shard", "1/3", "--sharding", "round-robin", "--list", "--json"])
        fake = FakeRun(done(stdout="[]"))
        self.run_rust(fake, only=[NAME], shard=(1, 3))
        self.assertEqual(fake.calls[0][0][6:], ["--re", mu.exact_regex(NAME), "--list", "--json"])

    def cargo_mutants(self, code=2, outcomes=(), logs=None):
        """A reply that writes outcomes.json and the logs, as cargo-mutants does."""

        def reply(cmd, kwargs):
            if outcomes:
                (self.out / "mutants.out" / "log").mkdir(parents=True, exist_ok=True)
                (self.out / "mutants.out" / "outcomes.json").write_text(json.dumps({"outcomes": list(outcomes)}))
            for rel, data in (logs or {}).items():
                (self.out / "mutants.out" / rel).write_bytes(data)
            kwargs["stdout"].write("cargo-mutants says hi\n")
            return done(code)

        return reply

    def test_lists_then_runs_and_reads_each_log(self):
        listed = done(stdout=json.dumps([{"name": n} for n in (NAME, NAME_2, NAME_3, "x:1:1: y")]))
        outcomes = [BASELINE_OK, outcome(NAME, "CaughtMutant", {"Failure": 100}, "log/a.log"),
                    outcome(NAME_2, "CaughtMutant", {"Failure": 100}, "log/b.log"),
                    outcome(NAME_3, "CaughtMutant", {"Failure": 100}, "log/none.log"),
                    outcome("x:1:1: y", "CaughtMutant", {"Failure": 100}, None)]
        logs = {"log/a.log": TEST_HEADER.encode() + b"test x ... FAILED \xff\n",
                "log/b.log": TEST_HEADER.encode() + b"No space left on device (os error 28)\n"}
        fake = FakeRun(listed, self.cargo_mutants(outcomes=outcomes, logs=logs))
        found, green, error = self.run_rust(fake)
        self.assertEqual((green, error), (True, ""))
        # A caught mutant whose log cannot be read, or has no path, is an error, never a kill.
        self.assertEqual([(x.key, x.status) for x in found],
                         [(NAME, mu.KILLED), (NAME_2, mu.ERROR), (NAME_3, mu.ERROR), ("x:1:1: y", mu.ERROR)])
        self.assertEqual(found[2].detail, "caught, but its test log is missing, unreadable or empty")
        base = ["cargo", "mutants", "-p", "seal", "--in-diff", "d.patch"]
        self.assertEqual(fake.calls[0], (base + ["--list", "--json"],
                                         {"cwd": self.root, "capture_output": True, "text": True, "encoding": "utf-8"}))
        cmd, kwargs = fake.calls[1]
        self.assertEqual(cmd, base + ["-o", str(self.out), "-j", "3"])
        self.assertEqual(sorted(kwargs), ["cwd", "stderr", "stdout"])
        self.assertEqual((kwargs["cwd"], kwargs["stderr"]), (self.root, subprocess.STDOUT))
        self.assertEqual(Path(kwargs["stdout"].name), self.out / "cargo-mutants.log")
        self.assertEqual((self.out / "cargo-mutants.log").read_text(encoding="utf-8"), "cargo-mutants says hi\n")

    def test_only_and_a_longer_limit(self):
        fake = FakeRun(done(stdout=json.dumps([{"name": NAME}])), self.cargo_mutants(outcomes=[BASELINE_OK]))
        found, green, _ = self.run_rust(fake, only=[NAME, NAME_2], longer=True)
        self.assertEqual(([x.status for x in found], green), ([mu.MISSING], True))
        picks = ["--re", mu.exact_regex(NAME), "--re", mu.exact_regex(NAME_2)]
        self.assertEqual(fake.calls[0][0][6:], picks + ["--list", "--json"])
        self.assertEqual(fake.calls[1][0][6:], picks + ["-o", str(self.out), "-j", "3", "--minimum-test-timeout", "135",
                                                        "--timeout-multiplier", "15"])

    def test_a_failed_listing_is_a_tool_error(self):
        fake = FakeRun(done(1, stderr="  " + "s" * 50 + "e" * 290 + "0123456789\n"))
        self.assertEqual(self.run_rust(fake), ([], True, "cargo mutants --list exited 1: " + "e" * 290 + "0123456789"))
        self.assertEqual(len(fake.calls), 1)

    def test_nothing_listed_runs_nothing(self):
        for stdout in ("[]", ""):
            with self.subTest(stdout=stdout):
                fake = FakeRun(done(stdout=stdout))
                self.assertEqual(self.run_rust(fake), ([], True, ""))
                self.assertEqual(len(fake.calls), 1)

    def test_a_catch_with_an_unreadable_or_empty_log_file_is_an_error(self):
        listed = done(stdout=json.dumps([{"name": NAME}, {"name": NAME_2}]))
        outcomes = [BASELINE_OK, outcome(NAME, "CaughtMutant", {"Failure": 100}, "log/dir"),
                    outcome(NAME_2, "CaughtMutant", {"Failure": 100}, "log/empty.log")]

        def reply(cmd, kwargs):
            out = self.cargo_mutants(outcomes=outcomes, logs={"log/empty.log": b""})(cmd, kwargs)
            (self.out / "mutants.out" / "log" / "dir").mkdir()  # a folder cannot be read as a file
            return out

        found, _, error = self.run_rust(FakeRun(listed, reply))
        self.assertEqual(error, "")
        self.assertEqual([(x.key, x.status) for x in found], [(NAME, mu.ERROR), (NAME_2, mu.ERROR)])

    def test_the_exit_code_of_the_run(self):
        listed = done(stdout=json.dumps([{"name": NAME}]))
        # The same output folder each time, as a rerun of one unit could meet it again.
        self.assertEqual(self.run_rust(FakeRun(listed, self.cargo_mutants(4))), ([], False, ""))
        for code in (1, 5, 101):
            with self.subTest(code=code):
                got = self.run_rust(FakeRun(listed, self.cargo_mutants(code)))
                self.assertEqual(got, ([], True, f"cargo mutants exited {code}, see {self.out / 'cargo-mutants.log'}"))
        found, green, error = self.run_rust(FakeRun(listed, self.cargo_mutants(0)))
        self.assertEqual((found, green), ([], True))
        self.assertTrue(error.startswith("no outcomes.json: "), error)
        for code in (0, 2, 3):
            with self.subTest(code=code):
                outcomes = [BASELINE_OK, outcome(NAME, "MissedMutant", "Success")]
                found, green, error = self.run_rust(FakeRun(listed, self.cargo_mutants(code, outcomes)))
                self.assertEqual(([x.status for x in found], green, error), ([mu.SURVIVED], True, ""))


class RunPython(unittest.TestCase):
    """run_python against a fake poodle."""

    KEY = [3, 0, 3, 3, "x", "Compare"]

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "root"
        self.tree = Path(tmp.name) / "scratch" / "t"
        self.out = Path(tmp.name) / "o" / "lab_x_x.py"  # two folders that do not exist yet

    def run_python(self, reply, only=None, longer=False, shard=None):
        fake = FakeRun(reply)
        with mock.patch.object(mu.subprocess, "run", fake):
            extra = {"shard": shard} if shard else {}
            got = mu.run_python(self.root, self.tree, "lab/x/x.py", {7, 3}, self.out, 2, only, longer, **extra)
        return got, fake

    def poodle(self, code=0, log=b"", report=None, planned=None):
        """A reply that writes poodle's log, report and the planned list."""

        def reply(cmd, kwargs):
            kwargs["stdout"].flush()
            kwargs["stdout"].buffer.write(log)
            if report is not None:
                (self.out / "poodle.json").write_text(json.dumps(report), encoding="utf-8")
            if planned is not None:
                (self.out / "planned.json").write_text(json.dumps(planned), encoding="utf-8")
            return done(code)

        return reply

    def config(self) -> dict:
        return tomllib.loads((self.out / "poodle.toml").read_text(encoding="utf-8"))["poodle"]

    def test_the_config_the_command_and_the_result(self):
        report = {"mutant_trials": [ClassifyPython.trial(3, "Mutant Found")]}
        (found, green, error), fake = self.run_python(
            self.poodle(report=report, planned=[self.KEY, [7, 0, 7, 1, "y", "Number"]]), only=[json.dumps(self.KEY)])
        self.assertEqual(([(x.line, x.status) for x in found], green, error), ([(3, mu.KILLED), (7, mu.MISSING)], True, ""))
        shim = Path(mu.__file__).resolve().as_posix()
        self.assertEqual(self.config(), {
            "source_folders": ["."], "only_files": ["lab/x/x.py"],
            "work_folder": (self.tree.parent / "work-lab_x_x.py").as_posix(),
            "max_workers": 2, "min_timeout": 45, "timeout_multiplier": 5,
            "runner": "command_line", "skip_mutators": ["all"], "add_mutators": ["mutants.in_diff"],
            "reporters": ["summary", "json"],
            "runner_opts": {"command_line": f"python {shim} --unittest lab/x"},
            "reporter_opts": {"json_report_file": (self.out / "poodle.json").as_posix(),
                              "json_report_found": True, "json_report_not_found": True},
            "mutator_opts": {"in_diff_lines": [3, 7], "in_diff_keep": [self.KEY], "in_diff_shard": [],
                             "in_diff_planned": (self.out / "planned.json").as_posix()},
        })
        cmd, kwargs = fake.calls[0]
        self.assertEqual(cmd, ["uv", "run", "--project", str(self.root / "scripts" / "mutants-py"), "--locked",
                               "--quiet", "poodle", "-c", str(self.out / "poodle.toml")])
        self.assertEqual(sorted(kwargs), ["cwd", "env", "stderr", "stdout"])
        self.assertEqual((kwargs["cwd"], kwargs["stderr"]), (self.tree, subprocess.STDOUT))
        self.assertEqual(Path(kwargs["stdout"].name), self.out / "poodle.log")
        env = kwargs["env"]
        self.assertEqual(env.pop("PYTHONPATH"), str(Path(mu.__file__).resolve().parent))
        self.assertEqual(env.pop("UV_PROJECT_ENVIRONMENT"), str(self.root / "target" / f"mutants-py-venv-{sys.platform}"))
        rest = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "UV_PROJECT_ENVIRONMENT")}
        self.assertEqual(env, rest)

    def test_a_shard_goes_to_in_diff_unless_mutants_are_named(self):
        self.run_python(self.poodle(5), shard=(1, 3))
        self.assertEqual(self.config()["mutator_opts"]["in_diff_shard"], [1, 3])
        self.run_python(self.poodle(5), only=[json.dumps(self.KEY)], shard=(1, 3))
        self.assertEqual(self.config()["mutator_opts"]["in_diff_shard"], [])

    def test_a_retest_has_three_times_the_limits(self):
        self.run_python(self.poodle(5), longer=True)
        self.assertEqual((self.config()["min_timeout"], self.config()["timeout_multiplier"]), (135, 15))
        self.assertEqual(self.config()["mutator_opts"]["in_diff_keep"], [])
        self.assertEqual(self.config()["mutator_opts"]["in_diff_shard"], [])

    def test_the_exit_code_of_the_run(self):
        self.assertEqual(self.run_python(self.poodle(5))[0], ([], True, ""))
        # The log is read as bytes that need not be UTF-8.
        self.assertEqual(self.run_python(self.poodle(3, b"\xff Clean Run Failed\n"))[0], ([], False, ""))
        for code, log in ((3, b"other\n"), (1, b""), (4, b"Clean Run Failed")):
            with self.subTest(code=code):
                got = self.run_python(self.poodle(code, log))[0]
                self.assertEqual(got, ([], True, f"poodle exited {code}, see {self.out / 'poodle.log'}"))
        for report, planned in ((None, []), ({"mutant_trials": []}, None)):
            with self.subTest(report=report):
                for name in ("poodle.json", "planned.json"):
                    (self.out / name).unlink(missing_ok=True)
                found, green, error = self.run_python(self.poodle(0, report=report, planned=planned))[0]
                self.assertEqual((found, green), ([], True))
                self.assertTrue(error.startswith("no poodle report: "), error)


def file_mutation(line: int, end: int, text: str) -> types.SimpleNamespace:
    return types.SimpleNamespace(lineno=line, col_offset=0, end_lineno=end, end_col_offset=1, text=text,
                                 mutator_name="Fake")


class Spoiler:
    """A mutator that changes the ast and the lines it is given, as poodle's own mutators do."""

    def __init__(self, config, echo):
        self.config = config
        echo("made")

    def create_mutations(self, parsed_ast, file_lines):
        parsed_ast.body.clear()
        file_lines.clear()
        return [file_mutation(1, 1, "filtered"), file_mutation(2, 3, "ends on a changed line"),
                file_mutation(4, 4, "unchanged"), file_mutation(5, 6, "the line after is changed"),
                file_mutation(1, 1, "kept")]


class Checker:
    """A mutator that records what it was given and makes nothing."""

    seen = None

    def __init__(self, config, echo):
        pass

    def create_mutations(self, parsed_ast, file_lines):
        Checker.seen = (len(parsed_ast.body), file_lines)
        return None


class InDiff(unittest.TestCase):
    """in_diff, poodle's mutator hook, against a stand-in for poodle.mutate."""

    LINES = ["a = 1", "b = 2"]

    def run_in_diff(self, keep=None, shard=None):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        planned = Path(tmp.name) / "planned.json"
        filters_from = []

        def parse_filters(lines):
            filters_from.append(lines)
            return "the filters"

        def is_filtered(filters, fm):
            self.assertEqual(filters, "the filters")
            return fm.text == "filtered"

        module = types.ModuleType("poodle.mutate")
        module.builtin_mutators = {"Spoiler": Spoiler, "Checker": Checker}
        module.parse_filters = parse_filters
        module.is_filtered = is_filtered
        package = types.ModuleType("poodle")
        package.mutate = module
        opts = {"in_diff_lines": [1, 3, 7], "in_diff_planned": str(planned)}
        if keep is not None:
            opts["in_diff_keep"] = keep
        if shard is not None:
            opts["in_diff_shard"] = shard
        config = types.SimpleNamespace(mutator_opts=opts)
        lines = list(self.LINES)
        with mock.patch.dict(sys.modules, {"poodle": package, "poodle.mutate": module}):
            found = mu.in_diff(config, ast.parse("a = 1\nb = 2\n"), lines, "extra", extra=1)
        self.assertEqual(lines, self.LINES)
        self.assertEqual(filters_from, [self.LINES])
        # Each mutator gets its own copy of the ast and the lines.
        self.assertEqual(Checker.seen, (2, self.LINES))
        return [fm.text for fm in found], json.loads(planned.read_text(encoding="utf-8"))

    def test_keeps_the_changed_lines(self):
        texts, planned = self.run_in_diff()
        self.assertEqual(texts, ["ends on a changed line", "kept"])
        self.assertEqual(planned, [[2, 0, 3, 1, "ends on a changed line", "Fake"], [1, 0, 1, 1, "kept", "Fake"]])

    def test_a_shard_keeps_every_nth_mutant(self):
        self.assertEqual(self.run_in_diff(shard=[0, 2])[0], ["ends on a changed line"])
        texts, planned = self.run_in_diff(shard=[1, 2])
        self.assertEqual((texts, planned), (["kept"], [[1, 0, 1, 1, "kept", "Fake"]]))
        self.assertEqual(self.run_in_diff(shard=[])[0], ["ends on a changed line", "kept"])

    def test_keeps_only_the_listed_mutants(self):
        texts, planned = self.run_in_diff(keep=[[1, 0, 1, 1, "kept", "Fake"]])
        self.assertEqual(texts, ["kept"])
        self.assertEqual(planned, [[1, 0, 1, 1, "kept", "Fake"]])


def tree_files(tree: Path) -> dict[str, bytes]:
    return {p.relative_to(tree).as_posix(): p.read_bytes() for p in tree.rglob("*") if p.is_file()}


class CopyTree(SharedRepo):
    def test_copies_the_tracked_files_as_they_are_in_the_working_tree(self):
        with tempfile.TemporaryDirectory() as dest:
            mu.copy_tree(self.root, Path(dest) / "t")
            got = tree_files(Path(dest) / "t")
        # Not the untracked file, nor the tracked one gone from the working tree.
        self.assertNotIn("other/untracked.py", got)
        self.assertNotIn("other/gone.py", got)
        self.assertEqual({k: got[k] for k in ("other/deep/b.py", "other/deep/c.py", "lab/x/x.py", "lab/r/new.py")},
                         {"other/deep/b.py": b"3\n", "other/deep/c.py": b"4\n", "lab/x/x.py": SHARED_NEW["lab/x/x.py"],
                          "lab/r/new.py": b"1\n2\nthree\n4\n5\n6\n"})
        self.assertEqual(len(got), len(SHARED_BASE) + len(ODD_CHARACTERS) - 1)


class MainArguments(unittest.TestCase):
    """main()'s command line, which it reads before touching git."""

    def run_main(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            try:
                code = mu.main(argv)
            except SystemExit as stop:
                code = stop.code
        return code, out.getvalue(), err.getvalue()

    def test_a_base_and_at_least_one_job_are_required(self):
        for argv in ([], ["--diff", "HEAD", "--jobs", "0"], ["--jobs", "2"]):
            with self.subTest(argv=argv):
                code, _, err = self.run_main(argv)
                self.assertEqual(code, 2)
                self.assertIn("error: --diff BASE is required, and --jobs must be at least 1", err)

    def test_a_shard_is_k_of_n_counting_from_0(self):
        for bad in ("2/2", "a/2", "1", "-1/2", "1/0", "1/2/3"):
            with self.subTest(bad):
                code, _, err = self.run_main(["--diff", "HEAD", f"--shard={bad}"])
                self.assertEqual(code, 2)
                self.assertIn(f"argument --shard: {bad!r} is not K/N with 0 <= K < N, such as 0/2", err)
        self.assertEqual(mu.shard_arg("0/1"), (0, 1))
        self.assertEqual(mu.shard_arg("10/12"), (10, 12))

    def test_earlier_summary_messages(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "s.json"

            def why(text):
                path.write_text(text, encoding="utf-8")
                with self.assertRaises(ValueError) as stop:
                    mu.load_earlier(path)
                return str(stop.exception).replace(str(path), "S")

            self.assertEqual(why('{"mutants": []}'), "S has no record of the lines it mutated, so a rerun cannot trust it; run it in full first")
            self.assertTrue(why("{}").startswith("cannot read S as an earlier run's summary.json: "))
            self.assertEqual(why('{"mutants": [], "diff_lines": {}, "baseline_red": ["rust a", "python b"]}'),
                             "S did not finish (red baseline: rust a, python b), so its files were not all scored")
            self.assertEqual(why('{"mutants": [], "diff_lines": {}, "shard": [0, 2]}'),
                             "S is one shard of a run, so it scored only part of each file; run it without --shard first")

    def test_a_rerun_and_a_shard_do_not_mix(self):
        code, _, err = self.run_main(["--diff", "HEAD", "--rerun", "s.json", "--shard", "0/2"])
        self.assertEqual(code, 2)
        self.assertTrue(err.strip().endswith("--rerun and --shard cannot be used together: a rerun covers whole files"), err)

    def test_help(self):
        code, out, _ = self.run_main(["--help"])
        self.assertEqual(code, 0)
        out = " ".join(out.split())  # argparse wraps to the terminal's width
        self.assertIn("Run mutation tests on the code a diff changes, and print a summary of at most 10 lines.", out)
        self.assertNotIn("Usage: python", out)
        self.assertIn("paths limit the diff to these paths options:", out)
        self.assertIn("--diff BASE mutate the lines changed since the merge base with BASE --jobs JOBS parallel builds "
                      "or test runs (default 2) --shard K/N run only shard K of N (K from 0), so a long run splits into "
                      "runs under a time cap --rerun SUMMARY test only the survivors of the run that wrote this summary.json, "
                      "plus the mutants on lines changed since", out)
        self.assertTrue(out.endswith("lines changed since"), out[-40:])
        self.assertNotIn("--unittest", out)

    def test_unittest_runs_one_folder_and_stops_at_the_first_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "test_one.py").write_text(
                "import unittest\nclass T(unittest.TestCase):\n def test_a(self): self.assertEqual(1, 2)\n"
                " def test_b(self): self.assertEqual(1, 2)\n", encoding="utf-8")
            code, _, err = self.run_main(["--unittest", tmp])
            sys.modules.pop("test_one", None)
        self.assertEqual(code, mu.UNITTEST_FAILED)
        self.assertTrue(err.startswith("F\n"), err[:20])
        self.assertIn("Ran 1 test", err)


class MainRun(SharedRepo):
    """main() on the shared repo, with cargo metadata and each unit's run faked."""

    # The crate, the Python file and two files that are not targets, all changed.
    PATHS = ["crates", "lab/x", "docs", "notes.txt"]

    def run_main(self, argv, results):
        self.shards = []
        root = self.root.resolve()
        self.addCleanup(shutil.rmtree, root / "target", True)
        units, scratch = [], []
        real_run, real_mkdtemp = subprocess.run, tempfile.mkdtemp

        def run(cmd, **kwargs):
            if "bytes-base" in cmd:
                raise subprocess.CalledProcessError(128, cmd, b"", b"fatal: bad \xff base\n")
            if cmd[0] != "cargo":
                return real_run(cmd, **kwargs)
            self.assertEqual(cmd, ["cargo", "metadata", "--no-deps", "--format-version", "1", "--locked"])
            self.assertEqual(kwargs, {"cwd": root, "capture_output": True, "text": True, "encoding": "utf-8", "check": True})
            packages = [{"name": name, "manifest_path": str(root / "crates" / name / "Cargo.toml")} for name in ("seal", "gate")]
            return done(stdout=json.dumps({"packages": packages}))

        def mkdtemp(**kwargs):
            scratch.append(Path(real_mkdtemp(**kwargs)))
            return str(scratch[-1])

        def run_with_reruns(kind, name, unit_args, shard):
            self.shards.append(shard)
            units.append((kind, name, unit_args, tree_files(unit_args[1]) if kind == "python" else {}))
            return results.pop(0)

        out = io.StringIO()
        runs_dir = root / "target" / "mutants"
        before = set(runs_dir.iterdir()) if runs_dir.exists() else set()
        cwd = os.getcwd()
        os.chdir(root / "lab")  # main finds the top of the repo from a subfolder
        try:
            with mock.patch.object(mu.subprocess, "run", run), mock.patch.object(mu.tempfile, "mkdtemp", mkdtemp), \
                    mock.patch.object(mu, "run_with_reruns", run_with_reruns), redirect_stdout(out):
                code = mu.main(argv)
        finally:
            os.chdir(cwd)
        # One new folder, or none when a run in the same second made it already.
        new = set(runs_dir.iterdir()) - before
        self.assertLessEqual(len(new), 1)
        run_dir = new.pop() if new else max(before)
        self.assertRegex(run_dir.name, r"^\d{8}-\d{6}$")
        return code, out.getvalue().splitlines(), units, scratch, root, run_dir

    def test_runs_each_changed_crate_and_python_file_then_writes_the_summary(self):
        python = mu.Mutant("python", "lab/x/x.py", "p", "lab/x/x.py", 4, "Number -> '4'", mu.SURVIVED)
        code, lines, units, scratch, root, out_dir = self.run_main(
            ["--diff", "HEAD", "--jobs", "1", *self.PATHS], [([m(mu.KILLED, "r")], True), ([python], True)])
        self.assertEqual(code, 1)
        self.assertEqual(units[0], ("rust", "seal", (root, "seal", out_dir / "diff.patch", out_dir / "rust" / "seal", 1), {}))
        kind, name, (r, tree, f, changed, o, jobs), files = units[1]
        self.assertEqual((kind, name, r, f, changed, o, jobs),
                         ("python", "lab/x/x.py", root, "lab/x/x.py", {4}, out_dir / "python" / "lab_x_x.py", 1))
        # The tree is a short temp path, removed after the run, holding the working tree's files.
        self.assertEqual((len(scratch), tree), (1, scratch[0] / "t"))
        self.assertTrue(scratch[0].name.startswith("pm-mut-"))
        self.assertFalse(scratch[0].exists())
        self.assertEqual(files["lab/x/x.py"], SHARED_NEW["lab/x/x.py"])
        self.assertEqual(files["crates/seal/Cargo.toml"], SHARED_BASE["crates/seal/Cargo.toml"])
        rel = out_dir.relative_to(root).as_posix()
        self.assertEqual(lines, [
            "mutants on: rust seal, python lab/x/x.py",
            "score: at least 50.0% (1 killed of 2; 0 with no result)",
            "survived 1, timeouts 0 (retested once), errors 0, no result 0, unviable 0 (not scored)",
            "  survived: lab/x/x.py:4 Number -> '4'",
            f"full output: {rel}/summary.json",
        ])
        text = (out_dir / "summary.json").read_text(encoding="utf-8")
        self.assertTrue(text.startswith('{\n "units": [\n  "rust seal",'), text[:40])
        self.assertEqual(json.loads(text), {"units": ["rust seal", "python lab/x/x.py"], "baseline_red": [], "shard": None, "diff_lines": {"lab/x/x.py": [4]},
                                            "lines": lines,
                                            "mutants": [vars(m(mu.KILLED, "r")), vars(python)]})
        # Written as git gave it: the byte in notes.txt that is not UTF-8 is kept.
        patch = (out_dir / "diff.patch").read_bytes()
        self.assertEqual(patch, mu.git_diff(root, "HEAD", self.PATHS).encode("utf-8", errors="surrogateescape"))
        self.assertIn(b"\n+\xe9\n", patch)

    def test_the_run_keeps_its_sources_and_a_rerun_reads_them(self):
        code, lines, units, scratch, root, first = self.run_main(["--diff", "HEAD", "lab/x"], [([], True)])
        self.assertEqual((first / "sources" / "lab" / "x" / "x.py").read_bytes(), SHARED_NEW["lab/x/x.py"])
        earlier = mu.Mutant("python", "lab/x/x.py", "[4,0,4,1,\"x\",\"Number\"]", "lab/x/x.py", 4, "n", mu.SURVIVED)
        (first / "summary.json").write_text(json.dumps({"mutants": [vars(m(mu.KILLED)), vars(earlier)], "diff_lines": {"lab/x/x.py": [4]}}), encoding="utf-8")
        seen = []
        real = mu.rerun_python
        mu.rerun_python = lambda args, prev, old, new, covered: seen.append((prev, old, new, covered)) or ([], True)
        self.addCleanup(setattr, mu, "rerun_python", real)
        self.run_main(["--diff", "HEAD", "--rerun", str(first / "summary.json"), "lab/x"], [])
        self.assertEqual(seen, [([earlier], SHARED_NEW["lab/x/x.py"].decode(), SHARED_NEW["lab/x/x.py"].decode(), {4})])

    def test_an_unusable_earlier_summary_is_a_usage_error_before_anything_is_made(self):
        cases = [("not json", "cannot read"), ('{"nope": 1}', "cannot read"), ('{"mutants": [{"unit": "u"}]}', "cannot read"),
                 ('{"mutants": [], "diff_lines": {}, "baseline_red": ["rust seal"]}', "did not finish"),
                 ('{"mutants": [], "diff_lines": {}, "shard": [0, 2]}', "one shard"), ('{"mutants": []}', "no record")]
        for text, why in cases:
            with self.subTest(text=text):
                bad = self.root / "bad.json"
                bad.write_text(text, encoding="utf-8")
                tmp = Path(tempfile.gettempdir())
                before, runs = set(tmp.glob("pm-mut-*")), set((self.root / "target").glob("mutants/*"))
                with redirect_stderr(io.StringIO()) as err, self.assertRaises(SystemExit) as stop:
                    self.run_main(["--diff", "HEAD", "--rerun", str(bad), "lab/x"], [])
                self.assertEqual(stop.exception.code, 2)
                self.assertIn(f"{bad}", err.getvalue())
                self.assertIn(why, err.getvalue())
                self.assertEqual((set(tmp.glob("pm-mut-*")), set((self.root / "target").glob("mutants/*"))), (before, runs))

    def test_a_shard_reaches_each_unit_and_the_summary(self):
        code, lines, units, _, root, _ = self.run_main(["--diff", "HEAD", "--shard", "1/3", *self.PATHS],
                                                       [([m(mu.KILLED, "r")], True), ([m(mu.KILLED, "p")], True)])
        self.assertEqual((code, self.shards), (0, [(1, 3), (1, 3)]))
        self.assertEqual(lines[0], "mutants on: rust seal, python lab/x/x.py (shard 1/3)")
        summary = json.loads((max((self.root / "target" / "mutants").iterdir()) / "summary.json").read_text(encoding="utf-8"))
        self.assertEqual(summary["shard"], [1, 3])
        self.run_main(["--diff", "HEAD", "docs"], [])
        self.assertEqual(self.shards, [])

    def test_a_red_baseline_stops_the_run(self):
        code, lines, units, scratch, root, out_dir = self.run_main(["--diff", "HEAD", *self.PATHS], [([], False)])
        self.assertEqual(code, 3)
        self.assertEqual([(kind, name, args[-1]) for kind, name, args, _ in units], [("rust", "seal", 2)])
        self.assertEqual(lines[1:], ["baseline not green, nothing scored: rust seal",
                                     f"full output: {out_dir.relative_to(root).as_posix()}/summary.json"])
        self.assertFalse(scratch[0].exists())
        self.assertEqual(json.loads((out_dir / "summary.json").read_text(encoding="utf-8"))["baseline_red"], ["rust seal"])

    def test_paths_limit_the_diff(self):
        code, lines, units, scratch, root, out_dir = self.run_main(["--diff", "HEAD", "docs", "notes.txt"], [])
        self.assertEqual((code, units, scratch), (mu.NOTHING_SELECTED, [], []))
        self.assertEqual(lines[0], "mutants on: nothing")

    def test_a_diff_it_cannot_read_stops_with_exit_3(self):
        code, lines, units, _, root, out_dir = self.run_main(["--diff", "HEAD", "lab/q"], [])
        self.assertEqual((code, units), (3, []))
        self.assertEqual(lines, ["mutants on: nothing, the diff could not be read",
                                 'error: git quoted the path "a/lab/q/caf\\303\\251.py", which this tool does not read; '
                                 "rename the file",
                                 f"full output: {out_dir.relative_to(root).as_posix()}/diff.patch"])

    def test_a_line_hazard_stops_with_exit_3_and_names_the_file(self):
        code, lines, units, _, root, out_dir = self.run_main(["--diff", "HEAD", "lab/h"], [])
        self.assertEqual((code, units), (3, []))
        self.assertEqual(lines, ["mutants on: nothing, lab/h/h.py cannot be mutated",
                                 "error: lab/h/h.py: line 2 holds a lone carriage return, so Python's line numbers "
                                 "differ from git's; remove it or escape it",
                                 f"full output: {out_dir.relative_to(root).as_posix()}/diff.patch"])

    def test_a_base_git_cannot_find_is_a_usage_error(self):
        err = io.StringIO()
        with redirect_stderr(err):
            with self.assertRaises(SystemExit) as stop:
                self.run_main(["--diff", "no-such-base"], [])
        self.assertEqual(stop.exception.code, 2)
        self.assertRegex(err.getvalue(), r"error: git diff against no-such-base failed: fatal: \S")

    def test_a_git_message_that_is_not_utf_8(self):
        err = io.StringIO()
        with redirect_stderr(err), self.assertRaises(SystemExit):
            self.run_main(["--diff", "bytes-base"], [])
        self.assertIn("error: git diff against bytes-base failed: fatal: bad \ufffd base", err.getvalue())

    def test_long_errors_are_cut_to_the_width(self):
        with mock.patch.object(mu, "WIDTH", 40):
            _, lines, *_ = self.run_main(["--diff", "HEAD", "lab/q"], [])
            self.assertEqual(lines[1], "error: git quoted the path \"a/lab/q/c...")

    def test_a_long_hazard_error_is_cut_to_the_width(self):
        with mock.patch.object(mu, "WIDTH", 40):
            _, lines, *_ = self.run_main(["--diff", "HEAD", "lab/h"], [])
            self.assertEqual(lines[1], "error: lab/h/h.py: line 2 holds a lon...")

    def test_a_long_shard_line_is_cut_to_the_width(self):
        with mock.patch.object(mu, "WIDTH", 40):
            _, lines, *_ = self.run_main(["--diff", "HEAD", "--shard", "0/2", *self.PATHS],
                                         [([m(mu.KILLED, "r")], True), ([m(mu.KILLED, "p")], True)])
            self.assertEqual(lines[0], "mutants on: rust seal, python lab/x/x...")

    def test_two_runs_in_one_second_share_its_folder(self):
        class Clock(datetime.datetime):
            @classmethod
            def now(cls, tz=None):
                return cls(2026, 1, 2, 3, 4, 5)

        with mock.patch.object(mu.datetime, "datetime", Clock):
            self.assertEqual(self.run_main(["--diff", "HEAD", "docs"], [])[-1].name, "20260102-030405")
            self.assertEqual(self.run_main(["--diff", "HEAD", "docs"], [])[0], mu.NOTHING_SELECTED)


class RunAsAScript(unittest.TestCase):
    """poodle starts `python mutants.py --unittest DIR` for each mutant."""

    STARTS_PROCESSES = True

    def test_the_exit_code_reaches_the_shell(self):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "test_one.py").write_text("import unittest\nclass T(unittest.TestCase):\n"
                                                " def test_bad(self): self.fail()\n", encoding="utf-8")
            proc = subprocess.run([sys.executable, mu.__file__, "--unittest", tmp], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 1, proc.stderr)
        self.assertIn("Ran 1 test", proc.stderr)


def load_tests(loader, tests, pattern):
    """Run the in-memory tests first and the ones that start git last. The runner stops at
    the first failure, so a mutant an in-memory test catches never waits for the slow ones."""
    flat = []

    def walk(suite):
        for t in suite:
            if isinstance(t, unittest.TestSuite):
                walk(t)
            else:
                flat.append(t)

    walk(tests)
    # A stable sort keeps each class's tests together, so setUpClass runs once per class.
    flat.sort(key=lambda t: getattr(t, "STARTS_PROCESSES", False))
    return unittest.TestSuite(flat)


COV = {1, 2, 3, 4}  # every line of RerunPlan.OLD, as an earlier run's diff


class RerunPlan(unittest.TestCase):
    """--rerun: an earlier run's survivors, plus the mutants on lines changed since."""

    @staticmethod
    def py(status, line, key=None):
        key = key or json.dumps([line, 4, line, 9, "x", "Number"])
        return mu.Mutant("python", "lab/a.py", key, "lab/a.py", line, "Number -> 'x'", status)

    OLD = "a\nb\nc\nd\n"

    def test_a_test_only_change_tests_the_survivors_alone(self):
        prev = [self.py(mu.KILLED, 1), self.py(mu.SURVIVED, 2), self.py(mu.TIMEOUT, 3), self.py(mu.UNVIABLE, 4)]
        since, again, carried = mu.plan_rerun(prev, self.OLD, self.OLD, {1, 2, 3, 4}, COV)
        self.assertEqual(since, set())
        self.assertEqual([m.line for m in again], [2, 3])
        self.assertEqual([m.line for m in carried], [1, 4])

    def test_a_changed_source_line_adds_that_lines_mutants_and_drops_its_old_ones(self):
        prev = [self.py(mu.SURVIVED, 2), self.py(mu.KILLED, 3), self.py(mu.SURVIVED, 4)]
        since, again, carried = mu.plan_rerun(prev, self.OLD, "a\nB\nc\nd\n", {2, 3, 4}, COV)
        self.assertEqual(since, {2})
        self.assertEqual([m.line for m in again], [4])
        self.assertEqual([m.line for m in carried], [3])

    def test_lines_added_above_move_the_old_mutants_with_their_lines(self):
        prev = [self.py(mu.SURVIVED, 3), self.py(mu.KILLED, 4)]
        since, again, carried = mu.plan_rerun(prev, self.OLD, "new\n" + self.OLD, {1, 4, 5}, COV)
        self.assertEqual(since, {1})
        self.assertEqual(again[0].line, 4)
        self.assertEqual(json.loads(again[0].key), [4, 4, 4, 9, "x", "Number"])
        self.assertEqual((carried[0].line, json.loads(carried[0].key)[2]), (5, 5))

    def test_line_map_names_the_unchanged_and_the_changed_lines(self):
        self.assertEqual(mu.line_map("a\nb\nc", "a\nX\nY\nc"), ({1: 1, 3: 4}, {2, 3}))
        self.assertEqual(mu.line_map("a\nb\nc", "a\nc"), ({1: 1, 3: 2}, set()))
        self.assertEqual(mu.line_map("a", "z\na"), ({1: 2}, {1}))

    def test_a_long_file_with_one_repeated_line_still_maps_its_unchanged_lines(self):
        old = "\n".join(["x"] * 300)
        self.assertEqual(mu.line_map(old, "y\n" + old), ({n: n + 1 for n in range(1, 301)}, {1}))

    def test_read_source_keeps_any_byte_and_a_missing_file_is_none(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "f.py"
            path.write_bytes(b"a\xe9\n")
            self.assertEqual(mu.read_source(path), "a\udce9\n")
            self.assertIsNone(mu.read_source(Path(tmp) / "none.py"))

    def test_a_diff_line_the_earlier_run_never_mutated_is_run_in_full(self):
        prev = [self.py(mu.KILLED, 4)]
        since, again, carried = mu.plan_rerun(prev, self.OLD, self.OLD, {1, 3, 4}, {4})
        self.assertEqual((since, again, [m.line for m in carried]), ({1, 3}, [], [4]))

    def test_the_earlier_diff_lines_move_with_the_source(self):
        self.assertEqual(mu.plan_rerun([], self.OLD, "new\n" + self.OLD, {1, 4, 5}, {4})[0], {1, 4})

    def test_since_lines_outside_the_diff_are_left_out(self):
        self.assertEqual(mu.plan_rerun([], self.OLD, "a\nB\nc\nD\n", {4}, COV)[0], {4})

    def test_a_mutant_spanning_a_changed_line_is_dropped(self):
        key = json.dumps([2, 0, 3, 5, "x", "Number"])
        since, again, carried = mu.plan_rerun([self.py(mu.SURVIVED, 2, key)], self.OLD, "a\nb\nINS\nc\nd\n", {3}, COV)
        self.assertEqual((again, carried), ([], []))

    def test_an_earlier_tool_failure_leaves_nothing_to_carry_so_the_file_runs_in_full(self):
        failed = self.py(mu.ERROR, 0, "tool")
        self.assertEqual(mu.plan_rerun([failed, self.py(mu.KILLED, 1)], self.OLD, self.OLD, {2, 3}, COV), ({2, 3}, [], []))

    def test_a_file_with_no_earlier_source_runs_all_its_diff_lines(self):
        self.assertEqual(mu.plan_rerun([], None, self.OLD, {2, 3}, COV), ({2, 3}, [], []))


class RerunPython(unittest.TestCase):
    def run_it(self, prev, old, new, results, lines=frozenset({2, 3}), covered=frozenset(COV)):
        calls = []

        def fake(kind, name, unit_args, only=None, shard=None):
            self.assertEqual((kind, name, shard), ("python", "lab/a.py", None))
            calls.append((sorted(unit_args[3]), str(unit_args[4]), only))
            return results.pop(0)

        with mock.patch.object(mu, "run_with_reruns", fake):
            out = mu.rerun_python(("root", "tree", "lab/a.py", set(lines), Path("out"), 2), prev, old, new, set(covered))
        return out, calls

    def test_survivors_and_changed_lines_are_two_runs_and_the_killed_are_carried(self):
        s, k = RerunPlan.py(mu.SURVIVED, 3), RerunPlan.py(mu.KILLED, 1)
        fresh_s, fresh_c = RerunPlan.py(mu.KILLED, 3), RerunPlan.py(mu.SURVIVED, 2, "c")
        (found, green), calls = self.run_it([s, k], RerunPlan.OLD, "a\nB\nc\nd\n",
                                            [([fresh_c], True), ([fresh_s], True)])
        self.assertTrue(green)
        self.assertEqual(calls, [([2], str(Path("out-since")), None), ([3], str(Path("out-survivors")), [s.key])])
        self.assertEqual(sorted((m.line, m.status) for m in found), [(1, mu.KILLED), (2, mu.SURVIVED), (3, mu.KILLED)])

    def test_a_test_only_change_runs_only_the_survivors(self):
        s = RerunPlan.py(mu.SURVIVED, 3)
        (found, _), calls = self.run_it([s], RerunPlan.OLD, RerunPlan.OLD, [([RerunPlan.py(mu.KILLED, 3)], True)])
        self.assertEqual([c[2] for c in calls], [[s.key]])
        self.assertEqual([m.status for m in found], [mu.KILLED])

    def test_a_survivor_the_run_never_reports_has_no_result(self):
        s = RerunPlan.py(mu.SURVIVED, 3)
        (found, _), _ = self.run_it([s], RerunPlan.OLD, RerunPlan.OLD, [([], True)])
        self.assertEqual([(m.status, m.detail) for m in found], [(mu.MISSING, "no result")])

    def test_a_red_baseline_scores_nothing(self):
        (found, green), _ = self.run_it([RerunPlan.py(mu.SURVIVED, 3)], RerunPlan.OLD, RerunPlan.OLD, [([], False)])
        self.assertEqual((found, green), ([], False))

    def test_nothing_to_run_carries_the_killed(self):
        (found, green), calls = self.run_it([RerunPlan.py(mu.KILLED, 3)], RerunPlan.OLD, RerunPlan.OLD, [])
        self.assertEqual((len(found), green, calls), (1, True, []))


if __name__ == "__main__":
    unittest.main()
