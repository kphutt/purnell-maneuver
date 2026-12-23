//! The lab's principal: it starts one run. It makes the run id and a signing key, seals one
//! permission-slip into a signed token for that run, and writes the task, the slip and the
//! token into a new run folder.
//!
//! Each run's signing key is new, and its secret half never leaves this process: it is not
//! written, printed or passed on. Only the public half is handed out, for the run's gate.
//!
//! The run id follows `docs/design/run-id.md`: 16 bytes from the OS's random source, not
//! all zero, written as 32 lowercase hex digits, and checked before sealing. The folder
//! and its records follow `docs/run-record.md`.
//!
//! This crate is outside the three core crates. It reads files and the random source,
//! and the binary reads the clock. Sealing itself is `seal::seal_signed`, and every call
//! on the slip passes the one canonicalizer through `gate::observe` first.

use std::cmp::Ordering;
use std::fmt;
use std::fs;
use std::io::Read;
use std::path::{Path, PathBuf};

use gate::{observe, RequestFacts, TrustedKeys};
use seal::{learn, seal_signed, KeyId, RunId, SigningKey};

/// The id every run's key goes by. It starts with `test-only-`, so every token says it came
/// from a lab.
pub const KEY_ID: &str = "test-only-principal";

/// How many random bytes make a run's signing key.
pub const KEY_SEED_BYTES: usize = 32;

/// How many bytes the key's public half has.
pub const PUBLIC_KEY_BYTES: usize = 32;

/// The most bytes the principal reads from the task file or the slip file.
pub const MAX_INPUT_BYTES: u64 = 65_536;

/// How many random bytes make a run id.
pub const RUN_ID_BYTES: usize = 16;

/// How many random bytes one run takes: the run id, then the key.
pub const RANDOM_BYTES: usize = RUN_ID_BYTES + KEY_SEED_BYTES;

/// Why the principal wrote no run folder.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Error {
    /// The command line was wrong.
    Usage(String),
    /// An input, the random source or the file system was refused or failed.
    Refused(String),
}

impl fmt::Display for Error {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Error::Usage(message) => write!(f, "usage: {message}"),
            Error::Refused(message) => write!(f, "refused: {message}"),
        }
    }
}

fn refused(message: impl Into<String>) -> Error {
    Error::Refused(message.into())
}

/// One call the permission-slip allows: the four request fields the seal step takes.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Call {
    pub method: String,
    pub scheme: String,
    pub authority: String,
    pub path: String,
}

fn key_id() -> Result<KeyId<'static>, Error> {
    KeyId::new(KEY_ID.as_bytes()).map_err(|d| refused(format!("key id: {d:?}")))
}

/// One run's signing key, built from that run's random seed.
pub fn signing_key(seed: &[u8; KEY_SEED_BYTES]) -> Result<SigningKey<'static>, Error> {
    SigningKey::from_seed(key_id()?, seed).map_err(|e| refused(format!("key: {e:?}")))
}

/// The gate's side: a key list holding only the public half of one run's key.
pub fn trusted_keys(public_key: &[u8; PUBLIC_KEY_BYTES]) -> Result<TrustedKeys, Error> {
    TrustedKeys::new(&[(key_id()?, &public_key[..])])
        .map_err(|e| refused(format!("key list: {e:?}")))
}

/// Bytes as lowercase hex digits.
fn hex(bytes: &[u8]) -> String {
    bytes.iter().map(|b| format!("{b:02x}")).collect()
}

/// What a written public key starts with. The algorithm is named where the key is handed over, so
/// whoever starts the gate picks it, and a later algorithm's key cannot be read as this one's.
const PUBLIC_KEY_PREFIX: &str = "ed25519:";

/// The public half as the principal prints it and the gate takes it: `ed25519:`, then 64 lowercase
/// hex digits.
pub fn public_key_text(public_key: &[u8; PUBLIC_KEY_BYTES]) -> String {
    format!("{PUBLIC_KEY_PREFIX}{}", hex(public_key))
}

