# The canonicalizer

`token::canonicalize` is the one place a request becomes a target: the request's fields, in the one spelling
a token's entries are compared with. Within it, the main way an exact-match list fails open is a merge: two requests that a
server keeps apart getting the same target. So a request that is not already in canonical form is denied, never
tidied. The host `EXAMPLE.com` is refused, not lowercased. The gate library page's
[Known limits](gate-library.md#known-limits) lists failures outside the canonicalizer.

| Field | Changed how | Denied when |
|---|---|---|
| Limits | Not changed | Method over 32 bytes, scheme over 16, authority over 259, path with query over 4096, MCP method over 64, MCP name over 1024. Checked before anything is read. A token over 8,000 bytes is denied too, by `token::present` when it reads the token, not by the canonicalizer |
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

### What the reader sees and the check does not

A caveat holds a method, a scheme, a host, a port and a path. An MCP caveat adds the two MCP values. A destination
can act on much more than that, so an allowed call can do something the list never named:

| Fact | What a destination might do with it | What the lab's gate service does |
|---|---|---|
| Query | Pick the action or the record. Some frameworks also read a different method from it, as in `_method=DELETE` | Passes it on. The check reads its length and raw bytes, not its meaning |
| Body | Pick the action or the record. It holds an MCP tool's arguments. A form field can name a different method, as in the query | Passes up to 65,536 bytes on, and reads only the length |
| A header that names another method: `X-HTTP-Method-Override`, `X-HTTP-Method`, `X-Method-Override` | Run a `DELETE` where the check approved a `POST` ([OWASP](https://wstg.owasp.org/latest/06-Configuration_and_Deployment_Management/05-HTTP_Methods/)) | Drops it |
| A header that names another path: `X-Original-URL`, `X-Rewrite-URL` | Serve that path, not the one the check approved ([a Symfony advisory](https://symfony.com/blog/cve-2018-14773-remove-support-for-legacy-and-risky-http-headers)) | Drops it |
| A header that names another host: `Forwarded`, `X-Forwarded-Host` | Choose another site or customer behind the same address | Drops it, and sends its own `Host` |
| A header that says who is calling: `Authorization`, `Cookie`, `X-Api-Key`, `X-Forwarded-For`, `X-Real-IP` | Act for another user, or trust the call as one from inside | Reads the token from `Authorization`, then drops them all |
| `Mcp-Param-` headers, which copy a tool's arguments | Route on them. [MCP requires](https://modelcontextprotocol.io/specification/2026-07-28/basic/transports/streamable-http#server-validation) a server to refuse a value that differs from the body | Drops them. It checks no MCP call |
| `Upgrade` | Change the protocol, so no later message is a request the gate can check | Drops it |
| Any other header, such as `Range` or `Content-Type` | Send part of an answer, or read the same body another way | Drops it |
| The port or socket the call arrived on, and the caller's address | Treat a call on an admin port, or from an inside address, as trusted | Does not check them. It opens its own connection, so the destination sees the gate's address on every call |

The last header row has no end, because a destination can give any header a meaning. So a reader that refuses only
the headers named here will miss some. The safer rule is the other way round: pass on a short list of headers, and
drop or refuse the rest. The lab's gate service does that.

Dropping headers does not help with the query or the body, since a job's own calls may need them. An allowed path
means any query and any body on that path, up to the size limits. Where that is too much, the destination has to
check them itself, or a gate has to refuse a call that has them. The library does neither.
