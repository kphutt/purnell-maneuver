//! A small command-line walkthrough of purnell-maneuver's observe -> learn -> seal -> check
//! flow, for trying it by hand.
//!
//! ```sh
//! cargo run --example try -- observe GET https example.com /orders
//! cargo run --example try -- seal GET https example.com /orders
//! cargo run --example try -- check <token> GET https example.com /orders
//! ```
//!
//! A request is four raw fields, one per [`gate::RequestFacts`] field, given as four
//! separate arguments -- never a URL string this CLI would have to split or tidy:
//!
//!     METHOD SCHEME AUTHORITY PATH
//!
//! for example `GET https example.com /orders?x=1`. Every byte is passed to
//! `gate::observe` exactly as typed: nothing here lowercases, decodes or otherwise
//! tidies it. That is the canonicalizer's job (see `docs/canonicalizer.md`),
//! not this CLI's.
//!
//! This CLI seals only what the canonicalizer accepted, and has no way to type a caveat and
//! have it sealed. The request itself is whatever you pass, and `check` takes any token
//! string, including one typed by hand, which it denies: only a token signed by the demo
//! key is accepted.
//!
//! **The demo key is for trying this out only.** The library has no randomness, so this
//! CLI signs with a fixed seed written below, and anyone who reads this file can sign
//! with it. Its id, `test-only-try`, says so in every token. A real deployment makes its
//! own seed, keeps it on the sealing side, and gives each gate only the public half
//! ([`seal::SigningKey::public_key`]), listed in a [`gate::TrustedKeys`]. `check` here
//! plays that gate, trusting the demo key's public half alone.
//!
//! Pass `--explain` (anywhere in the arguments) to narrate each step instead of just
//! the final answer. The core crates print nothing themselves -- they only ever return
//! structured results -- so every word of the narration below is built by this CLI from
//! those results.

use gate::{check, observe, present, Denial, Presented, RequestFacts, RunId, Target, TrustedKeys};

/// The demo key's seed: 32 bytes anyone can read, so a token signed with it proves only
/// that it came from this example.
const DEMO_SEED: &[u8; 32] = b"test-only seed for the try demo!";

/// The demo key's id. It starts with `test-only-`, so a token signed with it is
/// recognizable wherever it turns up.
const DEMO_KEY_ID: &[u8] = b"test-only-try";

/// The run `seal` names when `--run` is not given. Every token names a run.
const DEFAULT_RUN: &str = "try";

/// The latest-valid time `seal` writes when `--expires` is not given:
/// 2100-01-01T00:00:00Z, so the tokens in `docs/gate-library.md` keep working.
const DEFAULT_EXPIRES: u64 = 4_102_444_800;

const USAGE: &str = "\
try -- a small observe -> learn -> seal -> check walkthrough

USAGE:
    cargo run --example try -- observe [--explain] METHOD SCHEME AUTHORITY PATH
    cargo run --example try -- seal [--explain] [--run ID] [--expires SECONDS] (METHOD SCHEME AUTHORITY PATH)...
    cargo run --example try -- check [--explain] [--now SECONDS] TOKEN METHOD SCHEME AUTHORITY PATH

A request is four raw fields, one per RequestFacts field -- never a URL string:

    METHOD SCHEME AUTHORITY PATH

for example: GET https example.com /orders?x=1

    observe   prints the request's canonical target, or the denial that rejects it.
    seal      observes each given request, learns a caveat set, signs it into a
              token with the demo key, and prints the token plus the caveats that were
              learned (for review before you trust it).
    check     prints \"Allowed\" if TOKEN is signed by the demo key, has not expired,
              and allows the request, or the denial that rejects it.

The demo key's seed is written in this example's source, so its tokens prove nothing
outside it. Its id, test-only-try, says so in every token.

--run ID names the run the token is sealed for (default: try). The id is an opaque
label the caller supplies. `check --explain` prints the id it read but never uses it --
the id is not among the bytes `gate::check` is handed at all.

--expires SECONDS sets the token's latest-valid time, in whole seconds of Unix time
(default: 4102444800, which is 2100-01-01). --now SECONDS sets the time `check`
presents the token at (default: this machine's clock). The library itself reads no
clock: this CLI passes the time in.

--explain prints each step instead of just the final answer: the raw request facts
as given, the canonical target (or which rule denied it and why), and for `seal` the
full learned caveat set before it is sealed. For `check`, it follows the order the
library checks in: whether the token was accepted (its signature, key and expiry),
then whether the request canonicalized, then the final verdict -- but it never prints
a checked token's caveats, because the library never lets them leave it; use `seal --explain` to review a
caveat set before you trust it, not `check --explain` on someone else's token.

Exit code 0 means Allowed or success; any other code means a denial or a usage error.\
";

/// Exit code for a denial (the request or token was well formed but refused).
const EXIT_DENIED: i32 = 1;
/// Exit code for a usage error (bad arguments), distinct from a denial.
const EXIT_USAGE: i32 = 2;

fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let (output, code) = run(&args);
    if code == EXIT_USAGE {
        eprintln!("{output}");
    } else {
        println!("{output}");
    }
    std::process::exit(code);
}

