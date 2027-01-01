//! A fixed-seed random-input loop with no dependencies: random bytes as the token and as
//! the four HTTP request fields, fed to `gate::check`. It does not set the two MCP values.
//!
//! It asserts that `check` never panics and always returns `Allowed` or a named
//! `Denial`, that random tokens never allow anything, and that a signed token with any
//! edit never allows anything either (SIG-1). A fixed seed keeps every run the same, so
//! a failure reproduces. This is a cheap stand-in for `cargo fuzz` (which
//! needs a nightly toolchain and a C toolchain) until one is wired in.

// A test binary: panicking is how a test fails. clippy.toml already exempts `#[test]`
// functions from the panic lints; this extends that to the helpers they call.
#![allow(
    clippy::panic,
    clippy::indexing_slicing,
    clippy::unwrap_used,
    clippy::expect_used,
    clippy::arithmetic_side_effects
)]

use gate::{check, observe, present, Allowed, Denial, RequestFacts, RunId, Target, TrustedKeys};

/// The latest-valid time the tokens are sealed with, and the time they are presented at.
const EXPIRES: u64 = 4_102_444_800;
const NOW: u64 = 1_798_761_600;

/// The test key. Its id starts with `test-only-`, so a token signed with it is
/// recognizable wherever it turns up.
fn test_key() -> seal::SigningKey<'static> {
    seal::SigningKey::from_seed(seal::KeyId::new(b"test-only-fuzz").unwrap(), &[6u8; 32]).unwrap()
}

/// xorshift64 (Marsaglia, 2003): tiny, deterministic, good enough to pick test bytes.
struct Rng(u64);

impl Rng {
    fn next(&mut self) -> u64 {
        let mut x = self.0;
        x ^= x << 13;
        x ^= x >> 7;
        x ^= x << 17;
        self.0 = x;
        x
    }

    fn below(&mut self, n: usize) -> usize {
        (self.next() % n as u64) as usize
    }

    fn pick<'a, T>(&mut self, items: &'a [T]) -> &'a T {
        &items[self.below(items.len())]
    }
}

/// The characters a signature is written in.
const BASE64URL: &[u8] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_";

/// Bytes that matter to the canonicalizer or the token format, so random input hits
/// the interesting branches far more often than uniform bytes would.
const INTERESTING: &[u8] = b"%/.;: ?#@[]\\vV1GETgethps0123456789aAcCfFxXzZ-_~!\t\x00\x7f\x80\xff";

fn random_bytes(rng: &mut Rng, limit: usize) -> Vec<u8> {
    // Mostly short, sometimes right around the limit.
    let len = match rng.below(10) {
        0 => limit + rng.below(3),
        1 => limit.saturating_sub(rng.below(3)),
        _ => rng.below(24),
    };
    (0..len)
        .map(|_| {
            if rng.below(4) == 0 {
                rng.next() as u8
            } else {
                *rng.pick(INTERESTING)
            }
        })
        .collect()
}

/// A plausible request, so sealed tokens and checks overlap often enough to allow.
fn plausible(rng: &mut Rng) -> [Vec<u8>; 4] {
    [
        rng.pick(&["GET", "POST", "get"]).as_bytes().to_vec(),
        rng.pick(&["https", "http", "HTTPS"]).as_bytes().to_vec(),
        rng.pick(&[
            "example.com",
            "Example.com",
            "example.com:443",
            "example.com:80",
            "example.com:0443",
            "example.com:",
            "[::1]:8080",
            "[0::1]",
            "a.b",
            "127.0.0.1",
            "127.1",
            "0x7f.0.0.1",
            "2130706433",
            "user@example.com",
        ])
        .as_bytes()
        .to_vec(),
        rng.pick(&[
            "/",
            "/a",
            "/a/",
            "/caf%c3%a9",
            "/caf%C3%A9",
            "/a?x",
            "/a/../b",
            "/a/%2e%2e/b",
            "/a/%2E./b",
            "/a%2Fb",
            "/a%2fb",
            "/a%5Cb",
            "/a\\b",
            "/a//b",
            "/%41",
            "/a%25",
            "/a#b",
        ])
        .as_bytes()
        .to_vec(),
    ]
}

/// The raw request facts of four generated fields.
fn facts(fields: &[Vec<u8>; 4]) -> RequestFacts<'_> {
    RequestFacts {
        method: &fields[0],
        scheme: &fields[1],
        authority: &fields[2],
        path: &fields[3],
        mcp: None,
    }
}

/// Present with the test key at [`NOW`], then check. A token this build cannot read is
/// refused at the first step, and a caller gets one named answer either way.
fn check_token(
    keys: &TrustedKeys,
    token: &[u8],
    request: &RequestFacts,
) -> Result<Allowed, Denial> {
    check(present(token, keys, NOW)?.caveats(), request)
}

