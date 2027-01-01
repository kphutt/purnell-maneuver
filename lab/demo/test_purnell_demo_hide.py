"""purnell_demo_hide: a token's signature is hidden, whole or cut short, and the rest of the text is left alone.
Every token here is made up."""

from __future__ import annotations

import itertools
import json
import random
import re
import time
import tomllib
import unittest
from pathlib import Path
from urllib.parse import quote, urlencode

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


class ADecodedText(unittest.TestCase):
    def test_each_view_has_one_more_layer_off(self) -> None:
        self.assertEqual(h.decoded("g%2525h%41i%42j"), ["g%2525h%41i%42j", "g%25hAiBj", "g%hAiBj"])
        self.assertEqual(h.decoded(r"a\u0041b\nc%41"), [r"a\u0041b\nc%41", "aAb\nc%41", "aAb\ncA"])

    def test_text_still_changing_after_the_last_round_gives_only_texts(self) -> None:
        views = h.decoded("%" + "25" * 8 + "41")
        self.assertEqual((len(views), views[-1]), (h.ROUNDS + 1, "%41"))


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

    def test_a_following_v4_token_is_found_too(self) -> None:
        self.assertEqual(h.hide(head("v4") + "Ab-_" + head("v4") + "Cd-_"), head("v4") + MARK + head("v4") + MARK)

    def test_what_the_publish_step_hid_before_is_still_hidden(self) -> None:
        """Any version and any fields, with 128 hex digits."""
        for start in ("v3;caveat one;9;r;", "v1;x;", "v12;k;1;r;sql select 1;", f"{head('v3')}note here;"):
            with self.subTest(start=start):
                self.assertEqual(h.hide(start + V3), start + MARK)
        self.assertEqual(h.hide(f"v1;x;{V3};{V3}"), f"v1;x;{MARK};{MARK}")
        for text in (f";{V3}", f'v1;x" ;{V3}', f"v1;x\n;{V3}"):  # no marker on this line, or since the last quote
            with self.subTest(text=text):
                self.assertEqual(h.hide(text), text)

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


class Encoded(unittest.TestCase):
    """A token whose separators or characters are written as percent or JSON escapes."""

    def test_a_token_sent_in_a_url(self) -> None:
        for sig in (V3, V4, "Ab-_"):
            token = head("v3" if sig == V3 else "v4", CALL + MCP) + sig
            for text in (urlencode({"t": token}), quote(token, safe=""), quote(token, safe="").lower()):
                with self.subTest(text=text[:60], chars=len(sig)):
                    hidden = h.hide(text)
                    self.assertIn(MARK, hidden)
                    self.assertNotIn(sig[:4].lower(), hidden[hidden.index(MARK):].lower())
                    self.assertEqual(hidden[hidden.index(MARK):], MARK)

    def test_only_the_signature_is_replaced_in_an_encoded_token(self) -> None:
        for text, want in (
                ("/x?t=v4%3Bk%3B1%3Br%3BAb-_", f"/x?t=v4%3Bk%3B1%3Br%3B{MARK}"),
                ("/x?t=v4%3bk%3b1%3br%3bAb%2D_ a", f"/x?t=v4%3bk%3b1%3br%3b{MARK} a"),
                ("v4;k;1;r;http%20GET%20http%20127.0.0.1:8401%20%2Fa;Ab-_",
                 f"v4;k;1;r;http%20GET%20http%20127.0.0.1:8401%20%2Fa;{MARK}"),
                ("v4;k;1;r;http+GET+http+h:1+/a;Ab-_", f"v4;k;1;r;http+GET+http+h:1+/a;{MARK}"),
                ("v4;k;1;r;mcp POST https h /m tools/call get%3Bdoc;Ab-_",
                 f"v4;k;1;r;mcp POST https h /m tools/call get%3Bdoc;{MARK}"),
                (r"v4\u003Bk\u003b1\u003br\u003bAb-_", rf"v4\u003Bk\u003b1\u003br\u003b{MARK}"),
                (r'{"result":"v4;k;1;r;Ab\u002d_"}', f'{{"result":"v4;k;1;r;{MARK}"}}'),
                (r'"{\"t\":\"v4\\u003bk\\u003b1\\u003br\\u003bAb-_\"}"',
                 rf'"{{\"t\":\"v4\\u003bk\\u003b1\\u003br\\u003b{MARK}\"}}"')):
            with self.subTest(text=text):
                self.assertEqual(h.hide(text), want)


class Calls(unittest.TestCase):
    def test_a_quote_in_an_mcp_value(self) -> None:
        for value in ('get"doc', 'get\\"doc', '"'):
            start = f"v4;k;1;r;mcp POST https mcp.example.com /mcp tools/call {value};"
            with self.subTest(value=value):
                self.assertEqual(h.hide(start + "Ab-_"), start + MARK)

    def test_a_call_never_runs_from_one_json_field_into_the_next(self) -> None:
        text = json.dumps({"a": "v4;k;1;r;mcp POST https h /p tools/call x", "b": "y;z"}, separators=(",", ":"))
        self.assertIn('"b":"y;z"', h.hide(text))

    def test_only_a_call_of_the_real_shape_is_kept(self) -> None:
        for word in ("mcp", "http", "abc"):
            for rest in (" and then; more words;", ";", " GET http h;"):
                with self.subTest(word=word, rest=rest):
                    self.assertEqual(h.hide(f"v4;k;1;r;{word}{rest}"), f"v4;k;1;r;{MARK}{rest}")

    def test_a_signature_that_starts_like_a_call_does_not_swallow_the_next_token(self) -> None:
        for word in ("mcp", "http"):
            with self.subTest(word=word):
                self.assertEqual(h.hide(f"v4;k;1;r;{word} v4;k;1;r;Ab-_"), f"v4;k;1;r;{MARK} v4;k;1;r;{MARK}")


