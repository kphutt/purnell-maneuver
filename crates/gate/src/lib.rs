//! `gate` is the server side of `purnell-maneuver`: it observes requests and checks them
//! against tokens.
//!
//! - [`observe`] turns what a server reports about a request ([`RequestFacts`]) into the
//!   request's [`Target`]. While learning, observed targets go to `seal::learn`.
//! - [`present`] verifies a signed token against the caller's [`TrustedKeys`] and the
//!   current time the caller passes in, and splits it into the run it was sealed for
//!   ([`RunId`]) and the destinations it lists ([`Caveats`]). A token that is unsigned,
//!   signed by a key the caller did not list, edited, or expired is a named [`Denial`].
//! - [`check`] decides whether those destinations allow a request. The answer is
//!   [`Allowed`] or a named [`Denial`], never anything in between.
//! - [`compare_secrets`] compares two secrets in constant time.
//!
//! **`check` takes the caveats, never the token.** A token carries a run id, an opaque
//! label the caller supplies. `check` is handed [`Caveats`], an opaque handle over the
//! caveat region alone: the id is not in those bytes, and the handle's field is private
//! to the `token` crate, so there is no expression inside `check` that reaches the id. A
//! caller that wants the id asks [`Presented::run`] for it. A [`Caveats`] handle comes
//! only from a token whose signature and expiry passed.
//!
//! Both `observe` and `check` use the one canonicalizer in the `token` crate, so a
//! request observed while learning and the same request checked later always get the
//! same target. `gate` never reads the token format itself; only the `token` crate's
//! format module does.
//!
//! `no_std`, no `unsafe`, and no panics outside tests: see the README's "Design rules".
#![no_std]

pub use token::{
    present, Caveats, Denial, HttpTarget, KeyId, KeyListError, McpFacts, McpTarget, Presented,
    RequestFacts, RunId, Target, TrustedKeys, MAX_AUTHORITY_BYTES, MAX_KEY_ID_BYTES,
    MAX_MCP_METHOD_BYTES, MAX_MCP_NAME_BYTES, MAX_METHOD_BYTES, MAX_PATH_BYTES, MAX_RUN_ID_BYTES,
    MAX_SCHEME_BYTES, MAX_TOKEN_BYTES, MAX_TRUSTED_KEYS,
};

use subtle::ConstantTimeEq;
use token::{canonicalize, lists};

/// Proof that [`check`] allowed a request.
///
/// Only `gate` can make one: the field is private, and [`check`] builds it in exactly
/// one place. Everything else is a [`Denial`] (fail closed).
#[derive(Debug, PartialEq, Eq)]
pub struct Allowed {
    _private: (),
}

/// Observes a request: returns its target, for learning, or the reason it can't be
/// learned.
///
/// A request the canonicalizer denies can never be allowed later either, so it is
/// never learned.
pub fn observe(request: &RequestFacts) -> Result<Target, Denial> {
    canonicalize(request)
}

/// Checks whether `caveats` allow `request`.
///
/// - The target comes only from `request`. The caveats only list destinations; there
///   are no flags, modes, wildcards or options that change how this check runs, and the
///   token's key id, expiry and run id are not among the bytes this function is given.
///   Get `caveats` from [`present`].
/// - `caveats` come only from [`present`], which hands them out only for a token signed
///   by a key the caller trusts and not yet expired. A hand-written token, or one edited
///   after signing, is denied there and never reaches this function.
/// - The target must match a listed caveat exactly, byte for byte, after the
///   canonicalizer. Targets are not secret, so this is plain equality, not the
///   constant-time comparison [`compare_secrets`] uses for secrets.
/// - Every input is checked against its byte limit before it is read.
/// - An empty caveat set allows nothing.
pub fn check(caveats: Caveats<'_>, request: &RequestFacts) -> Result<Allowed, Denial> {
    let target = canonicalize(request)?;
    if lists(caveats, &target)? {
        Ok(Allowed { _private: () })
    } else {
        Err(Denial::NotListed)
    }
}