/// Seals with the test key, for one of two runs, so the run id varies too.
fn seal_for_some_run(rng: &mut Rng, set: &seal::CaveatSet) -> String {
    let run = if rng.below(2) == 0 {
        "r-fuzz-1"
    } else {
        "r-fuzz-2"
    };
    seal::seal_signed(
        &test_key(),
        EXPIRES,
        RunId::new(run.as_bytes()).unwrap(),
        set,
    )
    .unwrap()
}

/// A deliberately dumb, independent re-parser of a signed token: the oracle for the
/// real-token branch.
///
/// It knows nothing about `format.rs` and calls none of it. It splits the token on
/// `;`, drops the four fields in front (the version, the key id, the expiry and the run
/// id) and the signature at the end, splits each caveat on a space, and takes the four
/// fields after the kind tag as literal bytes. A request is "spelled out" by the token when
/// its raw method, scheme and authority are byte for byte some caveat's, and its raw
/// path up to the first `?` is that caveat's path.
///
/// The `?` is the only thing this re-parser knows beyond splitting: dropping the query
/// is the canonicalizer's one documented merge (see `docs/canonicalizer.md`). Every other rule
/// denies rather than rewrites, so an allowed request's raw bytes and the caveat it
/// matched must otherwise be identical. Being written here, by hand, from the token
/// grammar in `format.rs` rather than from the encoder matters: a bug shared by
/// the encoder and the decoder cannot hide from it.
fn spelled_out(token: &[u8], request: &[Vec<u8>; 4]) -> bool {
    let path = request[3]
        .split(|&byte| byte == b'?')
        .next()
        .unwrap_or_default();
    let fields: Vec<&[u8]> = token.split(|&byte| byte == b';').collect();
    let Some((_signature, front_and_caveats)) = fields.split_last() else {
        return false;
    };
    front_and_caveats.iter().skip(4).any(|caveat| {
        let fields: Vec<&[u8]> = caveat.split(|&byte| byte == b' ').collect();
        matches!(
            fields.as_slice(),
            [_kind, method, scheme, authority, listed_path]
                if *method == request[0].as_slice()
                    && *scheme == request[1].as_slice()
                    && *authority == request[2].as_slice()
                    && *listed_path == path
        )
    })
}

fn is_named(denial: Denial) -> bool {
    matches!(
        denial,
        Denial::EmptyToken
            | Denial::TokenTooLong
            | Denial::UnknownVersion
            | Denial::UnsignedToken
            | Denial::RetiredVersion
            | Denial::MalformedKeyId
            | Denial::UnknownKey
            | Denial::MalformedSignature
            | Denial::BadSignature
            | Denial::Expired
            | Denial::MalformedRunId
            | Denial::MalformedToken
            | Denial::UnknownCaveatKind
            | Denial::RequestTooLong
            | Denial::MalformedMethod
            | Denial::UnsupportedScheme
            | Denial::MalformedHost
            | Denial::MalformedPort
            | Denial::MalformedPath
            | Denial::NotListed
    )
}