class Bounded(unittest.TestCase):
    def test_no_more_than_a_signature_is_replaced(self) -> None:
        for start, sig in (("v3;k;9;r;", V3), ("v4;k;9;r;", V4)):
            with self.subTest(start=start):
                self.assertEqual(h.hide(start + sig + "X-API-Key: zz"), start + MARK + "X-API-Key: zz")

    def test_integration_many_token_starts_take_well_under_a_second(self) -> None:
        for text in ("v4;" * 12000, "v4;k;1;r;" * 4000, "v4;k;1;r;http+" + "+" * 36000, "%" + "25" * 18000):
            with self.subTest(text=text[:20]):
                start = time.perf_counter()
                h.hide(text)
                h.unsafe(text)
                self.assertLess(time.perf_counter() - start, 0.9)


class Unsafe(unittest.TestCase):
    """The check the publish step runs: may this text still hold a signature?"""

    def test_a_token_in_any_spelling_is_a_hit(self) -> None:
        token = head("v4") + "Ab-_"
        for text in (token, urlencode({"t": token}), quote(quote(token, safe=""), safe=""),
                     r"v4\u003bk\u003b1\u003br\u003bAb-_", json.dumps(json.dumps(token)),
                     "v4;k;1;r;grpc POST https h /p;Ab-_", f"v4;k;1;r;{MARK}-_", f"v4;k;1;r;{MARK}%2D_",
                     f"v4;k;1;r;{MARK} POST https h /p;Ab-_", f"v3;k;9;r;{V3[:126]}.txt",
                     f"{token} {head('v4')}{MARK}"):
            with self.subTest(text=text[:80]):
                self.assertTrue(h.unsafe(text))
                self.assertTrue(h.unsafe(h.hide(text)) or MARK in h.hide(text))

    def test_hidden_and_harmless_text_passes(self) -> None:
        for text in ("", "v4;", head("v4"), head("v4", ""), head("v4") + MARK, head("v4", CALL + MCP) + MARK,
                     head("v3") + MARK + '", "next": 1}', head("v4") + MARK + " and then http stops;",
                     head("v4") + MARK + head("v4") + MARK, head("v4", "") + head("v4", "") + MARK,
                     "v3;k;1;r;<signature>", "100% of v4 %zz", "C:\\new\\table"):
            with self.subTest(text=text[:80]):
                self.assertFalse(h.unsafe(text))

    def test_text_still_changing_after_the_last_round_is_a_hit(self) -> None:
        def nested(layers: int) -> str:
            return "%" + "25" * (layers - 1) + "41"
        self.assertFalse(h.unsafe(nested(8)))
        self.assertTrue(h.unsafe(nested(9)))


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


class SemicolonInAValue(unittest.TestCase):
    def test_no_short_signature_gets_past_both_rules(self) -> None:
        escapes = (str, quote, lambda t: t.replace(";", "%3B"), lambda t: t.replace(";", "\\u003b"))
        for value in ("a;b", "a+b;c", "a;b c", "a; b", "a;"):
            for inner in (quote, lambda t: quote(quote(t)), lambda t: t.replace(";", "%3B").replace(" ", "%20")):
                for space, outer in itertools.product(" +", escapes):
                    call = f"mcp POST https h /m tools/call {inner(value)};".replace(" ", space)
                    text = h.hide(outer(f"v4;k;1;r;{call}Qz7"))
                    with self.subTest(text=text):
                        self.assertTrue("Qz7" not in text or h.unsafe(text))

    def test_a_value_with_a_semicolon_and_then_a_quote_is_a_hit(self) -> None:
        for after in ",:}]":
            token = f"v4;k;9;r;mcp POST https h /m tools/call a%3Bb\"{after}c;Qz7"
            for text in (token, json.dumps({"t": token}), quote(token), token + "x" * 4409):
                with self.subTest(text=text[:70]):
                    self.assertTrue(h.unsafe(text))
                    self.assertTrue(h.unsafe(h.hide(text)))

    def test_a_value_with_an_escaped_semicolon_in_a_json_string_is_read_whole(self) -> None:
        text = r"v4\u003bk\u003b1\u003br\u003bmcp POST https h /m tools/call a%3Bb\u003b"
        self.assertEqual(h.hide(text + "Qz7"), text + MARK)


class After(unittest.TestCase):
    def test_words_after_a_hidden_signature_are_not_the_rest_of_a_call(self) -> None:
        self.assertFalse(h.unsafe(f"v4;k;1;r;{MARK} from http logs."))
        self.assertTrue(h.unsafe(f"v4;k;1;r;{MARK} GET http h /a;Ab"))

    def test_the_rest_of_a_call_is_a_hit_with_nothing_after_it(self) -> None:
        for rest in (" GET http h /a", " POST https h /p", "+GET+http+h+/a"):
            with self.subTest(rest=rest):
                self.assertTrue(h.unsafe(f"v4;k;1;r;{MARK}{rest}"))


class Shipped(unittest.TestCase):
    def test_the_package_holds_the_module_and_the_fence_denies_it(self) -> None:
        build = tomllib.loads((HERE / "pyproject.toml").read_text(encoding="utf-8"))["tool"]["hatch"]["build"]
        for target in build["targets"].values():
            self.assertIn("purnell_demo_hide.py", target["only-include"])
        self.assertIn(HERE / "purnell_demo_hide.py", pd.demo_files())


if __name__ == "__main__":
    unittest.main()