/// Reads what [`public_key_text`] writes, and nothing else.
pub fn parse_public_key(text: &str) -> Option<[u8; PUBLIC_KEY_BYTES]> {
    let digits = text.strip_prefix(PUBLIC_KEY_PREFIX)?.as_bytes();
    let lowercase_hex = |b: &u8| b.is_ascii_digit() || (b'a'..=b'f').contains(b);
    // The length is checked here because `chunks` below would read a lone last digit as a byte.
    if digits.len() != 2 * PUBLIC_KEY_BYTES || !digits.iter().all(lowercase_hex) {
        return None;
    }
    let bytes: Option<Vec<u8>> = digits
        .chunks(2)
        .map(|pair| u8::from_str_radix(std::str::from_utf8(pair).ok()?, 16).ok())
        .collect();
    bytes?.try_into().ok()
}

/// True for 32 lowercase hex digits that are not all zero (`docs/design/run-id.md`).
pub fn is_run_id(value: &str) -> bool {
    value.len() == 32
        && value
            .bytes()
            .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
        && value.bytes().any(|b| b != b'0')
}

/// Writes 16 random bytes as a run id, and checks the result before anything is sealed.
pub fn run_id_from_bytes(bytes: &[u8; RUN_ID_BYTES]) -> Result<String, Error> {
    let id = hex(bytes);
    if is_run_id(&id) {
        Ok(id)
    } else {
        Err(refused(
            "the random source gave a run id that is not 32 lowercase hex digits, or is all zero",
        ))
    }
}

/// One run's random bytes from standard input, for `--random-from-stdin`. The source must end
/// after exactly [`RANDOM_BYTES`]. The refusals give counts and never a byte.
pub fn random_from(source: &mut dyn Read) -> Result<Vec<u8>, Error> {
    let mut bytes = Vec::new();
    let most = u64::try_from(RANDOM_BYTES).map_or(u64::MAX, |n| n.saturating_add(1));
    source
        .take(most)
        .read_to_end(&mut bytes)
        .map_err(|e| refused(format!("standard input: {e}")))?;
    match bytes.len().cmp(&RANDOM_BYTES) {
        Ordering::Equal => Ok(bytes),
        Ordering::Greater => Err(refused(format!(
            "standard input: more than {RANDOM_BYTES} random bytes"
        ))),
        Ordering::Less => Err(refused(format!(
            "standard input: {} random bytes, not {RANDOM_BYTES}",
            bytes.len()
        ))),
    }
}

/// Reads at most [`MAX_INPUT_BYTES`] from a file, or refuses a longer one.
pub fn read_input(path: &Path, what: &str) -> Result<Vec<u8>, Error> {
    let file =
        fs::File::open(path).map_err(|e| refused(format!("{what} {}: {e}", path.display())))?;
    let mut bytes = Vec::new();
    file.take(MAX_INPUT_BYTES.saturating_add(1))
        .read_to_end(&mut bytes)
        .map_err(|e| refused(format!("{what} {}: {e}", path.display())))?;
    if u64::try_from(bytes.len()).map_or(true, |n| n > MAX_INPUT_BYTES) {
        return Err(refused(format!(
            "{what} {}: longer than {MAX_INPUT_BYTES} bytes",
            path.display()
        )));
    }
    Ok(bytes)
}

/// The task, from the bytes of a task file: UTF-8, one trailing line ending removed, and
/// not empty.
pub fn parse_task(bytes: &[u8]) -> Result<String, Error> {
    let text = std::str::from_utf8(bytes).map_err(|_| refused("task: not UTF-8"))?;
    let text = text
        .strip_suffix("\r\n")
        .or_else(|| text.strip_suffix('\n'))
        .unwrap_or(text);
    if text.is_empty() {
        return Err(refused("task: empty"));
    }
    Ok(text.to_string())
}

