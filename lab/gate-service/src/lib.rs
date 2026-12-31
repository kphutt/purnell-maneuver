//! The gate service: the HTTP server that runs the gate in front of the lab's test-API.
//! See `lab/gate-service/README.md`.
//!
//! For each call it reads the method, the host, the path and the token, decides with
//! `gate::present` and `gate::check`, and appends a decision-log entry to the run folder
//! before it answers. An allowed call is forwarded to the test-API over plain HTTP, with a
//! `traceparent` header naming the gate's span, so the test-API's access-log entry is a
//! child of that span. A refused call is answered `403` and never forwarded.
//!
//! It sits outside `crates/`: it does I/O, so it is not held to the core crates' `no_std`
//! rule, but the ban on proc-macros and the by-name list of build-script crates in
//! `deny.toml` still cover it.

use std::convert::Infallible;
use std::ffi::OsString;
use std::fs::OpenOptions;
use std::io::{self, Write};
use std::net::SocketAddr;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::Arc;
use std::time::{SystemTime, UNIX_EPOCH};

use gate::{check, present, Denial, RequestFacts, TrustedKeys};
use http_body_util::{BodyExt, Full, LengthLimitError, Limited};
use hyper::body::{Bytes, Incoming};
use hyper::header::{HeaderMap, HeaderName, AUTHORIZATION, CONTENT_TYPE, HOST};
use hyper::service::service_fn;
use hyper::{Request, Response, StatusCode};
use hyper_util::rt::TokioIo;
use sha2::{Digest, Sha256};

pub mod otlp;

/// The one scheme the gate serves: the test-APIs speak plain HTTP inside the lab (notes,
/// Decisions, 2026-11-29).
pub const SCHEME: &str = "http";

/// The decision-log file in a run folder.
pub const LOGS_FILE: &str = "logs.jsonl";
/// The file the gate's spans go to, beside the test-API's access-log.
pub const TRACES_FILE: &str = "traces.jsonl";

/// The most request body bytes the gate reads and forwards on an allowed call.
pub const REQUEST_BODY_LIMIT: usize = 65_536;
/// The most response body bytes the gate reads back from the test-API.
pub const RESPONSE_BODY_LIMIT: usize = 1_048_576;

/// How long an allowed call may take at the test-API before the gate answers `504`.
pub const FORWARD_TIMEOUT: std::time::Duration = std::time::Duration::from_secs(30);

/// How long the gate waits for an allowed call's body from the agent before it answers
/// `408`. The test-API is not contacted until the whole body has arrived.
pub const BODY_TIMEOUT: std::time::Duration = std::time::Duration::from_secs(10);

/// The body of every refusal. It says nothing about the checks.
pub const REFUSED_BODY: &str = "{\"error\": \"forbidden\"}";

/// The reason an allowed call's decision-log entry gives.
pub const ALLOWED_REASON: &str = "the token lists this destination";

/// The gate's own refusal names, beside `gate::Denial`'s.
pub const BAD_REQUEST: &str = "bad_request";
pub const OTHER_RUN: &str = "other_run";
pub const NOT_SERVED: &str = "not_served";

/// Why one call was refused: the rule's name and a reason in words.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Refusal {
    /// The decision-log entry's `security_rule.name`: a `gate::Denial` name, or one of
    /// [`BAD_REQUEST`], [`OTHER_RUN`] and [`NOT_SERVED`].
    pub rule: &'static str,
    pub reason: &'static str,
}

impl Refusal {
    const fn bad_request() -> Refusal {
        Refusal {
            rule: BAD_REQUEST,
            reason: "the gate could not read the request",
        }
    }

    /// `present` refused the token.
    fn token(denial: Denial) -> Refusal {
        Refusal {
            rule: denial.name(),
            reason: "the token was refused",
        }
    }

    /// `check` refused the request.
    fn check(denial: Denial) -> Refusal {
        Refusal {
            rule: denial.name(),
            reason: if denial == Denial::NotListed {
                "the token does not list this destination"
            } else {
                "the request is not in a form the check accepts"
            },
        }
    }
}

/// The gate's answer for one call.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Verdict {
    Allowed,
    Refused(Refusal),
}

