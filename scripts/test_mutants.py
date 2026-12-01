"""Tests for scripts/mutants.py: the scoring rules, each shown on a deliberately broken run.

Run with `python -m unittest discover -s scripts -p "test_*.py"`.
"""

from __future__ import annotations

import errno
import io
import os
import re
import socket
import subprocess
import sys
import tempfile
import textwrap
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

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

    def run_fake(self, *results):
        calls = []
        script = list(results)

        def fake(kind, *args, only=None, longer=False):
            calls.append((only, longer, str(args[-2])))
            return script.pop(0)

        real, mu.run_unit = mu.run_unit, fake
        try:
            found, green = mu.run_with_reruns("rust", "seal", ("root", "seal", "diff", Path("out"), 2))
        finally:
            mu.run_unit = real
        return found, green, calls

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

    def test_a_red_baseline_on_a_rerun_keeps_the_error(self):
        found, green, _ = self.run_fake(([m(mu.ERROR, "a")], True, ""), ([], False, ""))
        self.assertTrue(green)
        self.assertEqual(found[0].status, mu.ERROR)


class GitDiffIgnoresUserConfig(unittest.TestCase):
    """git_diff reads the same paths whatever the user's git config says."""

    STARTS_PROCESSES = True
    CONFIGS = [("diff.mnemonicPrefix", "true"), ("diff.noprefix", "true"), ("color.diff", "always"),
               ("color.ui", "always"), ("diff.relative", "true"), ("diff.suppressBlankEmpty", "true")]
    # The base file has a blank line 2, and the working tree adds line 4.
    BASE = "a = 1\n\nb = 2\n"
    WANT = {"lab/x/x.py": {4}}

    @classmethod
    def setUpClass(cls):
        # One repo for the class: each test puts back any setting it adds.
        cls.tmp = temp_repo({"lab/x/x.py": cls.BASE.encode()}, {"lab/x/x.py": (cls.BASE + "c = 3\n").encode()})
        cls.root = Path(cls.tmp.name)
        cls.config_file = cls.root / ".git" / "config"

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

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

    def diff_with_env(self, env: dict) -> str:
        saved = {k: os.environ.get(k) for k in env}
        os.environ.update(env)
        try:
            return mu.git_diff(self.root, "HEAD", [])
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
        plain = self.git("diff", "--merge-base", "HEAD", config=[("diff.mnemonicPrefix", "true")])
        self.assertIn("+++ w/lab/x/x.py", plain)
        blank = self.git("diff", "--merge-base", "HEAD", config=[("diff.suppressBlankEmpty", "true")])
        self.assertIn("\n a = 1\n\n b = 2\n+c = 3\n", blank)
        self.add_textconv()
        # The driver shifts every line by one, so a plain diff names the wrong line.
        self.assertEqual(mu.changed_lines(self.git("diff", "--merge-base", "HEAD")), {"lab/x/x.py": {5}})

    def test_repo_config_is_overridden(self):
        for key, value in self.CONFIGS:
            with self.subTest(config=key):
                saved = self.config_file.read_bytes()
                self.with_repo_config(key, value)
                try:
                    self.assertEqual(mu.changed_lines(mu.git_diff(self.root, "HEAD", [])), self.WANT)
                finally:
                    self.config_file.write_bytes(saved)

    def test_config_from_the_environment_is_dropped(self):
        for key, value in self.CONFIGS:
            with self.subTest(config=key):
                diff = self.diff_with_env({"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": key, "GIT_CONFIG_VALUE_0": value})
                self.assertEqual(mu.changed_lines(diff), self.WANT)

    def test_a_textconv_driver_is_not_used(self):
        self.add_textconv()
        self.assertEqual(mu.changed_lines(mu.git_diff(self.root, "HEAD", [])), self.WANT)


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


class GitDiffBytes(unittest.TestCase):
    """Characters that str.splitlines() or text mode would split on stay inside their line."""

    STARTS_PROCESSES = True

    @classmethod
    def setUpClass(cls):
        # One repo: a file per odd character, and a file whose name git quotes.
        base, new = {}, {}
        for i, (_, ch) in enumerate(ODD_CHARACTERS):
            base[f"lab/odd/x{i}.py"] = b"a = 1\n# x" + ch + b"y\nb = 2\n"
            new[f"lab/odd/x{i}.py"] = base[f"lab/odd/x{i}.py"] + b"c = 3\n"
        base["lab/q/café.py"] = b"a = 1\n"
        new["lab/q/café.py"] = b"a = 1\nb = 2\n"
        cls.tmp = temp_repo(base, new)
        cls.root = Path(cls.tmp.name)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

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


class Main(unittest.TestCase):
    """main() on a real temp repo."""

    STARTS_PROCESSES = True

    def test_main_stops_with_exit_3_and_names_the_file(self):
        base = {"lab/x/x.py": b"a = 1\n"}
        tmp = temp_repo(base, {"lab/x/x.py": b"a = 1\n# x\ry\nb = 2\n"})
        with tmp:
            cwd = os.getcwd()
            os.chdir(tmp.name)
            try:
                out = io.StringIO()
                with redirect_stdout(out):
                    code = mu.main(["--diff", "HEAD"])
            finally:
                os.chdir(cwd)
        self.assertEqual(code, 3)
        self.assertIn("error: lab/x/x.py: line 2 holds a lone carriage return", out.getvalue())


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

    def run_dir(self, body: str) -> int:
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "test_case.py").write_text(textwrap.dedent(body), encoding="utf-8")
            with redirect_stderr(io.StringIO()):
                code = mu.run_unittest(tmp)
            for name in [n for n in sys.modules if n == "test_case"]:
                del sys.modules[name]
            return code

    def test_runner_exit_codes(self):
        self.assertEqual(self.run_dir("import unittest\nclass T(unittest.TestCase):\n def test_ok(self): pass\n"), 0)
        self.assertEqual(self.run_dir(
            "import unittest\nclass T(unittest.TestCase):\n def test_bad(self): self.assertEqual(1, 2)\n"), 1)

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


if __name__ == "__main__":
    unittest.main()