/// The CLI's core logic: arguments in, output text and an exit code out. Kept separate
/// from `main` so it can be unit tested without touching the process's real args, exit
/// code or stdio.
fn run(args: &[String]) -> (String, i32) {
    let explain = args.iter().any(|arg| arg == "--explain");
    let filtered: Vec<String> = args
        .iter()
        .filter(|arg| arg.as_str() != "--explain")
        .cloned()
        .collect();
    let args = &filtered[..];

    let (options, args) = match take_options(args) {
        Ok(split) => split,
        Err(message) => {
            return (
                format!(
                    "{message}

{USAGE}"
                ),
                EXIT_USAGE,
            )
        }
    };
    let args = &args[..];

    let subcommand = args.first().map(String::as_str);
    for (given, name, applies_to) in [
        (options.run.is_some(), "--run", "seal"),
        (options.expires.is_some(), "--expires", "seal"),
        (options.now.is_some(), "--now", "check"),
    ] {
        if given && subcommand != Some(applies_to) {
            return (
                format!(
                    "{name} only applies to `{applies_to}`

{USAGE}"
                ),
                EXIT_USAGE,
            );
        }
    }

    match subcommand {
        Some("observe") => run_observe(args.get(1..).unwrap_or(&[]), explain),
        Some("seal") => run_seal(args.get(1..).unwrap_or(&[]), explain, &options),
        Some("check") => run_check(args.get(1..).unwrap_or(&[]), explain, &options),
        Some("-h") | Some("--help") | Some("help") => (USAGE.to_string(), 0),
        Some(other) => (
            format!("unknown subcommand '{other}'\n\n{USAGE}"),
            EXIT_USAGE,
        ),
        None => (USAGE.to_string(), EXIT_USAGE),
    }
}

/// The options that take a value: `--run ID` and `--expires SECONDS` for `seal`, and
/// `--now SECONDS` for `check`.
#[derive(Default)]
struct Options {
    run: Option<String>,
    expires: Option<u64>,
    now: Option<u64>,
}

/// Pulls the options out of the arguments, leaving the rest positional.
fn take_options(args: &[String]) -> Result<(Options, Vec<String>), String> {
    let mut rest = Vec::new();
    let mut options = Options::default();
    let mut remaining = args.iter();
    while let Some(arg) = remaining.next() {
        match arg.as_str() {
            "--run" => match remaining.next() {
                Some(id) => options.run = Some(id.clone()),
                None => return Err("--run needs an ID after it".to_string()),
            },
            "--expires" | "--now" => {
                let seconds = remaining
                    .next()
                    .and_then(|value| value.parse::<u64>().ok())
                    .ok_or_else(|| format!("{arg} needs a whole number of seconds after it"))?;
                if arg == "--expires" {
                    options.expires = Some(seconds);
                } else {
                    options.now = Some(seconds);
                }
            }
            _ => rest.push(arg.clone()),
        }
    }
    Ok((options, rest))
}

/// The demo signing key. Built from a fixed 32-byte seed, which cannot fail; a failure
/// here would be a bug in this file, so it is reported rather than unwrapped.
fn demo_key() -> Result<seal::SigningKey<'static>, String> {
    let id = seal::KeyId::new(DEMO_KEY_ID).map_err(|denial| format!("demo key id: {denial:?}"))?;
    seal::SigningKey::from_seed(id, DEMO_SEED).map_err(|error| format!("demo key: {error:?}"))
}

/// The gate's side: a key list trusting the demo key's public half, under its id.
fn demo_trusted_keys() -> Result<TrustedKeys, String> {
    let key = demo_key()?;
    TrustedKeys::new(&[(key.id(), &key.public_key()[..])])
        .map_err(|error| format!("demo key list: {error:?}"))
}

/// This machine's clock, in whole seconds of Unix time, for `check` when `--now` is not
/// given. The library never reads a clock; this CLI does, and passes the time in.
fn clock_now() -> u64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map_or(0, |since| since.as_secs())
}

/// Parses exactly one request's four raw fields. Never indexes or slices: a slice
/// pattern either matches four elements or it does not.
fn parse_request(fields: &[String]) -> Result<RequestFacts<'_>, String> {
    match fields {
        [method, scheme, authority, path] => Ok(RequestFacts {
            method: method.as_bytes(),
            scheme: scheme.as_bytes(),
            authority: authority.as_bytes(),
            path: path.as_bytes(),
            mcp: None,
        }),
        _ => Err(format!(
            "a request needs exactly 4 fields (METHOD SCHEME AUTHORITY PATH), got {}",
            fields.len()
        )),
    }
}

