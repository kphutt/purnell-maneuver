"""Hide the signature of each gate token in a text, and check that none is left. The demo, `lab/publish`,
`lab/routes_tried` and `lab/demo_tries` share these rules. Standard library only.

`hide` makes a record readable and is best effort. It keeps a `v3` or `v4` token's key id, expiry, run id
and whole calls, and replaces the signature after them, or the start of one. `unsafe` is the check to run
before publishing: it says yes unless it can tell that no signature follows any token start.

Both also read the text with percent and JSON escapes taken off, one layer at a time.
"""

from __future__ import annotations

import itertools
import re
from typing import Iterator

MARK = "<redacted:signature>"
# The call kinds `crates/token/src/format.rs` writes.
KINDS = ("http", "mcp")
# The most layers of escapes taken off.
ROUNDS = 8
HEADER = re.compile(r"(v[34]);[A-Za-z0-9_-]{1,32};[0-9]{1,20};[A-Za-z0-9_-]{1,64};")
# No more than a whole signature, so text that runs on from one is left for the other checks.
SIGNATURE = {"v3": re.compile(r"[0-9a-f]{0,128}"), "v4": re.compile(r"[A-Za-z0-9_-]{0,4412}")}


def _calls(space: str, field: str) -> str:
    """One whole call of either kind, its fields held apart by `space`."""
    http = space.join((KINDS[0], field, "https?", field, f"(?=/){field}"))
    mcp = space.join((KINDS[1], field, "https?", field, f"(?=/){field}", field, field))
    return f"(?:{http}|{mcp});"


# A `"` counts as part of a field unless it could be the end of a JSON string.
QUOTE = r'"(?![,:}\]])'
# A call sent as a form has `+` for each space. Its fields then hold no `+`, so there is one way to read it.
CALLS = re.compile("(?:{}|{})*".format(_calls(" ", rf"(?:[!#-:<-~]|{QUOTE})+"),
                                       _calls(r"\+", rf"(?:[!#-*,-:<-~]|{QUOTE})+")))
# What the publish step hid before: any version and any fields, then `;` and 128 hex digits, with no `"` or
# line break since the version. Read in one pass, so a line full of version marks stays fast.
HEX = re.compile(r'(v\d+;)|(["\n])|;([0-9a-f]{128})(?![0-9a-f])')

# A JSON string holds the escapes of the text in it, so its own come off first.
JSON_ESCAPE = re.compile(r'\\(?:u([0-9A-Fa-f]{4})|(["\\/bfnrt]))')
PERCENT = re.compile(r"%([0-9A-Fa-f]{2})")
LETTERS = dict(zip('"\\/bfnrt', '"\\/\b\f\n\r\t'))
# What follows a call's kind word. After `MARK`, it means a kind word was taken for the signature.
REST_OF_CALL = re.compile(r"[ +][!-~]+[ +]https?[ +][!-~]+[ +]/")
SIGNATURE_TEXT = re.compile(r"[A-Za-z0-9_-]")
# More of a token in the same string: a `;` in a call's value can end the reading before the signature.
MORE = re.compile(r'[^"\n]*?;[A-Za-z0-9_-]')


def _decode(text: str, starts: list[int]) -> tuple[str, list[int]]:
    """The text with one layer of escapes off, and where each of its characters began in the first text."""
    escape = JSON_ESCAPE if JSON_ESCAPE.search(text) else PERCENT
    kept = bytearray(b"\1" * len(starts))  # one flag for each place, 0 for all but the first place of an escape

    def character(m: re.Match[str]) -> str:
        kept[m.start() + 1:m.end()] = bytes(len(m[0]) - 1)
        return chr(int(m[1], 16)) if m[1] else LETTERS[m[2]]

    return escape.sub(character, text), list(itertools.compress(starts, kept))


def _views(text: str) -> Iterator[tuple[str | None, list[int]]]:
    """The text, then the text with each further layer of escapes off, until it stops changing. A last view
    of None says it was still changing after `ROUNDS` layers."""
    starts = [*range(len(text)), len(text)]
    for _ in range(ROUNDS + 1):
        yield text, starts
        decoded, places = _decode(text, starts)
        if decoded == text:
            return
        text, starts = decoded, places
    yield None, starts


def decoded(text: str) -> list[str]:
    """The text, and the text with each further layer of escapes off, for a check to read them all."""
    return [view for view, _ in _views(text) if view is not None]


def _tokens(view: str) -> Iterator[tuple[re.Match, int]]:
    """Each token start in a view, and where its signature would begin."""
    for header in HEADER.finditer(view):
        yield header, CALLS.match(view, header.end()).end()


def hide(text: str) -> str:
    """The text with each token signature, or the part of one that is there, replaced by `MARK`."""
    found: dict[int, tuple[int, int]] = {}  # by where the token starts
    for view, starts in _views(text):
        if view is None:
            break  # nomut: Keyword  (equivalent: a view of None is always the last)
        for header, start in _tokens(view):
            end = SIGNATURE[header[1]].match(view, start).end()
            if HEADER.match(view, end - 2):  # the next token starts right after this one
                end -= 2
            span, at = (starts[start], starts[end]), starts[header.start()]
            # The view that reads the most calls puts the signature furthest along.
            found[at] = max(span, found.get(at, span))
    spans, marked = list(found.values()), False
    for m in HEX.finditer(text):
        if m[3] is None:
            marked = m[1] is not None
        elif marked:
            spans.append(m.span(3))
    kept, end = [], 0
    for start, stop in sorted((start, stop) for start, stop in spans if stop > start):
        # Two rules can find the same signature.
        if start >= end:  # nomut: Compare  (equivalent: a `;` always stands between two signatures)
            kept += [text[end:start], MARK]
        end = max(end, stop)
    return "".join(kept) + text[end:]


def unsafe(text: str) -> bool:
    """Whether the text may still hold a signature, in any spelling. What cannot be told apart is a yes."""
    found: dict[int, tuple[int, bool]] = {}  # by where the token starts
    for view, starts in _views(text):
        if view is None:
            return True
        tokens = list(_tokens(view))
        ends = [header.start() for header, _ in tokens[1:]] + [len(view)]
        for (header, at), end in zip(tokens, ends):
            hit = MORE.match(view, at, max(at, end)) is not None
            ends_at = starts[at] - starts[at - 1]  # how long the last `;` read is in the text as written
            if view.startswith(MARK, at):
                at += len(MARK)
                hit = hit or REST_OF_CALL.match(view, at) is not None
            hit = hit or bool(SIGNATURE_TEXT.match(view, at)) and not HEADER.match(view, at)
            # A `;` spelled unlike the header's own is part of a call's value, so the calls go on after it.
            hit = hit or ends_at != starts[header.end()] - starts[header.end() - 1]
            # As in `hide`: judge each token where its calls are read furthest, as an escape in a call's
            # value can end the reading early in another view.
            token, read = starts[header.start()], (starts[at], hit)
            found[token] = max(read, found.get(token, read))
    return any(hit for _, hit in found.values())
