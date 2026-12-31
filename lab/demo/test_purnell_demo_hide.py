"""purnell_demo_hide: a token's signature is hidden, whole or cut short, and the rest of the text is left alone.
Every token here is made up."""

from __future__ import annotations

import random
import re
import tomllib
import unittest
from pathlib import Path

import purnell_demo as pd
import purnell_demo_hide as h

HERE = Path(__file__).resolve().parent
MARK = "<redacted:signature>"
RUN = "4bf92f3577b34da6a3ce929d0e0e4736"
CALL = "http GET http 127.0.0.1:8401 /orders/4471;"
MCP = "mcp POST https mcp.example.com /mcp tools/call get%20doc;"


def signature(chars: int, alphabet: str) -> str:
    pick = random.Random(chars)  # the same made-up signature every time
    return "".join(pick.choice(alphabet) for _ in range(chars))


V3 = signature(128, "0123456789abcdef")
V4 = signature(4412, "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_")


def head(version: str, calls: str = CALL) -> str:
    return f"{version};test-only-p;4102444800;{RUN};{calls}"


class Hidden(unittest.TestCase):
    def test_a_whole_token_of_each_version(self) -> None:
        for version, sig in (("v3", V3), ("v4", V4)):
            for calls in ("", CALL, CALL + MCP, CALL * 54):
                with self.subTest(version=version, calls=len(calls)):
                    self.assertEqual(h.hide(head(version, calls) + sig), head(version, calls) + MARK)

    def test_text_after_the_signature_is_left_for_the_other_checks(self) -> None:
        for after in (" next", '"}', "\nnext", "\r\n", ";more", "\\n", "\\u0022", "", "=", "+/x", "<home>"):
            with self.subTest(after=after):
                self.assertEqual(h.hide(f"a {head('v4')}{V4}{after}"), f"a {head('v4')}{MARK}{after}")

    def test_several_tokens_on_one_line(self) -> None:
        a, b = head("v3"), head("v4", "")
        self.assertEqual(h.hide(f'{{"a": "{a}{V3}", "b": "{b}{V4}"}}'), f'{{"a": "{a}{MARK}", "b": "{b}{MARK}"}}')

    def test_a_token_right_after_another_keeps_its_own_signature_hidden(self) -> None:
        a, b = head("v4"), head("v3")
        for cut in (0, 1, 40, 4412):
            with self.subTest(cut=cut):
                first = a + (MARK if cut else "")
                self.assertEqual(h.hide(a + V4[:cut] + b + V3), first + b + MARK)

    def test_a_signature_with_a_v_in_it_is_hidden_whole(self) -> None:
        for sig in ("v", "abv", "v3", "vvv4vv"):
            with self.subTest(sig=sig):
                self.assertEqual(h.hide(f"{head('v4')}{sig} x"), f"{head('v4')}{MARK} x")

    def test_the_longest_fields(self) -> None:
        start = f"v4;{'k' * 32};{'9' * 20};{'r' * 64};"
        self.assertEqual(h.hide(start + "abc"), start + MARK)

    def test_what_the_publish_step_hid_before_is_still_hidden(self) -> None:
        """Any version and any fields, with 128 hex digits."""
        for start in ("v3;caveat one;9;r;", "v1;x;", "v12;k;1;r;sql select 1;", f"{head('v3')}note here;"):
            with self.subTest(start=start):
                self.assertNotIn(V3, h.hide(start + V3))

    def test_text_that_only_looks_like_a_token_is_left_alone(self) -> None:
        for text in ("", "v3", "v4;", "v3;k;1;r", "v5;k;1;r;abc", "v30;k;1;r;abc", "v3;k;soon;r;abc",
                     f"v3;{'k' * 33};1;r;abc", f"v3;k;{'1' * 21};r;abc", f"v3;k;1;{'r' * 65};abc",
                     "v3;k k;1;r;abc", head("v4", ""), head("v4"), f"{head('v4')} next",
                     "v1;x;" + "a" * 127, "a" * 128):
            with self.subTest(text=text):
                self.assertEqual(h.hide(text), text)

    def test_hiding_twice_changes_nothing(self) -> None:
        once = h.hide(head("v4") + V4)
        self.assertEqual(h.hide(once), once)

    def test_the_call_kinds_are_the_ones_the_format_writes(self) -> None:
        source = (HERE.parent.parent / "crates/token/src/format.rs").read_text(encoding="utf-8")
        kinds = re.findall(r'const \w+_KIND: &\[u8\] = b"([^"]+)";', source)
        self.assertEqual(sorted(kinds), sorted(h.KINDS))


class CutAnywhere(unittest.TestCase):
    """A token cut at every place in its signature, with different text after it."""

    integration = True

    def check(self, after: str) -> None:
        for version, sig in (("v4", V4), ("v3", V3)):
            start = head(version, CALL + MCP)
            for cut in range(len(sig) + 1):
                want = start + (MARK if cut else "") + after
                if h.hide(start + sig[:cut] + after) != want:
                    self.fail(f"{version} cut at {cut}")

    def test_end_of_file(self) -> None:
        self.check("")

    def test_then_a_space_and_words(self) -> None:
        self.check(" and then; more words;")

    def test_then_a_quote(self) -> None:
        self.check('", "next": 1}')

    def test_then_a_newline(self) -> None:
        self.check("\nhttp GET;")

    def test_then_a_semicolon(self) -> None:
        self.check(";rest")

    def test_then_a_json_escape(self) -> None:
        self.check("\\n done")


class Shipped(unittest.TestCase):
    def test_the_package_holds_the_module_and_the_fence_denies_it(self) -> None:
        build = tomllib.loads((HERE / "pyproject.toml").read_text(encoding="utf-8"))["tool"]["hatch"]["build"]
        for target in build["targets"].values():
            self.assertIn("purnell_demo_hide.py", target["only-include"])
        self.assertIn(HERE / "purnell_demo_hide.py", pd.demo_files())


if __name__ == "__main__":
    unittest.main()
