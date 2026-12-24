//! Times the two steps a gate takes for each request: `present`, which checks the token's
//! signature and expiry, and `check`, which compares one request with the token's list.
//!
//! ```sh
//! cargo run --release --locked --example bench_check
//! cargo run --release --locked --example bench_check -- --limit 20
//! ```
//!
//! Each step is timed on a list of one call and on the longest list of this shape that fits in a
//! token. `check` reads the whole list on every request, whether or not it allows the call.
//!
//! The run fails when a median is over the limit times its baseline. The baselines were measured
//! on one machine, so on a slower one pass a higher `--limit`, or compare two commits. A plain
//! timing loop has no control for other load. It can show a large slowdown, not a small one.

use std::hint::black_box;
use std::time::Instant;

use gate::{check, observe, present, RequestFacts, RunId, Target, TrustedKeys};
use seal::{learn, seal_signed, CaveatSet, KeyId, SigningKey};

/// 32 bytes anyone can read, so a token signed with them proves nothing outside this example.
const SEED: &[u8; 32] = b"test-only seed for bench_check!!";
const KEY_ID: &[u8] = b"test-only-bench";
const EXPIRES: u64 = 4_102_444_800;
const NOW: u64 = 1_798_761_600;

/// Batches per row. The median batch is the row's result.
const BATCHES: usize = 101;
/// The least time one batch should take, so reading the clock is a small part of it.
const BATCH_NANOS: u128 = 1_000_000;

/// A median may be this many times its baseline before the run fails.
const DEFAULT_LIMIT: f64 = 5.0;

/// Each row's median in nanoseconds, rounded, on an AMD Ryzen 7 7800X3D
/// under Windows 11, built with Rust 1.100.0.
const BASELINES: [(&str, f64); 6] = [
    ("present, short list", 60_000.0),
    ("check allowed, short list", 1_200.0),
    ("check denied, short list", 1_200.0),
    ("present, full list", 78_000.0),
    ("check allowed, full list", 170_000.0),
    ("check denied, full list", 170_000.0),
];

type Failure = Box<dyn std::error::Error>;

fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let code = match parse_limit(&args).and_then(|limit| run(limit).map_err(|e| e.to_string())) {
        Ok(true) => 0,
        Ok(false) => 1,
        Err(message) => {
            eprintln!("bench_check: {message}");
            2
        }
    };
    std::process::exit(code);
}

/// The limit from the arguments: none, or `--limit` and a number above zero.
fn parse_limit(args: &[String]) -> Result<f64, String> {
    match args {
        [] => Ok(DEFAULT_LIMIT),
        [flag, value] if flag == "--limit" => value
            .parse::<f64>()
            .ok()
            .filter(|limit| limit.is_finite() && *limit > 0.0)
            .ok_or_else(|| format!("--limit needs a number above zero, not {value:?}")),
        _ => Err("usage: bench_check [--limit TIMES]".to_string()),
    }
}

/// Times every row and prints it. True when every row is within the limit.
fn run(limit: f64) -> Result<bool, Failure> {
    if cfg!(debug_assertions) {
        return Err("run it with --release, since a debug build is far slower".into());
    }
    let key = signing_key()?;
    let trusted = trusted(&key)?;
    let (full, count) = longest_token(&key)?;
    let short = token(&key, 1)?;
    println!(
        "lists: 1 call ({} bytes) and {count} calls ({} bytes)",
        short.len(),
        full.len()
    );

    let mut medians = Vec::new();
    for (text, last) in [(&short, 0), (&full, count.saturating_sub(1))] {
        let bytes = text.as_bytes();
        let listed = path(last);
        let unlisted = path(count);
        let presented = present(bytes, &trusted, NOW).map_err(debug)?;
        // Prove each row times what its name says, before timing it.
        check(presented.caveats(), &request(&listed)).map_err(debug)?;
        if check(presented.caveats(), &request(&unlisted)).is_ok() {
            return Err("the unlisted request was allowed".into());
        }
        medians.push(time(|| {
            present(black_box(bytes), &trusted, black_box(NOW)).is_ok()
        }));
        for wanted in [&listed, &unlisted] {
            let facts = request(wanted);
            medians.push(time(|| {
                check(black_box(presented.caveats()), black_box(&facts)).is_ok()
            }));
        }
    }

    let mut within = true;
    for ((name, baseline), median) in BASELINES.iter().zip(medians) {
        let ok = is_within(median, *baseline, limit);
        within &= ok;
        println!(
            "{name:<26} {median:>9.0} ns   baseline {baseline:>7.0} ns   {:.2}x   {}",
            median / baseline,
            if ok { "ok" } else { "TOO SLOW" }
        );
    }
    println!("limit: {limit} times the baseline");
    Ok(within)
}