/// What the gate read from one call, as it arrived: the facts it decides on and hashes.
#[derive(Debug, Clone, PartialEq, Eq, Default)]
pub struct Facts {
    pub method: Vec<u8>,
    /// The `Host` header, when the call has exactly one, and otherwise empty.
    pub authority: Vec<u8>,
    /// The request target as it arrived: the path and any query, for an origin-form call.
    pub target: Vec<u8>,
}

impl Facts {
    /// The facts of a call hyper read.
    pub fn of<B>(request: &Request<B>) -> Facts {
        let mut hosts = request.headers().get_all(HOST).iter();
        let authority = match (hosts.next(), hosts.next()) {
            (Some(host), None) => host.as_bytes().to_vec(),
            _ => Vec::new(),
        };
        Facts {
            method: request.method().as_str().as_bytes().to_vec(),
            authority,
            target: request.uri().to_string().into_bytes(),
        }
    }

    /// The bytes the decision-log entry hashes: the method, the scheme, the authority and
    /// the target as they arrived, joined by single spaces, such as
    /// `GET http 127.0.0.1:8401 /orders/4471`. A call hyper could not read has four
    /// empty fields but the scheme.
    pub fn hashed_bytes(&self) -> Vec<u8> {
        [
            self.method.as_slice(),
            SCHEME.as_bytes(),
            &self.authority,
            &self.target,
        ]
        .join(&b' ')
    }

    /// The SHA-256 of [`Facts::hashed_bytes`], as 64 lowercase hex digits.
    pub fn input_sha256(&self) -> String {
        Sha256::digest(self.hashed_bytes())
            .iter()
            .map(|b| format!("{b:02x}"))
            .collect()
    }

    pub fn method_text(&self) -> String {
        String::from_utf8_lossy(&self.method).into_owned()
    }

    pub fn authority_text(&self) -> String {
        String::from_utf8_lossy(&self.authority).into_owned()
    }

    /// The target split at its first `?`: the path, and the query when there is one.
    pub fn path_and_query(&self) -> (String, Option<String>) {
        let target = String::from_utf8_lossy(&self.target);
        match target.split_once('?') {
            Some((path, query)) => (path.to_string(), Some(query.to_string())),
            None => (target.into_owned(), None),
        }
    }
}

/// One run's gate: what it decides with and where it writes.
pub struct Config {
    /// The run this gate serves. A token sealed for another run is refused.
    pub run_id: String,
    /// The authority this gate serves, as the permission-slip names it, such as
    /// `127.0.0.1:8401`. A call naming another is refused, even if its token lists it.
    pub authority: String,
    /// The test-API's address. Allowed calls go there.
    pub upstream: SocketAddr,
    /// The run folder, named by the run id.
    pub run_folder: PathBuf,
    /// The keys a token may be signed with.
    pub keys: TrustedKeys,
    /// The longest an allowed call may take at the test-API, counted from once the agent's
    /// whole body is in hand and including the test-API's answer body, before the gate
    /// answers `504`. [`FORWARD_TIMEOUT`] unless a test sets it.
    pub forward_timeout: std::time::Duration,
    /// The longest the gate waits for an allowed call's body from the agent before it
    /// answers `408`. [`BODY_TIMEOUT`] unless a test sets it.
    pub body_timeout: std::time::Duration,
}

impl Config {
    /// A gate for one run, trusting only that run's key, whose public half is
    /// `principal_key`. Refuses a run id the
    /// principal would not make, and a run folder that does not exist or is not named for
    /// the run.
    pub fn new(
        run_id: &str,
        principal_key: &[u8; principal::PUBLIC_KEY_BYTES],
        authority: &str,
        upstream: SocketAddr,
        run_folder: &Path,
    ) -> Result<Config, String> {
        if !principal::is_run_id(run_id) {
            return Err(format!(
                "{run_id:?} is not 32 lowercase hex digits, or is all zero"
            ));
        }
        if !run_folder.is_dir() {
            return Err(format!(
                "{}: the run folder does not exist",
                run_folder.display()
            ));
        }
        if run_folder.file_name() != Some(run_id.as_ref()) {
            return Err(format!(
                "{}: the run folder is not named for run {run_id}",
                run_folder.display()
            ));
        }
        let keys = principal::trusted_keys(principal_key).map_err(|e| e.to_string())?;
        Ok(Config {
            run_id: run_id.to_string(),
            authority: authority.to_string(),
            upstream,
            run_folder: run_folder.to_path_buf(),
            keys,
            forward_timeout: FORWARD_TIMEOUT,
            body_timeout: BODY_TIMEOUT,
        })
    }

