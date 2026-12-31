"""Hide the signature of each gate token in a text, whole or cut short, before the text is kept or
published. The demo and `lab/publish` share this one rule. Standard library only.

After a `v3` or `v4` token's key id, expiry and run id, each whole call that ends in `;` is kept. The
next unbroken run of base64url characters is the signature, or the start of one, and is replaced.
Whatever follows is left as it is, for the other secret checks to read.
"""

from __future__ import annotations

import re

MARK = "<redacted:signature>"
# The call kinds `crates/token/src/format.rs` writes. A call is only kept when it starts with one, so a
# signature cut short and followed by words and a `;` is never taken for a call.
KINDS = ("http", "mcp")
HEADER = r"v[34];[A-Za-z0-9_-]{1,32};[0-9]{1,20};[A-Za-z0-9_-]{1,64};"
CALLS = rf'(?:(?:{"|".join(KINDS)}) [^;"\r\n]*;)*'
# The run stops where another token starts right after it, so that token is found too. Only a `v` can
# start one, so only a `v` is checked. The run may be empty: a required one would make the search give up the
# last call and take its kind for a signature.
TOKEN = re.compile(rf"{HEADER}{CALLS}((?:[A-Za-uw-z0-9_-]+|(?!{HEADER})v)*)")
# What the publish step hid before: any version and any fields, then 128 hex digits. Both rules read the
# text as it came, so neither can stop the other from matching.
HEX = re.compile(r'v\d+;[^"\n]*?;([0-9a-f]{128})(?![0-9a-f])')


def hide(text: str) -> str:
    """The text with each token signature, or the part of one that is there, replaced by `MARK`."""
    kept, end = [], 0
    found = (m.span(1) for rule in (TOKEN, HEX) for m in rule.finditer(text))
    for start, stop in sorted((start, stop) for start, stop in found if stop > start):
        if start >= end:  # the two rules can find the same signature
            kept += [text[end:start], MARK]
        end = max(end, stop)
    return "".join(kept) + text[end:]