#[test]
fn random_input_never_panics_and_always_gets_a_named_answer() {
    let mut rng = Rng(0x5eed_1234_abcd_0001);
    let key = test_key();
    let keys = TrustedKeys::new(&[(key.id(), &key.public_key()[..])]).unwrap();
    let mut allow_hits = 0u32;
    let mut mutated = 0u32;
    let mut reached_signature = 0u32;
    for round in 0..20_000 {
        let request: [Vec<u8>; 4] = if rng.below(2) == 0 {
            plausible(&mut rng)
        } else {
            [
                random_bytes(&mut rng, gate::MAX_METHOD_BYTES),
                random_bytes(&mut rng, gate::MAX_SCHEME_BYTES),
                random_bytes(&mut rng, gate::MAX_AUTHORITY_BYTES),
                random_bytes(&mut rng, gate::MAX_PATH_BYTES),
            ]
        };
        match rng.below(3) {
            // Random bytes as the token: never allowed.
            0 => {
                let mut token = random_bytes(&mut rng, gate::MAX_TOKEN_BYTES);
                // Give it a version, sometimes the trusted key's id and the fields after it,
                // and sometimes a made-up signature at the end, so each step of presenting
                // up to the signature check gets fuzzed. The steps after it need a good
                // signature, which nothing here has. None of it may allow anything.
                let prefixes: [&[u8]; 9] = [
                    b"v1;",
                    b"v1;http ",
                    b"v2;r-1;http ",
                    b"v3;",
                    b"v4;",
                    b"v4;test-only-fuzz;",
                    b"v4;test-only-fuzz;4102444800;r-1;http ",
                    b"v4;test-only-fuzz;4102444800;r-1;http GET https example.com /;",
                    b"",
                ];
                let prefix = *rng.pick(&prefixes);
                drop(token.splice(0..0, prefix.iter().copied()));
                if rng.below(2) == 0 {
                    // ';' and 4,412 base64url characters: the shape of a v4 signature.
                    token.push(b';');
                    token.extend((0..4412).map(|_| *rng.pick(BASE64URL)));
                }
                match check_token(&keys, &token, &facts(&request)) {
                    Ok(_) => panic!("round {round}: random token {token:?} allowed a request"),
                    Err(denial) => {
                        assert!(is_named(denial), "round {round}: {denial:?}");
                        if denial == Denial::BadSignature {
                            reached_signature += 1;
                        }
                    }
                }
            }
            // A real sealed token: allowed exactly when the request was observed.
            //
            // `listed` below is computed by running the request through `observe` --
            // the same canonicalizer `check` uses. So this branch is a round-trip
            // self-consistency check, not an oracle: a canonicalizer that reads one
            // rule wrongly reads it wrongly on both sides and this branch still
            // passes. The independent oracle lives in the mutated-token branch below,
            // and in the hand-labelled rows of `exhaustive.rs`.
            1 => {
                // Keep each draw that produced an observation, so the checked request
                // can reuse one and actually get allowed, not just checked against
                // targets it almost never matches.
                let mut observed_draws: Vec<[Vec<u8>; 4]> = Vec::new();
                let observed: Vec<Target> = (0..rng.below(4))
                    .filter_map(|_| {
                        let fields = plausible(&mut rng);
                        let target = observe(&facts(&fields)).ok();
                        if target.is_some() {
                            observed_draws.push(fields);
                        }
                        target
                    })
                    .collect();
                // About half the time, check the exact bytes of an observed draw, so
                // `Ok(Allowed)` happens often enough to be a real assertion instead of
                // almost never firing.
                let request = if !observed_draws.is_empty() && rng.below(2) == 0 {
                    rng.pick(&observed_draws).clone()
                } else {
                    request
                };
                let token = seal_for_some_run(&mut rng, &seal::learn(&observed));
                let listed = observe(&facts(&request)).is_ok_and(|t| observed.contains(&t));
                match check_token(&keys, token.as_bytes(), &facts(&request)) {
                    Ok(_) => {
                        allow_hits += 1;
                        assert!(listed, "round {round}: allowed an unobserved request");
                        assert!(
                            spelled_out(token.as_bytes(), &request),
                            "round {round}: token {token:?} allowed a request it does not \
                             spell out: {request:?}"
                        );
                    }
                    Err(denial) => {
                        assert!(is_named(denial), "round {round}: {denial:?}");
                        assert!(
                            !listed,
                            "round {round}: denied an observed request: {denial:?}"
                        );
                    }
                }
            }
            // A real sealed token with a few random edits: never panics, and never
            // allows anything at all (SIG-1), not even a request it was sealed for.
            _ => {
                // Keep each draw that produced an observation, as branch 1 does, so the
                // checked request is often one the unedited token would allow.
                let mut observed_draws: Vec<[Vec<u8>; 4]> = Vec::new();
                let observed: Vec<Target> = (0..1 + rng.below(3))
                    .filter_map(|_| {
                        let fields = plausible(&mut rng);
                        let target = observe(&facts(&fields)).ok();
                        if target.is_some() {
                            observed_draws.push(fields);
                        }
                        target
                    })
                    .collect();
                let sealed = seal_for_some_run(&mut rng, &seal::learn(&observed)).into_bytes();
                let mut token = sealed.clone();
                for _ in 0..1 + rng.below(3) {
                    let at = rng.below(token.len() + 1);
                    match rng.below(3) {
                        0 if at < token.len() => token[at] = *rng.pick(INTERESTING),
                        1 if at < token.len() => {
                            token.remove(at);
                        }
                        _ => token.insert(at, *rng.pick(INTERESTING)),
                    }
                }
                let request = if !observed_draws.is_empty() && rng.below(2) == 0 {
                    rng.pick(&observed_draws).clone()
                } else {
                    request
                };
                // A replacement can pick the byte that was already there, or an insert
                // can undo a removal: that is the sealed token again, not an edit.
                if token == sealed {
                    continue;
                }
                mutated += 1;
                match check_token(&keys, &token, &facts(&request)) {
                    Err(denial) => assert!(is_named(denial), "round {round}: {denial:?}"),
                    Ok(_) => panic!("round {round}: edited token {token:?} allowed {request:?}"),
                }
            }
        }
    }
    println!("real sealed token: {allow_hits} allow hits; edited tokens: {mutated}");
    // The real-token branch's `Ok` arm is where the independent re-parser runs, so it
    // must run often for that oracle to mean anything.
    assert!(
        allow_hits > 100,
        "the real-token branch must reach Ok(Allowed) often, not almost never"
    );
    assert!(
        reached_signature > 100,
        "the random-token branch must reach the signature check: {reached_signature}"
    );
    assert!(
        mutated > 1_000,
        "the edited-token branch must check many edited tokens"
    );
}