fn is_within(median: f64, baseline: f64, limit: f64) -> bool {
    median <= baseline * limit
}

/// The median time of one call, in nanoseconds, over [`BATCHES`] batches.
fn time<T>(mut step: impl FnMut() -> T) -> f64 {
    let mut batch = |calls: u32| {
        let start = Instant::now();
        for _ in 0..calls {
            black_box(step());
        }
        start.elapsed().as_nanos()
    };
    let mut calls: u32 = 1;
    while batch(calls) < BATCH_NANOS && calls < u32::MAX / 2 {
        calls = calls.saturating_mul(2);
    }
    let per_call = (0..BATCHES).map(|_| batch(calls) as f64 / f64::from(calls));
    median(per_call.collect())
}

/// The middle value, or the upper of the two middle ones. NaN when there is none, which no limit
/// accepts.
fn median(mut values: Vec<f64>) -> f64 {
    values.sort_by(f64::total_cmp);
    values.get(values.len() / 2).copied().unwrap_or(f64::NAN)
}

fn debug(error: impl std::fmt::Debug) -> Failure {
    format!("{error:?}").into()
}

fn signing_key() -> Result<SigningKey<'static>, Failure> {
    SigningKey::from_seed(KeyId::new(KEY_ID).map_err(debug)?, SEED).map_err(debug)
}

fn trusted(key: &SigningKey<'_>) -> Result<TrustedKeys, Failure> {
    TrustedKeys::new(&[(key.id(), &key.public_key()[..])]).map_err(debug)
}

/// Each call's path. A fixed width keeps the list in number order.
fn path(number: usize) -> String {
    format!("/orders/{number:04}")
}

fn request(path: &str) -> RequestFacts<'_> {
    RequestFacts {
        method: b"GET",
        scheme: b"https",
        authority: b"example.com",
        path: path.as_bytes(),
        mcp: None,
    }
}

fn calls(count: usize) -> Result<CaveatSet, Failure> {
    let targets: Result<Vec<Target>, _> = (0..count)
        .map(|number| observe(&request(&path(number))))
        .collect();
    Ok(learn(&targets.map_err(debug)?))
}

fn token(key: &SigningKey<'_>, count: usize) -> Result<String, Failure> {
    let run = RunId::new(b"bench").map_err(debug)?;
    seal_signed(key, EXPIRES, run, &calls(count)?).map_err(debug)
}

/// The longest token of this shape that seals, and how many calls it lists.
fn longest_token(key: &SigningKey<'_>) -> Result<(String, usize), Failure> {
    let mut longest = (token(key, 1)?, 1_usize);
    while let Ok(text) = token(key, longest.1.saturating_add(1)) {
        longest = (text, longest.1.saturating_add(1));
    }
    Ok(longest)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn words(args: &[&str]) -> Vec<String> {
        args.iter().map(ToString::to_string).collect()
    }

    #[test]
    fn the_limit_is_five_unless_given() {
        assert_eq!(parse_limit(&[]), Ok(5.0));
        assert_eq!(parse_limit(&words(&["--limit", "0.5"])), Ok(0.5));
    }

    #[test]
    fn a_bad_limit_is_refused() {
        for bad in ["0", "-1", "NaN", "inf", "fast"] {
            assert!(parse_limit(&words(&["--limit", bad])).is_err(), "{bad}");
        }
        assert!(parse_limit(&words(&["--limit"])).is_err());
        assert!(parse_limit(&words(&["--limits", "2"])).is_err());
    }

    #[test]
    fn a_median_at_the_limit_passes_and_one_over_it_fails() {
        assert!(is_within(50.0, 10.0, 5.0));
        assert!(!is_within(50.1, 10.0, 5.0));
        assert!(!is_within(median(Vec::new()), 10.0, 5.0));
    }

    #[test]
    fn the_median_ignores_one_slow_batch() {
        assert_eq!(median(vec![3.0, 900.0, 1.0, 2.0, 4.0]), 3.0);
    }

    #[test]
    fn the_longest_token_is_one_call_short_of_too_long() {
        let key = signing_key().unwrap();
        let (text, count) = longest_token(&key).unwrap();
        assert!(count > 1 && text.len() <= seal::MAX_TOKEN_BYTES);
        assert!(token(&key, count + 1).is_err());
    }

    #[test]
    fn the_last_call_is_allowed_and_the_next_is_not() {
        let key = signing_key().unwrap();
        let (text, count) = longest_token(&key).unwrap();
        let trusted = trusted(&key).unwrap();
        let presented = present(text.as_bytes(), &trusted, NOW).unwrap();
        assert!(check(presented.caveats(), &request(&path(count - 1))).is_ok());
        assert_eq!(
            check(presented.caveats(), &request(&path(count))),
            Err(gate::Denial::NotListed)
        );
    }
}
