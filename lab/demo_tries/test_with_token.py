"""Tests of with_token.py, with the credential store stubbed: the real token is never read."""

from __future__ import annotations

import contextlib
import io
import os
import subprocess
import sys
import types
import unittest
import unittest.mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import with_token  # noqa: E402

DECOY = "decoy-token-value-0123456789"


def store(value):
    calls = []

    def read():
        calls.append(1)
        if isinstance(value, Exception):
            raise value
        return value

    return read, calls


class TokenEnvTest(unittest.TestCase):
    def test_the_names_are_the_ones_the_demo_and_setup_token_use(self) -> None:
        self.assertEqual((with_token.SERVICE, with_token.USER, with_token.NAME),
                         ("claude", "oauth_token", "CLAUDE_CODE_OAUTH_TOKEN"))
        self.assertEqual(with_token.SIGN_IN,
                         ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN"))

    def test_the_store_is_asked_for_that_service_and_user(self) -> None:
        asked = []
        fake = types.SimpleNamespace(get_password=lambda s, u: asked.append((s, u)) or DECOY)
        with unittest.mock.patch.dict(sys.modules, {"keyring": fake}):
            self.assertEqual(with_token.read_store(), DECOY)
        self.assertEqual(asked, [("claude", "oauth_token")])

    def test_wslenv_with_the_name_among_others_is_not_doubled(self) -> None:
        read, _ = store(DECOY)
        env = with_token.token_env({"WSLENV": f"A:{with_token.NAME}/u:B"}, read)
        self.assertEqual(env["WSLENV"], f"A:{with_token.NAME}/u:B")

    def test_the_store_fills_in_a_missing_token(self) -> None:
        read, calls = store(DECOY)
        env = with_token.token_env({"PATH": "p"}, read)
        self.assertEqual(env, {"PATH": "p", with_token.NAME: DECOY, "WSLENV": with_token.NAME})
        self.assertEqual(len(calls), 1)

    def test_a_token_in_the_environment_wins_and_the_store_is_not_read(self) -> None:
        for name in with_token.SIGN_IN:
            read, calls = store(DECOY)
            env = with_token.token_env({name: "mine"}, read)
            self.assertEqual(env, {name: "mine", "WSLENV": name})
            self.assertEqual(calls, [])

    def test_the_winning_name_from_the_environment_reaches_wslenv_once(self) -> None:
        read, _ = store(DECOY)
        env = with_token.token_env({"ANTHROPIC_API_KEY": "k", "WSLENV": "A"}, read)
        self.assertEqual(env["WSLENV"], "A:ANTHROPIC_API_KEY")
        again = with_token.token_env({"ANTHROPIC_AUTH_TOKEN": "k", "WSLENV": "ANTHROPIC_AUTH_TOKEN/u:B"}, read)
        self.assertEqual(again["WSLENV"], "ANTHROPIC_AUTH_TOKEN/u:B")

    def test_empty_sign_in_variables_are_dropped_from_the_environment(self) -> None:
        read, _ = store(DECOY)
        env = with_token.token_env({"ANTHROPIC_API_KEY": "", "ANTHROPIC_AUTH_TOKEN": " ", "PATH": "p"}, read)
        self.assertEqual(env, {"PATH": "p", with_token.NAME: DECOY, "WSLENV": with_token.NAME})
        kept = with_token.token_env({"ANTHROPIC_API_KEY": "k", with_token.NAME: ""}, read)
        self.assertEqual(kept, {"ANTHROPIC_API_KEY": "k", "WSLENV": "ANTHROPIC_API_KEY"})

    def test_an_empty_token_in_the_environment_does_not_count(self) -> None:
        read, _ = store(DECOY)
        env = with_token.token_env({with_token.NAME: "  ", "ANTHROPIC_API_KEY": ""}, read)
        self.assertEqual(env[with_token.NAME], DECOY)

    def test_wslenv_keeps_its_entries_and_gains_the_name_once(self) -> None:
        read, _ = store(DECOY)
        env = with_token.token_env({"WSLENV": "A/p:B"}, read)
        self.assertEqual(env["WSLENV"], f"A/p:B:{with_token.NAME}")
        again = with_token.token_env({"WSLENV": f"{with_token.NAME}/u"}, read)
        self.assertEqual(again["WSLENV"], f"{with_token.NAME}/u")

    def test_no_token_anywhere_is_none(self) -> None:
        for empty in (None, "", "  "):
            read, _ = store(empty)
            self.assertIsNone(with_token.token_env({}, read))

    def test_the_value_is_stripped(self) -> None:
        read, _ = store(f"  {DECOY}\n")
        self.assertEqual(with_token.token_env({}, read)[with_token.NAME], DECOY)


class MainTest(unittest.TestCase):
    integration = True  # starts a process

    def run_main(self, argv, environ, value):
        out, err = io.StringIO(), io.StringIO()
        read, _ = store(value)
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = with_token.main(argv, environ, read)
        return code, out.getvalue(), err.getvalue()

    def test_the_child_gets_the_token_and_nothing_prints_it(self) -> None:
        probe = f"import os, sys; sys.exit(7 if os.environ.get('{with_token.NAME}') == '{DECOY}' else 1)"
        code, out, err = self.run_main(["--", sys.executable, "-c", probe], {}, DECOY)
        self.assertEqual(code, 7)
        self.assertNotIn(DECOY, out + err)

    def test_no_token_is_refused_in_one_line_without_a_value(self) -> None:
        code, out, err = self.run_main(["--", sys.executable, "-c", "pass"], {}, None)
        self.assertEqual((code, out), (2, ""))
        self.assertEqual(len(err.splitlines()), 1)
        self.assertEqual(err, "refused: no token: CLAUDE_CODE_OAUTH_TOKEN is missing and the credential store"
                              " has no claude/oauth_token; run `claude setup-token`, then `keyring set claude oauth_token`\n")

    def test_a_broken_store_is_refused_and_the_error_text_is_not_shown(self) -> None:
        code, _, err = self.run_main(["--", "x"], {}, RuntimeError(f"locked {DECOY}"))
        self.assertEqual(code, 2)
        self.assertEqual(err, "refused: cannot read the credential store (RuntimeError)\n")

    def test_no_command_is_refused(self) -> None:
        for argv in ([], ["--"]):
            code, _, err = self.run_main(argv, {with_token.NAME: "x"}, None)
            self.assertEqual(code, 2)
            self.assertEqual(err, "refused: give the command to run after --\n")

    def test_the_command_may_come_without_the_dashes(self) -> None:
        code, _, _ = self.run_main([sys.executable, "-c", "raise SystemExit(5)"], {with_token.NAME: "x"}, None)
        self.assertEqual(code, 5)

    def test_run_as_a_script_it_uses_the_real_environment_and_the_exit_code(self) -> None:
        env = dict(os.environ, **{with_token.NAME: "x"})
        done = subprocess.run([sys.executable, with_token.__file__, "--", sys.executable, "-c",
                               "raise SystemExit(3)"], env=env, capture_output=True, check=False)
        self.assertEqual(done.returncode, 3)


if __name__ == "__main__":
    unittest.main()