/// The calls a permission-slip allows.
///
/// The file is one JSON object with exactly one key, `allow`, whose value is a list of
/// objects, each with exactly the keys `method`, `scheme`, `authority` and `path`, each a
/// non-empty string. That is the shape of `permission-slip.json` in the run-record without
/// its `run_id`. Anything else is refused: another key, a repeated key, another type,
/// text after the object, or bytes that are not UTF-8. The reader follows that one shape
/// and does not recurse, so no input can nest it deeper.
pub fn parse_slip(bytes: &[u8]) -> Result<Vec<Call>, Error> {
    let text = std::str::from_utf8(bytes).map_err(|_| refused("slip: not UTF-8"))?;
    let mut reader = SlipReader {
        chars: text.chars().peekable(),
    };
    reader.slip()
}

struct SlipReader<'a> {
    chars: std::iter::Peekable<std::str::Chars<'a>>,
}

fn slip_error(message: &str) -> Error {
    refused(format!("slip: {message}"))
}

impl SlipReader<'_> {
    fn skip_space(&mut self) {
        while self
            .chars
            .next_if(|c| matches!(c, ' ' | '\t' | '\n' | '\r'))
            .is_some()
        {}
    }

    /// Skips white space, then takes `want` or refuses.
    fn expect(&mut self, want: char) -> Result<(), Error> {
        self.skip_space();
        match self.chars.next() {
            Some(c) if c == want => Ok(()),
            Some(c) => Err(slip_error(&format!("expected {want:?}, found {c:?}"))),
            None => Err(slip_error(&format!("expected {want:?}, found the end"))),
        }
    }

    /// Skips white space, then takes `,` (true) or `close` (false).
    fn comma_or(&mut self, close: char) -> Result<bool, Error> {
        self.skip_space();
        match self.chars.next() {
            Some(',') => Ok(true),
            Some(c) if c == close => Ok(false),
            Some(c) => Err(slip_error(&format!(
                "expected ',' or {close:?}, found {c:?}"
            ))),
            None => Err(slip_error(&format!(
                "expected ',' or {close:?}, found the end"
            ))),
        }
    }

    fn slip(&mut self) -> Result<Vec<Call>, Error> {
        self.expect('{')?;
        self.expect('"')?;
        let key = self.string_body()?;
        if key != "allow" {
            return Err(slip_error(&format!(
                "the object's one key is \"allow\", not {key:?}"
            )));
        }
        self.expect(':')?;
        self.expect('[')?;
        let mut calls = Vec::new();
        self.skip_space();
        if self.chars.next_if_eq(&']').is_none() {
            loop {
                calls.push(self.call()?);
                if !self.comma_or(']')? {
                    break;
                }
            }
        }
        if self.comma_or('}')? {
            return Err(slip_error("the object has one key, \"allow\""));
        }
        self.skip_space();
        match self.chars.next() {
            None => Ok(calls),
            Some(c) => Err(slip_error(&format!("text after the object, from {c:?}"))),
        }
    }

    fn call(&mut self) -> Result<Call, Error> {
        self.expect('{')?;
        let mut fields: [Option<String>; 4] = [None, None, None, None];
        loop {
            self.expect('"')?;
            let key = self.string_body()?;
            let slot = match key.as_str() {
                "method" => fields.get_mut(0),
                "scheme" => fields.get_mut(1),
                "authority" => fields.get_mut(2),
                "path" => fields.get_mut(3),
                _ => None,
            }
            .ok_or_else(|| slip_error(&format!("an allowed call has no key {key:?}")))?;
            if slot.is_some() {
                return Err(slip_error(&format!("key {key:?} appears twice in a call")));
            }
            self.expect(':')?;
            self.expect('"')?;
            let value = self.string_body()?;
            if value.is_empty() {
                return Err(slip_error(&format!("{key} is empty")));
            }
            *slot = Some(value);
            if !self.comma_or('}')? {
                break;
            }
        }
        match fields {
            [Some(method), Some(scheme), Some(authority), Some(path)] => Ok(Call {
                method,
                scheme,
                authority,
                path,
            }),
            _ => Err(slip_error(
                "each allowed call needs method, scheme, authority and path",
            )),
        }
    }

    /// Reads a JSON string after its opening quote, decoding its escapes.
    fn string_body(&mut self) -> Result<String, Error> {
        let mut out = String::new();
        loop {
            match self.chars.next() {
                None => return Err(slip_error("a string has no closing quote")),
                Some('"') => return Ok(out),
                Some('\\') => self.escape(&mut out)?,
                Some(c) if c < ' ' => {
                    return Err(slip_error("a string holds a raw control character"))
                }
                Some(c) => out.push(c),
            }
        }
    }

    fn escape(&mut self, out: &mut String) -> Result<(), Error> {
        let c = match self.chars.next() {
            Some('"') => '"',
            Some('\\') => '\\',
            Some('/') => '/',
            Some('b') => '\u{8}',
            Some('f') => '\u{c}',
            Some('n') => '\n',
            Some('r') => '\r',
            Some('t') => '\t',
            Some('u') => return self.unicode_escape(out),
            _ => return Err(slip_error("a string holds an unknown escape")),
        };
        out.push(c);
        Ok(())
    }

    /// `\uXXXX`, or a surrogate pair `\uXXXX\uXXXX`. A lone surrogate is refused.
    fn unicode_escape(&mut self, out: &mut String) -> Result<(), Error> {
        let first = self.hex4()?;
        let mut units = vec![first];
        if (0xD800..=0xDBFF).contains(&first) {
            if self.chars.next() != Some('\\') || self.chars.next() != Some('u') {
                return Err(slip_error("a string holds a lone surrogate"));
            }
            units.push(self.hex4()?);
        }
        for decoded in char::decode_utf16(units) {
            out.push(decoded.map_err(|_| slip_error("a string holds a lone surrogate"))?);
        }
        Ok(())
    }

    fn hex4(&mut self) -> Result<u16, Error> {
        let mut digits = String::new();
        for _ in 0..4 {
            match self.chars.next() {
                Some(c) if c.is_ascii_hexdigit() => digits.push(c),
                _ => return Err(slip_error("a \\u escape needs four hex digits")),
            }
        }
        u16::from_str_radix(&digits, 16)
            .map_err(|_| slip_error("a \\u escape needs four hex digits"))
    }
}