/// The raw facts of one request, formatted for `--explain`, exactly as given -- no
/// lowercasing, decoding or tidying; only lossy UTF-8 display of the same bytes
/// `gate::observe` is about to read.
fn describe_request(request: &RequestFacts<'_>) -> String {
    format!(
        "request:\n  method:    {}\n  scheme:    {}\n  authority: {}\n  path:      {}",
        String::from_utf8_lossy(request.method),
        String::from_utf8_lossy(request.scheme),
        String::from_utf8_lossy(request.authority),
        String::from_utf8_lossy(request.path),
    )
}

/// A canonical target, formatted the same way a token's `http` caveat body is written,
/// so it can be copied straight into another `try` command.
fn target_line(target: &Target) -> String {
    match target.as_http() {
        Some(http) => format!(
            "{} {} {} {}",
            http.method(),
            http.scheme(),
            http.authority(),
            http.path()
        ),
        None => "(a target kind this example does not know how to print)".to_string(),
    }
}

/// A short, human reason for a [`Denial`], for `--explain`. Mirrors the doc comments on
/// `Denial` and the canonicalizer's rules; kept here because the core crates
/// return only the named case, never a text message, so any prose has to live in the CLI
/// that prints it.
fn denial_reason(denial: Denial) -> String {
    match denial {
        Denial::EmptyToken => "the token was zero bytes long".to_string(),
        Denial::TokenTooLong => "the token was longer than the maximum token length".to_string(),
        Denial::UnknownVersion => {
            "the token's version is not one this build knows (only v4)".to_string()
        }
        Denial::UnsignedToken => {
            "the token is an unsigned v1 or v2 token, which proves nothing about who wrote it"
                .to_string()
        }
        Denial::RetiredVersion => {
            "the token is a v3 token, signed with an algorithm this build no longer checks"
                .to_string()
        }
        Denial::MalformedKeyId => {
            "the token's key id is missing, empty, too long, or carries a byte outside A-Z, a-z, 0-9, - and _"
                .to_string()
        }
        Denial::UnknownKey => "the token names a key this gate does not trust".to_string(),
        Denial::MalformedSignature => {
            "the token does not end in a ';' and 4,412 base64url characters".to_string()
        }
        Denial::BadSignature => {
            "the signature does not verify: the token was not signed by the key it names, or was edited after signing"
                .to_string()
        }
        Denial::Expired => "the token's latest-valid time has passed".to_string(),
        Denial::MalformedRunId => {
            "the token's run id is missing, empty, too long, or carries a byte outside A-Z, a-z, 0-9, - and _"
                .to_string()
        }
        Denial::MalformedToken => {
            "the token is signed, but its expiry or caveats are not exactly what seal would have written"
                .to_string()
        }
        Denial::UnknownCaveatKind => {
            "the token holds a caveat kind this build does not know (only http and mcp today)"
                .to_string()
        }
        Denial::RequestTooLong => "a request field was longer than its limit".to_string(),
        Denial::MalformedMethod => "the method is empty or is not a valid HTTP token".to_string(),
        Denial::UnsupportedScheme => "the scheme is not http or https".to_string(),
        Denial::MalformedHost => {
            "the host is empty, has an empty label or a trailing dot, an unsupported \
             byte, or a non-canonical numeric or IPv6 form"
                .to_string()
        }
        Denial::MalformedPort => {
            "the port is empty, zero, has a leading zero, is not all digits, is above \
             65535, or spells out the scheme's default"
                .to_string()
        }
        Denial::MalformedPath => {
            "the path does not start with \"/\", or has a \".\", \"..\" or empty \
             segment, or a byte the canonicalizer will not pass through unchanged"
                .to_string()
        }
        Denial::NotListed => {
            "the request and the token are both well formed, but the token does not \
             list this exact target"
                .to_string()
        }
        // `Denial` is `#[non_exhaustive]`: a later version of `token` may add a case
        // this build has never heard of. It still has a stable name -- `Denial::name`
        // has no catch-all of its own (see `crates/token/src/denial.rs`) -- so the
        // fallback narrates that name instead of going fully generic.
        _ => format!(
            "denied for a reason newer than this example knows about ({})",
            denial.name()
        ),
    }
}

/// Whether a [`Denial`] means the *token* failed to decode, as opposed to the request
/// itself, or the request simply not being listed. Used only to narrate `check
/// --explain`: once `present` has accepted the token, `gate::check` canonicalizes the
/// request first, and only then reads the token's caveats, which can still deny here.
fn is_token_format_denial(denial: Denial) -> bool {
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
    )
}

/// How `--explain` narrates a verified token: the key that signed it, how long it is
/// valid, and the run it names.
fn run_line(presented: &Presented<'_>) -> String {
    format!(
        "-> the token is signed by key {}, valid until {}, and names run {} (read here, never inside check)
",
        presented.key_id().as_str(),
        presented.expires_at(),
        presented.run().as_str()
    )
}

