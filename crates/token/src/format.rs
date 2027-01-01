//! The token's byte format. This is the only module that knows it.
//!
//! One version, `v4`: a signed token, expected to be replaced (probably by a standard
//! format) later. Everything else goes through [`encode_signed`], [`present`] and
//! [`lists`], so that change stays inside this file. The tokens of earlier builds are
//! retired, and nothing writes them: [`present`] denies the unsigned `v1` and `v2` ones
//! as `UnsignedToken`, and the Ed25519-signed `v3` ones as `RetiredVersion`.
//!
//! # The grammar
//!
//! In ABNF (RFC 5234), where `SP` is one space. A quoted string in ABNF matches either case,
//! so the terminals with letters in them are written as byte values:
//!
//! ```text
//! token       = signed-part ";" signature
//! signed-part = %x76.34 ";" key-id            ; "v4", lowercase ";" expires ";" run-id *( ";" caveat )
//! key-id      = 1*32( ALPHA / DIGIT / "-" / "_" )
//! expires     = "0" / ( %x31-39 0*19DIGIT )   ; a u64, as Rust's Display writes it
//! run-id      = 1*64( ALPHA / DIGIT / "-" / "_" )
//! signature   = 4412( ALPHA / DIGIT / "-" / "_" )  ; 3,309 bytes as unpadded base64url
//! caveat      = kind SP body
//! kind        = 1*( %x61-7A / DIGIT / "-" )   ; lowercase letters, digits, "-"
//! body        = http-body / mcp-body          ; one per kind this build knows
//! http-body   = method SP scheme SP authority SP path
//! mcp-body    = http-body SP mcp-value SP mcp-value
//! mcp-value   = 1*( plain / escape )
//! plain       = %x21-24 / %x26-3A / %x3C-7E    ; printable ASCII, no SP, "%" or ";"
//! escape      = "%20" / "%25" / %x25.33.42     ; "%3B": the three bytes a body cannot hold
//! ```
//!
//! For example, a token allowing two destinations, with its 4,412-character signature
//! shortened to `<signature>`:
//!
//! ```text
//! v4;seal-2026-11;1798761600;run-1;http GET https example.com /orders;http POST https example.com:8443 /orders;<signature>
//! ```
//!
//! and one allowing a single MCP tool call:
//!
//! ```text
//! v4;seal-2026-11;1798761600;run-1;mcp POST https mcp.example.com /mcp tools/call get_document;<signature>
//! ```
//!
//! # The signature
//!
//! The signature is ML-DSA-65 (FIPS 204, deterministic, with an empty context string) over
//! a fixed 26-byte label (the 25 characters `purnell-maneuver token v4`, then a zero byte),
//! followed by the signed part: every byte before the token's last `;` (DS-2 in
//! `docs/design/token-signing.md`). The label keeps a signature made for anything else
//! from passing for a token's, and the signed part starts with the version and the key id,
//! so both are covered: swapping the key id, even for another id the gate lists for the
//! same key, fails the signature. The signature is written in unpadded base64url only, and
//! its length leaves no spare bits in that text, so each one has a single spelling. It
//! counts toward [`MAX_TOKEN_BYTES`].
//!
//! # The order of checks
//!
//! [`present`] reads a token front to back in a fixed order and stops at the first
//! failure (DS-7): the length, the version, the key id, the key, the signature's
//! spelling, the signature itself, the expiry, and the run id. Before the signature
//! passes it reads only the length, the version, the key id and the signature, each
//! found by position with a fixed format and a size limit, so a forged token's expiry,
//! run id and caveats are never read. The caveats are left for `gate::check`, which
//! reads them through [`lists`].
//!
//! # The run id
//!
//! Every token names a run: an opaque [`RunId`] label that the caller supplies. It has no
//! internal structure: it is bytes from a small alphabet, compared exactly and never
//! folded, and this build attaches no meaning to any part of it. A caller with no run to
//! name passes a fixed id of its own, so the token has one shape.
//!
//! A token rides in a request header through every hop to its destination, so anything in
//! it is exposed to every proxy, every log and the destination itself. Keep secrets and
//! personal data out of the id.
//!
//! **The id is structurally unreachable from `gate::check`** — see [`Caveats`].
//!
//! # The caveats
//!
//! - Every caveat starts with its kind, so a later kind of destination (for example a
//!   JSON-RPC operation or a queue topic) can be added as a new kind with its own body,
//!   without changing how existing caveats are read. A well-formed kind this build does
//!   not know denies the whole token (`UnknownCaveatKind`): a gate never skips a caveat
//!   it cannot read.
//! - Each field is exactly what the canonicalizer produces for it. The authority is the
//!   host, plus `:port` only when the port is not the scheme's default, which is the
//!   one spelling the canonicalizer accepts back. An `mcp` caveat is an `http` caveat's
//!   four fields followed by the two MCP values, in that order, because an MCP call is
//!   an HTTP request plus the operation it names. Those two are the only fields whose
//!   stored spelling is not the spelling they arrived in: the canonicalizer
//!   percent-encodes a space, a `%` and a `;` on the way in, and reads that spelling
//!   back on the way out, so the separators below stay separators.
//! - Caveats are in ascending order with no repeats, so a caveat set has exactly one
//!   token per key, expiry and run. With zero caveats the signed part ends with the run id
//!   (the signature still follows), and the token allows nothing.
//! - Nothing here escapes anything: `;` and space never appear in a canonical field by
//!   the time it is written (a method is an RFC 9110 token, which excludes both; a host
//!   is letters, digits, `-`, `_`, `.` or a bracketed IPv6 literal; a port is digits; a
//!   path denies `;` and has spaces percent-encoded; an MCP value is stored
//!   percent-encoded, which is the canonicalizer's rule and not this module's). Every
//!   byte is printable ASCII, so the token fits in an HTTP header value.
//! - The token has no flags, modes, wildcards or options. It lists destinations, plus the
//!   key that signed it, its latest-valid time and the id of the run it was sealed for,
//!   none of which `gate::check` can read. It never changes how it is checked: the
//!   version fixes the algorithm, and the key id only picks among the keys the caller
//!   listed. The kind says what a caveat is, not how to check it.
//!
//! Decoding is strict: anything not in the exact form [`encode_signed`] writes is
//! denied. One harmless exception: a stored MCP value whose required wire form is over
//! its byte limit reads back, but no request can match it. Each stored caveat is read
//! back through the canonicalizer's rules, so the `http` kind means "an HTTP target
//! under this rule set": a rule that is later tightened makes old caveats deny, and a
//! rule may never be widened without a new kind (see `canonical.rs`).

use alloc::string::{String, ToString};
use alloc::vec::Vec;

use crate::canonical::canonicalize_stored;
use crate::signature::{
    read_signature, write_signature, SigningFailed, SIGNATURE_BYTES, SIGNATURE_CHARS,
};
use crate::{
    CaveatSet, Denial, HttpTarget, McpFacts, RequestFacts, SigningKey, Target, TrustedKeys,
};

/// The longest token accepted, in bytes, signature included. Checked before the token
/// is read.
/// Some servers and proxies allow a single header less than 8 KiB, so a token near this
/// size may not reach the gate. A deployment should check the header limit of every hop.
pub const MAX_TOKEN_BYTES: usize = 8000;

/// The longest run id a token may carry, in bytes. Checked before the id is read.
///
/// 64 bytes holds every identifier shape a caller is likely to have already: a UUID in
/// its dashed form (36), a ULID (26), a W3C trace id in hex (32), or a short
/// human-readable name with a counter on the end. It is a byte limit, never a character
/// count.
pub const MAX_RUN_ID_BYTES: usize = 64;

/// The longest key id a token may carry, in bytes. Checked before the id is read.
///
/// 32 bytes holds a ULID (26), a 128-bit id in hex (32), or a dated name such as
/// `seal-2026-11`. A key id names one of a gate's few keys, so it needs less room than a
/// run id, and every byte of it rides on every request.
pub const MAX_KEY_ID_BYTES: usize = 32;

/// The retired versions. Read only to name them: the two unsigned ones deny as
/// `UnsignedToken`, and `v3`, signed with Ed25519, as `RetiredVersion`.
const VERSION_1: &[u8] = b"v1";
const VERSION_2: &[u8] = b"v2";
const VERSION_3: &[u8] = b"v3";
const VERSION_4: &[u8] = b"v4";
const CAVEAT_SEPARATOR: u8 = b';';
const FIELD_SEPARATOR: u8 = b' ';

/// What a `v4` signature is made over, in front of the signed part (DS-2): this library's
/// name and the token version, ending in a zero byte that no token byte can be, so no
/// token text can pass for the label. A later version gets its own label.
const SIGNED_BYTES_LABEL: &[u8] = b"purnell-maneuver token v4\0";

/// The bytes a token spends on its signature: the `;` in front of it, then its text.
const SIGNATURE_FIELD_BYTES: usize = 1 + SIGNATURE_CHARS;

/// The longest signed part that still leaves room for the signature within
/// [`MAX_TOKEN_BYTES`].
const MAX_SIGNED_PART_BYTES: usize = MAX_TOKEN_BYTES - SIGNATURE_FIELD_BYTES;

/// The most digits a `u64` takes in decimal (`18446744073709551615`).
const MAX_EXPIRY_DIGITS: usize = 20;

/// The longest the fields before the calls can be, with the `;` between them.
const MAX_FRONT_BYTES: usize =
    VERSION_4.len() + 1 + MAX_KEY_ID_BYTES + 1 + MAX_EXPIRY_DIGITS + 1 + MAX_RUN_ID_BYTES;

// A token must have room for 50 calls of 63 bytes, each with a `;` in front, even when its
// other fields are as long as they can be. A longer signature stops the build here.
const _: () = assert!(MAX_FRONT_BYTES + 50 * (1 + 63) <= MAX_SIGNED_PART_BYTES);

/// True when `bytes` is 1 to `limit` bytes, each `A-Z`, `a-z`, `0-9`, `-` or `_`: the
/// rule a run id and a key id share.
fn is_label(bytes: &[u8], limit: usize) -> bool {
    !bytes.is_empty()
        && bytes.len() <= limit
        && bytes
            .iter()
            .all(|&byte| byte.is_ascii_alphanumeric() || byte == b'-' || byte == b'_')
}

/// An opaque label the caller supplies for a token.
///
/// It is compared as exact bytes and never folded, so `R-1` and `r-1` are two runs. The
/// alphabet is `A-Z`, `a-z`, `0-9`, `-` and `_`, which excludes both of the token's
/// separators, so a run id can never break the grammar around it.
///
/// **Unlike a [`Caveat`](crate::Caveat), this has a public constructor, and that is
/// deliberate.** A caveat limits reach and may only come from the canonicalizer. A run id
/// grants nothing: it is a label, and the library attaches no meaning to it. Whoever seals
/// the token chooses it, so that caller must be able to build one.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
pub struct RunId<'a> {
    text: &'a str,
}

impl<'a> RunId<'a> {
    /// Reads a run id, or names why it is not one.
    ///
    /// Empty, longer than [`MAX_RUN_ID_BYTES`], or carrying any byte outside the
    /// alphabet above gives [`Denial::MalformedRunId`] — the same rule, and the same
    /// name, that denies a token carrying one.
    pub fn new(bytes: &'a [u8]) -> Result<RunId<'a>, Denial> {
        if !is_label(bytes, MAX_RUN_ID_BYTES) {
            return Err(Denial::MalformedRunId);
        }
        // Every accepted byte is ASCII, so this cannot fail; it is written as a
        // conversion rather than an assumption so there is no unwrap here.
        core::str::from_utf8(bytes)
            .map(|text| RunId { text })
            .map_err(|_| Denial::MalformedRunId)
    }

    /// The id as text, for writing it into a record.
    pub fn as_str(&self) -> &'a str {
        self.text
    }
}