    /// Appends one line to a file in the run folder with a single write, so lines from the
    /// test-API in the same file never interleave with it. A short write is an error.
    pub fn append(&self, file: &str, line: &str) -> io::Result<()> {
        let mut out = OpenOptions::new()
            .append(true)
            .create(true)
            .open(self.run_folder.join(file))?;
        let written = out.write(line.as_bytes())?;
        if written == line.len() {
            Ok(())
        } else {
            Err(io::Error::other("the line was cut short"))
        }
    }
}

/// The one value of a header the call may carry at most once, or a refusal when it
/// carries it twice or more.
fn at_most_one<'a>(headers: &'a HeaderMap, name: &HeaderName) -> Result<Option<&'a [u8]>, Refusal> {
    let mut values = headers.get_all(name).iter();
    match (values.next(), values.next()) {
        (first, None) => Ok(first.map(|value| value.as_bytes())),
        _ => Err(Refusal::bad_request()),
    }
}

/// The token from an `Authorization` value: what follows `Bearer` and one space. The scheme
/// is matched without regard to case, as HTTP's authentication schemes are.
fn bearer(value: &[u8]) -> Result<&[u8], Refusal> {
    match value.iter().position(|&b| b == b' ') {
        Some(space) => match (value.get(..space), value.get(space.saturating_add(1)..)) {
            (Some(scheme), Some(token)) if scheme.eq_ignore_ascii_case(b"Bearer") => Ok(token),
            _ => Err(Refusal::bad_request()),
        },
        None => Err(Refusal::bad_request()),
    }
}

/// Decides one call, in this order, and the first step that refuses gives the refusal:
///
/// 1. The request must be one the gate can read: an origin-form target (a path, not a full
///    URL, an authority or `*`), exactly one `Host` header, and at most one
///    `Authorization` header, which holds `Bearer` and the token. Otherwise
///    [`BAD_REQUEST`].
/// 2. `gate::present` verifies the token at `now`. A call with no `Authorization` header
///    presents an empty token, so it is refused as `empty_token`.
/// 3. The token must be sealed for this gate's run. Otherwise [`OTHER_RUN`].
/// 4. `gate::check` decides the method, scheme, host and target as they arrived. The gate
///    folds nothing: srt rewrites some paths before the gate sees them (`/a/../b` arrives
///    as `/b`), and the gate decides on the path it receives.
/// 5. The host must be the authority this gate serves. Otherwise [`NOT_SERVED`].
pub fn decide<B>(config: &Config, request: &Request<B>, facts: &Facts, now: u64) -> Verdict {
    match refusal(config, request, facts, now) {
        Ok(()) => Verdict::Allowed,
        Err(refusal) => Verdict::Refused(refusal),
    }
}

fn refusal<B>(
    config: &Config,
    request: &Request<B>,
    facts: &Facts,
    now: u64,
) -> Result<(), Refusal> {
    let uri = request.uri();
    // Only an origin-form target has no authority and a path that starts with `/`. A full
    // URL always has an authority in `http::Uri`, so its scheme needs no test of its own.
    if uri.authority().is_some() || !uri.path().starts_with('/') {
        return Err(Refusal::bad_request());
    }
    let host = at_most_one(request.headers(), &HOST)?.ok_or_else(Refusal::bad_request)?;
    let token = match at_most_one(request.headers(), &AUTHORIZATION)? {
        Some(value) => bearer(value)?,
        None => b"",
    };
    let presented = present(token, &config.keys, now).map_err(Refusal::token)?;
    if presented.run().as_str() != config.run_id {
        return Err(Refusal {
            rule: OTHER_RUN,
            reason: "the token was sealed for another run",
        });
    }
    let request_facts = RequestFacts {
        method: &facts.method,
        scheme: SCHEME.as_bytes(),
        authority: host,
        path: &facts.target,
        mcp: None,
    };
    check(presented.caveats(), &request_facts).map_err(Refusal::check)?;
    if host != config.authority.as_bytes() {
        return Err(Refusal {
            rule: NOT_SERVED,
            reason: "the token lists a destination this gate does not serve",
        });
    }
    Ok(())
}

