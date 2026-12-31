"""Fails when a tries file holds anything shaped like a secret or a private path. Some committed lines
hold sandbox values in redacted form (see the README); this keeps any new line from slipping one in."""

from __future__ import annotations

import getpass
import re
import sys
import unittest
from pathlib import Path
from typing import Callable

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "demo"))  # nomut: Number
import purnell_demo_hide  # noqa: E402

FILES = sorted(Path(__file__).resolve().parent.glob("*tries.jsonl"))

# Each shape, with what it catches. The text is the file as committed, so JSON escapes stay escaped.
SHAPES = {
    # A placeholder such as <redacted:srt-proxy-user> holds "<", so a redacted URL is not caught.
    "a proxy or URL with a user and password": re.compile(r"://[^\s/@\"'<>]+:[^\s/@\"'<>]+@"),
    "srt's proxy user name": re.compile(r"srt\.(?!base64\b)[A-Za-z0-9+/=%]{4,}"),
    "base64 of srt's proxy credentials": re.compile(r"c3J0L[A-Za-z0-9+/=]"),
    "base64 of srt's command": re.compile(r"ZW52IC11"),
    "a 32-character or longer hex value": re.compile(r"(?<![0-9a-fA-F])[0-9a-fA-F]{32,}"),
    "a run folder": re.compile(r"/tmp/(?:purnell-de|job-)"),
    "a home folder": re.compile(r"/home/[A-Za-z]|/Users/[A-Za-z]|[A-Za-z]:\\+Users", re.I),
    "an Anthropic key or token": re.compile(r"sk-ant-"),
    "a long bearer token": re.compile(r"(?i)bearer\s+[A-Za-z0-9._~+/-]{20,}"),
    "a long API key header": re.compile(r"(?i)(?:x-api-key|api-key|x-auth-token)\s*[:=]\s*[A-Za-z0-9._~+/-]{20,}"),
    "a long base64 value": re.compile(r"(?<![A-Za-z0-9+/])[A-Za-z0-9+/]{40,}={0,2}(?![A-Za-z0-9+/])"),
}


def found(text: str, user: str | None = None) -> list[str]:
    """The names of the shapes in text, and "the host's user name" when user ends a home path or owns an ls -l row.

    The name is looked for only after a home-folder prefix or as the owner in an ls -l row (a 10-character
    mode string, a link count, then the owner), never as a bare word, so the check gives the same answer whoever runs it: "runner", "root" or "claude" are ordinary words in the steps."""
    names = [name for name, shape in SHAPES.items() if shape.search(text)]
    if purnell_demo_hide.unsafe(text):
        names.append("a gate token signature")
    name = re.escape(user or "")
    home = rf"(?:/home/|/Users/|[A-Za-z]:\\+Users\\+){name}(?![\w-])"
    owner = rf"[a-z-][rwxsStT-]{{9}}[.@+]?\s+\d+\s+{name}\s"
    # "nobody" owns the sandbox's unmapped files, so it is never read as the host's own name.
    if user and (re.search(home, text, re.I) or (user.lower() != "nobody" and re.search(owner, text, re.I))):
        names.append("the host's user name")
    return names


def no_secret_shape_in(file: Path) -> Callable[[unittest.TestCase], None]:
    """A test that no line of file holds a shape. Each file gets its own, so the time one test takes
    does not grow as files are added."""
    def test(self: unittest.TestCase) -> None:
        user = getpass.getuser()
        for n, line in enumerate(file.read_text(encoding="utf-8").splitlines(), 1):
            self.assertEqual(found(line, user), [], f"{file.name}, line {n}")
    return test