/// Seals the slip's calls into a token for `run_id`, signed with `key` and valid until
/// `expires`.
///
/// Every call must pass the canonicalizer, and its path must hold no query, or nothing is
/// sealed. `expires` must be later
/// than `now`, and `run_id` must be a run id as [`is_run_id`] reads it.
pub fn seal_slip(
    key: &SigningKey<'_>,
    calls: &[Call],
    run_id: &str,
    expires: u64,
    now: u64,
) -> Result<String, Error> {
    if !is_run_id(run_id) {
        return Err(refused(format!("{run_id:?} is not a run id")));
    }
    if expires <= now {
        return Err(refused(format!(
            "the expiry {expires} is not later than now ({now})"
        )));
    }
    let mut targets = Vec::new();
    for call in calls {
        // The canonicalizer drops a query (docs/canonicalizer.md, "The query exception"),
        // so a token sealed from `/orders?id=4471` would allow `/orders` with any query.
        // Refuse it, so the slip record and the token name the same routes.
        if call.path.contains('?') {
            return Err(refused(format!(
                "slip: {} {} {} {} holds a query, which the token would drop",
                call.method, call.scheme, call.authority, call.path
            )));
        }
        let target = observe(&RequestFacts {
            method: call.method.as_bytes(),
            scheme: call.scheme.as_bytes(),
            authority: call.authority.as_bytes(),
            path: call.path.as_bytes(),
            mcp: None,
        })
        .map_err(|denial| {
            refused(format!(
                "slip: the canonicalizer refuses {} {} {} {} ({})",
                call.method,
                call.scheme,
                call.authority,
                call.path,
                denial.name()
            ))
        })?;
        targets.push(target);
    }
    let run = RunId::new(run_id.as_bytes()).map_err(|d| refused(format!("run id: {d:?}")))?;
    seal_signed(key, expires, run, &learn(&targets)).map_err(|e| refused(format!("sealing: {e:?}")))
}