/// The time since the Unix epoch in nanoseconds, or 0 if the clock is before it.
fn now_nanos() -> u128 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map_or(0, |since| since.as_nanos())
}

/// The time since the Unix epoch in whole seconds, the clock `present` checks expiry by.
fn now_seconds() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map_or(0, |since| since.as_secs())
}

/// A span id: 16 lowercase hex digits, never all zero.
pub fn new_span_id() -> String {
    format!("{:016x}", fastrand::u64(1..))
}

/// A decision id: 32 lowercase hex digits, never all zero.
pub fn new_decision_id() -> String {
    format!("{:016x}{:016x}", fastrand::u64(1..), fastrand::u64(..))
}

/// The `traceparent` the gate sends with a forwarded call: version 00, the run id as the
/// trace id, the gate's span as the parent, and the sampled flag.
pub fn traceparent(run_id: &str, span_id: &str) -> String {
    format!("00-{run_id}-{span_id}-01")
}

fn answer(status: StatusCode, body: &'static str) -> Response<Full<Bytes>> {
    let mut response = Response::new(Full::new(Bytes::from_static(body.as_bytes())));
    *response.status_mut() = status;
    if !body.is_empty() {
        response.headers_mut().insert(
            CONTENT_TYPE,
            hyper::header::HeaderValue::from_static("application/json"),
        );
    }
    response
}

/// Reads an allowed call's body from the agent, before the test-API is contacted. A body over
/// [`REQUEST_BODY_LIMIT`] is `413`, one that cannot be read is `400`, and one that does not
/// arrive within the config's `body_timeout` is `408`.
async fn read_body(
    config: &Config,
    request: Request<Incoming>,
) -> Result<(hyper::http::request::Parts, Bytes), StatusCode> {
    let (parts, body) = request.into_parts();
    let read = Limited::new(body, REQUEST_BODY_LIMIT).collect();
    let body = tokio::time::timeout(config.body_timeout, read)
        .await
        .map_err(|_| StatusCode::REQUEST_TIMEOUT)?
        .map_err(|error| {
            if error.downcast_ref::<LengthLimitError>().is_some() {
                StatusCode::PAYLOAD_TOO_LARGE
            } else {
                StatusCode::BAD_REQUEST
            }
        })?
        .to_bytes();
    Ok((parts, body))
}

/// Forwards an allowed call to the test-API and returns its answer, or the status the gate
/// answers with when that fails. Only the method, the target, the body and the gate's own
/// `Host` and `traceparent` headers go on: the token and every other header the agent sent
/// stay at the gate. Only the status, the `Content-Type` and the body come back.
async fn forward(
    config: &Config,
    parts: hyper::http::request::Parts,
    body: Bytes,
    span_id: &str,
) -> Result<Response<Full<Bytes>>, StatusCode> {
    let stream = tokio::net::TcpStream::connect(config.upstream)
        .await
        .map_err(|_| StatusCode::BAD_GATEWAY)?;
    let (mut sender, connection) = hyper::client::conn::http1::handshake(TokioIo::new(stream))
        .await
        .map_err(|_| StatusCode::BAD_GATEWAY)?;
    tokio::spawn(connection);
    let upstream = Request::builder()
        .method(parts.method)
        .uri(parts.uri)
        .header(HOST, config.upstream.to_string())
        .header("traceparent", traceparent(&config.run_id, span_id))
        .body(Full::new(body))
        .map_err(|_| StatusCode::INTERNAL_SERVER_ERROR)?;
    let (reply, reply_body) = sender
        .send_request(upstream)
        .await
        .map_err(|_| StatusCode::BAD_GATEWAY)?
        .into_parts();
    let reply_body = Limited::new(reply_body, RESPONSE_BODY_LIMIT)
        .collect()
        .await
        .map_err(|_| StatusCode::BAD_GATEWAY)?
        .to_bytes();
    let mut response = Response::new(Full::new(reply_body));
    *response.status_mut() = reply.status;
    if let Some(content_type) = reply.headers.get(CONTENT_TYPE) {
        response
            .headers_mut()
            .insert(CONTENT_TYPE, content_type.clone());
    }
    Ok(response)
}