/// The name a token gives the key that signed it.
///
/// A label the caller chooses, not a key: it is not derived from the key bytes and it is
/// not secret, since every token carries it in plain text. It has the run id's alphabet,
/// `A-Z`, `a-z`, `0-9`, `-` and `_`, so it cannot break the grammar around it, and it is
/// compared as exact bytes and never folded, so `K-1` and `k-1` are two ids.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
pub struct KeyId<'a> {
    text: &'a str,
}

impl<'a> KeyId<'a> {
    /// Reads a key id, or names why it is not one.
    ///
    /// Empty, longer than [`MAX_KEY_ID_BYTES`], or carrying any byte outside the
    /// alphabet above gives [`Denial::MalformedKeyId`], the same rule, and the same
    /// name, that denies a token carrying such an id.
    pub fn new(bytes: &'a [u8]) -> Result<KeyId<'a>, Denial> {
        if !is_label(bytes, MAX_KEY_ID_BYTES) {
            return Err(Denial::MalformedKeyId);
        }
        // Every accepted byte is ASCII, so this cannot fail; it is written as a
        // conversion rather than an assumption so there is no unwrap here.
        core::str::from_utf8(bytes)
            .map(|text| KeyId { text })
            .map_err(|_| Denial::MalformedKeyId)
    }

    /// The id as text, for writing it into a token or a record.
    pub fn as_str(&self) -> &'a str {
        self.text
    }
}

/// The caveat region of a presented token: **the only thing `gate::check` is ever
/// handed**, and the reason the run id cannot reach it.
///
/// Two barriers, either of which would be enough on its own:
///
/// - **By type.** The one field is private to this crate, and this type has no public
///   accessor of any kind — not even a `Debug` that prints its contents. `gate` is a
///   different crate, so reaching the field from `check` is `error[E0616]`, a compile
///   error rather than a rule someone has to remember. The check to run by hand is
///   recorded in the tests at the bottom of this file, for the same reason the
///   `Target` one is (a compile-fail test crate would mean a proc-macro dependency).
/// - **By construction.** [`present`] cuts the token *after* the version, the key id,
///   the expiry and the run id, and *before* the signature, so the bytes behind this
///   handle contain none of them. Even a caller that could read the field would find no
///   id in it, so the whole check is a function of the caveat region and the request,
///   and of nothing else the token carries.
///
/// A handle exists only on [`present`]'s success path, after the signature and the
/// expiry have passed, and nothing else can make one (SIG-4).
///
/// This is the same discipline as caveat construction (no public constructor): make it
/// the shape of the code, not a policy.
#[derive(Clone, Copy, PartialEq, Eq)]
pub struct Caveats<'a> {
    /// Everything after the `;` that follows the run id, up to the signature's `;`: the
    /// caveats, still separated by `;`. `None` when there is no such `;` at all, which
    /// is a token that lists nothing.
    body: Option<&'a [u8]>,
}

impl core::fmt::Debug for Caveats<'_> {
    /// Prints a length, never the bytes. A token's insides never leave this module, and
    /// a derived `Debug` would be a way around that.
    fn fmt(&self, formatter: &mut core::fmt::Formatter<'_>) -> core::fmt::Result {
        formatter
            .debug_struct("Caveats")
            .field("bytes", &self.body.map_or(0, <[u8]>::len))
            .finish()
    }
}

/// A verified token, split into what it carries: the key that signed it, its
/// latest-valid time, the run it was sealed for, and the destinations it lists.
///
/// Splitting is the only way to any of them, and from that point on they are separate
/// values that cannot be got back from each other. A caller keeps this; the check is
/// handed only [`Presented::caveats`].
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Presented<'a> {
    key_id: KeyId<'a>,
    expires: u64,
    run: RunId<'a>,
    caveats: Caveats<'a>,
}

impl<'a> Presented<'a> {
    /// The run this token was sealed for.
    pub fn run(&self) -> RunId<'a> {
        self.run
    }

    /// The id of the key whose signature this token carries.
    pub fn key_id(&self) -> KeyId<'a> {
        self.key_id
    }

    /// The token's latest-valid time, in whole seconds of Unix time.
    pub fn expires_at(&self) -> u64 {
        self.expires
    }

    /// The caveat region, for `gate::check`. See [`Caveats`].
    pub fn caveats(&self) -> Caveats<'a> {
        self.caveats
    }
}

/// The kind tag of an HTTP caveat.
const HTTP_KIND: &[u8] = b"http";

/// The kind tag of an MCP caveat.
///
/// **A kind names the rules its body is read under**, and [`Caveats`] carries no version
/// tag on purpose, so `decode` has no version to branch on: the kind is the only thing
/// that pins those rules. Once tokens are in use, a change to what an `mcp`
/// body *means* — the storage encoding is exactly such a change — is a new kind rather
/// than a new version. No tokens are in use yet.
const MCP_KIND: &[u8] = b"mcp";

/// Why a caveat set could not be sealed into a token.
///
/// `#[non_exhaustive]` so a later version can add a case without breaking callers.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
#[non_exhaustive]
pub enum SealError {
    /// The token would be longer than [`MAX_TOKEN_BYTES`], so `gate` would deny it.
    TokenTooLong,
    /// The signature library could not make a signature, so there is no token.
    SigningFailed,
}

/// Writes a caveat set as a signed `v4` token: the key's id, the latest-valid time, the
/// run, the destinations, and last the signature.
///
/// `expires` is the latest-valid time in whole seconds of Unix time. It is required, so
/// no token is sealed without one. How far ahead to set it is the caller's choice: this
/// library reads no clock.
///
/// The signature is deterministic ML-DSA-65 over the label and the signed part (see the
/// module docs), so the same key, expiry, run and set always give the same
/// token, byte for byte. It counts toward [`MAX_TOKEN_BYTES`]: writing stops with
/// [`SealError::TokenTooLong`] once the signed part leaves no room for it, so this
/// never makes a token too long to present. The size is checked after each whole caveat,
/// so writing stops at the first one that passes the limit, and the text built by then can
/// be longer than a token by up to that caveat. If no signature could be made, the answer is
/// [`SealError::SigningFailed`] and never a token without one.
pub fn encode_signed(
    key: &SigningKey<'_>,
    expires: u64,
    run: RunId<'_>,
    set: &CaveatSet,
) -> Result<String, SealError> {
    let separator = char::from(CAVEAT_SEPARATOR);
    let mut token = String::new();
    push_str(&mut token, VERSION_4);
    token.push(separator);
    token.push_str(key.id().as_str());
    token.push(separator);
    // `Display` for a `u64`: decimal, no sign, no leading zero, `0` on its own (DS-4).
    token.push_str(&expires.to_string());
    token.push(separator);
    token.push_str(run.as_str());
    // The fields so far are at most 121 bytes, so only the caveats can pass the limit.
    for caveat in set.caveats() {
        token.push(separator);
        write_caveat(&mut token, caveat.target());
        if token.len() > MAX_SIGNED_PART_BYTES {
            return Err(SealError::TokenTooLong);
        }
    }
    let signature = key.sign(&signed_bytes(token.as_bytes()));
    finish(token, signature)
}

/// Ends a token with its signature, or gives no token when there is none.
fn finish(
    mut signed_part: String,
    signature: Result<[u8; SIGNATURE_BYTES], SigningFailed>,
) -> Result<String, SealError> {
    let signature = signature.map_err(|SigningFailed| SealError::SigningFailed)?;
    signed_part.push(char::from(CAVEAT_SEPARATOR));
    write_signature(&mut signed_part, &signature);
    Ok(signed_part)
}

/// The bytes a `v4` signature covers: the label, then the signed part (DS-2). At most
/// 26 + 3,587 bytes.
fn signed_bytes(signed_part: &[u8]) -> Vec<u8> {
    let mut bytes = Vec::with_capacity(SIGNED_BYTES_LABEL.len().saturating_add(signed_part.len()));
    bytes.extend_from_slice(SIGNED_BYTES_LABEL);
    bytes.extend_from_slice(signed_part);
    bytes
}

/// Reads the expiry exactly as Rust's `Display` writes a `u64`: decimal, no sign, no
/// leading zero, `0` on its own, and no value above `u64::MAX`. Anything else is `None`
/// (DS-4).
fn read_expiry(field: &[u8]) -> Option<u64> {
    let (&first, _) = field.split_first()?;
    if field.len() > MAX_EXPIRY_DIGITS || (first == b'0' && field.len() > 1) {
        return None;
    }
    field.iter().try_fold(0u64, |value, &digit| {
        if !digit.is_ascii_digit() {
            return None;
        }
        value
            .checked_mul(10)?
            .checked_add(u64::from(digit.wrapping_sub(b'0')))
    })
}

/// Verifies a token and splits it into what it carries, or names why it is not a token
/// this build accepts.
///
/// `keys` is the caller's built key list, and `now` the current time in whole seconds of
/// Unix time: this library reads no clock. The checks run in this order, and the first
/// failure is the answer (DS-7 in `docs/design/token-signing.md`):
///
/// 1. the length is zero: [`Denial::EmptyToken`];
/// 2. the length is over [`MAX_TOKEN_BYTES`]: [`Denial::TokenTooLong`];
/// 3. the version, the bytes before the first `;`: [`Denial::UnsignedToken`] for the
///    retired `v1` and `v2`, [`Denial::RetiredVersion`] for the retired `v3`,
///    [`Denial::UnknownVersion`] for anything else but `v4`;
/// 4. the key id, up to the next `;`, which must exist: [`Denial::MalformedKeyId`];
/// 5. the key id, looked up in `keys` as exact bytes: [`Denial::UnknownKey`];
/// 6. the last 4,413 bytes, a `;` and 4,412 base64url characters, starting after the key
///    id's `;`: [`Denial::MalformedSignature`];
/// 7. the signature over the label and the signed part, checked once, with the key from
///    step 5: [`Denial::BadSignature`], also when its bytes do not decode;
/// 8. the expiry: [`Denial::MalformedToken`];
/// 9. `now` against the expiry: [`Denial::Expired`] once `now` is past it;
/// 10. the run id: [`Denial::MalformedRunId`], also when it is missing.
///
/// Steps 1 to 6 do no signature work, and nothing after the key id is read as a field
/// until the signature passes. The caveats are not read here: `gate::check` reads them.
pub fn present<'a>(token: &'a [u8], keys: &TrustedKeys, now: u64) -> Result<Presented<'a>, Denial> {
    // Steps 1 and 2: the length, before anything is read.
    if token.is_empty() {
        return Err(Denial::EmptyToken);
    }
    if token.len() > MAX_TOKEN_BYTES {
        return Err(Denial::TokenTooLong);
    }
    // Step 3: the version.
    let (version, after_version) = split_at_separator(token);
    match version {
        VERSION_1 | VERSION_2 => return Err(Denial::UnsignedToken),
        VERSION_3 => return Err(Denial::RetiredVersion),
        VERSION_4 => {}
        _ => return Err(Denial::UnknownVersion),
    }
    // Step 4: the key id, which must be followed by a `;`, then its size limit and
    // alphabet.
    let after_version = after_version.ok_or(Denial::MalformedKeyId)?;
    let (key_id, after_key_id) = split_at_separator(after_version);
    let after_key_id = after_key_id.ok_or(Denial::MalformedKeyId)?;
    let key_id = KeyId::new(key_id)?;
    // Step 5: the key.
    let key = keys.find(key_id).ok_or(Denial::UnknownKey)?;
    // Step 6: the signature's spelling, found by position. It must start after the key
    // id's `;`, so the two can never share a byte.
    let body_bytes = after_key_id
        .len()
        .checked_sub(SIGNATURE_FIELD_BYTES)
        .ok_or(Denial::MalformedSignature)?;
    let (body, signature) = after_key_id
        .split_at_checked(body_bytes)
        .ok_or(Denial::MalformedSignature)?;
    let signature = match signature.split_first() {
        Some((&CAVEAT_SEPARATOR, text)) => read_signature(text),
        _ => None,
    }
    .ok_or(Denial::MalformedSignature)?;
    let signed_part = token
        .len()
        .checked_sub(SIGNATURE_FIELD_BYTES)
        .and_then(|signed_bytes| token.get(..signed_bytes))
        .ok_or(Denial::MalformedSignature)?;
    // Step 7: the signature, over the label and then the signed part.
    if !key.verify(&signed_bytes(signed_part), &signature) {
        return Err(Denial::BadSignature);
    }
    // Step 8: the expiry, the first field after the key id.
    let (expires, after_expiry) = split_at_separator(body);
    let expires = read_expiry(expires).ok_or(Denial::MalformedToken)?;
    // Step 9: the expiry against the caller's time. Equal is still valid.
    if now > expires {
        return Err(Denial::Expired);
    }
    // Step 10: the run id, then the caveat region, which is left for `check`.
    let after_expiry = after_expiry.ok_or(Denial::MalformedRunId)?;
    let (run, after_run) = split_at_separator(after_expiry);
    Ok(Presented {
        key_id,
        expires,
        run: RunId::new(run)?,
        caveats: Caveats { body: after_run },
    })
}