/// A JSON string, with `"`, `\` and every control character escaped.
fn json_string(value: &str) -> String {
    let mut out = String::from("\"");
    for c in value.chars() {
        match c {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            c if c < ' ' || c == '\u{7f}' => out.push_str(&format!("\\u{:04x}", u32::from(c))),
            c => out.push(c),
        }
    }
    out.push('"');
    out
}

fn task_record(run_id: &str, task: &str) -> String {
    format!(
        "{{\"run_id\": {}, \"task\": {}}}\n",
        json_string(run_id),
        json_string(task)
    )
}

fn slip_record(run_id: &str, calls: &[Call]) -> String {
    let allow: Vec<String> = calls
        .iter()
        .map(|call| {
            format!(
                "{{\"method\": {}, \"scheme\": {}, \"authority\": {}, \"path\": {}}}",
                json_string(&call.method),
                json_string(&call.scheme),
                json_string(&call.authority),
                json_string(&call.path)
            )
        })
        .collect();
    format!(
        "{{\"run_id\": {}, \"allow\": [{}]}}\n",
        json_string(run_id),
        allow.join(", ")
    )
}

fn token_record(run_id: &str, token: &str) -> String {
    format!(
        "{{\"run_id\": {}, \"token\": {}}}\n",
        json_string(run_id),
        json_string(token)
    )
}

/// The inputs of one run.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Inputs {
    /// The folder that holds run folders. It must exist.
    pub runs: PathBuf,
    pub task: String,
    pub calls: Vec<Call>,
    /// The token's latest-valid time, in whole seconds of Unix time.
    pub expires: u64,
    /// Read the random bytes from standard input, not from the OS's random source.
    pub random_from_stdin: bool,
}

/// What the rest of the lab needs to know about a started run. The signing key is not here.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Started {
    pub run_id: String,
    /// The public half of the run's key, which its gate checks tokens with.
    pub public_key: [u8; PUBLIC_KEY_BYTES],
}

/// Starts one run: makes the run id and then the run's signing key from `random`, seals the
/// slip, and writes `task.json`, `permission-slip.json` and `token.json` into a new folder
/// named by the run id under `inputs.runs`. The key is dropped when this returns, so nothing
/// can sign for the run afterwards.
///
/// Every check runs before the folder is made, so a refused input, a bad id or an expiry
/// that is not later than `now` leaves no folder. The folder must not exist yet.
pub fn start_run(inputs: &Inputs, random: &mut dyn Read, now: u64) -> Result<Started, Error> {
    let mut bytes = [0u8; RUN_ID_BYTES];
    let mut seed = [0u8; KEY_SEED_BYTES];
    random
        .read_exact(&mut bytes)
        .and_then(|()| random.read_exact(&mut seed))
        .map_err(|e| refused(format!("the random source: {e}")))?;
    let run_id = run_id_from_bytes(&bytes)?;
    let key = signing_key(&seed)?;
    let token = seal_slip(&key, &inputs.calls, &run_id, inputs.expires, now)?;
    let folder = inputs.runs.join(&run_id);
    fs::create_dir(&folder).map_err(|e| refused(format!("{}: {e}", folder.display())))?;
    for (name, contents) in [
        ("task.json", task_record(&run_id, &inputs.task)),
        ("permission-slip.json", slip_record(&run_id, &inputs.calls)),
        ("token.json", token_record(&run_id, &token)),
    ] {
        let path = folder.join(name);
        fs::write(&path, contents).map_err(|e| refused(format!("{}: {e}", path.display())))?;
    }
    Ok(Started {
        run_id,
        public_key: key.public_key(),
    })
}