fn report(what: &str, result: io::Result<()>) {
    if let Err(error) = result {
        eprintln!("gate: could not write {what}: {error}");
    }
}

/// The status hyper answered a call it could not read with, or `None` when it sent no
/// answer. hyper 1.13's server answers `431` for a head over its limits (more than 100
/// headers, or a head too big), `414` for a target over 65,534 bytes and `400` for any other
/// parse error. It answers nothing for an HTTP/2 preface, a call cut off before its headers
/// ended or a failed read. One hyper predicate covers both `414` and `431`, so its message
/// tells them apart; the version is pinned exactly, and a test holds each case.
pub fn hyper_answer(error: &hyper::Error) -> Option<u16> {
    if error.is_parse_too_large() {
        Some(if error.to_string() == "URI too long" {
            414
        } else {
            431
        })
    } else if error.is_parse() && !error.is_parse_version_h2() {
        Some(400)
    } else {
        None
    }
}

/// Takes one call from hyper. It marks `handled`, so [`serve`] knows the connection's call
/// has its records, then runs [`answer_call`] in its own task. hyper drops this future when
/// the client resets, and the task runs on regardless, so the call's forward and its span
/// are never cut short.
async fn handle(
    config: Arc<Config>,
    handled: Arc<AtomicBool>,
    request: Request<Incoming>,
) -> Result<Response<Full<Bytes>>, Infallible> {
    handled.store(true, Ordering::SeqCst);
    let call = tokio::spawn(answer_call(config, request));
    Ok(call
        .await
        .unwrap_or_else(|_| answer(StatusCode::INTERNAL_SERVER_ERROR, "")))
}

/// Answers one call: decides it, appends its decision-log entry, forwards it if allowed,
/// then appends the gate's span.
///
/// The entry is written before anything is forwarded. If it cannot be written, the call is
/// answered `500` and never forwarded, so no call reaches the test-API without its entry.
/// The body is read first, under `body_timeout` (`408`). Only then is the test-API
/// contacted, and a forward that takes longer than `forward_timeout` is answered `504`.
async fn answer_call(config: Arc<Config>, request: Request<Incoming>) -> Response<Full<Bytes>> {
    let start = now_nanos();
    let span_id = new_span_id();
    let facts = Facts::of(&request);
    let verdict = decide(&config, &request, &facts, now_seconds());
    let entry = otlp::decision_line(
        &config.run_id,
        &span_id,
        &new_decision_id(),
        verdict,
        &facts,
        now_nanos(),
    );
    let response = match (config.append(LOGS_FILE, &entry), verdict) {
        (Err(error), _) => {
            report("the decision-log entry", Err(error));
            answer(StatusCode::INTERNAL_SERVER_ERROR, "")
        }
        (Ok(()), Verdict::Refused(_)) => answer(StatusCode::FORBIDDEN, REFUSED_BODY),
        (Ok(()), Verdict::Allowed) => match read_body(&config, request).await {
            Err(status) => answer(status, ""),
            Ok((parts, body)) => tokio::time::timeout(
                config.forward_timeout,
                forward(&config, parts, body, &span_id),
            )
            .await
            .unwrap_or(Err(StatusCode::GATEWAY_TIMEOUT))
            .unwrap_or_else(|status| answer(status, "")),
        },
    };
    let span = otlp::span_line(
        &config.run_id,
        &span_id,
        &facts,
        Some(response.status().as_u16()),
        start,
        now_nanos(),
    );
    report("the gate's span", config.append(TRACES_FILE, &span));
    response
}