/// Everything up to the first `;`, and everything after it — `None` when there is no
/// `;` at all, which is a token with nothing following that field.
fn split_at_separator(bytes: &[u8]) -> (&[u8], Option<&[u8]>) {
    match bytes.iter().position(|&byte| byte == CAVEAT_SEPARATOR) {
        Some(at) => {
            let (field, rest) = bytes.split_at(at);
            // `rest` starts with the separator, so dropping one byte always succeeds.
            (field, rest.get(1..))
        }
        None => (bytes, None),
    }
}

/// Reads a presented token's caveats and says whether they list `target`.
///
/// The target comes only from the caller, never from the token. The decoded caveat set
/// never leaves this module, so a token can never be turned into a caveat set and sealed
/// again. A [`Caveats`] handle comes only from a token whose signature and expiry
/// passed, so this never answers for an unverified token.
pub fn lists(caveats: Caveats<'_>, target: &Target) -> Result<bool, Denial> {
    Ok(decode(caveats)?.lists(target))
}

/// Pushes ASCII bytes onto a `String`. The version tags and kind tags are ASCII, so each
/// byte is one char.
fn push_str(out: &mut String, ascii: &[u8]) {
    out.extend(ascii.iter().map(|&byte| char::from(byte)));
}

fn write_caveat(out: &mut String, target: &Target) {
    let separator = char::from(FIELD_SEPARATOR);
    // The kind tags are ASCII, so each byte is one char.
    let kind = match target {
        Target::Http(_) => HTTP_KIND,
        Target::Mcp(_) => MCP_KIND,
    };
    push_str(out, kind);
    match target {
        Target::Http(http) => write_http_body(out, http),
        Target::Mcp(mcp) => {
            write_http_body(out, mcp.http());
            out.push(separator);
            out.push_str(mcp.method());
            out.push(separator);
            out.push_str(mcp.name());
        }
    }
}

/// The four HTTP fields, each preceded by the field separator. Shared, because an `mcp`
/// body starts with exactly the same four.
fn write_http_body(out: &mut String, http: &HttpTarget) {
    let separator = char::from(FIELD_SEPARATOR);
    out.push(separator);
    out.push_str(http.method());
    out.push(separator);
    out.push_str(http.scheme());
    out.push(separator);
    out.push_str(&http.authority());
    out.push(separator);
    out.push_str(http.path());
}

/// Reads the caveat region. It holds no version tag and no run id, so this — and
/// therefore every verdict — depends on nothing the token carries but the caveats.
fn decode(caveats: Caveats<'_>) -> Result<CaveatSet, Denial> {
    let mut targets: Vec<Target> = Vec::new();
    let Some(body) = caveats.body else {
        return Ok(CaveatSet::from_targets(targets));
    };
    for piece in body.split(|&byte| byte == CAVEAT_SEPARATOR) {
        let target = decode_caveat(piece)?;
        // Strictly ascending: no repeats, and only one way to write a given set.
        if targets.last().is_some_and(|previous| *previous >= target) {
            return Err(Denial::MalformedToken);
        }
        targets.push(target);
    }
    Ok(CaveatSet::from_targets(targets))
}

/// Reads one caveat: its kind tag, then the body that kind defines.
fn decode_caveat(piece: &[u8]) -> Result<Target, Denial> {
    let mut kind_and_body = piece.splitn(2, |&byte| byte == FIELD_SEPARATOR);
    let kind = kind_and_body.next().unwrap_or_default();
    let body = kind_and_body.next();
    let is_kind = !kind.is_empty()
        && kind
            .iter()
            .all(|&byte| byte.is_ascii_lowercase() || byte.is_ascii_digit() || byte == b'-');
    if !is_kind {
        return Err(Denial::MalformedToken);
    }
    // The kind is read before the body, so a kind this build does not know is named as
    // such whatever follows it, and a caveat is never skipped.
    let is_mcp = match kind {
        HTTP_KIND => false,
        MCP_KIND => true,
        _ => return Err(Denial::UnknownCaveatKind),
    };
    let target = decode_body(body.ok_or(Denial::MalformedToken)?, is_mcp)?;
    // A stored caveat is valid only if writing its target back gives exactly the same
    // bytes. This keeps every rule in the canonicalizer: the format itself knows only
    // where the fields are. It rejects `HTTPS`, `Example.com`, `:0443`, `:443` on
    // https, `%c3`, `/a?x` and the like.
    let mut canonical = String::new();
    write_caveat(&mut canonical, &target);
    if canonical.as_bytes() != piece {
        return Err(Denial::MalformedToken);
    }
    Ok(target)
}