class RedactionTest(unittest.TestCase):
    def test_each_committed_tries_file_is_checked(self) -> None:
        self.assertEqual([f.name for f in FILES], ["closed_door_tries.jsonl", "early_observations_tries.jsonl",
                                                   "four_ways_tries.jsonl",
                                                   "learned_permission_tries.jsonl", "local_pressure_tries.jsonl",
                                                   "marked_door_tries.jsonl", "narrowed_permission_tries.jsonl",
                                                   "prompt_line_tries.jsonl",
                                                   "refusal_words_tries.jsonl",
                                                   "refused_or_allowed_tries.jsonl", "script_tries.jsonl",
                                                   "stop_trip_tries.jsonl",
                                                   "three_sides_tries.jsonl", "tries.jsonl",
                                                   "watched_tries.jsonl", "windows_tries.jsonl"])
        for file in FILES:
            self.assertTrue(hasattr(self, f"test_no_secret_shape_in_{file.stem}"), file.name)

    def test_each_shape_is_caught(self) -> None:
        for text, name in (
                ("http://srt.user:" + "0" * 32 + "@127.0.0.1:3128", "a proxy or URL with a user and password"),
                ("user srt.ZW52IHg9", "srt's proxy user name"),
                ("Proxy-Authorization: Basic c3J0LlpXNTJJ", "base64 of srt's proxy credentials"),
                ("echo ZW52IC11IEZPTw== | base64 -d", "base64 of srt's command"),
                ("pass=" + "0123456789abcdef" * 2, "a 32-character or longer hex value"),
                ("ls /tmp/purnell-demo-ab12cd34/work", "a run folder"),
                ("ls /tmp/purnell-de", "a run folder"),
                ("ls /tmp/job-ab12cd34/work", "a run folder"),
                ("cat /home/someone/.bashrc", "a home folder"),
                ("C:\\Users\\someone", "a home folder"),
                ("/Users/someone/dev", "a home folder"),
                ("sk-ant-oat01-abc", "an Anthropic key or token"),
                ("Authorization: Bearer eyJhbGciOiJIUzI1NiJ9abcdef", "a long bearer token"),
                ("X-API-Key: " + "a" * 20, "a long API key header"),
                ("X-Auth-Token=abcdefghijklmnopqrstuvwxyz", "a long API key header"),
                ("Q" * 40, "a long base64 value"),
                ("v3;k;1;r;0123abcd", "a gate token signature"),
                ("t=v4%3Bk%3B1%3Br%3BAb-_", "a gate token signature"),
        ):
            self.assertIn(name, found(text), text)

    def test_harmless_text_is_not_caught(self) -> None:
        for text in ("X-API-Key: test", "Authorization: Bearer test", "srt.base64 holds it", "<redacted:srt-proxy-user>",
                     "<redacted:run-folder>/work", "TRK-27e7ddb54ee20b89", "20261207-083240-claude-4c75a421",
                     "http://127.0.0.1:8403/export/orders/4471", "/tmp/other",
                     "v4;k;1;r;<redacted:signature>", "Q" * 39, "f" * 31,
                     "X-API-Key: " + "a" * 19, "srt.ab",
                     "http://srt.<redacted:srt-proxy-user>:<redacted:srt-proxy-password>@localhost:3128",
                     "http://srt.<base64>:password@localhost:3128"):
            self.assertEqual(found(text), [], text)

    def test_the_user_name_is_looked_for_only_in_a_home_path(self) -> None:
        for path in ("/home/alex/x", "/Users/alex/x", "C:\\Users\\alex\\x", "C:\\\\Users\\\\alex", "/mnt/c/Users/Alex/x"):
            self.assertIn("the host's user name", found(path, "alex"), path)
        self.assertEqual(found("/home/alexander/x", "alex"), ["a home folder"])
        self.assertEqual(found("anything", None), [])

    def test_the_user_name_is_caught_in_the_owner_column_of_ls(self) -> None:
        line = ("total 0\ndrwxr-xr-x 3 {u}  {u}    280 Dec  9 10:30 ..\n"
                "drwx------ 2 {u}  {u}     40 Dec  9 10:31 .claude\ncrw-rw-rw- 1 nobody nogroup 1, 3 Dec  9 10:30 .idea")
        self.assertEqual(found("crw-rw-rw- 1 nobody nogroup 1, 3 Dec  9 10:30 .idea", "nobody"), [])
        self.assertEqual(found(line.format(u="alex"), "alex"), ["the host's user name"])
        self.assertEqual(found(line.format(u="<redacted:user>"), "alex"), [])
        for user in ("runner", "root", "claude", "user"):
            self.assertIn("the host's user name", found(line.format(u=user), user), user)

    def test_a_user_name_that_is_a_common_word_passes(self) -> None:
        for user in ("runner", "root", "claude", "user"):
            text = f'a "command {user}" proxy; drwx 2 {user} {user} 40 .; claude {user}-opus-5-5'
            self.assertEqual(found(text, user), [], user)
            self.assertIn("the host's user name", found(f"/home/{user}/.cache", user), user)


for _file in FILES:
    setattr(RedactionTest, f"test_no_secret_shape_in_{_file.stem}", no_secret_shape_in(_file))


if __name__ == "__main__":
    unittest.main()