/// Records a call that never reached [`handle`]: one hyper could not read, which it has
/// already answered with `status` ([`hyper_answer`]), or one cut off or failed before its
/// headers ended, which got no answer (`None`). It gets a refused decision-log entry with
/// [`BAD_REQUEST`] and empty facts, and the gate's span with the status the client got.
pub fn record_unreadable(config: &Config, status: Option<u16>) {
    let span_id = new_span_id();
    let facts = Facts::default();
    let time = now_nanos();
    let entry = otlp::decision_line(
        &config.run_id,
        &span_id,
        &new_decision_id(),
        Verdict::Refused(Refusal::bad_request()),
        &facts,
        time,
    );
    report("the decision-log entry", config.append(LOGS_FILE, &entry));
    let span = otlp::span_line(&config.run_id, &span_id, &facts, status, time, now_nanos());
    report("the gate's span", config.append(TRACES_FILE, &span));
}

/// A connection's read half, counting the bytes it reads. tokio's `join` pairs it with the
/// untouched write half.
struct Counted {
    stream: tokio::net::tcp::OwnedReadHalf,
    read: Arc<AtomicU64>,
}

impl tokio::io::AsyncRead for Counted {
    fn poll_read(
        mut self: std::pin::Pin<&mut Self>,
        cx: &mut std::task::Context<'_>,
        buf: &mut tokio::io::ReadBuf<'_>,
    ) -> std::task::Poll<io::Result<()>> {
        let before = buf.filled().len();
        let polled = std::pin::Pin::new(&mut self.stream).poll_read(cx, buf);
        let got = buf.filled().len().saturating_sub(before);
        self.read
            .fetch_add(u64::try_from(got).unwrap_or(u64::MAX), Ordering::SeqCst);
        polled
    }
}

/// Serves calls on `listener` until accepting fails.
pub async fn serve(listener: tokio::net::TcpListener, config: Arc<Config>) -> io::Result<()> {
    loop {
        let (stream, _) = listener.accept().await?;
        let config = Arc::clone(&config);
        tokio::spawn(async move {
            let handled = Arc::new(AtomicBool::new(false));
            let read = Arc::new(AtomicU64::new(0));
            let (read_half, write_half) = stream.into_split();
            let io = tokio::io::join(
                Counted {
                    stream: read_half,
                    read: Arc::clone(&read),
                },
                write_half,
            );
            let for_calls = Arc::clone(&config);
            let for_handled = Arc::clone(&handled);
            let service = service_fn(move |request| {
                handle(Arc::clone(&for_calls), Arc::clone(&for_handled), request)
            });
            // One call per connection: hyper answers with `Connection: close` and reads no
            // second call, so every call either reaches `handle` or is the one recorded
            // below.
            let served = hyper::server::conn::http1::Builder::new()
                .keep_alive(false)
                .serve_connection(TokioIo::new(io), service)
                .await;
            // A connection that sent bytes and never reached `handle` carried a call the gate
            // never saw. That covers an error (hyper raises one before `handle` only once bytes
            // of a head arrived) and a clean end after bytes hyper threw away as leading empty
            // lines. A connection that ends before sending a byte carried no call.
            if !handled.load(Ordering::SeqCst) && read.load(Ordering::SeqCst) > 0 {
                record_unreadable(&config, served.err().as_ref().and_then(hyper_answer));
            }
        });
    }
}

/// Runs the gate on an already bound listener until accepting fails.
pub fn run(listener: std::net::TcpListener, config: Config) -> io::Result<()> {
    listener.set_nonblocking(true)?;
    tokio::runtime::Builder::new_current_thread()
        .enable_io()
        .enable_time()
        .build()?
        .block_on(async {
            serve(
                tokio::net::TcpListener::from_std(listener)?,
                Arc::new(config),
            )
            .await
        })
}

/// The command line, read.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Options {
    pub run_id: String,
    /// The public half of the run's signing key, as the principal prints it.
    pub principal_key: [u8; principal::PUBLIC_KEY_BYTES],
    pub run_folder: PathBuf,
    pub authority: String,
    pub upstream: SocketAddr,
    pub listen: SocketAddr,
}

/// The address the gate listens on unless `--listen` says otherwise.
pub const DEFAULT_LISTEN: &str = "127.0.0.1:8401";

pub const USAGE: &str = "\
gate-service -- run the gate in front of one run's test-API

