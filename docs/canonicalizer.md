# The canonicalizer

`token::canonicalize` is the one place a request becomes a target: the request's fields, in the one spelling
a token's entries are compared with. Within it, the main way an exact-match list fails open is a merge: two requests that a
server keeps apart getting the same target. So a request that is not already in canonical form is denied, never
tidied. The host `EXAMPLE.com` is refused, not lowercased. The gate library page's
[Known limits](gate-library.md#known-limits) lists failures outside the canonicalizer.

| Field | Changed how | Denied when |
|---|---|---|
| Limits | Not changed | Method over 32 bytes, scheme over 16, authority over 259, path with query over 4096, MCP method over 64, MCP name over 1024. Checked before anything is read. A token over 8192 is denied too, by `token::present` when it reads the token, not by the canonicalizer |
| Method | Not changed | Empty, or not an RFC 9110 token |
| Scheme | Not changed | Not exactly `http` or `https` |
| Host name | Not changed | Uppercase, an empty label, a byte other than lowercase ASCII letters, digits, `-`, `_` and `.`, or over 253 bytes |
| Numeric host | Not changed | The last label is a number and the host is not exactly a dotted quad, so `127.1` and `2130706433` deny |
| IPv6 host | Not changed | Not bracketed, not in RFC 5952 form, a zone id, an embedded IPv4 part, or an IPv4-mapped address |
| User info | Not applicable | Any `@` in the authority |
| Port | If absent, filled in from the scheme (80 or 443) | The scheme's default written out, empty, a leading zero (so `0` itself too), not all digits, or above 65535 |
| Query | Dropped after its bytes are read | A `#`, or a raw byte outside `0x21..=0x7E`: a control byte, space, DEL or non-ASCII byte |
| Fragment | Not applicable | A `#` anywhere |
| Path shape | Not changed | Not starting with `/`, a `.` or `..` segment, or an empty segment other than a trailing `/` |
| Path bytes | Not changed | A byte outside letters, digits and `- . _ ~ ! $ & ' ( ) * + , = : @ /`, unless percent-encoded |
| Percent-encoding | Kept as written, never re-cased. Each escape is read only to check it | A malformed escape, lowercase hex, an encoded `/`, `\`, `%`, `;` or control byte, or an encoded letter, digit or `- . _ ~` |
| Decoded bytes | Decoded only to check them. The target keeps the path as written | The bytes the path stands for are not well-formed UTF-8 |
| `Mcp-Method`, `Mcp-Name` | Read through MCP's `=?base64?…?=` wrapper when present, then stored percent-encoded | Empty. Over 64 or 1024 bytes on the wire or once stored. A byte outside `0x20..=0x7E`. A value that needed the wrapper and arrived plain. A wrapper that was not needed. Base64 that is not canonical |

## The query exception

The query is dropped, so requests that differ only in the query share a target. This is the one merge the
canonicalizer makes on purpose. Its bytes are read first, because a raw CR or LF could inject a header if a host
forwards the request target. Its structure and percent-encoding are not parsed.

The cost is that an API that picks its action from the query string gets one target for every action behind that
path. This library cannot limit such an API per action today.

## Changing a rule

A stored caveat, one allowed destination in a token, must read back through the current rules. Tightening a rule is
safe: an old caveat stops reading back and its token denies. Widening a rule would silently widen existing tokens, so it needs a new caveat kind. A
new token version cannot do that job, because `check` is handed the caveats with the version cut away.

## Reading a request

The core takes `RequestFacts`: raw bytes for each field. Something in front of it has to copy those bytes out of the
platform's request. That reader must never tidy anything. It must also deny when two copies of one fact disagree,
such as a `Host` header and `:authority`.

The library includes no such reader. The lab's gate service (`lab/gate-service`) has one, for the lab's plain HTTP/1
calls only. It takes a target that starts with `/` and names no host, and it refuses a call that does not have
exactly one `Host` header.