/// A short, human reason for a [`seal::SealError`], for `--explain`. See
/// [`denial_reason`] for why this prose lives here rather than in the core.
fn seal_error_reason(error: seal::SealError) -> &'static str {
    match error {
        seal::SealError::TokenTooLong => {
            "the sealed token would be longer than the maximum token length"
        }
        seal::SealError::SigningFailed => "the signature could not be made",
        _ => "sealing failed for a reason newer than this example knows about",
    }
}

fn run_observe(args: &[String], explain: bool) -> (String, i32) {
    let request = match parse_request(args) {
        Ok(request) => request,
        Err(message) => return (format!("{message}\n\n{USAGE}"), EXIT_USAGE),
    };
    let result = observe(&request);
    if !explain {
        return match result {
            Ok(target) => (target_line(&target), 0),
            Err(denial) => (format!("Denied: {denial:?}"), EXIT_DENIED),
        };
    }

    let mut out = describe_request(&request);
    out.push('\n');
    match result {
        Ok(target) => {
            out.push_str("-> canonicalized to: ");
            out.push_str(&target_line(&target));
            (out, 0)
        }
        Err(denial) => {
            out.push_str("-> denied: ");
            out.push_str(&format!("{denial:?}"));
            out.push_str(" \u{2014} ");
            out.push_str(&denial_reason(denial));
            (out, EXIT_DENIED)
        }
    }
}

fn run_check(args: &[String], explain: bool, options: &Options) -> (String, i32) {
    let (token, request_fields) = match args.split_first() {
        Some((token, rest)) => (token, rest),
        None => {
            return (
                format!("check needs a TOKEN and a request\n\n{USAGE}"),
                EXIT_USAGE,
            )
        }
    };
    let request = match parse_request(request_fields) {
        Ok(request) => request,
        Err(message) => return (format!("{message}\n\n{USAGE}"), EXIT_USAGE),
    };
    let keys = match demo_trusted_keys() {
        Ok(keys) => keys,
        Err(message) => return (message, EXIT_USAGE),
    };
    let now = options.now.unwrap_or_else(clock_now);

    // Presenting verifies the token and splits it into the run it names and the caveats
    // it lists. Only the caveats reach `check`; the run is printed by `--explain` and
    // used for nothing.
    if !explain {
        return match present(token.as_bytes(), &keys, now) {
            Err(denial) => (format!("Denied: {denial:?}"), EXIT_DENIED),
            Ok(presented) => match check(presented.caveats(), &request) {
                Ok(_allowed) => ("Allowed".to_string(), 0),
                Err(denial) => (format!("Denied: {denial:?}"), EXIT_DENIED),
            },
        };
    }

    // Explain mode narrates the steps in the order the library takes them, so it gives
    // the same denial as plain mode: `present` verifies the token first, then
    // `gate::check` canonicalizes the request and reads the caveats. It calls `observe`
    // (the same canonicalizer) separately only to describe the request step; `check`
    // itself still makes the real decision. It never reaches into the token's decoded
    // caveats -- there is no public way to, on purpose.
    let mut out = describe_request(&request);
    out.push('\n');
    let presented = match present(token.as_bytes(), &keys, now) {
        Ok(presented) => presented,
        Err(denial) => {
            out.push_str("-> the token is refused before the request is read: ");
            out.push_str(&format!("{denial:?}"));
            out.push_str(" \u{2014} ");
            out.push_str(&denial_reason(denial));
            return (out, EXIT_DENIED);
        }
    };
    out.push_str(&run_line(&presented));
    match observe(&request) {
        Err(denial) => {
            out.push_str("-> the token is accepted, but the request itself is denied: ");
            out.push_str(&format!("{denial:?}"));
            out.push_str(" \u{2014} ");
            out.push_str(&denial_reason(denial));
            (out, EXIT_DENIED)
        }
        Ok(target) => {
            out.push_str("-> canonical target: ");
            out.push_str(&target_line(&target));
            out.push('\n');
            match check(presented.caveats(), &request) {
                Ok(_allowed) => {
                    out.push_str("-> the token decoded, and lists this exact target -> Allowed");
                    (out, 0)
                }
                Err(denial) if is_token_format_denial(denial) => {
                    out.push_str("-> the token's caveats did not decode: ");
                    out.push_str(&format!("{denial:?}"));
                    out.push_str(" \u{2014} ");
                    out.push_str(&denial_reason(denial));
                    (out, EXIT_DENIED)
                }
                Err(denial) => {
                    out.push_str(
                        "-> the token decoded, but its caveats are never shown outside \
                         the library; it \
                         does not list this exact target -> Denied: ",
                    );
                    out.push_str(&format!("{denial:?}"));
                    (out, EXIT_DENIED)
                }
            }
        }
    }
}