/// The result of comparing two secrets.
///
/// A named enum rather than a bare `bool`, so a caller can't mix up which value means
/// "matched". This follows the README's "Design rules": bytes in, a small named enum out,
/// nothing else.
///
/// `#[non_exhaustive]`: a later version may add a variant (for example a
/// finer-grained "matched, but one side was empty" case). `#[non_exhaustive]` lets that
/// happen without it being a breaking change for existing callers, who already have to
/// handle an unknown case via a wildcard `_` arm.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
#[non_exhaustive]
pub enum Comparison {
    /// The two inputs held the same bytes.
    Equal,
    /// The two inputs did not hold the same bytes (including when their lengths
    /// differ).
    NotEqual,
}

/// The maximum length, in bytes, that [`compare_secrets`] accepts for either input.
///
/// 4096 bytes (4 KiB) is generous headroom above real secrets: API keys and bearer
/// tokens are almost always well under 256 bytes, and even a large bundled credential
/// (a JWT with several claims, a PEM-encoded key) rarely exceeds a few KiB. The limit
/// exists so every caller — including a wasm host or an Envoy filter with a fixed
/// memory and CPU budget — gets a fixed upper bound on the cost of one call, instead of
/// a caller being able to force an unbounded-length comparison. Raise it if a real
/// caller needs more room; a real secret should never actually hit this limit.
pub const MAX_INPUT_LEN: usize = 4096;

/// Errors [`compare_secrets`] can return.
///
/// `#[non_exhaustive]`: one named case today, and later versions may add more named
/// error cases. `#[non_exhaustive]` lets this crate add a new variant later
/// without that being a breaking change for existing callers, who already have to
/// handle an unknown case via a wildcard `_` arm.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
#[non_exhaustive]
pub enum GateError {
    /// `a`, `b`, or both were longer than [`MAX_INPUT_LEN`].
    InputTooLong,
}

/// Compares two secrets as raw bytes, in constant time.
///
/// This never case-folds or normalizes its inputs — it compares exactly the bytes
/// given, per the README's "Design rules". For any two inputs no longer than
/// [`MAX_INPUT_LEN`], comparison time does not depend on where the first differing
/// byte falls. As with any constant-time comparison, the *lengths* of `a` and `b` are
/// not kept secret: the underlying `subtle` comparison returns early when the lengths
/// differ, and the [`MAX_INPUT_LEN`] check below runs before it, comparing only
/// lengths. Both are fine because lengths are not secret here. If a caller's secret has
/// a variable length that itself must stay secret, hash it to a fixed length before
/// comparing.
///
/// Returns [`GateError::InputTooLong`] if either input is longer than
/// [`MAX_INPUT_LEN`], without allocating and without comparing any bytes.
pub fn compare_secrets(a: &[u8], b: &[u8]) -> Result<Comparison, GateError> {
    if a.len() > MAX_INPUT_LEN || b.len() > MAX_INPUT_LEN {
        return Err(GateError::InputTooLong);
    }
    if bool::from(a.ct_eq(b)) {
        Ok(Comparison::Equal)
    } else {
        Ok(Comparison::NotEqual)
    }
}

#[cfg(test)]
mod tests {
    extern crate std;

    use super::*;

    const EXPIRES: u64 = 4_102_444_800;
    const NOW: u64 = 1_798_761_600;