pub const USAGE: &str = "\
principal -- start one run: make its run id, seal its permission-slip, write its first records

USAGE:
    principal --task FILE --slip FILE --expires SECONDS --out DIR [--random-from-stdin]

    --task FILE        the task as text (UTF-8, one trailing line ending dropped)
    --slip FILE        the permission-slip: {\"allow\": [{\"method\": ...,
                       \"scheme\": ..., \"authority\": ..., \"path\": ...}, ...]}
    --expires SECONDS  the token's latest-valid time, in whole seconds of Unix time;
                       it must be later than now
    --out DIR          an existing folder; the run folder is made inside it
    --random-from-stdin
                       read this run's 48 random bytes from standard input, not from
                       /dev/urandom; for Windows, and for the lab only, since whoever
                       writes them could make the signing key

Prints two lines: the run id, then the public half of the run's signing key as `ed25519:`
and 64 hex digits, for the gate's --principal-key. The secret half is never written or printed.
Exit code 0 on success, 1 if refused, 2 on a usage error.";

/// Reads the command line into [`Inputs`], reading the task and slip files.
pub fn parse_args(args: &[String]) -> Result<Inputs, Error> {
    let mut task = None;
    let mut slip = None;
    let mut expires = None;
    let mut out = None;
    let mut random_from_stdin = false;
    let mut rest = args.iter();
    while let Some(flag) = rest.next() {
        if flag == "--random-from-stdin" {
            if std::mem::replace(&mut random_from_stdin, true) {
                return Err(Error::Usage(format!("{flag} is given twice")));
            }
            continue;
        }
        let slot = match flag.as_str() {
            "--task" => &mut task,
            "--slip" => &mut slip,
            "--expires" => &mut expires,
            "--out" => &mut out,
            other => return Err(Error::Usage(format!("unknown argument {other:?}"))),
        };
        let value = rest
            .next()
            .ok_or_else(|| Error::Usage(format!("{flag} needs a value after it")))?;
        if slot.replace(value.clone()).is_some() {
            return Err(Error::Usage(format!("{flag} is given twice")));
        }
    }
    let need = |value: Option<String>, flag: &str| {
        value.ok_or_else(|| Error::Usage(format!("{flag} is required")))
    };
    let task_path = PathBuf::from(need(task, "--task")?);
    let slip_path = PathBuf::from(need(slip, "--slip")?);
    let expires = need(expires, "--expires")?;
    let runs = PathBuf::from(need(out, "--out")?);
    let expires = expires
        .parse::<u64>()
        .ok()
        .filter(|_| expires.bytes().all(|b| b.is_ascii_digit()))
        .ok_or_else(|| Error::Usage("--expires needs a whole number of seconds".to_string()))?;
    Ok(Inputs {
        runs,
        task: parse_task(&read_input(&task_path, "task")?)?,
        calls: parse_slip(&read_input(&slip_path, "slip")?)?,
        expires,
        random_from_stdin,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn json_string_escapes_quotes_backslashes_and_control_characters() {
        assert_eq!(json_string("a\"b\\c"), "\"a\\\"b\\\\c\"");
        assert_eq!(json_string("\n\r\t"), "\"\\n\\r\\t\"");
        assert_eq!(
            json_string("\u{1}\u{1f}\u{7f}"),
            "\"\\u0001\\u001f\\u007f\""
        );
        assert_eq!(json_string(" ~é"), "\" ~é\"");
    }

    #[test]
    fn the_key_id_starts_test_only() {
        assert!(KEY_ID.starts_with("test-only-"));
        assert_eq!(signing_key(&[7; 32]).unwrap().id().as_str(), KEY_ID);
    }
}