/// Reads a caveat body's fields back through the canonicalizer's rules: four fields for
/// an `http` caveat, six for an `mcp` one. The format knows only where the fields are;
/// every rule about what may be in them stays in `canonical.rs`.
///
/// It reads them through [`canonicalize_stored`], not `canonicalize`: these are bytes a
/// caveat body holds, and an MCP value's stored spelling is percent-encoded where its
/// wire spelling is base64-wrapped. For every other field, and for a whole `http`
/// caveat, the two are the same function.
fn decode_body(body: &[u8], is_mcp: bool) -> Result<Target, Denial> {
    let mut fields = body.split(|&byte| byte == FIELD_SEPARATOR);
    let (Some(method), Some(scheme), Some(authority), Some(path)) =
        (fields.next(), fields.next(), fields.next(), fields.next())
    else {
        return Err(Denial::MalformedToken);
    };
    let mcp = if is_mcp {
        let (Some(mcp_method), Some(mcp_name)) = (fields.next(), fields.next()) else {
            return Err(Denial::MalformedToken);
        };
        Some(McpFacts {
            method: mcp_method,
            name: mcp_name,
        })
    } else {
        None
    };
    if fields.next().is_some() {
        return Err(Denial::MalformedToken);
    }
    canonicalize_stored(&RequestFacts {
        method,
        scheme,
        authority,
        path,
        mcp,
    })
    .map_err(|_| Denial::MalformedToken)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::signature::checks;
    use crate::target::test_support::{facts, mcp_facts};
    use crate::{canonicalize, learn, KeyListError, PUBLIC_KEY_BYTES};
    use alloc::format;
    use alloc::vec;

    /// The trusted test key's id. Every test key id starts with `test-only-` (DS-10), so
    /// a token signed with one is recognizable wherever it turns up.
    const KEY_ID: &str = "test-only-a";
    /// The latest-valid time the tests seal with: 2100-01-01T00:00:00Z.
    const EXPIRES: u64 = 4_102_444_800;
    /// The time the tests present at: 2027-01-01T00:00:00Z, well before [`EXPIRES`].
    const NOW: u64 = 1_798_761_600;
    /// The run the tests seal for.
    const RUN: &str = "r-1";

    fn observe(method: &str, scheme: &str, authority: &str, path: &str) -> Target {
        canonicalize(&facts(method, scheme, authority, path)).unwrap()
    }

    /// An MCP call to `https://mcp.example.com/mcp`.
    fn call(mcp_method: &str, mcp_name: &str) -> Target {
        canonicalize(&mcp_facts(
            "POST",
            "https",
            "mcp.example.com",
            "/mcp",
            mcp_method,
            mcp_name,
        ))
        .unwrap()
    }

    fn get(path: &str) -> Target {
        observe("GET", "https", "example.com", path)
    }

    fn run_id(text: &str) -> RunId<'_> {
        RunId::new(text.as_bytes()).unwrap()
    }

    fn key_id(text: &str) -> KeyId<'_> {
        KeyId::new(text.as_bytes()).unwrap()
    }

    /// A test key, built from a seed of 32 copies of one byte.
    fn test_key(id: &'static str, seed: u8) -> SigningKey<'static> {
        assert!(id.starts_with("test-only-"));
        SigningKey::from_seed(key_id(id), &[seed; 32]).unwrap()
    }

    /// The one key the tests trust by default.
    fn key() -> SigningKey<'static> {
        test_key(KEY_ID, 1)
    }

    /// A key list holding each key's public half under its own id.
    fn trusting(signers: &[&SigningKey<'_>]) -> TrustedKeys {
        let halves: Vec<[u8; PUBLIC_KEY_BYTES]> =
            signers.iter().map(|key| key.public_key()).collect();
        let entries: Vec<(KeyId<'_>, &[u8])> = signers
            .iter()
            .zip(&halves)
            .map(|(key, half)| (key.id(), half.as_slice()))
            .collect();
        TrustedKeys::new(&entries).unwrap()
    }

    /// The key list that trusts [`key`] alone.
    fn keys() -> TrustedKeys {
        trusting(&[&key()])
    }

    fn signed(key: &SigningKey<'_>, expires: u64, run: &str, observed: &[Target]) -> String {
        encode_signed(key, expires, run_id(run), &learn(observed)).unwrap()
    }

    /// A token sealed from real observations with the trusted key: the only way tests get
    /// a valid token from a caveat set.
    fn sealed(observed: &[Target]) -> String {
        signed(&key(), EXPIRES, RUN, observed)
    }

    /// The same, for another run.
    fn sealed_for(run: &str, observed: &[Target]) -> String {
        signed(&key(), EXPIRES, run, observed)
    }

    /// Signs any signed part with `key`, as only the sealing side could: for tests whose
    /// token must carry bytes [`encode_signed`] never writes. Written from the grammar,
    /// not by calling the writer, so a bug in one is not copied into the other.
    fn sign_bytes_by_hand(key: &SigningKey<'_>, signed_part: &[u8]) -> Vec<u8> {
        sign_with_label(key, SIGNED_BYTES_LABEL, signed_part)
    }

    /// The same, over any bytes in front of the signed part.
    fn sign_with_label(key: &SigningKey<'_>, label: &[u8], signed_part: &[u8]) -> Vec<u8> {
        let signature = key.sign(&[label, signed_part].concat()).unwrap();
        [signed_part, b";", spelled(&signature).as_bytes()].concat()
    }

    fn spelled(signature: &[u8; SIGNATURE_BYTES]) -> String {
        let mut text = String::new();
        write_signature(&mut text, signature);
        text
    }

    /// A signature field of the right shape that no key made.
    fn made_up_signature() -> String {
        "A".repeat(SIGNATURE_CHARS)
    }

    /// The end of a `v3` token: 64 bytes as 128 hex digits.
    fn v3_signature() -> String {
        "5f".repeat(64)
    }

    fn sign_by_hand(key: &SigningKey<'_>, signed_part: &str) -> String {
        String::from_utf8(sign_bytes_by_hand(key, signed_part.as_bytes())).unwrap()
    }

    /// A token from the trusted key whose caveat region is `region`, written by hand:
    /// `None` is a token whose signed part ends with its run id.
    fn with_caveats(region: Option<&str>) -> String {
        let fields = format!("v4;{KEY_ID};{EXPIRES};{RUN}");
        match region {
            None => sign_by_hand(&key(), &fields),
            Some(region) => sign_by_hand(&key(), &format!("{fields};{region}")),
        }
    }

    /// Everything before the token's last 4,413 bytes, and the signature the 4,412 after the
    /// `;` spell.
    fn split_signature(token: &str) -> (&str, [u8; SIGNATURE_BYTES]) {
        let at = token.len().checked_sub(4413).unwrap();
        let (signed_part, field) = token.split_at(at);
        let text = field.strip_prefix(';').expect("a `;` before the signature");
        let signature = read_signature(text.as_bytes()).expect("4,412 base64url characters");
        (signed_part, signature)
    }

    /// The caveats as a token writes them: the signed part after the run id's `;`, or
    /// nothing for a token that lists none.
    fn caveats_text(token: &str) -> &str {
        let (signed_part, _) = split_signature(token);
        signed_part.splitn(5, ';').nth(4).unwrap_or_default()
    }

    /// Present with the trusted key at [`NOW`], then check: the two steps every caller
    /// takes, in one place.
    fn token_lists(token: &[u8], target: &Target) -> Result<bool, Denial> {
        lists(present(token, &keys(), NOW)?.caveats(), target)
    }

    /// The same, for a caveat region written by hand and signed by the trusted key.
    fn region_lists(region: &str, target: &Target) -> Result<bool, Denial> {
        token_lists(with_caveats(Some(region)).as_bytes(), target)
    }

    fn assert_denied(tokens: &[&str], denial: Denial) {
        for token in tokens {
            assert_eq!(
                token_lists(token.as_bytes(), &get("/")),
                Err(denial),
                "{token:?}"
            );
        }
    }

    /// Each region, signed by the trusted key, denies with `denial`: the signature is
    /// good, so the answer is the caveat reader's.
    fn assert_regions_denied(regions: &[&str], denial: Denial) {
        for region in regions {
            assert_eq!(region_lists(region, &get("/")), Err(denial), "{region:?}");
        }
    }

    /// The token with the byte at `at` replaced.
    fn with_byte(token: &str, at: usize, byte: u8) -> Vec<u8> {
        let mut bytes = token.as_bytes().to_vec();
        bytes[at] = byte;
        bytes
    }

    /// Present with the trusted key at [`NOW`].
    fn presented(token: &[u8]) -> Result<Presented<'_>, Denial> {
        present(token, &keys(), NOW)
    }

    #[test]
    fn an_empty_caveat_set_ends_with_the_run_id_and_lists_nothing() {
        let token = sealed(&[]);
        assert_eq!(caveats_text(&token), "");
        assert_eq!(
            split_signature(&token).0,
            format!("v4;{KEY_ID};{EXPIRES};{RUN}")
        );
        assert_eq!(token_lists(token.as_bytes(), &get("/")), Ok(false));
        assert_eq!(
            presented(token.as_bytes()).unwrap().caveats(),
            Caveats { body: None }
        );
    }

    #[test]
    fn decoding_gives_back_the_learned_set() {
        let set = learn(&[
            get("/a"),
            get("/b"),
            observe("PUT", "http", "x", "/"),
            observe("PUT", "http", "x:443", "/"),
            observe("GET", "https", "example.com:80", "/"),
        ]);
        let token = encode_signed(&key(), EXPIRES, run_id(RUN), &set).unwrap();
        assert_eq!(
            decode(presented(token.as_bytes()).unwrap().caveats()),
            Ok(set)
        );
    }

    #[test]
    fn a_signed_token_at_the_limit_is_read() {
        // Two caveats whose paths fill the token to exactly MAX_TOKEN_BYTES: each caveat
        // is ";http GET https example.com " (28 bytes) plus its path.
        let header = format!("v4;{KEY_ID};{EXPIRES};{RUN}").len();
        let room = MAX_TOKEN_BYTES - SIGNATURE_FIELD_BYTES - header - 2 * 28;
        let first = get(&format!("/a{}", "x".repeat(room / 2 - 2)));
        let second = get(&format!("/b{}", "x".repeat(room - room / 2 - 2)));
        let token = sealed(&[first.clone(), second]);
        // Written out, so a lower limit fails here.
        assert_eq!(token.len(), 8000);
        assert_eq!(token_lists(token.as_bytes(), &first), Ok(true));
    }

    #[test]
    fn unknown_versions_are_denied() {
        assert_denied(
            &[
                "V1", "V2", "V3", "V4", "v10", "v20", "v30", "v40", "v5", "v0", "v1 ", "v2 ",
                "v3 ", "v4 ", " v1", " v3", " v4", "1", "3", "4", "x", ";", "v", "v1\n", "v3\n",
                "v4\n", "\u{e9}4",
            ],
            Denial::UnknownVersion,
        );
        assert_eq!(
            token_lists(b"\xffv4;test-only-a", &get("/")),
            Err(Denial::UnknownVersion)
        );
    }

    /// SIG-16: the unsigned versions deny with their own name, whatever follows the
    /// version: a body, a run id, a signature tail, or nothing.
    #[test]
    fn v1_and_v2_tokens_deny_as_unsigned() {
        let signature_tail = format!(";{}", v3_signature());
        let good = sealed(&[get("/")]);
        let (_, real_signature) = good.split_at(good.len() - SIGNATURE_FIELD_BYTES);
        for token in [
            "v1".to_string(),
            "v1;".to_string(),
            "v1;http GET https example.com /".to_string(),
            "v2".to_string(),
            "v2;".to_string(),
            "v2;r-1".to_string(),
            "v2;r-1;http GET https example.com /".to_string(),
            "v2;r 1;not even a caveat".to_string(),
            // A signature tail changes nothing: an unsigned version is refused before
            // any signature is looked at, a well-formed one included.
            format!("v1;http GET https example.com /{signature_tail}"),
            format!("v2;r-1;http GET https example.com /{signature_tail}"),
            format!("v1;{KEY_ID};{EXPIRES};{RUN};http GET https example.com /{real_signature}"),
            format!("v2;{KEY_ID};{EXPIRES};{RUN};http GET https example.com /{real_signature}"),
            format!("v1;{KEY_ID};{EXPIRES};{RUN};http GET https example.com /;xyz"),
        ] {
            assert_eq!(
                presented(token.as_bytes()),
                Err(Denial::UnsignedToken),
                "{token:?}"
            );
        }
        // Even the exact bytes of a signed token, relabelled `v1` or `v2`.
        for version in *b"12" {
            let relabelled = with_byte(&good, 1, version);
            assert_eq!(presented(&relabelled), Err(Denial::UnsignedToken));
        }
    }

    /// A `v3` token as the last build with Ed25519 sealed it, with a signature that was
    /// valid then. Its key and its id are the test key `signed_tokens.json` held.
    const VALID_V3_TOKEN: &str =
        "v3;test-only-signed-a;4102444800;run-1;http GET https api.example.com /orders;\
        1d00e2555e2052f4956c674a5fa8e2381a36d8f8c5b2e2cda9325066f6f2f4f4\
        fcd6cd82ad17d5a32233ac87854da81a7930d53e3bcfb56815196f6f23e0eb0f";

    /// `v3` denies with its own name, whatever follows the version, trusted key id or not.
    #[test]
    fn v3_tokens_deny_as_a_retired_version() {
        let fields = format!("{KEY_ID};{EXPIRES};{RUN};http GET https example.com /");
        let good = sealed(&[get("/")]);
        for token in [
            VALID_V3_TOKEN.to_string(),
            "v3".to_string(),
            "v3;".to_string(),
            "v3;bad id;garbage".to_string(),
            format!("v3;{fields}"),
            format!("v3;{fields};{}", v3_signature()),
            format!("v3;{fields};{}", made_up_signature()),
            // A `v4` token relabelled, and one signed in full as if it were `v3`.
            good.replacen("v4", "v3", 1),
            sign_by_hand(&key(), &format!("v3;{fields}")),
        ] {
            assert_eq!(
                presented(token.as_bytes()),
                Err(Denial::RetiredVersion),
                "{token:?}"
            );
        }
        // Relabelled `v4`, its signature is too short to be one.
        let relabelled = format!("v4;{fields};{}", v3_signature());
        assert_eq!(
            presented(relabelled.as_bytes()),
            Err(Denial::MalformedSignature)
        );
        // Padded to the length of one, it is read and does not verify.
        let mut padded = [0u8; SIGNATURE_BYTES];
        padded[..64].fill(0x5f);
        let padded = format!("v4;{fields};{}", spelled(&padded));
        assert_eq!(presented(padded.as_bytes()), Err(Denial::BadSignature));
    }

    /// SIG-1, SIG-2 and SIG-4: a token signed by the trusted key presents and lists what
    /// was sealed; the same caveats signed by any other key deny before a caveat is read.
    #[test]
    fn a_signed_token_presents_and_a_token_from_another_key_does_not() {
        let observed = [get("/a"), call("tools/call", "get_document")];
        let token = sealed(&observed);
        let presented_token = presented(token.as_bytes()).unwrap();
        assert_eq!(presented_token.run().as_str(), RUN);
        assert_eq!(presented_token.key_id().as_str(), KEY_ID);
        assert_eq!(presented_token.expires_at(), EXPIRES);
        assert_eq!(lists(presented_token.caveats(), &get("/a")), Ok(true));
        assert_eq!(lists(presented_token.caveats(), &get("/b")), Ok(false));

        // The same id and the same caveats, signed by a key the gate does not trust.
        let impostor = test_key(KEY_ID, 2);
        let forged = signed(&impostor, EXPIRES, RUN, &observed);
        assert_eq!(caveats_text(&forged), caveats_text(&token));
        assert_eq!(presented(forged.as_bytes()), Err(Denial::BadSignature));
    }

    /// SIG-1: changing any byte of a signed token, the signature included, makes it deny,
    /// and so does removing any byte or adding one anywhere.
    #[test]
    fn any_edit_to_a_signed_token_denies() {
        let token = sealed(&[get("/a"), call("tools/call", "get_document")]);
        assert!(presented(token.as_bytes()).is_ok());
        let edits = token.len() * 3 + 1;
        let keys = keys();
        let mut denied = 0;
        for at in 0..token.len() {
            let original = token.as_bytes()[at];
            // A different byte that keeps the token printable, so the edit is a plausible
            // forgery and not only a malformed one.
            let replacement = if original == b'a' { b'b' } else { b'a' };
            let mut removed = token.as_bytes().to_vec();
            removed.remove(at);
            let mut added = token.as_bytes().to_vec();
            added.insert(at, b'a');
            for edited in [with_byte(&token, at, replacement), removed, added] {
                assert!(
                    present(&edited, &keys, NOW).is_err(),
                    "edit at {at}: {edited:?}"
                );
                denied += 1;
            }
        }
        let mut appended = token.as_bytes().to_vec();
        appended.push(b'0');
        assert!(presented(&appended).is_err());
        denied += 1;
        assert_eq!(denied, edits);
    }

    /// The reviewer's case for a forgery: the caveats edited after signing, keeping the
    /// signature, deny as `bad_signature`, and the edited caveat is never read.
    #[test]
    fn a_token_edited_after_signing_denies_as_a_bad_signature() {
        let token = sealed(&[get("/orders")]);
        let forged = token.replace("/orders", "/admins");
        assert_eq!(forged.len(), token.len());
        assert_eq!(presented(forged.as_bytes()), Err(Denial::BadSignature));
        // Widening the expiry, or renaming the run, is an edit too.
        let later = token.replace(&EXPIRES.to_string(), &(EXPIRES + 1).to_string());
        assert_eq!(presented(later.as_bytes()), Err(Denial::BadSignature));
        let renamed = token.replace(";r-1;", ";r-2;");
        assert_eq!(presented(renamed.as_bytes()), Err(Denial::BadSignature));
        // A signature byte changed, or the signature replaced by another token's.
        let last = token.len() - 1;
        let flipped = with_byte(&token, last, if token.ends_with('A') { b'B' } else { b'A' });
        assert_eq!(presented(&flipped), Err(Denial::BadSignature));
        let other = sealed(&[get("/admins")]);
        let swapped = format!(
            "{};{}",
            split_signature(&token).0,
            &other[other.len() - SIGNATURE_CHARS..]
        );
        assert_eq!(presented(swapped.as_bytes()), Err(Denial::BadSignature));
    }

    /// SIG-2: a hand-written token is denied even when every caveat in it is canonical
    /// and its signature field is well formed.
    #[test]
    fn a_hand_written_canonical_token_is_denied() {
        let hand_written = format!(
            "v4;{KEY_ID};{EXPIRES};{RUN};http DELETE https example.com /admin;{}",
            made_up_signature()
        );
        assert_eq!(
            presented(hand_written.as_bytes()),
            Err(Denial::BadSignature)
        );
        let all_ones = format!(
            "v4;{KEY_ID};{EXPIRES};{RUN};http DELETE https example.com /admin;{}",
            "_".repeat(SIGNATURE_CHARS)
        );
        assert_eq!(presented(all_ones.as_bytes()), Err(Denial::BadSignature));
    }

    /// SIG-9: a signature over the signed part without the label, or over the label with
    /// another version, does not verify.
    #[test]
    fn a_signature_without_the_label_does_not_verify() {
        let key = key();
        let signed_part = format!("v4;{KEY_ID};{EXPIRES};{RUN};http GET https example.com /");
        let v3_label = b"purnell-maneuver token v3\0".as_slice();
        for label in [b"".as_slice(), v3_label, b"purnell-maneuver token v4"] {
            let token = sign_with_label(&key, label, signed_part.as_bytes());
            assert_eq!(presented(&token), Err(Denial::BadSignature), "{label:?}");
        }
        // And the same bytes signed with the label do.
        assert!(presented(sign_by_hand(&key, &signed_part).as_bytes()).is_ok());
    }

    /// SIG-3: a token is valid while `now` is at or before its latest-valid time, and
    /// denies as `expired` from the next second on.
    #[test]
    fn an_expired_token_is_denied() {
        let key = key();
        let keys = keys();
        let token = signed(&key, 1_000, RUN, &[get("/")]);
        for now in [0, 1, 999, 1_000] {
            assert!(present(token.as_bytes(), &keys, now).is_ok(), "now {now}");
        }
        for now in [1_001, 1_002, u64::MAX] {
            assert_eq!(
                present(token.as_bytes(), &keys, now),
                Err(Denial::Expired),
                "now {now}"
            );
        }
        // The two ends of the range.
        let at_zero = signed(&key, 0, RUN, &[]);
        assert!(present(at_zero.as_bytes(), &keys, 0).is_ok());
        assert_eq!(present(at_zero.as_bytes(), &keys, 1), Err(Denial::Expired));
        let never = signed(&key, u64::MAX, RUN, &[]);
        assert!(present(never.as_bytes(), &keys, u64::MAX).is_ok());
    }

    /// The expiry is read exactly as `Display` writes a `u64`, and only after the
    /// signature passes. Every token here is signed by the trusted key, so the answer is
    /// the expiry reader's.
    #[test]
    fn a_malformed_expiry_is_denied_after_the_signature() {
        for expiry in [
            "",
            "01",
            "00",
            "-1",
            "+1",
            " 1",
            "1 ",
            "1a",
            "0x10",
            "1.5",
            "\u{e9}",
            "18446744073709551616",
            "99999999999999999999",
            "000000000000000000001",
            "184467440737095516150",
        ] {
            let token = sign_by_hand(&key(), &format!("v4;{KEY_ID};{expiry};{RUN}"));
            assert_eq!(
                presented(token.as_bytes()),
                Err(Denial::MalformedToken),
                "{expiry:?}"
            );
        }
        for (expiry, value) in [
            ("0", 0),
            ("7", 7),
            ("10", 10),
            ("4102444800", 4_102_444_800),
            ("18446744073709551615", u64::MAX),
        ] {
            let token = sign_by_hand(&key(), &format!("v4;{KEY_ID};{expiry};{RUN}"));
            let read = present(token.as_bytes(), &keys(), 0).unwrap();
            assert_eq!(read.expires_at(), value, "{expiry:?}");
        }
    }

    /// The fields after the key id, when there are fewer than the grammar asks for.
    #[test]
    fn a_signed_token_missing_its_expiry_or_run_id_is_denied() {
        for (signed_part, denial) in [
            // The signature starts right after the key id's `;`: the signed part ends in
            // that `;`, and the expiry is empty.
            (format!("v4;{KEY_ID};"), Denial::MalformedToken),
            (format!("v4;{KEY_ID};{EXPIRES}"), Denial::MalformedRunId),
            (format!("v4;{KEY_ID};{EXPIRES};"), Denial::MalformedRunId),
            (
                format!("v4;{KEY_ID};{EXPIRES};;http GET https example.com /"),
                Denial::MalformedRunId,
            ),
        ] {
            let token = sign_by_hand(&key(), &signed_part);
            assert_eq!(presented(token.as_bytes()), Err(denial), "{signed_part:?}");
        }
    }

    /// DS-7 step 4: the key id is read before anything else after the version, with its
    /// size limit, and its `;` must exist.
    #[test]
    fn a_malformed_key_id_in_a_token_is_denied() {
        let tail = format!(";{EXPIRES};{RUN};{}", made_up_signature());
        let over = "a".repeat(MAX_KEY_ID_BYTES + 1);
        for token in [
            "v4".to_string(),
            "v4;".to_string(),
            format!("v4;{KEY_ID}"),
            format!("v4;{}", "a".repeat(200)),
            format!("v4;{tail}"),
            format!("v4;{over}{tail}"),
            format!("v4;test only{tail}"),
            format!("v4;test.only{tail}"),
            format!("v4;test-\u{e9}{tail}"),
            "v4;http GET https example.com /orders".to_string(),
        ] {
            assert_eq!(
                presented(token.as_bytes()),
                Err(Denial::MalformedKeyId),
                "{token:?}"
            );
        }
        // At the limit, the id is read and looked up.
        let longest = "a".repeat(MAX_KEY_ID_BYTES);
        assert_eq!(
            presented(format!("v4;{longest}{tail}").as_bytes()),
            Err(Denial::UnknownKey)
        );
    }

    /// SIG-6 and SIG-17: an id the caller did not list denies as `unknown_key` before any
    /// signature work, so the signature field is not even read for spelling. Ids are
    /// exact bytes.
    #[test]
    fn an_unknown_key_is_denied_before_the_signature_is_read() {
        let token = sealed(&[get("/")]);
        for id in [
            "test-only-b",
            "test-only-A",
            "TEST-ONLY-A",
            "test-only-a-",
            "test-only",
        ] {
            let renamed = token.replacen(KEY_ID, id, 1);
            assert_eq!(
                presented(renamed.as_bytes()),
                Err(Denial::UnknownKey),
                "{id}"
            );
            let garbled = format!("v4;{id};not;a;token");
            assert_eq!(
                presented(garbled.as_bytes()),
                Err(Denial::UnknownKey),
                "{id}"
            );
        }
        assert_eq!(presented(b"v4;test-only-b;"), Err(Denial::UnknownKey));
    }

    /// DS-7 step 6: the last 4,413 bytes must be a `;` and 4,412 base64url characters, and
    /// must start after the key id's `;`.
    #[test]
    fn a_malformed_signature_is_denied_before_any_signature_work() {
        let token = sealed(&[get("/")]);
        let (signed_part, _) = split_signature(&token);
        let text = &token[token.len() - SIGNATURE_CHARS..];
        for bad in [
            format!("{signed_part};{}", &text[1..]),
            format!("{signed_part};{text}A"),
            format!("{signed_part}{text}"),
            format!("{signed_part};;{}", &text[1..]),
            // Outside the alphabet, padding and plain base64's two characters included.
            format!("{signed_part};{}=", &text[1..]),
            format!("{signed_part};{}+", &text[1..]),
            format!("{signed_part};{}/", &text[1..]),
            format!("{signed_part};{} ", &text[1..]),
            format!("{signed_part};+{}", &text[1..]),
            format!("{signed_part};{text}="),
            format!("{signed_part};{}", v3_signature()),
            signed_part.to_string(),
            format!("{signed_part};"),
            // The key id's `;` is also the token's last `;`: the signature would start
            // inside the key id's field, which step 6 refuses.
            format!("v4;{KEY_ID};{}", made_up_signature()),
            format!("v4;{KEY_ID};{}", &text[..SIGNATURE_CHARS - 1]),
            format!("v4;{KEY_ID};"),
            format!("v4;{KEY_ID};x"),
        ] {
            assert_eq!(
                checks::during(|| presented(bad.as_bytes()).map(|_| ())),
                (0, Err(Denial::MalformedSignature)),
                "{bad:?}"
            );
        }
        // An extra `;` in front of the signature leaves the signature whole and changes
        // what it was made over.
        let extra = format!("{signed_part};;{text}");
        assert_eq!(presented(extra.as_bytes()), Err(Denial::BadSignature));
        // The shortest token whose signature does start after the key id's `;`: the
        // signature is then read and checked, and the empty expiry is never reached.
        let shortest = format!("v4;{KEY_ID};;{}", made_up_signature());
        assert_eq!(presented(shortest.as_bytes()), Err(Denial::BadSignature));
    }

    /// The signature is checked before any field is trusted, and once: no check for a token
    /// refused at steps 1 to 6, one for every other token, however many keys the gate
    /// lists, whatever the answer. `gate` hands out this same `present`.
    #[test]
    fn a_token_costs_at_most_one_signature_check() {
        let key = key();
        let keys = trusting(&[
            &test_key("test-only-1", 11),
            &test_key("test-only-2", 12),
            &key,
            &test_key("test-only-4", 14),
        ]);
        let fields = format!("{KEY_ID};{EXPIRES};{RUN}");
        let made_up = made_up_signature();
        let good = sealed(&[get("/a"), get("/b")]);
        let cases: Vec<(String, usize, Option<Denial>)> = vec![
            (String::new(), 0, Some(Denial::EmptyToken)),
            (
                format!("v4;{fields};{}", "A".repeat(MAX_TOKEN_BYTES)),
                0,
                Some(Denial::TokenTooLong),
            ),
            (
                format!("v2;{fields};{made_up}"),
                0,
                Some(Denial::UnsignedToken),
            ),
            (
                format!("v3;{fields};{made_up}"),
                0,
                Some(Denial::RetiredVersion),
            ),
            (
                format!("v5;{fields};{made_up}"),
                0,
                Some(Denial::UnknownVersion),
            ),
            (
                format!("v4;bad id;0;r;{made_up}"),
                0,
                Some(Denial::MalformedKeyId),
            ),
            (
                format!("v4;test-only-x;0;r;{made_up}"),
                0,
                Some(Denial::UnknownKey),
            ),
            (
                format!("v4;{fields};{made_up}A"),
                0,
                Some(Denial::MalformedSignature),
            ),
            (
                format!("v4;{fields};{made_up}"),
                1,
                Some(Denial::BadSignature),
            ),
            (good.replace("/b", "/c"), 1, Some(Denial::BadSignature)),
            (
                sign_by_hand(&key, &format!("v4;{KEY_ID};x;{RUN}")),
                1,
                Some(Denial::MalformedToken),
            ),
            (signed(&key, 0, RUN, &[]), 1, Some(Denial::Expired)),
            (
                sign_by_hand(&key, &format!("v4;{KEY_ID};{EXPIRES};bad run")),
                1,
                Some(Denial::MalformedRunId),
            ),
            (good, 1, None),
        ];
        for (token, expected, denial) in &cases {
            let (count, answer) = checks::during(|| present(token.as_bytes(), &keys, NOW));
            assert_eq!(answer.err(), *denial, "{token:?}");
            assert_eq!(count, *expected, "{token:?}");
        }
        // Reading the caveats, many times over, costs none.
        let token = &cases.last().unwrap().0;
        let read = present(token.as_bytes(), &keys, NOW).unwrap();
        let (count, listed) = checks::during(|| {
            (0..10)
                .filter(|_| lists(read.caveats(), &get("/a")) == Ok(true))
                .count()
        });
        assert_eq!((count, listed), (0, 10));
    }

    /// SIG-6: the order of denials. Each token below fails at one step and at every step
    /// after it too, and the first failure is the answer.
    #[test]
    fn the_checks_run_in_the_documented_order() {
        let bad_signature = format!(";{}", made_up_signature());
        let expired_and_bad = |rest: &str| format!("v4;{KEY_ID};0;{rest}");
        let cases: Vec<(Vec<u8>, Denial)> = vec![
            (Vec::new(), Denial::EmptyToken),
            // Too long, and also unsigned, unknown and malformed.
            (vec![b'v'; MAX_TOKEN_BYTES + 1], Denial::TokenTooLong),
            (
                [b"v1;".as_slice(), &[b'x'; MAX_TOKEN_BYTES]].concat(),
                Denial::TokenTooLong,
            ),
            (
                [b"v4;".as_slice(), &[b';'; MAX_TOKEN_BYTES]].concat(),
                Denial::TokenTooLong,
            ),
            // Unsigned, with a malformed key id and signature behind it.
            (
                format!("v2;bad id;x{bad_signature}").into_bytes(),
                Denial::UnsignedToken,
            ),
            // Retired, with a malformed key id and signature behind it.
            (b"v3;bad id;garbage".to_vec(), Denial::RetiredVersion),
            // Unknown, with the rest of a signed token behind it.
            (
                format!("v5;{KEY_ID};{EXPIRES};{RUN}{bad_signature}").into_bytes(),
                Denial::UnknownVersion,
            ),
            // A malformed key id, with an unknown key's worth of garbage behind it.
            (b"v4;bad id;garbage".to_vec(), Denial::MalformedKeyId),
            // An unknown key, with a malformed signature behind it.
            (b"v4;test-only-b;0;r;x;yz".to_vec(), Denial::UnknownKey),
            // A malformed signature, on a token whose expiry has passed and whose run id
            // and caveats are malformed.
            (
                expired_and_bad("bad run;nope;GGGG").into_bytes(),
                Denial::MalformedSignature,
            ),
            // A bad signature, on a token whose expiry is malformed, whose run id is
            // malformed, and whose caveats are malformed.
            (
                format!("v4;{KEY_ID};x;bad run;nope{bad_signature}").into_bytes(),
                Denial::BadSignature,
            ),
            (
                expired_and_bad(&format!("bad run;nope{bad_signature}")).into_bytes(),
                Denial::BadSignature,
            ),
            // Signed: a malformed expiry, with a malformed run id behind it.
            (
                sign_bytes_by_hand(&key(), format!("v4;{KEY_ID};x;bad run;nope").as_bytes()),
                Denial::MalformedToken,
            ),
            // Signed: expired, with a malformed run id and caveats behind it.
            (
                sign_bytes_by_hand(&key(), expired_and_bad("bad run;nope").as_bytes()),
                Denial::Expired,
            ),
            // Signed and current: a malformed run id, with malformed caveats behind it.
            (
                sign_bytes_by_hand(
                    &key(),
                    format!("v4;{KEY_ID};{EXPIRES};bad run;nope").as_bytes(),
                ),
                Denial::MalformedRunId,
            ),
        ];
        for (token, denial) in &cases {
            assert_eq!(present(token, &keys(), 1), Err(*denial), "{token:?}");
        }
        // Signed, current and with a good run id: presenting succeeds, and the malformed
        // caveats are left for the check, which reads them last.
        let caveats_last = sign_bytes_by_hand(
            &key(),
            format!("v4;{KEY_ID};{EXPIRES};{RUN};nope").as_bytes(),
        );
        let read = present(&caveats_last, &keys(), 1).unwrap();
        assert_eq!(
            lists(read.caveats(), &get("/")),
            Err(Denial::UnknownCaveatKind)
        );
    }

    /// SIG-7: the key id picks only among the caller's keys, and the signature covers it.
    /// A token signed by one trusted key but naming another does not verify, and neither
    /// does a token whose id is swapped for another id the caller lists for the same key.
    #[test]
    fn the_key_id_only_picks_among_the_callers_keys_and_is_signed() {
        let a = test_key("test-only-a", 1);
        let b = test_key("test-only-b", 2);
        let a_again = test_key("test-only-c", 1);
        assert_eq!(a.public_key(), a_again.public_key());
        let keys = trusting(&[&a, &b, &a_again]);
        let token = signed(&a, EXPIRES, RUN, &[get("/")]);
        assert!(present(token.as_bytes(), &keys, NOW).is_ok());
        let by_c = signed(&a_again, EXPIRES, RUN, &[get("/")]);
        assert!(present(by_c.as_bytes(), &keys, NOW).is_ok());
        for other in ["test-only-b", "test-only-c"] {
            let renamed = token.replacen("test-only-a", other, 1);
            assert_eq!(
                present(renamed.as_bytes(), &keys, NOW),
                Err(Denial::BadSignature),
                "{other}"
            );
        }
        // Each key verifies only its own tokens, whichever order the list is in.
        let reversed = trusting(&[&a_again, &b, &a]);
        assert!(present(token.as_bytes(), &reversed, NOW).is_ok());
        let by_b = signed(&b, EXPIRES, RUN, &[get("/")]);
        assert!(present(by_b.as_bytes(), &reversed, NOW).is_ok());
        let only_b = trusting(&[&b]);
        assert_eq!(
            present(token.as_bytes(), &only_b, NOW),
            Err(Denial::UnknownKey)
        );
    }

    /// SIG-12: the token's length is checked before anything is read, and the key list's
    /// size and keys were checked when it was built, so `present` takes no unchecked
    /// list. A signed token at exactly the limit is read; one byte more is refused.
    #[test]
    fn the_cost_of_presenting_is_bounded_before_any_signature_work() {
        let token = sealed(&[get("/")]);
        let mut longest = token.clone().into_bytes();
        longest.resize(MAX_TOKEN_BYTES, b'x');
        assert_ne!(presented(&longest), Err(Denial::TokenTooLong));
        longest.push(b'x');
        assert_eq!(presented(&longest), Err(Denial::TokenTooLong));
        // The key list is refused when built, so no list of five reaches `present`.
        let five: Vec<SigningKey<'static>> = [
            "test-only-1",
            "test-only-2",
            "test-only-3",
            "test-only-4",
            "test-only-5",
        ]
        .iter()
        .zip(1u8..)
        .map(|(id, seed)| test_key(id, seed))
        .collect();
        let halves: Vec<[u8; PUBLIC_KEY_BYTES]> = five.iter().map(SigningKey::public_key).collect();
        let entries: Vec<(KeyId<'_>, &[u8])> = five
            .iter()
            .zip(&halves)
            .map(|(key, half)| (key.id(), half.as_slice()))
            .collect();
        assert_eq!(TrustedKeys::new(&entries), Err(KeyListError::TooManyKeys));
        assert_eq!(
            TrustedKeys::new(&[(key_id(KEY_ID), &[1u8; 31][..])]),
            Err(KeyListError::MalformedKey)
        );
    }

    /// SIG-4: a token that fails its signature or its expiry gives no `Presented`, so no
    /// `Caveats` handle, so `lists` (and `gate::check`) is never reached for it.
    #[test]
    fn only_a_verified_current_token_gives_a_caveats_handle() {
        let observed = [get("/")];
        let good = sealed(&observed);
        assert_eq!(token_lists(good.as_bytes(), &get("/")), Ok(true));
        let forged = signed(&test_key(KEY_ID, 9), EXPIRES, RUN, &observed);
        let expired = signed(&key(), NOW - 1, RUN, &observed);
        for (token, denial) in [(forged, Denial::BadSignature), (expired, Denial::Expired)] {
            assert_eq!(
                presented(token.as_bytes()).map(|read| read.caveats()),
                Err(denial)
            );
            assert_eq!(token_lists(token.as_bytes(), &get("/")), Err(denial));
        }
    }

    // --- the run id ----------------------------------------------------------------

    #[test]
    fn a_token_carries_the_run_it_was_sealed_for() {
        let token = sealed_for("run-1", &[get("/a")]);
        assert_eq!(presented(token.as_bytes()).unwrap().run().as_str(), "run-1");
    }

    /// As an equality rather than a claim: the run id, the key and the expiry change the
    /// token's bytes and change nothing the checker sees. The caveat region is byte for
    /// byte the same under each.
    #[test]
    fn the_fields_in_front_change_no_verdict_and_no_caveat_byte() {
        let observed = [get("/a"), get("/b")];
        let plain = sealed(&observed);
        let plain_region = presented(plain.as_bytes()).unwrap().caveats();
        let other_key = test_key("test-only-other", 7);
        let keys = trusting(&[&key(), &other_key]);
        let longest = "z".repeat(MAX_RUN_ID_BYTES);
        let mut tokens: Vec<String> = ["r-2", "R-1", "a", longest.as_str()]
            .iter()
            .map(|run| sealed_for(run, &observed))
            .collect();
        tokens.push(signed(&other_key, EXPIRES, RUN, &observed));
        tokens.push(signed(&key(), u64::MAX, RUN, &observed));
        for token in &tokens {
            let read = present(token.as_bytes(), &keys, NOW).unwrap();
            assert_eq!(read.caveats(), plain_region, "{token}");
            for (path, expected) in [("/a", true), ("/b", true), ("/c", false)] {
                assert_eq!(
                    lists(read.caveats(), &get(path)),
                    Ok(expected),
                    "{token} path {path:?}"
                );
            }
        }
    }

    /// The bytes handed to `check` do not carry the version, the key id, the expiry, the
    /// run id or the signature, whatever they are. This is the "by construction" half of
    /// the guarantee; the "by type" half is a compile error and is checked by hand (see
    /// `the_run_id_is_unreachable_from_check`).
    ///
    /// The claim is that the region is exactly the caveats as written, not the absence of
    /// the id's bytes: an id may legitimately spell something a caveat also contains
    /// (`http`, `GET`), so a substring search would fail on a correct implementation.
    #[test]
    fn the_caveat_region_is_the_caveats_and_nothing_else() {
        let observed = [get("/a"), get("/b")];
        for id in ["run-1", "http", "GET", "example", "v4", "0"] {
            let token = sealed_for(id, &observed);
            let region = presented(token.as_bytes()).unwrap().caveats().body;
            assert_eq!(
                region,
                Some(b"http GET https example.com /a;http GET https example.com /b".as_slice()),
                "run {id:?}"
            );
        }
    }

    #[test]
    fn malformed_run_ids_are_denied() {
        for run in [
            "",
            "http GET https example.com /",
            "r 1",
            "r.1",
            "r/1",
            "r:1",
            "r\n1",
            "r\u{e9}1",
            "r%201",
        ] {
            for rest in ["", ";http GET https example.com /"] {
                let token = sign_by_hand(&key(), &format!("v4;{KEY_ID};{EXPIRES};{run}{rest}"));
                assert_eq!(
                    presented(token.as_bytes()),
                    Err(Denial::MalformedRunId),
                    "{run:?}{rest:?}"
                );
            }
        }
    }

    #[test]
    fn a_run_id_at_the_limit_reads_back_and_one_byte_over_denies() {
        let longest = "a".repeat(MAX_RUN_ID_BYTES);
        let token = sealed_for(&longest, &[get("/a")]);
        assert_eq!(
            presented(token.as_bytes()).unwrap().run().as_str(),
            longest.as_str()
        );
        let over = "a".repeat(MAX_RUN_ID_BYTES.saturating_add(1));
        assert_eq!(
            RunId::new(over.as_bytes()),
            Err(Denial::MalformedRunId),
            "one byte over the limit"
        );
        let token = sign_by_hand(
            &key(),
            &format!("v4;{KEY_ID};{EXPIRES};{over};http GET https example.com /"),
        );
        assert_eq!(presented(token.as_bytes()), Err(Denial::MalformedRunId));
    }

    #[test]
    fn a_malformed_caveat_denies_even_when_an_earlier_one_matches() {
        assert_eq!(
            region_lists(
                "http GET https example.com /a;http GET https example.com /../b",
                &get("/a")
            ),
            Err(Denial::MalformedToken)
        );
    }

    #[test]
    fn non_utf8_caveat_bytes_are_denied() {
        for region in [
            b"http GET https example.com /\xff".as_slice(),
            b"\xff GET https example.com /",
        ] {
            let signed_part = [format!("v4;{KEY_ID};{EXPIRES};{RUN};").as_bytes(), region].concat();
            let token = sign_bytes_by_hand(&key(), &signed_part);
            assert_eq!(token_lists(&token, &get("/")), Err(Denial::MalformedToken));
        }
    }

    #[test]
    fn the_caveats_are_written_as_documented() {
        let token = sealed(&[
            observe("POST", "https", "example.com", "/orders"),
            observe("GET", "https", "example.com", "/orders?page=2"),
            observe("GET", "http", "[::1]:8080", "/caf%C3%A9/"),
            observe("PUT", "https", "example.com:8443", "/orders"),
        ]);
        assert_eq!(
            caveats_text(&token),
            "http GET http [::1]:8080 /caf%C3%A9/;http GET https example.com /orders;\
             http POST https example.com /orders;http PUT https example.com:8443 /orders"
        );
    }

    #[test]
    fn a_sealed_token_lists_what_was_learned_and_nothing_else() {
        let token = sealed(&[get("/a"), get("/b/")]);
        assert_eq!(token_lists(token.as_bytes(), &get("/a")), Ok(true));
        assert_eq!(token_lists(token.as_bytes(), &get("/b/")), Ok(true));
        assert_eq!(token_lists(token.as_bytes(), &get("/b")), Ok(false));
        assert_eq!(token_lists(token.as_bytes(), &get("/")), Ok(false));
    }

    #[test]
    fn empty_token_is_denied() {
        assert_eq!(token_lists(b"", &get("/")), Err(Denial::EmptyToken));
    }

    #[test]
    fn over_long_token_is_denied_before_reading() {
        let token = vec![b'x'; MAX_TOKEN_BYTES + 1];
        assert_eq!(token_lists(&token, &get("/")), Err(Denial::TokenTooLong));
    }

    #[test]
    fn the_longest_authority_reads_back() {
        // The host limit leaves room for a five-digit port in the authority.
        let authority = "a".repeat(253) + ":65535";
        let target = observe("GET", "https", &authority, "/");
        let token = sealed(core::slice::from_ref(&target));
        assert_eq!(token_lists(token.as_bytes(), &target), Ok(true));
    }

    /// A NOTE, not a test that runs: the "by type" half of the guarantee is a compile
    /// error, and checking it needs a crate that must fail to build. The repo does not
    /// automate that, because a compile-fail test crate would pull in a proc-macro
    /// dependency, which the core does not allow. So it is recorded here, the
    /// same way the `Target` `E0603` check is recorded in `target.rs`, as a command to
    /// run by hand after changing this file:
    ///
    /// ```text
    /// cargo build -p gate 2>&1   # after adding, inside gate::check:
    /// //   let _ = caveats.body;
    /// # expected: error[E0616]: field `body` of struct `token::Caveats` is private
    /// ```
    #[test]
    fn the_run_id_is_unreachable_from_check() {
        // Inside this crate the field is reachable: the barrier is
        // the crate boundary, not an accessor someone could add without noticing.
        let token = sealed_for("r-1", &[get("/a")]);
        let region = presented(token.as_bytes()).unwrap().caveats();
        assert!(region.body.is_some());
    }

    #[test]
    fn a_debug_of_the_caveat_region_prints_no_bytes() {
        let token = sealed_for("r-secret", &[get("/private")]);
        let printed = format!("{:?}", presented(token.as_bytes()).unwrap().caveats());
        assert!(!printed.contains("private"), "{printed}");
        assert!(!printed.contains("r-secret"), "{printed}");
    }

    #[test]
    fn a_run_id_is_never_folded() {
        assert_ne!(run_id("r-1"), run_id("R-1"));
        assert_eq!(run_id("R-1").as_str(), "R-1");
    }

    #[test]
    fn the_alphabet_is_exactly_what_is_documented() {
        for byte in 0u8..=255 {
            let allowed = byte.is_ascii_alphanumeric() || byte == b'-' || byte == b'_';
            assert_eq!(
                RunId::new(&[byte]).is_ok(),
                allowed,
                "byte {byte:#04x} ({:?})",
                char::from(byte)
            );
        }
        assert_eq!(RunId::new(b""), Err(Denial::MalformedRunId));
    }

    #[test]
    fn malformed_caveat_bodies_are_denied() {
        // Hand-written, and each one is not what `seal` would write.
        assert_regions_denied(
            &[
                "",
                ";",
                "http GET https example.com /;",
                "http GET https example.com",
                "http GET https example.com / extra",
                "http GET  https example.com /",
                "http GET https example.com /a b",
                "http",
                "http ",
                " http GET https example.com /",
                "HTTP GET https example.com /",
                "Http GET https example.com /",
                "ht_tp GET https example.com /",
                "ht.tp GET https example.com /",
                "GET https example.com 443 /",
                "http GET HTTPS example.com /",
                "http GET https Example.com /",
                "http GET https EXAMPLE.COM /",
                "http GET https [2001:DB8::1] /",
                "http GET Https example.com /",
                "http GET https example.com:443 /",
                "http GET http example.com:80 /",
                "http GET https example.com:0443 /",
                "http GET https example.com:0 /",
                "http GET https example.com:70000 /",
                "http GET https example.com: /",
                "http GET https example.com 443 /",
                "http GET https 127.1 /",
                "http GET https [0::1] /",
                "http GET https example.com /caf%c3%a9",
                "http GET https example.com /a?x=1",
                "http GET https example.com /a#x",
                "http GET https example.com /../a",
                "http GET https example.com //a",
                "http GET https example.com a",
                "http GET https example.com /%61",
                "http GET ftp example.com /",
                "http G(T https example.com /",
                "http GET https ex@mple.com /",
                "http GET https example.com. /",
                "http GET https example.com /\u{e9}",
                "http GET https example.com /\n",
            ],
            Denial::MalformedToken,
        );
    }

    #[test]
    fn unknown_caveat_kinds_are_denied() {
        // Well-formed kinds this build does not know: a later format addition, never
        // skipped, so the whole token denies even when another caveat would match.
        // The kind is read before its body, so an unknown kind is named as such
        // whatever follows it.
        assert_regions_denied(
            &[
                "queue orders.created",
                "queue",
                "tcp example.com 8443",
                "https GET https example.com /",
                "http2 GET https example.com /",
                "mcp2 POST https mcp.example.com /mcp tools/call get_document",
                "0 x",
                "-",
                "http GET https example.com /;queue orders.created",
                "queue orders.created;http GET https example.com /",
            ],
            Denial::UnknownCaveatKind,
        );
        assert_eq!(
            region_lists("http GET https example.com /;jsonrpc tools/call", &get("/")),
            Err(Denial::UnknownCaveatKind)
        );
    }

    #[test]
    fn the_mcp_kind_is_as_documented() {
        let token = sealed(&[call("tools/call", "get_document")]);
        assert_eq!(
            caveats_text(&token),
            "mcp POST https mcp.example.com /mcp tools/call get_document"
        );
        assert_eq!(
            token_lists(token.as_bytes(), &call("tools/call", "get_document")),
            Ok(true)
        );
    }

    /// A value carrying a space or a `;` is expressible, and has exactly one stored
    /// spelling.
    #[test]
    fn a_value_with_a_separator_seals_and_reads_back() {
        for (wire, stored) in [
            ("us west 1", "us%20west%201"),
            ("file:///a;b", "file:///a%3Bb"),
            ("a%20b", "a%2520b"),
        ] {
            let target = call("tools/call", wire);
            let token = sealed(core::slice::from_ref(&target));
            assert_eq!(
                caveats_text(&token),
                format!("mcp POST https mcp.example.com /mcp tools/call {stored}"),
                "{wire:?}"
            );
            assert_eq!(token_lists(token.as_bytes(), &target), Ok(true), "{wire:?}");
            // The stored spelling is not a wire spelling: sent as one it is a different
            // value, and the caveat does not list it.
            let other = call("tools/call", stored);
            assert_eq!(token_lists(token.as_bytes(), &other), Ok(false), "{wire:?}");
        }
    }

    /// The headline the kind exists for: at HTTP depth these two requests are the same
    /// bytes, and at MCP depth they are two destinations.
    #[test]
    fn the_same_post_with_two_operations_is_two_caveats() {
        let token = sealed(&[
            call("tools/call", "get_document"),
            call("tools/call", "delete_document"),
            call("resources/read", "file:///a"),
        ]);
        assert_eq!(
            caveats_text(&token),
            "mcp POST https mcp.example.com /mcp resources/read file:///a;\
             mcp POST https mcp.example.com /mcp tools/call delete_document;\
             mcp POST https mcp.example.com /mcp tools/call get_document"
        );
        let only_get = sealed(&[call("tools/call", "get_document")]);
        assert_eq!(
            token_lists(only_get.as_bytes(), &call("tools/call", "get_document")),
            Ok(true)
        );
        for other in [
            call("tools/call", "delete_document"),
            call("resources/read", "get_document"),
            call("prompts/get", "get_document"),
        ] {
            assert_eq!(token_lists(only_get.as_bytes(), &other), Ok(false));
        }
    }

    /// The two kinds never stand in for each other, in either direction.
    #[test]
    fn an_mcp_caveat_does_not_list_the_post_underneath_it() {
        let mcp = sealed(&[call("tools/call", "get_document")]);
        let post = observe("POST", "https", "mcp.example.com", "/mcp");
        assert_eq!(token_lists(mcp.as_bytes(), &post), Ok(false));

        let http = sealed(core::slice::from_ref(&post));
        assert_eq!(
            token_lists(http.as_bytes(), &call("tools/call", "get_document")),
            Ok(false)
        );
        assert_eq!(token_lists(http.as_bytes(), &post), Ok(true));
    }

    /// Both kinds in one token, ordered and read back.
    #[test]
    fn a_token_may_hold_both_kinds() {
        let token = sealed(&[
            observe("GET", "https", "mcp.example.com", "/health"),
            call("tools/call", "get_document"),
        ]);
        assert_eq!(
            caveats_text(&token),
            "http GET https mcp.example.com /health;\
             mcp POST https mcp.example.com /mcp tools/call get_document"
        );
        assert_eq!(
            token_lists(token.as_bytes(), &call("tools/call", "get_document")),
            Ok(true)
        );
        assert_eq!(
            token_lists(
                token.as_bytes(),
                &observe("GET", "https", "mcp.example.com", "/health")
            ),
            Ok(true)
        );
    }

    #[test]
    fn malformed_mcp_bodies_are_denied() {
        // Hand-written, and each one is not what `seal` would write.
        assert_regions_denied(
            &[
                // The wrong number of fields, either way. A space still ends a field,
                // which is exactly why a value carrying one is stored encoded.
                "mcp POST https mcp.example.com /mcp",
                "mcp POST https mcp.example.com /mcp tools/call",
                "mcp POST https mcp.example.com /mcp tools/call get_document extra",
                "mcp POST https mcp.example.com /mcp tools/call get document",
                "mcp ",
                // The HTTP half still runs through every HTTP rule.
                "mcp POST HTTPS mcp.example.com /mcp tools/call get_document",
                "mcp POST https MCP.example.com /mcp tools/call get_document",
                "mcp POST https mcp.example.com:443 /mcp tools/call get_document",
                "mcp POST https mcp.example.com /m%63p tools/call get_document",
                // And the MCP half runs through every rule about a *stored* value: an
                // empty one, a byte encoded that did not have to be, lowercase hex, and
                // an escape that names nothing.
                "mcp POST https mcp.example.com /mcp tools/call ",
                "mcp POST https mcp.example.com /mcp  get_document",
                "mcp POST https mcp.example.com /mcp tools/call get%5Fdocument",
                "mcp POST https mcp.example.com /mcp tools/call get%3bdocument",
                "mcp POST https mcp.example.com /mcp tools/call get%2",
                "mcp POST https mcp.example.com /mcp tools/call get%ZZdocument",
            ],
            Denial::MalformedToken,
        );
        // MCP header *values* are case-sensitive, so `TOOLS/CALL` is a well-formed
        // caveat naming a different operation, not a malformed one. Nothing is folded.
        let shouting = "mcp POST https mcp.example.com /mcp TOOLS/CALL get_document";
        assert_eq!(
            region_lists(shouting, &call("tools/call", "get_document")),
            Ok(false)
        );
        assert_eq!(
            region_lists(shouting, &call("TOOLS/CALL", "get_document")),
            Ok(true)
        );
        // The sentinel is a *wire* spelling and never reaches a caveat body. A value
        // that reads as a wrapper travels wrapped and is stored as the value itself,
        // and the wrapper's own bytes are an ordinary different value.
        let stored = "mcp POST https mcp.example.com /mcp tools/call =?BASE64?Zm9v?=";
        assert_eq!(
            region_lists(
                stored,
                &call("tools/call", "=?base64?PT9CQVNFNjQ/Wm05dj89?=")
            ),
            Ok(true)
        );
        let wrapper_as_a_value =
            "mcp POST https mcp.example.com /mcp tools/call =?base64?PT9CQVNFNjQ/Wm05dj89?=";
        assert_eq!(
            region_lists(
                wrapper_as_a_value,
                &call("tools/call", "=?base64?PT9CQVNFNjQ/Wm05dj89?=")
            ),
            Ok(false)
        );
    }

    /// An `mcp` caveat sorts after every `http` one, and repeats and unsorted pairs
    /// deny the same way they do for `http`.
    #[test]
    fn mcp_caveats_are_sorted_and_unrepeated() {
        assert_regions_denied(
            &[
                "mcp POST https mcp.example.com /mcp tools/call a;\
                 mcp POST https mcp.example.com /mcp tools/call a",
                "mcp POST https mcp.example.com /mcp tools/call b;\
                 mcp POST https mcp.example.com /mcp tools/call a",
                "mcp POST https mcp.example.com /mcp tools/call a;\
                 http GET https mcp.example.com /health",
            ],
            Denial::MalformedToken,
        );
    }

    #[test]
    fn repeated_or_unsorted_caveats_are_denied() {
        assert_regions_denied(
            &[
                "http GET https example.com /;http GET https example.com /",
                "http GET https example.com /b;http GET https example.com /a",
                "http POST https example.com /;http GET https example.com /",
                "http GET https example.com:8443 /;http GET https example.com /",
            ],
            Denial::MalformedToken,
        );
    }

    #[test]
    fn port_order_is_numeric_not_textual() {
        // 80 sorts before 443 as a number, after it as text; the sealed order is numeric.
        let token = sealed(&[
            observe("GET", "https", "example.com", "/"),
            observe("GET", "https", "example.com:80", "/"),
        ]);
        assert_eq!(
            caveats_text(&token),
            "http GET https example.com:80 /;http GET https example.com /"
        );
        assert_eq!(token_lists(token.as_bytes(), &get("/")), Ok(true));
    }

    #[test]
    fn the_same_key_and_set_always_give_the_same_token() {
        let observed = [get("/b"), call("tools/call", "get_document"), get("/a")];
        let key = test_key("test-only-a", 1);
        let first = signed(&key, 1_798_761_600, "run-1", &observed);
        let second = signed(&key, 1_798_761_600, "run-1", &observed);
        assert_eq!(first, second);
        // A key rebuilt from the same seed, and the set learned in another order, too.
        let rebuilt = test_key("test-only-a", 1);
        let reordered = [get("/a"), get("/b"), call("tools/call", "get_document")];
        assert_eq!(signed(&rebuilt, 1_798_761_600, "run-1", &reordered), first);
        // Anything else changes the signature.
        let others = [
            signed(
                &test_key("test-only-a", 2),
                1_798_761_600,
                "run-1",
                &observed,
            ),
            signed(
                &test_key("test-only-b", 1),
                1_798_761_600,
                "run-1",
                &observed,
            ),
            signed(&key, 1_798_761_601, "run-1", &observed),
            signed(&key, 1_798_761_600, "run-2", &observed),
            signed(&key, 1_798_761_600, "run-1", &observed[..2]),
        ];
        for other in &others {
            assert_ne!(
                split_signature(other).1,
                split_signature(&first).1,
                "{other}"
            );
        }
    }

    #[test]
    fn the_v4_format_is_as_documented() {
        let observed = [
            get("/orders"),
            observe("POST", "https", "example.com:8443", "/orders"),
        ];
        let token = signed(
            &test_key("test-only-a", 1),
            1_798_761_600,
            "run-1",
            &observed,
        );
        let (signed_part, _) = split_signature(&token);
        assert_eq!(
            signed_part,
            "v4;test-only-a;1798761600;run-1;http GET https example.com /orders;\
             http POST https example.com:8443 /orders"
        );
        assert!(token.bytes().all(|byte| (0x20..=0x7e).contains(&byte)));
    }

    #[test]
    fn an_empty_set_is_the_fields_then_the_signature() {
        let token = signed(&test_key("test-only-a", 1), 0, "r", &[]);
        let (signed_part, _) = split_signature(&token);
        assert_eq!(signed_part, "v4;test-only-a;0;r");
        assert_eq!(token.len(), signed_part.len() + SIGNATURE_FIELD_BYTES);
    }

    #[test]
    fn the_expiry_is_written_as_display_writes_a_u64() {
        let key = test_key("test-only-a", 1);
        for (expires, written) in [
            (0, "0"),
            (1, "1"),
            (10, "10"),
            (u64::MAX, "18446744073709551615"),
        ] {
            let token = signed(&key, expires, "r", &[]);
            assert_eq!(
                split_signature(&token).0,
                format!("v4;test-only-a;{written};r")
            );
        }
    }

    #[test]
    fn the_signed_bytes_are_the_label_then_the_signed_part() {
        // The label is written out here, not read from the constant, so a change to it
        // fails this test.
        let label: &[u8] = b"purnell-maneuver token v4\x00";
        assert_eq!(label.len(), 26);
        let bytes = signed_bytes(b"v4;test-only-a;0;r");
        assert!(bytes.starts_with(label), "{bytes:?}");
        assert_eq!(bytes.get(26..), Some(&b"v4;test-only-a;0;r"[..]));
        assert_eq!(bytes.len(), 26 + 18);
    }

    #[test]
    fn the_signature_is_ml_dsa_65_over_the_label_and_the_signed_part() {
        use ml_dsa::signature::Verifier as _;
        use ml_dsa::{MlDsa65, Signature, VerifyingKey};

        let key = test_key("test-only-a", 1);
        let token = signed(&key, 1_798_761_600, "run-1", &[get("/a")]);
        let (signed_part, signature) = split_signature(&token);
        let signature = Signature::<MlDsa65>::try_from(signature.as_slice()).unwrap();
        let public = VerifyingKey::<MlDsa65>::decode(&key.public_key().into());
        let mut message = b"purnell-maneuver token v4\x00".to_vec();
        message.extend_from_slice(signed_part.as_bytes());
        assert!(public.verify(&message, &signature).is_ok());
        // Without the label, or over the whole token text, it does not verify (SIG-9).
        assert!(public.verify(signed_part.as_bytes(), &signature).is_err());
        assert!(public.verify(token.as_bytes(), &signature).is_err());
    }

    /// A signer that fails gives the named error, and no token without a signature.
    #[test]
    fn a_failed_signature_gives_no_token() {
        let signed_part = "v4;test-only-a;0;r".to_string();
        assert_eq!(
            finish(signed_part.clone(), Err(SigningFailed)),
            Err(SealError::SigningFailed)
        );
        assert_eq!(
            finish(signed_part, Ok([0; SIGNATURE_BYTES])),
            Ok(format!("v4;test-only-a;0;r;{}", made_up_signature()))
        );
    }

    /// The count behind the compile-time check: with every other field as long as it can be,
    /// 54 calls of 63 bytes fit and 55 do not.
    #[test]
    fn a_full_token_has_room_for_54_calls_of_63_bytes() {
        let key_name = format!("test-only-{}", "k".repeat(MAX_KEY_ID_BYTES - 10));
        assert_eq!(key_name.len(), MAX_KEY_ID_BYTES);
        let key = SigningKey::from_seed(key_id(&key_name), &[1; 32]).unwrap();
        let run = "r".repeat(MAX_RUN_ID_BYTES);
        let calls: Vec<Target> = (10..65)
            .map(|i| get(&format!("/{}{i}", "a".repeat(33))))
            .collect();
        let token = signed(&key, u64::MAX, &run, &calls[..54]);
        assert_eq!(MAX_FRONT_BYTES, 121);
        assert_eq!(token.len(), 121 + 54 * 64 + 4413);
        assert_eq!(
            encode_signed(&key, u64::MAX, run_id(&run), &learn(&calls)),
            Err(SealError::TokenTooLong)
        );
    }

    #[test]
    fn a_signed_token_at_the_limit_is_written_and_one_byte_over_is_refused() {
        let key = test_key("test-only-a", 1);
        // The fields in front of the caveats, then two caveats whose paths make up the
        // rest: each caveat is ";http GET https example.com " (28 bytes) plus its path.
        let header = "v4;test-only-a;1798761600;run-1".len();
        let room = MAX_TOKEN_BYTES - SIGNATURE_FIELD_BYTES - header - 2 * 28;
        let first = get(&format!("/a{}", "x".repeat(room / 2 - 2)));
        let fits = get(&format!("/b{}", "x".repeat(room - room / 2 - 2)));
        let over = get(&format!("/b{}", "x".repeat(room - room / 2 - 1)));

        let token = signed(&key, 1_798_761_600, "run-1", &[first.clone(), fits]);
        // Written out, so a lower limit fails here.
        assert_eq!(token.len(), 8000);
        assert!(split_signature(&token).0.ends_with('x'));

        // One byte more. The signed part alone (3,588 bytes) is under the limit, so this
        // is refused only because the signature counts toward it.
        assert_eq!(
            encode_signed(&key, 1_798_761_600, run_id("run-1"), &learn(&[first, over])),
            Err(SealError::TokenTooLong)
        );
    }

    #[test]
    fn sealing_more_than_fits_with_a_signature_is_refused() {
        let key = test_key("test-only-a", 1);
        let long = |i: usize| get(&format!("/{i}{}", "a".repeat(1500)));
        assert!(encode_signed(&key, 0, run_id("r"), &learn(&[long(0)])).is_ok());
        assert_eq!(
            encode_signed(&key, 0, run_id("r"), &learn(&[long(0), long(1), long(2)])),
            Err(SealError::TokenTooLong)
        );
    }

    #[test]
    fn malformed_key_ids_are_refused() {
        let over = "a".repeat(MAX_KEY_ID_BYTES + 1);
        for bad in [
            "",
            over.as_str(),
            "seal 1",
            "seal;1",
            "seal.1",
            "seal/1",
            "s\u{e9}al",
        ] {
            assert_eq!(
                KeyId::new(bad.as_bytes()),
                Err(Denial::MalformedKeyId),
                "{bad:?}"
            );
        }
        let longest = "a".repeat(MAX_KEY_ID_BYTES);
        assert_eq!(
            KeyId::new(longest.as_bytes()).map(|id| id.as_str()),
            Ok(longest.as_str())
        );
    }

    #[test]
    fn the_key_id_alphabet_is_exactly_the_run_ids() {
        for byte in 0u8..=255 {
            let allowed = byte.is_ascii_alphanumeric() || byte == b'-' || byte == b'_';
            assert_eq!(
                KeyId::new(&[byte]).is_ok(),
                allowed,
                "byte {byte:#04x} ({:?})",
                char::from(byte)
            );
        }
    }

    #[test]
    fn a_key_id_is_never_folded() {
        let lower = KeyId::new(b"k-1").unwrap();
        let upper = KeyId::new(b"K-1").unwrap();
        assert_ne!(lower, upper);
        assert_eq!(upper.as_str(), "K-1");
    }
}
