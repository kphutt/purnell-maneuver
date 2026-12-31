//! `token` is the part of `purnell-maneuver` that `seal` and `gate` share.
//!
//! It holds the words both sides must agree on, and nothing else:
//!
//! - [`RequestFacts`]: what a server reports about one request, as plain bytes.
//! - [`canonicalize`]: the **one** canonicalizer. It turns request facts into a
//!   [`Target`] — an [`HttpTarget`], or an [`McpTarget`] when the request carries MCP's
//!   mirrored headers — or denies. `gate` uses it both to observe requests and to check them,
//!   and every server adapter must use it too, never its own string comparison. All of
//!   its rules live in one module, so the rule set can be replaced without touching the
//!   token format or the flow.
//! - [`Caveat`] and [`CaveatSet`]: the destinations a token allows. The only public way
//!   to get a caveat set is [`learn`], from targets that came out of [`canonicalize`],
//!   and no public function turns text into a caveat. A person can still write a token
//!   by hand, but without the signing key it is denied.
//! - [`encode_signed`], [`present`] and [`lists`]: the token's byte format.
//!   [`encode_signed`] writes a signed `v4` token, and [`present`] verifies one against
//!   the caller's [`TrustedKeys`] and the current time the caller passes in. They live in
//!   one small private module, and nothing else in the workspace knows the format. The
//!   unsigned `v1` and `v2` tokens of earlier builds deny as `UnsignedToken`, and the
//!   Ed25519-signed `v3` ones as `RetiredVersion`.
//! - [`SigningKey`] and [`KeyId`]: the ML-DSA-65 key [`encode_signed`] signs with, built
//!   from a 32-byte seed, and the id the token names it by. [`SigningKey::public_key`]
//!   gives the 1,952-byte public half a gate lists in its [`TrustedKeys`].
//! - [`RunId`]: the opaque id every token carries, naming the run it was sealed for.
//!   [`present`] splits a verified token into that id and a [`Caveats`] handle, and the
//!   handle is the only thing `gate::check` is ever given, so what checks a request can
//!   never read the id.
//! - [`Denial`]: every way a check can say no, by name.
//!
//! Most callers use `gate` (observe, check) and `seal` (learn, seal) instead of this
//! crate directly.
//!
//! `no_std` + `alloc`, no `unsafe`, no panics, and one dependency: `ml-dsa`, the signature
//! library, which only one private module names. See the README's "Design rules".
#![no_std]

extern crate alloc;

mod canonical;
mod caveat;
mod denial;
mod format;
mod key;
mod signature;
mod target;

pub use canonical::{
    canonicalize, MAX_AUTHORITY_BYTES, MAX_MCP_METHOD_BYTES, MAX_MCP_NAME_BYTES, MAX_METHOD_BYTES,
    MAX_PATH_BYTES, MAX_SCHEME_BYTES,
};
pub use caveat::{learn, Caveat, CaveatSet};
pub use denial::Denial;
pub use format::{
    encode_signed, lists, present, Caveats, KeyId, Presented, RunId, SealError, MAX_KEY_ID_BYTES,
    MAX_RUN_ID_BYTES, MAX_TOKEN_BYTES,
};
pub use key::{KeyListError, SigningKey, SigningKeyError, TrustedKeys, MAX_TRUSTED_KEYS};
pub use signature::{NAME as ALGORITHM_NAME, PUBLIC_KEY_BYTES};
pub use target::{HttpTarget, McpFacts, McpTarget, RequestFacts, Target};