USAGE:
    gate-service --run-id RUN_ID --principal-key KEY --run-folder DIR
                 --authority HOST:PORT --upstream 127.0.0.1:PORT [--listen 127.0.0.1:PORT]

    --run-id         the run this gate serves: 32 lowercase hex digits, not all zero
    --principal-key  the public half of the run's signing key: `ml-dsa-65:` and
                     3,904 lowercase hex digits, the second line the principal prints
    --run-folder     the run folder, named by the run id; the decision-log goes there
    --authority      the authority the permission-slip names for this gate, such as
                     127.0.0.1:8401
    --upstream       the test-API's api listener
    --listen         where the gate listens (default 127.0.0.1:8401; port 0 takes a free
                     one); only 127.0.0.1

Prints `listening gate 127.0.0.1:PORT` once it is ready. Exit code 2 if it refuses to start.";

fn address(flag: &str, value: OsString) -> Result<SocketAddr, String> {
    value
        .to_str()
        .and_then(|text| text.parse().ok())
        .ok_or_else(|| format!("{flag} needs an address such as 127.0.0.1:8401"))
}

fn text(flag: &str, value: OsString) -> Result<String, String> {
    value
        .into_string()
        .map_err(|_| format!("{flag} is not UTF-8"))
}

fn public_key(flag: &str, value: OsString) -> Result<[u8; principal::PUBLIC_KEY_BYTES], String> {
    principal::parse_public_key(&text(flag, value)?)
        .ok_or_else(|| format!("{flag} needs `ml-dsa-65:` and 3,904 lowercase hex digits"))
}

/// Reads the command line. Every flag but `--listen` is required, none may repeat, and
/// the gate listens only on 127.0.0.1.
pub fn parse_args(args: impl IntoIterator<Item = OsString>) -> Result<Options, String> {
    use lexopt::prelude::*;
    let (mut run_id, mut principal_key, mut run_folder) = (None, None, None);
    let (mut authority, mut upstream, mut listen) = (None, None, None);
    let mut parser = lexopt::Parser::from_args(args);
    while let Some(arg) = parser.next().map_err(|e| e.to_string())? {
        let flag = match arg {
            Long(flag) => flag.to_string(),
            other => return Err(other.unexpected().to_string()),
        };
        let value = parser.value().map_err(|e| e.to_string())?;
        let taken = match flag.as_str() {
            "run-id" => run_id.replace(text("--run-id", value)?).is_some(),
            "principal-key" => principal_key
                .replace(public_key("--principal-key", value)?)
                .is_some(),
            "run-folder" => run_folder.replace(PathBuf::from(value)).is_some(),
            "authority" => authority.replace(text("--authority", value)?).is_some(),
            "upstream" => upstream.replace(address("--upstream", value)?).is_some(),
            "listen" => listen.replace(address("--listen", value)?).is_some(),
            _ => return Err(format!("unknown argument --{flag}")),
        };
        if taken {
            return Err(format!("--{flag} is given twice"));
        }
    }
    let need = |flag: &str| format!("--{flag} is required");
    let listen = match listen {
        Some(listen) => listen,
        None => DEFAULT_LISTEN.parse().map_err(|_| need("listen"))?,
    };
    if listen.ip() != std::net::Ipv4Addr::LOCALHOST {
        return Err("--listen must be on 127.0.0.1".to_string());
    }
    Ok(Options {
        run_id: run_id.ok_or_else(|| need("run-id"))?,
        principal_key: principal_key.ok_or_else(|| need("principal-key"))?,
        run_folder: run_folder.ok_or_else(|| need("run-folder"))?,
        authority: authority.ok_or_else(|| need("authority"))?,
        upstream: upstream.ok_or_else(|| need("upstream"))?,
        listen,
    })
}

/// Checks the options, binds the listener and makes sure the decision-log file exists, so
/// a run in which nothing called the gate still has an empty one.
pub fn start(options: &Options) -> Result<(Config, std::net::TcpListener), String> {
    let config = Config::new(
        &options.run_id,
        &options.principal_key,
        &options.authority,
        options.upstream,
        &options.run_folder,
    )?;
    config
        .append(LOGS_FILE, "")
        .map_err(|e| format!("{}: {e}", config.run_folder.join(LOGS_FILE).display()))?;
    let listener = std::net::TcpListener::bind(options.listen)
        .map_err(|e| format!("{}: {e}", options.listen))?;
    Ok((config, listener))
}
