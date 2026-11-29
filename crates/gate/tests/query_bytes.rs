//! The query is dropped from a target, but its bytes are read first: a raw CR or LF
//! there must not reach a host that forwards the request target.

// A test binary: panicking is how a test fails. clippy.toml already exempts `#[test]`
// functions from the panic lints; this extends that to the helpers they call.
#![allow(
    clippy::panic,
    clippy::indexing_slicing,
    clippy::unwrap_used,
    clippy::expect_used,
    clippy::arithmetic_side_effects
)]

use gate::{check, observe, present, Denial, RequestFacts};

/// The latest-valid time these tests seal with (2100-01-01), and the time they present
/// at (2027-01-01).
const EXPIRES: u64 = 4_102_444_800;
const NOW: u64 = 1_798_761_600;

/// The test key. Its id starts with `test-only-`, so a token signed with it is
/// recognizable wherever it turns up.
fn test_key() -> seal::SigningKey<'static> {
    seal::SigningKey::from_seed(seal::KeyId::new(b"test-only-tests").unwrap(), &[5u8; 32]).unwrap()
}

/// The gate's side: the test key's public half, under its id.
fn trusted() -> gate::TrustedKeys {
    let key = test_key();
    gate::TrustedKeys::new(&[(key.id(), &key.public_key()[..])]).unwrap()
}

/// Seals a caveat set with the test key, for a fixed run.
fn seal(set: &seal::CaveatSet) -> Result<String, seal::SealError> {
    seal::seal_signed(
        &test_key(),
        EXPIRES,
        seal::RunId::new(b"r-tests").unwrap(),
        set,
    )
}

fn check_path(path: &[u8]) -> Result<(), Denial> {
    let orders = observe(&RequestFacts {
        method: b"GET",
        scheme: b"https",
        authority: b"example.com",
        path: b"/orders",
        mcp: None,
    })
    .unwrap();
    let token = seal(&seal::learn(&[orders])).unwrap();
    let caveats = present(token.as_bytes(), &trusted(), NOW)
        .unwrap()
        .caveats();
    let request = RequestFacts {
        method: b"GET",
        scheme: b"https",
        authority: b"example.com",
        path,
        mcp: None,
    };
    check(caveats, &request).map(|_| ())
}

#[test]
fn a_query_byte_outside_printable_ascii_is_denied_through_check() {
    for byte in 0u8..=255 {
        let expected = if matches!(byte, 0x21..=0x7E) && byte != b'#' {
            Ok(())
        } else {
            Err(Denial::MalformedPath)
        };
        let paths = [
            [b"/orders?".as_slice(), &[byte]].concat(),
            [b"/orders?".as_slice(), &[byte], b"x"].concat(),
            [b"/orders?a=".as_slice(), &[byte], b"b"].concat(),
        ];
        for path in paths {
            assert_eq!(check_path(&path), expected, "{path:?}");
        }
    }
}

#[test]
fn a_crlf_in_the_query_cannot_carry_a_header() {
    assert_eq!(
        check_path(b"/orders?\r\nX-Injected: 1"),
        Err(Denial::MalformedPath)
    );
}

#[test]
fn a_valid_query_stays_allowed() {
    for path in [
        b"/orders?".as_slice(),
        b"/orders?page=2&sort=asc",
        b"/orders?a=%0D%0A",
        b"/orders?x=/../;%zz?y",
    ] {
        assert_eq!(check_path(path), Ok(()), "{path:?}");
    }
}