fn run_seal(args: &[String], explain: bool, options: &Options) -> (String, i32) {
    if args.is_empty() || !args.len().is_multiple_of(4) {
        return (
            format!(
                "seal needs one or more requests, each 4 fields (METHOD SCHEME \
                 AUTHORITY PATH); got {} field(s)\n\n{USAGE}",
                args.len()
            ),
            EXIT_USAGE,
        );
    }

    let mut narration = String::new();
    let mut targets = Vec::new();
    for (index, fields) in args.chunks(4).enumerate() {
        let request = match parse_request(fields) {
            Ok(request) => request,
            Err(message) => {
                return (
                    format!("request {}: {message}", index.saturating_add(1)),
                    EXIT_USAGE,
                )
            }
        };
        if explain {
            narration.push_str(&format!("request {}:\n", index.saturating_add(1)));
            narration.push_str(&describe_request(&request));
            narration.push('\n');
        }
        match observe(&request) {
            Ok(target) => {
                if explain {
                    narration.push_str("  -> observed: ");
                    narration.push_str(&target_line(&target));
                    narration.push_str("\n\n");
                }
                targets.push(target);
            }
            Err(denial) => {
                if explain {
                    narration.push_str("  -> denied, so learning stops here: ");
                    narration.push_str(&format!("{denial:?}"));
                    narration.push_str(" \u{2014} ");
                    narration.push_str(&denial_reason(denial));
                    return (narration, EXIT_DENIED);
                }
                return (
                    format!("request {} denied: {denial:?}", index.saturating_add(1)),
                    EXIT_DENIED,
                );
            }
        }
    }

    let caveat_set = seal::learn(&targets);
    if explain {
        narration.push_str(&format!(
            "learned {} caveat(s):\n",
            caveat_set.caveats().count()
        ));
        for caveat in caveat_set.caveats() {
            narration.push_str("  ");
            narration.push_str(&target_line(caveat.target()));
            narration.push('\n');
        }
        narration.push('\n');
    }

    let id = options.run.as_deref().unwrap_or(DEFAULT_RUN);
    let run = match RunId::new(id.as_bytes()) {
        Ok(run) => run,
        Err(denial) => {
            return (
                format!("--run {id:?} is not a run id: {}", denial_reason(denial)),
                EXIT_USAGE,
            )
        }
    };
    let key = match demo_key() {
        Ok(key) => key,
        Err(message) => return (message, EXIT_USAGE),
    };
    let expires = options.expires.unwrap_or(DEFAULT_EXPIRES);
    let sealed = seal::seal_signed(&key, expires, run, &caveat_set);
    match sealed {
        Ok(token) => {
            if explain {
                narration.push_str(&format!("sealed token: {token}"));
                (narration, 0)
            } else {
                let mut output = format!("token: {token}\n");
                output.push_str("learned caveats:\n");
                let mut any = false;
                for caveat in caveat_set.caveats() {
                    any = true;
                    output.push_str("  ");
                    output.push_str(&target_line(caveat.target()));
                    output.push('\n');
                }
                if !any {
                    output.push_str("  (none)\n");
                }
                (output.trim_end().to_string(), 0)
            }
        }
        Err(error) => {
            if explain {
                narration.push_str("sealing denied: ");
                narration.push_str(&format!("{error:?}"));
                narration.push_str(" \u{2014} ");
                narration.push_str(seal_error_reason(error));
                (narration, EXIT_DENIED)
            } else {
                (format!("could not seal: {error:?}"), EXIT_DENIED)
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn args(strings: &[&str]) -> Vec<String> {
        strings.iter().map(|s| (*s).to_string()).collect()
    }

    #[test]
    fn observe_prints_the_canonical_target() {
        let (output, code) = run(&args(&[
            "observe",
            "GET",
            "https",
            "example.com",
            "/orders?x=1",
        ]));
        assert_eq!(code, 0);
        assert_eq!(output, "GET https example.com /orders");
    }

    #[test]
    fn observe_names_the_denial_for_a_tricky_path() {
        let (output, code) = run(&args(&[
            "observe",
            "GET",
            "https",
            "example.com",
            "/a/../b",
        ]));
        assert_eq!(code, EXIT_DENIED);
        assert_eq!(output, "Denied: MalformedPath");
    }

    #[test]
    fn observe_denies_an_explicit_default_port() {
        let (output, code) = run(&args(&["observe", "GET", "https", "example.com:443", "/"]));
        assert_eq!(code, EXIT_DENIED);
        assert_eq!(output, "Denied: MalformedPort");
    }

    #[test]
    fn observe_rejects_the_wrong_number_of_fields() {
        let (_output, code) = run(&args(&["observe", "GET", "https", "example.com"]));
        assert_eq!(code, EXIT_USAGE);
    }

    #[test]
    fn no_subcommand_prints_usage_and_exits_nonzero() {
        let (output, code) = run(&args(&[]));
        assert_eq!(code, EXIT_USAGE);
        assert!(output.contains("USAGE"));
    }

    #[test]
    fn unknown_subcommand_is_a_usage_error() {
        let (_output, code) = run(&args(&["nope"]));
        assert_eq!(code, EXIT_USAGE);
    }

    #[test]
    fn help_flag_prints_usage_and_succeeds() {
        let (output, code) = run(&args(&["--help"]));
        assert_eq!(code, 0);
        assert!(output.contains("USAGE"));
    }

    #[test]
    fn seal_then_check_allows_the_learned_request_and_denies_a_different_one() {
        let (seal_output, seal_code) =
            run(&args(&["seal", "GET", "https", "example.com", "/orders"]));
        assert_eq!(seal_code, 0);
        let token = seal_output
            .lines()
            .next()
            .and_then(|line| line.strip_prefix("token: "))
            .expect("seal always prints a token line first");
        assert!(seal_output.contains("GET https example.com /orders"));

        let (allowed_output, allowed_code) = run(&args(&[
            "check",
            token,
            "GET",
            "https",
            "example.com",
            "/orders?page=2",
        ]));
        assert_eq!(allowed_code, 0);
        assert_eq!(allowed_output, "Allowed");

        let (denied_output, denied_code) = run(&args(&[
            "check",
            token,
            "GET",
            "https",
            "example.com",
            "/other",
        ]));
        assert_eq!(denied_code, EXIT_DENIED);
        assert_eq!(denied_output, "Denied: NotListed");
    }

    #[test]
    fn sealing_nothing_is_a_usage_error() {
        let (_output, code) = run(&args(&["seal"]));
        assert_eq!(code, EXIT_USAGE);
    }

    #[test]
    fn check_denies_a_bad_token() {
        let (output, code) = run(&args(&[
            "check",
            "not-a-real-token",
            "GET",
            "https",
            "example.com",
            "/",
        ]));
        assert_eq!(code, EXIT_DENIED);
        assert_eq!(output, "Denied: UnknownVersion");
    }

    #[test]
    fn observe_explain_narrates_the_request_and_the_canonical_target() {
        let (output, code) = run(&args(&[
            "observe",
            "--explain",
            "GET",
            "https",
            "example.com",
            "/orders?x=1",
        ]));
        assert_eq!(code, 0);
        assert!(output.contains("method:    GET"));
        assert!(output.contains("scheme:    https"));
        assert!(output.contains("authority: example.com"));
        assert!(output.contains("path:      /orders?x=1"));
        assert!(output.ends_with("GET https example.com /orders"));
    }

    #[test]
    fn observe_explain_names_the_rule_and_the_reason_for_a_tricky_path() {
        let (output, code) = run(&args(&[
            "observe",
            "--explain",
            "GET",
            "https",
            "example.com",
            "/a/../b",
        ]));
        assert_eq!(code, EXIT_DENIED);
        assert!(output.contains("MalformedPath"));
        assert!(output.contains("does not start with"));
    }

    #[test]
    fn seal_explain_lists_the_learned_caveats_and_the_token() {
        let (output, code) = run(&args(&[
            "seal",
            "--explain",
            "GET",
            "https",
            "example.com",
            "/a",
            "GET",
            "https",
            "example.com",
            "/b",
        ]));
        assert_eq!(code, 0);
        assert!(output.contains("learned 2 caveat(s)"));
        assert!(output.contains("GET https example.com /a"));
        assert!(output.contains("GET https example.com /b"));
        assert!(output.contains("sealed token: v4;test-only-try;4102444800;try;"));
    }

    #[test]
    fn seal_explain_stops_at_the_first_denied_request() {
        let (output, code) = run(&args(&[
            "seal",
            "--explain",
            "GET",
            "https",
            "example.com",
            "/a/../b",
        ]));
        assert_eq!(code, EXIT_DENIED);
        assert!(output.contains("denied, so learning stops here"));
        assert!(output.contains("MalformedPath"));
    }

    #[test]
    fn check_explain_reports_each_step_for_an_allowed_request() {
        let (seal_output, _) = run(&args(&["seal", "GET", "https", "example.com", "/orders"]));
        let token = seal_output
            .lines()
            .next()
            .and_then(|line| line.strip_prefix("token: "))
            .expect("seal always prints a token line first");

        let (output, code) = run(&args(&[
            "check",
            "--explain",
            token,
            "GET",
            "https",
            "example.com",
            "/orders?page=2",
        ]));
        assert_eq!(code, 0);
        assert!(output.contains("canonical target: GET https example.com /orders"));
        assert!(output.contains("the token decoded"));
        assert!(output.ends_with("Allowed"));
    }

    #[test]
    fn check_explain_reports_not_listed_without_exposing_the_tokens_caveats() {
        let (seal_output, _) = run(&args(&["seal", "GET", "https", "example.com", "/orders"]));
        let token = seal_output
            .lines()
            .next()
            .and_then(|line| line.strip_prefix("token: "))
            .expect("seal always prints a token line first");

        let (output, code) = run(&args(&[
            "check",
            "--explain",
            token,
            "GET",
            "https",
            "example.com",
            "/other",
        ]));
        assert_eq!(code, EXIT_DENIED);
        assert!(output.contains("NotListed"));
        assert!(output.contains("never shown outside"));
        // The learned caveat's own path ("/orders") must never appear: only the
        // checked request's target ("/other") may.
        assert!(!output.contains("/orders"));
    }

    #[test]
    fn check_explain_names_the_request_when_only_the_request_is_denied() {
        let token = seal_token(&["seal", "GET", "https", "example.com", "/orders"]);
        let (output, code) = check_code(&token, &["--explain"], "/a/../b");
        assert_eq!(code, EXIT_DENIED);
        assert!(output.contains("the token is accepted"), "{output}");
        assert!(
            output.contains("the request itself is denied: MalformedPath"),
            "{output}"
        );
    }

    /// The token is checked before the request in both modes, as the library does: a
    /// forged token with a malformed request is a forged token, whichever mode asks.
    #[test]
    fn check_and_check_explain_give_the_same_denial_for_a_bad_token_and_a_bad_request() {
        let token = seal_token(&["seal", "GET", "https", "example.com", "/orders"]);
        let forged = token.replace("/orders", "/admins");
        for bad_token in [forged.as_str(), "v1", "not-a-real-token"] {
            let (plain, plain_code) = check_code(bad_token, &[], "/a/../b");
            let (explained, explained_code) = check_code(bad_token, &["--explain"], "/a/../b");
            assert_eq!(plain_code, EXIT_DENIED);
            assert_eq!(explained_code, plain_code);
            let denial = plain.strip_prefix("Denied: ").expect("a denial");
            assert_ne!(denial, "MalformedPath", "{bad_token}");
            assert!(
                explained.contains(&format!(
                    "the token is refused before the request is read: {denial}"
                )),
                "{bad_token}: {explained}"
            );
            assert!(!explained.contains("MalformedPath"), "{explained}");
        }
        assert_eq!(
            check_code(&forged, &[], "/a/../b").0,
            "Denied: BadSignature"
        );
    }

    #[test]
    fn check_explain_reports_when_the_token_itself_does_not_decode() {
        let (output, code) = run(&args(&[
            "check",
            "--explain",
            "not-a-real-token",
            "GET",
            "https",
            "example.com",
            "/",
        ]));
        assert_eq!(code, EXIT_DENIED);
        assert!(output.contains("the token is refused before the request is read"));
        assert!(output.contains("UnknownVersion"));
        assert!(!output.contains("canonical target"), "{output}");
    }

    #[test]
    fn seal_for_a_run_names_the_run_and_check_reads_it_back() {
        let (seal_output, seal_code) = run(&args(&[
            "seal",
            "--run",
            "run-1",
            "GET",
            "https",
            "example.com",
            "/orders",
        ]));
        assert_eq!(seal_code, 0);
        let token = seal_output
            .lines()
            .next()
            .and_then(|line| line.strip_prefix("token: "))
            .expect("seal always prints a token line first");
        assert!(
            token.starts_with("v4;test-only-try;4102444800;run-1;"),
            "{token}"
        );

        let (output, code) = run(&args(&[
            "check",
            "--explain",
            token,
            "GET",
            "https",
            "example.com",
            "/orders?page=2",
        ]));
        assert_eq!(code, 0);
        assert!(
            output.contains(
                "signed by key test-only-try, valid until 4102444800, and names run run-1"
            ),
            "{output}"
        );
        assert!(output.contains("Allowed"), "{output}");
    }

    /// The run id changes the token's bytes and changes no answer.
    #[test]
    fn the_run_id_changes_no_verdict() {
        let request = ["GET", "https", "example.com", "/orders"];
        let mut tokens = Vec::new();
        for extra in [vec![], vec!["--run", "r-1"], vec!["--run", "r-2"]] {
            let mut argv = vec!["seal"];
            argv.extend(extra);
            argv.extend(request);
            let (output, code) = run(&args(&argv));
            assert_eq!(code, 0);
            tokens.push(
                output
                    .lines()
                    .next()
                    .and_then(|line| line.strip_prefix("token: "))
                    .expect("a token line")
                    .to_string(),
            );
        }
        assert_eq!(tokens.len(), 3);
        for token in &tokens {
            for (path, expected) in [("/orders", 0), ("/other", EXIT_DENIED)] {
                let (_out, code) = run(&args(&[
                    "check",
                    token,
                    "GET",
                    "https",
                    "example.com",
                    path,
                ]));
                assert_eq!(code, expected, "{token} {path}");
            }
        }
    }

    /// The first line of `seal`'s output, without its `token: ` label.
    fn seal_token(argv: &[&str]) -> String {
        let (output, code) = run(&args(argv));
        assert_eq!(code, 0, "{output}");
        output
            .lines()
            .next()
            .and_then(|line| line.strip_prefix("token: "))
            .expect("seal always prints a token line first")
            .to_string()
    }

    fn check_code(token: &str, extra: &[&str], path: &str) -> (String, i32) {
        let mut argv = vec!["check"];
        argv.extend(extra);
        argv.extend([token, "GET", "https", "example.com", path]);
        run(&args(&argv))
    }

    #[test]
    fn an_unsigned_v1_or_v2_token_is_refused() {
        for token in [
            "v1;http GET https example.com /orders",
            "v2;r-1;http GET https example.com /orders",
        ] {
            let (output, code) = check_code(token, &[], "/orders");
            assert_eq!(code, EXIT_DENIED);
            assert_eq!(output, "Denied: UnsignedToken");
        }
    }

    #[test]
    fn a_v3_token_is_refused_by_name() {
        let token = format!(
            "v3;test-only-try;4102444800;try;http GET https example.com /orders;{}",
            "5f".repeat(64)
        );
        let (output, code) = check_code(&token, &[], "/orders");
        assert_eq!(code, EXIT_DENIED);
        assert_eq!(output, "Denied: RetiredVersion");
        let (output, _) = check_code(&token, &["--explain"], "/orders");
        assert!(output.contains("no longer checks"), "{output}");
    }

    #[test]
    fn a_token_edited_after_sealing_is_refused() {
        let token = seal_token(&["seal", "GET", "https", "example.com", "/orders"]);
        let edited = token.replace("/orders", "/admins");
        let (output, code) = check_code(&edited, &[], "/admins");
        assert_eq!(code, EXIT_DENIED);
        assert_eq!(output, "Denied: BadSignature");
        let (output, _) = check_code(&edited, &["--explain"], "/admins");
        assert!(output.contains("BadSignature"), "{output}");
        assert!(output.contains("edited after signing"), "{output}");
    }

    #[test]
    fn a_token_is_refused_once_it_expires() {
        let token = seal_token(&[
            "seal",
            "--expires",
            "1000",
            "GET",
            "https",
            "example.com",
            "/orders",
        ]);
        assert!(token.starts_with("v4;test-only-try;1000;try;"), "{token}");
        assert_eq!(check_code(&token, &["--now", "1000"], "/orders").1, 0);
        let (output, code) = check_code(&token, &["--now", "1001"], "/orders");
        assert_eq!(code, EXIT_DENIED);
        assert_eq!(output, "Denied: Expired");
        // Without `--now` the machine's clock is used, and 1000 is long past.
        assert_eq!(check_code(&token, &[], "/orders").0, "Denied: Expired");
    }

    #[test]
    fn the_time_options_are_checked() {
        for argv in [
            vec![
                "seal",
                "--expires",
                "soon",
                "GET",
                "https",
                "example.com",
                "/",
            ],
            vec!["seal", "--expires"],
            vec![
                "check",
                "--now",
                "-1",
                "v4",
                "GET",
                "https",
                "example.com",
                "/",
            ],
            vec!["seal", "--now", "1", "GET", "https", "example.com", "/"],
            vec![
                "check",
                "--expires",
                "1",
                "v4",
                "GET",
                "https",
                "example.com",
                "/",
            ],
            vec![
                "check",
                "--run",
                "r-1",
                "v4",
                "GET",
                "https",
                "example.com",
                "/",
            ],
        ] {
            let (_output, code) = run(&args(&argv));
            assert_eq!(code, EXIT_USAGE, "{argv:?}");
        }
    }

    /// The demo key's public half is what `check` trusts: a token the demo key signed is
    /// accepted by a key list built from it, and its signature is the library's.
    #[test]
    fn check_trusts_the_demo_keys_public_half() {
        let token = seal_token(&["seal", "GET", "https", "example.com", "/orders"]);
        let keys = demo_trusted_keys().unwrap();
        let presented = present(token.as_bytes(), &keys, 0).unwrap();
        assert_eq!(presented.key_id().as_str(), "test-only-try");
        assert_eq!(presented.run().as_str(), "try");
        assert_eq!(presented.expires_at(), DEFAULT_EXPIRES);
    }

    #[test]
    fn a_run_id_that_breaks_the_rules_is_a_usage_error() {
        let (output, code) = run(&args(&[
            "seal",
            "--run",
            "r 1",
            "GET",
            "https",
            "example.com",
            "/orders",
        ]));
        assert_eq!(code, EXIT_USAGE);
        assert!(output.contains("is not a run id"), "{output}");
    }

    #[test]
    fn run_without_an_id_and_run_on_the_wrong_subcommand_are_usage_errors() {
        let (_output, code) = run(&args(&[
            "seal",
            "GET",
            "https",
            "example.com",
            "/a",
            "--run",
        ]));
        assert_eq!(code, EXIT_USAGE);
        let (_output, code) = run(&args(&[
            "observe",
            "--run",
            "r-1",
            "GET",
            "https",
            "example.com",
            "/a",
        ]));
        assert_eq!(code, EXIT_USAGE);
    }
}