    fn get(path: &str) -> RequestFacts<'_> {
        RequestFacts {
            method: b"GET",
            scheme: b"https",
            authority: b"example.com",
            path: path.as_bytes(),
            mcp: None,
        }
    }

    fn test_key(seed: u8) -> token::SigningKey<'static> {
        token::SigningKey::from_seed(KeyId::new(b"test-only-gate").unwrap(), &[seed; 32]).unwrap()
    }

    /// The gate's key list: the public half of `test_key(1)`, under its id.
    fn trusted() -> TrustedKeys {
        let key = test_key(1);
        TrustedKeys::new(&[(key.id(), &key.public_key()[..])]).unwrap()
    }

    /// Seals through `token` directly: `seal` is not a dependency of `gate`, and this is
    /// the same learn and sign that `seal::learn` and `seal::seal_signed` call.
    fn sealed(paths: &[&str], run: &str) -> std::string::String {
        let observed: std::vec::Vec<Target> = paths
            .iter()
            .map(|path| observe(&get(path)).unwrap())
            .collect();
        let run = RunId::new(run.as_bytes()).unwrap();
        token::encode_signed(&test_key(1), EXPIRES, run, &token::learn(&observed)).unwrap()
    }

    /// Present, then check. Every caller does these two steps; this keeps the tests
    /// below reading as "does this token allow this request".
    fn check_token(token: &[u8], request: &RequestFacts) -> Result<Allowed, Denial> {
        check(present(token, &trusted(), NOW)?.caveats(), request)
    }

    #[test]
    fn observe_is_the_canonicalizer() {
        let target = observe(&get("/a?x=1")).unwrap();
        assert_eq!(target.as_http().map(HttpTarget::path), Some("/a"));
        assert_eq!(observe(&get("/a/../b")), Err(Denial::MalformedPath));
    }

    #[test]
    fn a_learned_request_is_allowed_and_nothing_else() {
        let token = sealed(&["/a"], "r-1");
        assert_eq!(
            check_token(token.as_bytes(), &get("/a?page=2")),
            Ok(Allowed { _private: () })
        );
        assert_eq!(
            check_token(token.as_bytes(), &get("/b")),
            Err(Denial::NotListed)
        );
    }

    #[test]
    fn an_empty_caveat_set_allows_nothing() {
        let token = sealed(&[], "r-1");
        assert_eq!(
            check_token(token.as_bytes(), &get("/")),
            Err(Denial::NotListed)
        );
    }

    #[test]
    fn a_bad_token_is_denied_before_any_request_is_read() {
        // Presenting happens first, so a token this build cannot read is refused
        // without the request ever being canonicalized. The request below is malformed
        // too, and the token's denial is the one that comes back.
        assert_eq!(check_token(b"", &get("/a/../b")), Err(Denial::EmptyToken));
    }

    #[test]
    fn a_bad_request_is_denied_before_the_caveats_are_read() {
        let token = sealed(&[], "r-1");
        let caveats = present(token.as_bytes(), &trusted(), NOW)
            .unwrap()
            .caveats();
        assert_eq!(check(caveats, &get("/a/../b")), Err(Denial::MalformedPath));
    }

    /// SIG-2. This test pinned a known gap until signing landed: a token written by hand,
    /// never sealed from an observation, allowed the target it listed. Now it is denied
    /// in every form a person without the signing key can write: as an unsigned `v1` or
    /// `v2` token, as a `v4` token with a made-up signature, and as a `v4` token signed
    /// by a key the gate does not list.
    #[test]
    fn a_hand_written_canonical_token_is_denied() {
        let delete_admin = RequestFacts {
            method: b"DELETE",
            path: b"/admin",
            ..get("/")
        };
        assert_eq!(
            check_token(b"v1;http DELETE https example.com /admin", &delete_admin),
            Err(Denial::UnsignedToken)
        );
        assert_eq!(
            check_token(
                b"v2;r-1;http DELETE https example.com /admin",
                &delete_admin
            ),
            Err(Denial::UnsignedToken)
        );
        let made_up = std::format!(
            "v4;test-only-gate;{EXPIRES};r-1;http DELETE https example.com /admin;{}",
            "A".repeat(4412)
        );
        assert_eq!(
            check_token(made_up.as_bytes(), &delete_admin),
            Err(Denial::BadSignature)
        );
        let observed = [observe(&delete_admin).unwrap()];
        let run = RunId::new(b"r-1").unwrap();
        let by_another_key =
            token::encode_signed(&test_key(2), EXPIRES, run, &token::learn(&observed)).unwrap();
        assert_eq!(
            check_token(by_another_key.as_bytes(), &delete_admin),
            Err(Denial::BadSignature)
        );
        // The same token, signed by the trusted key, is allowed: the signature is the
        // whole difference.
        let by_the_trusted_key =
            token::encode_signed(&test_key(1), EXPIRES, run, &token::learn(&observed)).unwrap();
        assert!(check_token(by_the_trusted_key.as_bytes(), &delete_admin).is_ok());
    }

    #[test]
    fn a_bad_token_is_denied_for_a_good_request() {
        assert_eq!(check_token(b"", &get("/")), Err(Denial::EmptyToken));
        assert_eq!(check_token(b"v9", &get("/")), Err(Denial::UnknownVersion));
        assert_eq!(check_token(b"v1", &get("/")), Err(Denial::UnsignedToken));
        assert_eq!(
            check_token(b"v2;r-1", &get("/")),
            Err(Denial::UnsignedToken)
        );
        assert_eq!(
            check_token(b"v3;test-only-gate;0;r-1", &get("/")),
            Err(Denial::RetiredVersion)
        );
        assert_eq!(check_token(b"v4", &get("/")), Err(Denial::MalformedKeyId));
        assert_eq!(
            check_token(b"v4;test-only-other;", &get("/")),
            Err(Denial::UnknownKey)
        );
        assert_eq!(
            check_token(b"v4;test-only-gate;0;r-1", &get("/")),
            Err(Denial::MalformedSignature)
        );
        let token = sealed(&["/"], "r-1");
        let expired = present(token.as_bytes(), &trusted(), EXPIRES + 1);
        assert_eq!(expired.map(|_| ()), Err(Denial::Expired));
    }

    /// The whole point of the split, stated as a test `gate` itself can make: the run id
    /// is read by the caller, the caveats go to `check`, and every id gives the
    /// same verdict for the same request.
    #[test]
    fn the_run_is_read_beside_the_check_and_never_inside_it() {
        for id in ["r-1", "r-2", "R-1"] {
            let token = sealed(&["/a"], id);
            let presented = present(token.as_bytes(), &trusted(), NOW).unwrap();
            assert_eq!(presented.run().as_str(), id);
            assert!(check(presented.caveats(), &get("/a")).is_ok(), "{id}");
            assert_eq!(
                check(presented.caveats(), &get("/b")),
                Err(Denial::NotListed),
                "{id}"
            );
        }
    }

    #[test]
    fn equal_bytes_are_equal() {
        assert_eq!(
            compare_secrets(b"same-secret", b"same-secret"),
            Ok(Comparison::Equal)
        );
    }

    #[test]
    fn unequal_bytes_are_not_equal() {
        assert_eq!(
            compare_secrets(b"secret-one", b"secret-two"),
            Ok(Comparison::NotEqual)
        );
    }

    #[test]
    fn different_lengths_are_not_equal() {
        assert_eq!(
            compare_secrets(b"short", b"much-longer-secret"),
            Ok(Comparison::NotEqual)
        );
    }

    #[test]
    fn both_empty_are_equal() {
        assert_eq!(compare_secrets(b"", b""), Ok(Comparison::Equal));
    }

    #[test]
    fn one_empty_is_not_equal() {
        assert_eq!(compare_secrets(b"", b"x"), Ok(Comparison::NotEqual));
    }

    #[test]
    fn a_over_the_limit_is_rejected() {
        let a = [0x61u8; MAX_INPUT_LEN + 1];
        assert_eq!(compare_secrets(&a, b"short"), Err(GateError::InputTooLong));
    }

    #[test]
    fn b_over_the_limit_is_rejected() {
        let b = [0x61u8; MAX_INPUT_LEN + 1];
        assert_eq!(compare_secrets(b"short", &b), Err(GateError::InputTooLong));
    }

    #[test]
    fn both_exactly_at_the_limit_still_compares() {
        let a = [0x61u8; MAX_INPUT_LEN];
        let b = [0x61u8; MAX_INPUT_LEN];
        assert_eq!(compare_secrets(&a, &b), Ok(Comparison::Equal));
    }

    #[test]
    fn both_exactly_at_the_limit_and_unequal_still_compares() {
        let a = [0x61u8; MAX_INPUT_LEN];
        let mut b = [0x61u8; MAX_INPUT_LEN];
        b[MAX_INPUT_LEN - 1] = 0x62;
        assert_eq!(compare_secrets(&a, &b), Ok(Comparison::NotEqual));
    }
}
