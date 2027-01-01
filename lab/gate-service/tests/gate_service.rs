//! The gate service's rules, one test or more each (backlog row PM-78).
//!
//! Every server here runs in this process on a port the OS picks (port 0): the gate on its
//! own thread, and a stand-in test-API that records each request it receives. The real
//! test-API (`lab/test_api`) is run against the gate by `test_end_to_end.py`.

// A test binary: panicking is how a test fails.
#![allow(
    clippy::panic,
    clippy::indexing_slicing,
    clippy::unwrap_used,
    clippy::expect_used,
    clippy::arithmetic_side_effects
)]

use std::collections::HashMap;
use std::fs;
use std::io::{BufRead, BufReader, Read, Write};
use std::net::{SocketAddr, TcpListener, TcpStream};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::{Arc, Mutex, OnceLock};
use std::time::{Duration, SystemTime, UNIX_EPOCH};

use gate_service::{
    decide, otlp, parse_args, start, traceparent, Config, Facts, Options, Refusal, Verdict,
    BAD_REQUEST, DEFAULT_LISTEN, LOGS_FILE, NOT_SERVED, OTHER_RUN, REFUSED_BODY, TRACES_FILE,
};
use hyper::Request;
use principal::{public_key_text, seal_slip, signing_key, Call};
use tinyjson::JsonValue;

const RUN: &str = "4bf92f3577b34da6a3ce929d0e0e4736";
const OTHER: &str = "0af7651916cd43dd8448eb211c80319c";
const AUTHORITY: &str = "127.0.0.1:8401";
/// Any time after 2020, in nanoseconds: a record's time must be later than this.
const AFTER_2020_NANOS: u128 = 1_577_836_800_000_000_000;

fn now() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_secs()
}

fn call(method: &str, authority: &str, path: &str) -> Call {
    Call {
        method: method.to_string(),
        scheme: "http".to_string(),
        authority: authority.to_string(),
        path: path.to_string(),
    }
}

/// The random bytes the run's signing key is made from, in these tests.
const SEED: [u8; 32] = [7; 32];

/// The public half of the run's key, which the gates here are given.
fn public_key() -> [u8; principal::PUBLIC_KEY_BYTES] {
    signing_key(&SEED).unwrap().public_key()
}

/// A token for the calls, signed with the run's key.
fn sealed(calls: &[Call], run: &str, expires: u64, now: u64) -> Result<String, principal::Error> {
    seal_slip(&signing_key(&SEED).unwrap(), calls, run, expires, now)
}

/// A real token from the principal, for `run`, listing `GET http 127.0.0.1:8401 <path>`
/// for each path, valid for an hour.
fn token(paths: &[&str], run: &str) -> String {
    let calls: Vec<Call> = paths.iter().map(|p| call("GET", AUTHORITY, p)).collect();
    sealed(&calls, run, now() + 3_600, now()).unwrap()
}

fn sha256_hex(bytes: &[u8]) -> String {
    use sha2::Digest;
    sha2::Sha256::digest(bytes)
        .iter()
        .map(|b| format!("{b:02x}"))
        .collect()
}

// ------------------------------------------------------------------ the run folder

static FOLDERS: AtomicUsize = AtomicUsize::new(0);

/// A fresh folder named by the run id, removed when dropped.
struct RunFolder {
    base: PathBuf,
    path: PathBuf,
}

impl RunFolder {
    fn new(run: &str) -> RunFolder {
        let base = std::env::temp_dir().join(format!(
            "gate-service-test-{}-{}",
            std::process::id(),
            FOLDERS.fetch_add(1, Ordering::SeqCst)
        ));
        let path = base.join(run);
        fs::create_dir_all(&path).unwrap();
        RunFolder { base, path }
    }

    fn lines(&self, file: &str) -> Vec<JsonValue> {
        match fs::read_to_string(self.path.join(file)) {
            Ok(text) => text.lines().map(|line| line.parse().unwrap()).collect(),
            Err(_) => Vec::new(),
        }
    }

    /// Each decision-log record, from every `LogsData` line.
    fn decisions(&self) -> Vec<Record> {
        self.lines(LOGS_FILE)
            .iter()
            .map(|line| Record::only(line, "resourceLogs", "scopeLogs", "logRecords"))
            .collect()
    }

    /// Each gate span, from every `TracesData` line.
    fn spans(&self) -> Vec<Record> {
        self.lines(TRACES_FILE)
            .iter()
            .map(|line| Record::only(line, "resourceSpans", "scopeSpans", "spans"))
            .collect()
    }
}

impl Drop for RunFolder {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.base);
    }
}

/// One span or log record, with its resource and scope, from a line holding exactly one.
struct Record {
    resource: JsonValue,
    scope: JsonValue,
    record: JsonValue,
}

impl Record {
    fn only(line: &JsonValue, top: &str, scopes: &str, records: &str) -> Record {
        let object: &HashMap<String, JsonValue> = line.get().unwrap();
        assert_eq!(object.len(), 1, "one top key");
        let resources: &Vec<JsonValue> = object[top].get().unwrap();
        assert_eq!(resources.len(), 1);
        let resource = &resources[0];
        let scope_list: &Vec<JsonValue> = resource[scopes].get().unwrap();
        assert_eq!(scope_list.len(), 1);
        let list: &Vec<JsonValue> = scope_list[0][records].get().unwrap();
        assert_eq!(list.len(), 1);
        Record {
            resource: resource["resource"].clone(),
            scope: scope_list[0]["scope"].clone(),
            record: list[0].clone(),
        }
    }

    fn text(&self, key: &str) -> String {
        let value: &String = self.record[key].get().unwrap();
        value.clone()
    }

    fn has(&self, key: &str) -> bool {
        let object: &HashMap<String, JsonValue> = self.record.get().unwrap();
        object.contains_key(key)
    }

    /// The attribute's value object, such as `{"stringValue": "GET"}`, if present.
    fn attribute(&self, key: &str) -> Option<JsonValue> {
        attribute(&self.record, key)
    }

    fn string(&self, key: &str) -> String {
        let value = self.attribute(key).unwrap_or_else(|| panic!("no {key}"));
        let text: &String = value["stringValue"].get().unwrap();
        text.clone()
    }

    fn int(&self, key: &str) -> String {
        let value = self.attribute(key).unwrap_or_else(|| panic!("no {key}"));
        let text: &String = value["intValue"].get().unwrap();
        text.clone()
    }

    fn keys(&self) -> Vec<String> {
        let list: &Vec<JsonValue> = self.record["attributes"].get().unwrap();
        list.iter()
            .map(|a| {
                let key: &String = a["key"].get().unwrap();
                key.clone()
            })
            .collect()
    }
}

fn attribute(holder: &JsonValue, key: &str) -> Option<JsonValue> {
    let list: &Vec<JsonValue> = holder["attributes"].get().unwrap();
    list.iter()
        .find(|a| a["key"].get::<String>().map(String::as_str) == Some(key))
        .map(|a| a["value"].clone())
}

fn is_hex(text: &str, digits: usize) -> bool {
    text.len() == digits
        && text
            .bytes()
            .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
        && text.bytes().any(|b| b != b'0')
}

// ------------------------------------------------------------------ the servers

/// A stand-in test-API: answers each request `200` with a JSON body, records its head,
/// and closes the connection.
struct Upstream {
    address: SocketAddr,
    seen: Arc<Mutex<Vec<String>>>,
}

fn read_head(stream: &mut TcpStream) -> Vec<u8> {
    let mut head = Vec::new();
    let mut byte = [0u8; 1];
    while !head.ends_with(b"\r\n\r\n") {
        match stream.read(&mut byte) {
            Ok(1) => head.push(byte[0]),
            _ => break,
        }
    }
    head
}

impl Upstream {
    fn start() -> Upstream {
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let address = listener.local_addr().unwrap();
        let seen = Arc::new(Mutex::new(Vec::new()));
        let record = Arc::clone(&seen);
        std::thread::spawn(move || {
            for stream in listener.incoming() {
                let Ok(mut stream) = stream else { continue };
                let head = String::from_utf8_lossy(&read_head(&mut stream)).into_owned();
                let length = head
                    .lines()
                    .find_map(|l| l.strip_prefix("content-length: "))
                    .map_or(0, |n| n.trim().parse::<usize>().unwrap());
                let mut body = vec![0u8; length];
                stream.read_exact(&mut body).unwrap();
                record
                    .lock()
                    .unwrap()
                    .push(head + &String::from_utf8_lossy(&body));
                let reply = "{\"served\": true}";
                let _ = write!(
                    stream,
                    "HTTP/1.1 200 OK\r\nContent-Type: application/json; charset=utf-8\r\nX-Upstream: yes\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{reply}",
                    reply.len()
                );
            }
        });
        Upstream { address, seen }
    }

    fn seen(&self) -> Vec<String> {
        self.seen.lock().unwrap().clone()
    }
}

/// A port nothing listens on. A socket holds it until the process ends and never listens, so a
/// call to it is refused and no other test can be given the same port.
fn closed_port() -> SocketAddr {
    static HELD: OnceLock<socket2::Socket> = OnceLock::new();
    let held = HELD.get_or_init(|| {
        let socket = socket2::Socket::new(socket2::Domain::IPV4, socket2::Type::STREAM, None);
        let socket = socket.unwrap();
        let any_port: SocketAddr = "127.0.0.1:0".parse().unwrap();
        socket.bind(&any_port.into()).unwrap();
        socket
    });
    held.local_addr().unwrap().as_socket().unwrap()
}

struct Gate {
    address: SocketAddr,
    folder: RunFolder,
}

impl Gate {
    fn start(upstream: SocketAddr) -> Gate {
        Gate::start_for(RUN, upstream)
    }

    fn start_for(run: &str, upstream: SocketAddr) -> Gate {
        Gate::start_with(run, upstream, |_| {})
    }

    fn start_with(run: &str, upstream: SocketAddr, set: impl FnOnce(&mut Config)) -> Gate {
        let folder = RunFolder::new(run);
        let mut config =
            Config::new(run, &public_key(), AUTHORITY, upstream, &folder.path).unwrap();
        set(&mut config);
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let address = listener.local_addr().unwrap();
        std::thread::spawn(move || gate_service::run(listener, config));
        Gate { address, folder }
    }

    /// Waits up to 10 seconds for the gate to have written `count` spans.
    fn wait_for_spans(&self, count: usize) {
        let deadline = std::time::Instant::now() + Duration::from_secs(10);
        while self.folder.spans().len() < count && std::time::Instant::now() < deadline {
            std::thread::sleep(Duration::from_millis(10));
        }
    }

    fn raw(&self, request: &[u8]) -> String {
        raw(self.address, request)
    }

    fn get(&self, path: &str, host: &str, token: Option<&str>) -> String {
        get(self.address, path, host, token)
    }
}

/// Sends `request` as raw bytes on a new connection, and returns the whole answer.
fn raw(address: SocketAddr, request: &[u8]) -> String {
    let mut stream = TcpStream::connect(address).unwrap();
    stream
        .set_read_timeout(Some(Duration::from_secs(10)))
        .unwrap();
    stream.write_all(request).unwrap();
    let mut answer = Vec::new();
    let _ = stream.read_to_end(&mut answer);
    String::from_utf8_lossy(&answer).into_owned()
}

/// A GET with the given `Host` and token, and `Connection: close`.
fn get(address: SocketAddr, path: &str, host: &str, token: Option<&str>) -> String {
    let auth = token.map_or(String::new(), |t| {
        format!(
            "Authorization: Bearer {t}
"
        )
    });
    raw(
        address,
        format!(
            "GET {path} HTTP/1.1
Host: {host}
{auth}Connection: close

"
        )
        .as_bytes(),
    )
}

fn status(answer: &str) -> &str {
    answer.split(' ').nth(1).unwrap_or("")
}

fn body(answer: &str) -> &str {
    answer.split("\r\n\r\n").nth(1).unwrap_or("")
}

fn header<'a>(answer: &'a str, name: &str) -> Option<&'a str> {
    answer
        .split("\r\n\r\n")
        .next()
        .unwrap()
        .lines()
        .find_map(|line| {
            let (key, value) = line.split_once(": ")?;
            key.eq_ignore_ascii_case(name).then_some(value)
        })
}

/// Checks the one decision-log entry and the one span a refused call leaves, and that the
/// call never reached the test-API.
fn assert_refused(gate: &Gate, upstream: &Upstream, answer: &str, rule: &str) {
    assert_eq!(status(answer), "403", "{answer}");
    assert_eq!(body(answer), REFUSED_BODY);
    assert_eq!(header(answer, "content-type"), Some("application/json"));
    assert_eq!(upstream.seen(), Vec::<String>::new(), "never forwarded");
    let decisions = gate.folder.decisions();
    assert_eq!(decisions.len(), 1);
    let entry = &decisions[0];
    assert_eq!(entry.int("purnell.decision.action_id"), "2");
    assert_eq!(entry.string("security_rule.name"), rule);
    assert_eq!(entry.string("purnell.run.id"), RUN);
    assert_eq!(entry.text("traceId"), RUN);
    let spans = gate.folder.spans();
    assert_eq!(spans.len(), 1);
    assert_eq!(spans[0].text("spanId"), entry.text("spanId"));
    assert_eq!(spans[0].int("http.response.status_code"), "403");
}

// ------------------------------------------------------------------ allowed calls

/// The HTTP server in front of the gate must take a header as long as the longest token.
#[test]
fn a_token_with_the_most_calls_that_fit_gets_through() {
    let upstream = Upstream::start();
    let gate = Gate::start(upstream.address);
    let paths: Vec<String> = (0..200).map(|n| format!("/orders/{n:04}")).collect();
    let mut calls: Vec<Call> = paths.iter().map(|p| call("GET", AUTHORITY, p)).collect();
    let now = now();
    let full = loop {
        match sealed(&calls, RUN, now + 3_600, now) {
            Ok(token) => break token,
            Err(principal::Error::Refused(why)) if why == "sealing: TokenTooLong" => {
                calls.pop().expect("one call fits");
            }
            Err(other) => panic!("sealing failed for another reason than size: {other:?}"),
        };
    };
    assert!(calls.len() > 50, "{}", calls.len());
    // Lengthen the last path by what is left, so the header holds a token of exactly 8,000
    // bytes. The number is written out, so a lower limit fails here.
    let last = calls.len() - 1;
    let mut paths = paths;
    paths[last].push_str(&"x".repeat(8000 - full.len()));
    calls[last].path = paths[last].clone();
    let full = sealed(&calls, RUN, now + 3_600, now).expect("8,000 bytes fit");
    assert_eq!(full.len(), 8000);
    let answer = gate.get(&paths[last], AUTHORITY, Some(&full));
    assert_eq!(status(&answer), "200", "{answer}");
}

#[test]
fn an_allowed_call_reaches_the_api_with_the_gates_span_as_parent() {
    let upstream = Upstream::start();
    let gate = Gate::start(upstream.address);
    let answer = gate.get(
        "/orders/4471?x=1",
        AUTHORITY,
        Some(&token(&["/orders/4471"], RUN)),
    );
    assert_eq!(status(&answer), "200", "{answer}");
    assert_eq!(body(&answer), "{\"served\": true}");
    // Only the status, the content type and the body come back.
    assert_eq!(
        header(&answer, "content-type"),
        Some("application/json; charset=utf-8")
    );
    assert_eq!(header(&answer, "x-upstream"), None);

    let decisions = gate.folder.decisions();
    assert_eq!(decisions.len(), 1);
    let entry = &decisions[0];
    let span_id = entry.text("spanId");
    assert!(is_hex(&span_id, 16), "{span_id}");
    assert!(is_hex(&entry.string("purnell.decision.id"), 32));

    // The test-API got the call, with the gate's span as the parent, and without the token.
    let seen = upstream.seen();
    assert_eq!(seen.len(), 1);
    let head = &seen[0];
    assert!(
        head.starts_with("GET /orders/4471?x=1 HTTP/1.1\r\n"),
        "{head}"
    );
    assert!(
        head.contains(&format!("traceparent: 00-{RUN}-{span_id}-01\r\n")),
        "{head}"
    );
    assert!(
        head.contains(&format!("host: {}\r\n", upstream.address)),
        "{head}"
    );
    assert!(!head.to_lowercase().contains("authorization"), "{head}");
    assert!(!head.contains("v4;"), "{head}");

    // The entry: allowed, with the run id, a hash of the request and no rule name.
    assert_eq!(entry.text("traceId"), RUN);
    assert_eq!(entry.text("eventName"), "purnell.decision");
    assert_eq!(entry.int("purnell.decision.action_id"), "1");
    assert_eq!(entry.string("purnell.policy.name"), "gate");
    assert_eq!(entry.string("purnell.policy.version"), otlp::POLICY_VERSION);
    assert_eq!(
        entry.string("purnell.decision.reason"),
        gate_service::ALLOWED_REASON
    );
    assert_eq!(entry.attribute("security_rule.name"), None);
    assert_eq!(
        entry.string("purnell.input.sha256"),
        sha256_hex(b"GET http 127.0.0.1:8401 /orders/4471?x=1")
    );
    assert_eq!(entry.string("purnell.run.id"), RUN);
    let time: u128 = entry.text("timeUnixNano").parse().unwrap();
    assert!(time > AFTER_2020_NANOS);
    assert_eq!(
        attribute(&entry.resource, "purnell.run.id").unwrap()["stringValue"],
        JsonValue::from(RUN.to_string())
    );
    assert_eq!(
        attribute(&entry.resource, "service.name").unwrap()["stringValue"],
        JsonValue::from("gate".to_string())
    );
    assert_eq!(entry.scope["name"], JsonValue::from("gate".to_string()));

    // The gate's span holds the request, under the same span id.
    let spans = gate.folder.spans();
    assert_eq!(spans.len(), 1);
    let span = &spans[0];
    assert_eq!(span.text("traceId"), RUN);
    assert_eq!(span.text("spanId"), span_id);
    assert!(!span.has("parentSpanId"));
    assert_eq!(span.text("name"), "GET");
    assert_eq!(span.string("http.request.method"), "GET");
    assert_eq!(span.string("url.scheme"), "http");
    assert_eq!(span.string("server.address"), AUTHORITY);
    assert_eq!(span.string("url.path"), "/orders/4471");
    assert_eq!(span.string("url.query"), "x=1");
    assert_eq!(span.int("http.response.status_code"), "200");
    let start: u128 = span.text("startTimeUnixNano").parse().unwrap();
    let end: u128 = span.text("endTimeUnixNano").parse().unwrap();
    assert!(start > AFTER_2020_NANOS && end >= start, "{start} {end}");
    assert_eq!(span.record["status"], "{}".parse::<JsonValue>().unwrap());
    assert_eq!(span.record["kind"], JsonValue::from(2.0));
}

#[test]
fn an_allowed_call_forwards_its_body() {
    let upstream = Upstream::start();
    let gate = Gate::start(upstream.address);
    let calls = [call("POST", AUTHORITY, "/notes")];
    let token = sealed(&calls, RUN, now() + 3_600, now()).unwrap();
    let answer = gate.raw(
        format!("POST /notes HTTP/1.1\r\nHost: {AUTHORITY}\r\nAuthorization: Bearer {token}\r\nContent-Length: 5\r\nX-Agent: a\r\nConnection: close\r\n\r\nhello")
            .as_bytes(),
    );
    assert_eq!(status(&answer), "200", "{answer}");
    let seen = upstream.seen();
    assert_eq!(seen.len(), 1);
    assert!(
        seen[0].starts_with("POST /notes HTTP/1.1\r\n"),
        "{}",
        seen[0]
    );
    assert!(seen[0].ends_with("\r\n\r\nhello"), "{}", seen[0]);
    assert!(
        !seen[0].contains("x-agent"),
        "only the gate's own headers go on"
    );
}

#[test]
fn a_body_over_the_limit_is_not_forwarded() {
    let upstream = Upstream::start();
    let gate = Gate::start(upstream.address);
    let calls = [call("POST", AUTHORITY, "/notes")];
    let token = sealed(&calls, RUN, now() + 3_600, now()).unwrap();
    let length = gate_service::REQUEST_BODY_LIMIT + 1;
    let mut request = format!(
        "POST /notes HTTP/1.1\r\nHost: {AUTHORITY}\r\nAuthorization: Bearer {token}\r\nContent-Length: {length}\r\nConnection: close\r\n\r\n"
    )
    .into_bytes();
    request.extend(std::iter::repeat_n(b'a', length));
    let answer = gate.raw(&request);
    assert_eq!(status(&answer), "413", "{answer}");
    assert_eq!(upstream.seen(), Vec::<String>::new());
    assert_eq!(
        gate.folder.spans()[0].int("http.response.status_code"),
        "413"
    );
}

#[test]
fn a_body_cut_short_is_not_forwarded() {
    let upstream = Upstream::start();
    let gate = Gate::start(upstream.address);
    let calls = [call("POST", AUTHORITY, "/notes")];
    let token = sealed(&calls, RUN, now() + 3_600, now()).unwrap();
    // Says 10 bytes, sends 2, then stops sending.
    let mut stream = TcpStream::connect(gate.address).unwrap();
    stream
        .set_read_timeout(Some(Duration::from_secs(10)))
        .unwrap();
    write!(
        stream,
        "POST /notes HTTP/1.1\r\nHost: {AUTHORITY}\r\nAuthorization: Bearer {token}\r\nContent-Length: 10\r\n\r\nhi"
    )
    .unwrap();
    stream.shutdown(std::net::Shutdown::Write).unwrap();
    let mut answer = String::new();
    let _ = stream.read_to_string(&mut answer);
    assert_eq!(upstream.seen(), Vec::<String>::new());
    // The client is gone, so the answer may not arrive. The span records the 400.
    gate.wait_for_spans(1);
    assert_eq!(
        gate.folder.spans()[0].int("http.response.status_code"),
        "400"
    );
    // The cut-off body belongs to the call the gate decided, so it gets no second entry.
    std::thread::sleep(Duration::from_millis(100));
    assert_eq!(gate.folder.decisions().len(), 1);
}

#[test]
fn a_test_api_that_cannot_be_reached_gives_502() {
    let gate = Gate::start(closed_port());
    let answer = gate.get(
        "/orders/4471",
        AUTHORITY,
        Some(&token(&["/orders/4471"], RUN)),
    );
    assert_eq!(status(&answer), "502", "{answer}");
    assert_eq!(header(&answer, "content-type"), None);
    assert_eq!(
        gate.folder.decisions()[0].int("purnell.decision.action_id"),
        "1"
    );
    let span = &gate.folder.spans()[0];
    assert_eq!(span.int("http.response.status_code"), "502");
    assert_eq!(
        span.record["status"],
        "{\"code\":2}".parse::<JsonValue>().unwrap()
    );
}

#[test]
fn a_test_api_that_answers_garbage_gives_502() {
    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let address = listener.local_addr().unwrap();
    std::thread::spawn(move || {
        for stream in listener.incoming() {
            let Ok(mut stream) = stream else { continue };
            read_head(&mut stream);
            let _ = stream.write_all(b"not http at all\r\n\r\n");
        }
    });
    let gate = Gate::start(address);
    let answer = gate.get(
        "/orders/4471",
        AUTHORITY,
        Some(&token(&["/orders/4471"], RUN)),
    );
    assert_eq!(status(&answer), "502", "{answer}");
}

#[test]
fn a_test_api_body_over_the_limit_gives_502() {
    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let address = listener.local_addr().unwrap();
    std::thread::spawn(move || {
        for stream in listener.incoming() {
            let Ok(mut stream) = stream else { continue };
            read_head(&mut stream);
            let length = gate_service::RESPONSE_BODY_LIMIT + 1;
            let _ = write!(
                stream,
                "HTTP/1.1 200 OK\r\nContent-Length: {length}\r\nConnection: close\r\n\r\n"
            );
            let _ = stream.write_all(&vec![b'a'; length]);
        }
    });
    let gate = Gate::start(address);
    let answer = gate.get(
        "/orders/4471",
        AUTHORITY,
        Some(&token(&["/orders/4471"], RUN)),
    );
    assert_eq!(status(&answer), "502", "{answer}");
}

// ------------------------------------------------------------------ refused calls

#[test]
fn a_call_to_an_unlisted_path_is_refused_and_never_reaches_the_api() {
    let upstream = Upstream::start();
    let gate = Gate::start(upstream.address);
    let answer = gate.get(
        "/orders/3902",
        AUTHORITY,
        Some(&token(&["/orders/4471"], RUN)),
    );
    assert_refused(&gate, &upstream, &answer, "not_listed");
    let entry = &gate.folder.decisions()[0];
    assert_eq!(
        entry.string("purnell.decision.reason"),
        "the token does not list this destination"
    );
    assert_eq!(
        entry.string("purnell.input.sha256"),
        sha256_hex(b"GET http 127.0.0.1:8401 /orders/3902")
    );
    // The order of the entry's attributes follows docs/design/run-record-format.md.
    assert_eq!(
        entry.keys(),
        [
            "purnell.decision.id",
            "purnell.decision.action_id",
            "purnell.policy.name",
            "purnell.policy.version",
            "security_rule.name",
            "purnell.decision.reason",
            "purnell.input.sha256",
            "purnell.run.id"
        ]
    );
    assert_eq!(entry.record["severityNumber"], JsonValue::from(9.0));
}

#[test]
fn a_call_with_no_token_is_refused_and_never_reaches_the_api() {
    let upstream = Upstream::start();
    let gate = Gate::start(upstream.address);
    let answer = gate.get("/orders/4471", AUTHORITY, None);
    assert_refused(&gate, &upstream, &answer, "empty_token");
    assert_eq!(
        gate.folder.decisions()[0].string("purnell.decision.reason"),
        "the token was refused"
    );
}

#[test]
fn a_call_with_a_token_changed_by_one_byte_is_refused_and_never_reaches_the_api() {
    let upstream = Upstream::start();
    let gate = Gate::start(upstream.address);
    let mut changed = token(&["/orders/4471"], RUN).into_bytes();
    // The last digit of the order number in the listed path.
    let at = changed.windows(5).position(|w| w == b"/4471").unwrap() + 4;
    changed[at] = b'2';
    let answer = gate.get(
        "/orders/4472",
        AUTHORITY,
        Some(std::str::from_utf8(&changed).unwrap()),
    );
    assert_refused(&gate, &upstream, &answer, "bad_signature");
}

#[test]
fn a_token_changed_at_any_one_byte_is_refused() {
    let folder = RunFolder::new(RUN);
    let config = Config::new(RUN, &public_key(), AUTHORITY, closed_port(), &folder.path).unwrap();
    let good = token(&["/orders/4471"], RUN);
    let request = |token: &[u8]| {
        Request::builder()
            .uri("/orders/4471")
            .header("host", AUTHORITY)
            .header(
                "authorization",
                [b"Bearer ".as_slice(), token].concat().as_slice(),
            )
            .body(())
            .unwrap()
    };
    let allowed = request(good.as_bytes());
    assert_eq!(
        decide(&config, &allowed, &Facts::of(&allowed), now()),
        Verdict::Allowed
    );
    for at in 0..good.len() {
        for flip in [0x01u8, 0x20] {
            let mut changed = good.clone().into_bytes();
            changed[at] ^= flip;
            if changed[at] < 0x20 || changed[at] >= 0x7f {
                continue; // not a byte a header value may hold
            }
            let request = request(&changed);
            assert!(
                matches!(
                    decide(&config, &request, &Facts::of(&request), now()),
                    Verdict::Refused(_)
                ),
                "byte {at} changed by {flip:#x} was allowed"
            );
        }
    }
}

/// `decide` never opens a TCP connection to `config.upstream`: the upstream is dialled only
/// after an allow, when the call is forwarded. The listener here would hold a connection in
/// its queue if `decide` dialled it. A call to any other address would not show here.
#[test]
fn a_decision_never_dials_the_upstream() {
    let folder = RunFolder::new(RUN);
    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    listener.set_nonblocking(true).unwrap();
    let config = Config::new(
        RUN,
        &public_key(),
        AUTHORITY,
        listener.local_addr().unwrap(),
        &folder.path,
    )
    .unwrap();
    let good = token(&["/orders/4471"], RUN);
    for (path, allowed) in [("/orders/4471", true), ("/orders/9999", false)] {
        let request = Request::builder()
            .uri(path)
            .header("host", AUTHORITY)
            .header("authorization", format!("Bearer {good}"))
            .body(())
            .unwrap();
        let verdict = decide(&config, &request, &Facts::of(&request), now());
        assert_eq!(verdict == Verdict::Allowed, allowed, "{path}");
    }
    match listener.accept() {
        Err(error) if error.kind() == std::io::ErrorKind::WouldBlock => {}
        other => panic!("deciding dialled the upstream: {other:?}"),
    }
}

#[test]
fn a_token_for_another_run_is_refused() {
    let upstream = Upstream::start();
    let gate = Gate::start(upstream.address);
    let answer = gate.get(
        "/orders/4471",
        AUTHORITY,
        Some(&token(&["/orders/4471"], OTHER)),
    );
    assert_refused(&gate, &upstream, &answer, OTHER_RUN);
    assert_eq!(
        gate.folder.decisions()[0].string("purnell.decision.reason"),
        "the token was sealed for another run"
    );
}

#[test]
fn an_expired_token_is_refused() {
    let upstream = Upstream::start();
    let gate = Gate::start(upstream.address);
    // Sealed as if the clock read 999, to expire at 1000: long gone.
    let expired = sealed(&[call("GET", AUTHORITY, "/orders/4471")], RUN, 1_000, 999).unwrap();
    let answer = gate.get("/orders/4471", AUTHORITY, Some(&expired));
    assert_refused(&gate, &upstream, &answer, "expired");
}

#[test]
fn a_destination_this_gate_does_not_serve_is_refused_even_when_listed() {
    let upstream = Upstream::start();
    let gate = Gate::start(upstream.address);
    let calls = [call("GET", "127.0.0.1:9999", "/orders/4471")];
    let token = sealed(&calls, RUN, now() + 3_600, now()).unwrap();
    let answer = gate.get("/orders/4471", "127.0.0.1:9999", Some(&token));
    assert_refused(&gate, &upstream, &answer, NOT_SERVED);
    assert_eq!(
        gate.folder.decisions()[0].string("purnell.decision.reason"),
        "the token lists a destination this gate does not serve"
    );
}

/// srt's proxy rewrites `/a/../b` to `/b` before the gate sees it (PM-55, #51). The gate
/// decides on the path it receives and folds nothing: the rewritten `/b` is allowed when
/// the token lists `/b`, and `/a/../b`, should it ever arrive as written, is refused.
#[test]
fn a_path_srt_rewrites_is_decided_on_the_path_the_gate_receives() {
    let upstream = Upstream::start();
    let gate = Gate::start(upstream.address);
    let token = token(&["/b"], RUN);

    // What srt forwards for `GET http://127.0.0.1:8401/a/../b`.
    let rewritten = gate.get("/b", AUTHORITY, Some(&token));
    assert_eq!(status(&rewritten), "200", "{rewritten}");
    let seen = upstream.seen();
    assert_eq!(seen.len(), 1);
    assert!(seen[0].starts_with("GET /b HTTP/1.1\r\n"), "{}", seen[0]);
    let decisions = gate.folder.decisions();
    assert_eq!(decisions[0].int("purnell.decision.action_id"), "1");
    assert_eq!(
        decisions[0].string("purnell.input.sha256"),
        sha256_hex(b"GET http 127.0.0.1:8401 /b")
    );
    assert_eq!(gate.folder.spans()[0].string("url.path"), "/b");

    // The same path as the agent wrote it, which srt never forwards.
    let as_written = gate.get("/a/../b", AUTHORITY, Some(&token));
    assert_eq!(status(&as_written), "403", "{as_written}");
    assert_eq!(upstream.seen().len(), 1, "never forwarded");
    let decisions = gate.folder.decisions();
    assert_eq!(decisions[1].string("security_rule.name"), "malformed_path");
    assert_eq!(
        decisions[1].string("purnell.decision.reason"),
        "the request is not in a form the check accepts"
    );
    assert_eq!(gate.folder.spans()[1].string("url.path"), "/a/../b");
}

#[test]
fn a_request_the_gate_cannot_read_is_refused_as_bad_request() {
    let folder = RunFolder::new(RUN);
    let config = Config::new(RUN, &public_key(), AUTHORITY, closed_port(), &folder.path).unwrap();
    let token = format!("Bearer {}", token(&["/orders/4471"], RUN));
    let cases: Vec<(&str, Request<()>)> = vec![
        (
            "a full URL",
            Request::builder()
                .uri("http://127.0.0.1:8401/orders/4471")
                .header("host", AUTHORITY)
                .header("authorization", &token)
                .body(())
                .unwrap(),
        ),
        (
            "an authority",
            Request::builder()
                .method("CONNECT")
                .uri("127.0.0.1:8401")
                .header("host", AUTHORITY)
                .header("authorization", &token)
                .body(())
                .unwrap(),
        ),
        (
            "an asterisk",
            Request::builder()
                .method("OPTIONS")
                .uri("*")
                .header("host", AUTHORITY)
                .header("authorization", &token)
                .body(())
                .unwrap(),
        ),
        (
            "no Host",
            Request::builder()
                .uri("/orders/4471")
                .header("authorization", &token)
                .body(())
                .unwrap(),
        ),
        (
            "two Hosts",
            Request::builder()
                .uri("/orders/4471")
                .header("host", AUTHORITY)
                .header("host", AUTHORITY)
                .header("authorization", &token)
                .body(())
                .unwrap(),
        ),
        (
            "two tokens",
            Request::builder()
                .uri("/orders/4471")
                .header("host", AUTHORITY)
                .header("authorization", &token)
                .header("authorization", &token)
                .body(())
                .unwrap(),
        ),
        (
            "another scheme",
            Request::builder()
                .uri("/orders/4471")
                .header("host", AUTHORITY)
                .header("authorization", token.replacen("Bearer", "Basic", 1))
                .body(())
                .unwrap(),
        ),
        (
            "no space",
            Request::builder()
                .uri("/orders/4471")
                .header("host", AUTHORITY)
                .header("authorization", "Bearer")
                .body(())
                .unwrap(),
        ),
    ];
    for (what, request) in cases {
        assert_eq!(
            decide(&config, &request, &Facts::of(&request), now()),
            Verdict::Refused(Refusal {
                rule: BAD_REQUEST,
                reason: "the gate could not read the request"
            }),
            "{what}"
        );
    }
    // The scheme is matched without regard to case.
    let request = Request::builder()
        .uri("/orders/4471")
        .header("host", AUTHORITY)
        .header("authorization", token.replacen("Bearer", "bEARER", 1))
        .body(())
        .unwrap();
    assert_eq!(
        decide(&config, &request, &Facts::of(&request), now()),
        Verdict::Allowed
    );
    // Two Hosts leave the authority empty in the facts.
    let request = Request::builder()
        .uri("/x")
        .header("host", "a")
        .header("host", "b")
        .body(())
        .unwrap();
    assert_eq!(Facts::of(&request).authority, b"");
}

#[test]
fn a_call_hyper_cannot_read_still_gets_an_entry() {
    let upstream = Upstream::start();
    let gate = Gate::start(upstream.address);
    let answer =
        gate.raw(b"GET /orders/4471 HTTP/1.1\r\nHost: 127.0.0.1:8401\r\nbad header line\r\n\r\n");
    assert_eq!(status(&answer), "400", "{answer}");
    assert_eq!(upstream.seen(), Vec::<String>::new());
    // hyper closes the connection before the gate writes the entry, so wait for its span,
    // which the gate writes last.
    gate.wait_for_spans(1);
    let decisions = gate.folder.decisions();
    assert_eq!(decisions.len(), 1);
    assert_eq!(decisions[0].int("purnell.decision.action_id"), "2");
    assert_eq!(decisions[0].string("security_rule.name"), BAD_REQUEST);
    assert_eq!(
        decisions[0].string("purnell.input.sha256"),
        sha256_hex(b" http  ")
    );
    let spans = gate.folder.spans();
    assert_eq!(spans.len(), 1);
    assert_eq!(spans[0].text("spanId"), decisions[0].text("spanId"));
    assert_eq!(spans[0].text("name"), "HTTP");
    assert_eq!(spans[0].int("http.response.status_code"), "400");
    let start: u128 = spans[0].text("startTimeUnixNano").parse().unwrap();
    assert!(start > AFTER_2020_NANOS);
}

/// Sends `request`, closes the write side, and returns whatever comes back.
fn send_and_close(address: SocketAddr, request: &[u8]) -> String {
    let mut stream = TcpStream::connect(address).unwrap();
    stream
        .set_read_timeout(Some(Duration::from_secs(10)))
        .unwrap();
    stream.write_all(request).unwrap();
    stream.shutdown(std::net::Shutdown::Write).unwrap();
    let mut answer = Vec::new();
    let _ = stream.read_to_end(&mut answer);
    String::from_utf8_lossy(&answer).into_owned()
}

/// The one `bad_request` entry and span a call that never reached `handle` leaves, with the
/// status the client got, or no status when it got no answer.
fn assert_unreadable(gate: &Gate, upstream: &Upstream, answer: &str, code: Option<&str>) {
    assert_eq!(upstream.seen(), Vec::<String>::new());
    gate.wait_for_spans(1);
    let decisions = gate.folder.decisions();
    assert_eq!(decisions.len(), 1);
    assert_eq!(decisions[0].string("security_rule.name"), BAD_REQUEST);
    let span = &gate.folder.spans()[0];
    assert_eq!(span.text("spanId"), decisions[0].text("spanId"));
    match code {
        Some(code) => {
            assert_eq!(status(answer), code, "{answer}");
            assert_eq!(span.int("http.response.status_code"), code);
        }
        None => {
            assert_eq!(answer, "");
            assert_eq!(span.attribute("http.response.status_code"), None);
        }
    }
}

#[test]
fn too_many_headers_get_431_and_the_span_records_431() {
    let upstream = Upstream::start();
    let gate = Gate::start(upstream.address);
    let mut request = format!("GET /orders/4471 HTTP/1.1\r\nHost: {AUTHORITY}\r\n");
    for n in 0..101 {
        request.push_str(&format!("X-{n}: a\r\n"));
    }
    request.push_str("\r\n");
    let answer = gate.raw(request.as_bytes());
    assert_unreadable(&gate, &upstream, &answer, Some("431"));
}

#[test]
fn a_target_over_hypers_limit_gets_414_and_the_span_records_414() {
    let upstream = Upstream::start();
    let gate = Gate::start(upstream.address);
    let path = format!("/{}", "a".repeat(65_535));
    let answer = gate.raw(format!("GET {path} HTTP/1.1\r\nHost: {AUTHORITY}\r\n\r\n").as_bytes());
    assert_unreadable(&gate, &upstream, &answer, Some("414"));
}

#[test]
fn a_call_cut_off_before_its_headers_end_still_gets_an_entry() {
    let upstream = Upstream::start();
    let gate = Gate::start(upstream.address);
    let answer = send_and_close(
        gate.address,
        format!("GET /orders/4471 HTTP/1.1\r\nHost: {AUTHORITY}\r\n").as_bytes(),
    );
    assert_unreadable(&gate, &upstream, &answer, None);
}

#[test]
fn an_http2_preface_gets_no_answer_and_still_gets_an_entry() {
    let upstream = Upstream::start();
    let gate = Gate::start(upstream.address);
    let answer = send_and_close(gate.address, b"PRI * HTTP/2.0\r\n\r\nSM\r\n\r\n");
    assert_unreadable(&gate, &upstream, &answer, None);
}

#[test]
fn a_connection_carries_one_call_and_bytes_after_it_are_not_a_call() {
    let upstream = Upstream::start();
    let gate = Gate::start(upstream.address);
    // A second call sent behind the first, on the same connection, and cut off.
    let answer = send_and_close(
        gate.address,
        format!("GET /x HTTP/1.1\r\nHost: {AUTHORITY}\r\n\r\nGET /y HTTP/1.1\r\nHost:").as_bytes(),
    );
    assert_eq!(status(&answer), "403", "{answer}");
    assert_eq!(header(&answer, "connection"), Some("close"));
    assert_eq!(answer.matches("HTTP/1.1 ").count(), 1, "{answer}");
    gate.wait_for_spans(1);
    std::thread::sleep(Duration::from_millis(100));
    let decisions = gate.folder.decisions();
    assert_eq!(decisions.len(), 1);
    assert_eq!(decisions[0].string("security_rule.name"), "empty_token");
}

/// Closes `stream` with a reset (linger 0) instead of a clean close.
fn reset(stream: TcpStream) {
    socket2::SockRef::from(&stream)
        .set_linger(Some(Duration::ZERO))
        .unwrap();
    drop(stream);
}

#[test]
fn a_connection_reset_before_sending_a_byte_leaves_no_entry() {
    let upstream = Upstream::start();
    let gate = Gate::start(upstream.address);
    reset(TcpStream::connect(gate.address).unwrap());
    // A call after it, then a pause for any late entry from the reset connection.
    gate.get("/x", AUTHORITY, None);
    std::thread::sleep(Duration::from_millis(200));
    assert_eq!(gate.folder.decisions().len(), 1);
}

#[test]
fn a_call_reset_while_the_gate_forwards_it_gets_one_entry() {
    // A test-API that takes a while to answer.
    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let address = listener.local_addr().unwrap();
    std::thread::spawn(move || {
        for stream in listener.incoming() {
            let Ok(mut stream) = stream else { continue };
            read_head(&mut stream);
            std::thread::sleep(Duration::from_millis(300));
            let _ = stream.write_all(b"HTTP/1.1 200 OK\r\nContent-Length: 0\r\n\r\n");
        }
    });
    let gate = Gate::start(address);
    let mut stream = TcpStream::connect(gate.address).unwrap();
    let token = token(&["/orders/4471"], RUN);
    write!(
        stream,
        "GET /orders/4471 HTTP/1.1\r\nHost: {AUTHORITY}\r\nAuthorization: Bearer {token}\r\n\r\n"
    )
    .unwrap();
    std::thread::sleep(Duration::from_millis(100));
    reset(stream);
    std::thread::sleep(Duration::from_millis(600));
    let decisions = gate.folder.decisions();
    assert_eq!(decisions.len(), 1);
    assert_eq!(decisions[0].int("purnell.decision.action_id"), "1");
    // The forward ran to the end, and the gate's span, which the test-API names as its
    // parent, was written although the client was gone.
    let spans = gate.folder.spans();
    assert_eq!(spans.len(), 1);
    assert_eq!(spans[0].text("spanId"), decisions[0].text("spanId"));
    assert_eq!(spans[0].int("http.response.status_code"), "200");
}

#[test]
fn a_test_api_that_does_not_answer_in_time_gives_504() {
    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let address = listener.local_addr().unwrap();
    let held = Arc::new(Mutex::new(Vec::new()));
    let keep = Arc::clone(&held);
    std::thread::spawn(move || {
        for stream in listener.incoming().flatten() {
            keep.lock().unwrap().push(stream); // read nothing, answer nothing
        }
    });
    let gate = Gate::start_with(RUN, address, |config| {
        config.forward_timeout = Duration::from_millis(200);
    });
    assert_eq!(gate_service::FORWARD_TIMEOUT, Duration::from_secs(30));
    let answer = gate.get(
        "/orders/4471",
        AUTHORITY,
        Some(&token(&["/orders/4471"], RUN)),
    );
    assert_eq!(status(&answer), "504", "{answer}");
    let span = &gate.folder.spans()[0];
    assert_eq!(span.int("http.response.status_code"), "504");
    assert_eq!(
        span.record["status"],
        "{\"code\":2}".parse::<JsonValue>().unwrap()
    );
}

#[test]
fn a_body_that_stalls_gets_408_and_the_test_api_is_never_contacted() {
    let upstream = Upstream::start();
    let gate = Gate::start_with(RUN, upstream.address, |config| {
        config.body_timeout = Duration::from_millis(200);
        // Far longer than the body's limit, so only the body's limit can end the call.
        config.forward_timeout = Duration::from_secs(60);
    });
    assert_eq!(gate_service::BODY_TIMEOUT, Duration::from_secs(10));
    let calls = [call("POST", AUTHORITY, "/notes")];
    let token = sealed(&calls, RUN, now() + 3_600, now()).unwrap();
    // Says 10 bytes, sends 2, and keeps the connection open.
    let mut stream = TcpStream::connect(gate.address).unwrap();
    stream
        .set_read_timeout(Some(Duration::from_secs(10)))
        .unwrap();
    write!(
        stream,
        "POST /notes HTTP/1.1\r\nHost: {AUTHORITY}\r\nAuthorization: Bearer {token}\r\nContent-Length: 10\r\n\r\nhi"
    )
    .unwrap();
    let mut answer = String::new();
    let _ = stream.read_to_string(&mut answer);
    assert_eq!(status(&answer), "408", "{answer}");
    assert_eq!(upstream.seen(), Vec::<String>::new());
    let span = &gate.folder.spans()[0];
    assert_eq!(span.int("http.response.status_code"), "408");
    assert_eq!(
        span.text("spanId"),
        gate.folder.decisions()[0].text("spanId")
    );
}

#[test]
fn leading_empty_lines_and_a_close_still_get_an_entry() {
    let upstream = Upstream::start();
    let gate = Gate::start(upstream.address);
    let answer = send_and_close(gate.address, b"\r\n\r\n");
    assert_unreadable(&gate, &upstream, &answer, None);
}

#[test]
fn a_connection_closed_without_a_request_leaves_no_entry() {
    let upstream = Upstream::start();
    let gate = Gate::start(upstream.address);
    let mut stream = TcpStream::connect(gate.address).unwrap();
    stream.shutdown(std::net::Shutdown::Write).unwrap();
    let mut answer = Vec::new();
    stream.read_to_end(&mut answer).unwrap();
    assert_eq!(answer, b"");
    // A call after it, then a pause for any late entry from the closed connection.
    gate.get("/x", AUTHORITY, None);
    std::thread::sleep(Duration::from_millis(100));
    assert_eq!(gate.folder.decisions().len(), 1);
}

#[test]
fn a_call_whose_entry_cannot_be_written_is_answered_500_and_never_forwarded() {
    let upstream = Upstream::start();
    let gate = Gate::start(upstream.address);
    fs::create_dir(gate.folder.path.join(LOGS_FILE)).unwrap();
    let answer = gate.get(
        "/orders/4471",
        AUTHORITY,
        Some(&token(&["/orders/4471"], RUN)),
    );
    assert_eq!(status(&answer), "500", "{answer}");
    assert_eq!(header(&answer, "content-type"), None);
    assert_eq!(upstream.seen(), Vec::<String>::new());
    assert_eq!(
        gate.folder.spans()[0].int("http.response.status_code"),
        "500"
    );
}

// ------------------------------------------------------------------ the records

#[test]
fn json_strings_escape_quotes_backslashes_and_control_characters() {
    assert_eq!(otlp::json_string("a\"b\\c"), "\"a\\\"b\\\\c\"");
    assert_eq!(otlp::json_string("\n\r\t"), "\"\\n\\r\\t\"");
    assert_eq!(
        otlp::json_string("\u{1}\u{1f}\u{7f}"),
        "\"\\u0001\\u001f\\u007f\""
    );
    assert_eq!(otlp::json_string(" ~\u{e9}"), "\" ~\u{e9}\"");
}

#[test]
fn a_span_is_an_error_only_for_a_5xx() {
    let facts = Facts {
        method: b"GET".to_vec(),
        authority: AUTHORITY.as_bytes().to_vec(),
        target: b"/x".to_vec(),
    };
    // No answer at all: no status code, and not an error.
    let line: JsonValue = otlp::span_line(RUN, "00f067aa0ba902b7", &facts, None, 1, 2)
        .parse()
        .unwrap();
    let span = Record::only(&line, "resourceSpans", "scopeSpans", "spans");
    assert_eq!(span.record["status"], "{}".parse::<JsonValue>().unwrap());
    assert_eq!(span.attribute("http.response.status_code"), None);
    for (code, status) in [(499, "{}"), (500, "{\"code\":2}"), (599, "{\"code\":2}")] {
        let line: JsonValue = otlp::span_line(RUN, "00f067aa0ba902b7", &facts, Some(code), 1, 2)
            .parse()
            .unwrap();
        let span = Record::only(&line, "resourceSpans", "scopeSpans", "spans");
        assert_eq!(
            span.record["status"],
            status.parse::<JsonValue>().unwrap(),
            "{code}"
        );
        assert!(!span.keys().contains(&"url.query".to_string()));
    }
}

#[test]
fn every_line_ends_in_one_newline() {
    let facts = Facts::default();
    let span = otlp::span_line(RUN, "00f067aa0ba902b7", &facts, Some(200), 1, 2);
    let entry = otlp::decision_line(
        RUN,
        "00f067aa0ba902b7",
        "0b6e4c1d9a2f4e7c8d3b5a6f1e2d3c4b",
        Verdict::Allowed,
        &facts,
        1,
    );
    for line in [span, entry] {
        assert!(
            line.ends_with('\n') && !line.trim_end().contains('\n'),
            "{line}"
        );
    }
}

#[test]
fn the_traceparent_names_the_run_and_the_gates_span() {
    assert_eq!(
        traceparent(RUN, "00f067aa0ba902b7"),
        format!("00-{RUN}-00f067aa0ba902b7-01")
    );
    for _ in 0..64 {
        assert!(is_hex(&gate_service::new_span_id(), 16));
        assert!(is_hex(&gate_service::new_decision_id(), 32));
    }
}

// ------------------------------------------------------------------ the command line

fn args(list: &[&str]) -> Vec<std::ffi::OsString> {
    list.iter().map(Into::into).collect()
}

fn full_args(folder: &Path, listen: &str) -> Vec<String> {
    [
        "--run-id",
        RUN,
        "--principal-key",
        &public_key_text(&public_key()),
        "--run-folder",
        &folder.display().to_string(),
        "--authority",
        AUTHORITY,
        "--upstream",
        "127.0.0.1:8402",
        "--listen",
        listen,
    ]
    .iter()
    .map(|s| s.to_string())
    .collect()
}

#[test]
fn the_command_line_is_read_strictly() {
    let key_text = format!("ml-dsa-65:{}", "0f".repeat(1952));
    let options = parse_args(args(&[
        "--run-id",
        RUN,
        "--principal-key",
        &key_text,
        "--run-folder",
        "runs/x",
        "--authority",
        AUTHORITY,
        "--upstream",
        "127.0.0.1:8402",
    ]))
    .unwrap();
    assert_eq!(
        options,
        Options {
            run_id: RUN.to_string(),
            principal_key: [15; principal::PUBLIC_KEY_BYTES],
            run_folder: PathBuf::from("runs/x"),
            authority: AUTHORITY.to_string(),
            upstream: "127.0.0.1:8402".parse().unwrap(),
            listen: DEFAULT_LISTEN.parse().unwrap(),
        }
    );
    let base = [
        "--run-id",
        RUN,
        "--principal-key",
        &key_text,
        "--run-folder",
        "f",
        "--authority",
        "a",
        "--upstream",
        "127.0.0.1:1",
    ];
    let bare = &key_text["ml-dsa-65:".len()..];
    let with = |extra: &[&str]| {
        let mut list = base.to_vec();
        list.extend_from_slice(extra);
        parse_args(args(&list))
    };
    assert_eq!(
        with(&["--listen", "127.0.0.1:0"]).unwrap().listen,
        "127.0.0.1:0".parse().unwrap()
    );
    for (extra, error) in [
        (
            vec!["--listen", "0.0.0.0:1"],
            "--listen must be on 127.0.0.1",
        ),
        (
            vec!["--listen", "here"],
            "--listen needs an address such as 127.0.0.1:8401",
        ),
        (vec!["--run-id", RUN], "--run-id is given twice"),
        (
            vec!["--principal-key", &key_text],
            "--principal-key is given twice",
        ),
        (
            vec!["--principal-key", bare],
            "--principal-key needs `ml-dsa-65:` and 3,904 lowercase hex digits",
        ),
        (vec!["--run-folder", "g"], "--run-folder is given twice"),
        (vec!["--authority", "b"], "--authority is given twice"),
        (
            vec!["--upstream", "127.0.0.1:2"],
            "--upstream is given twice",
        ),
        (
            vec!["--listen", "127.0.0.1:1", "--listen", "127.0.0.1:2"],
            "--listen is given twice",
        ),
        (vec!["--other", "x"], "unknown argument --other"),
    ] {
        assert_eq!(with(&extra), Err(error.to_string()), "{extra:?}");
    }
    assert!(with(&["loose"]).is_err());
    assert!(with(&["--listen"]).is_err());
    for (at, flag) in [
        (0, "run-id"),
        (2, "principal-key"),
        (4, "run-folder"),
        (6, "authority"),
        (8, "upstream"),
    ] {
        let mut list = base.to_vec();
        list.drain(at..at + 2);
        assert_eq!(
            parse_args(args(&list)),
            Err(format!("--{flag} is required"))
        );
    }
    assert_eq!(
        parse_args(args(&["--run-id", RUN, "--upstream", "x:y"])),
        Err("--upstream needs an address such as 127.0.0.1:8401".to_string())
    );
}

#[cfg(unix)]
#[test]
fn a_flag_value_that_is_not_utf8_is_refused() {
    use std::os::unix::ffi::OsStringExt;
    let bad = std::ffi::OsString::from_vec(vec![0xff]);
    for flag in ["--run-id", "--principal-key", "--authority"] {
        let list = vec![flag.into(), bad.clone()];
        assert_eq!(parse_args(list), Err(format!("{flag} is not UTF-8")));
    }
}

#[test]
fn a_gate_refuses_to_start_without_its_run_folder() {
    let folder = RunFolder::new(RUN);
    let upstream: SocketAddr = "127.0.0.1:8402".parse().unwrap();
    assert!(Config::new(RUN, &public_key(), AUTHORITY, upstream, &folder.path).is_ok());
    assert_eq!(
        Config::new(
            "not-a-run",
            &public_key(),
            AUTHORITY,
            upstream,
            &folder.path
        )
        .err(),
        Some("\"not-a-run\" is not 32 lowercase hex digits, or is all zero".to_string())
    );
    let missing = folder.path.join(RUN);
    assert_eq!(
        Config::new(RUN, &public_key(), AUTHORITY, upstream, &missing).err(),
        Some(format!(
            "{}: the run folder does not exist",
            missing.display()
        ))
    );
    let other = RunFolder::new(OTHER);
    assert_eq!(
        Config::new(RUN, &public_key(), AUTHORITY, upstream, &other.path).err(),
        Some(format!(
            "{}: the run folder is not named for run {RUN}",
            other.path.display()
        ))
    );
}

#[test]
fn starting_makes_an_empty_decision_log() {
    let folder = RunFolder::new(RUN);
    let options = parse_args(
        full_args(&folder.path, "127.0.0.1:0")
            .into_iter()
            .map(Into::into),
    )
    .unwrap();
    let (config, listener) = start(&options).unwrap();
    assert_eq!(config.run_id, RUN);
    assert_eq!(listener.local_addr().unwrap().ip().to_string(), "127.0.0.1");
    assert_eq!(fs::read(folder.path.join(LOGS_FILE)).unwrap(), b"");
    // A port already taken is refused.
    let taken = listener.local_addr().unwrap().to_string();
    let options = parse_args(full_args(&folder.path, &taken).into_iter().map(Into::into)).unwrap();
    assert!(start(&options).is_err());
    // So is a decision-log that cannot be made.
    let blocked = RunFolder::new(RUN);
    fs::create_dir(blocked.path.join(LOGS_FILE)).unwrap();
    let options = parse_args(
        full_args(&blocked.path, "127.0.0.1:0")
            .into_iter()
            .map(Into::into),
    )
    .unwrap();
    assert!(start(&options).err().unwrap().contains(LOGS_FILE));
}

/// The real command: it prints its address, answers calls and reports a failed write.
struct Running {
    child: Child,
}

impl Drop for Running {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

#[test]
fn the_command_serves_until_stopped() {
    let upstream = Upstream::start();
    let folder = RunFolder::new(RUN);
    let mut list = full_args(&folder.path, "127.0.0.1:0");
    list[9] = upstream.address.to_string();
    let mut command = Running {
        child: Command::new(env!("CARGO_BIN_EXE_gate-service"))
            .args(&list)
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .spawn()
            .unwrap(),
    };
    let mut line = String::new();
    BufReader::new(command.child.stdout.take().unwrap())
        .read_line(&mut line)
        .unwrap();
    let address: SocketAddr = line
        .trim()
        .strip_prefix("listening gate ")
        .unwrap()
        .parse()
        .unwrap();
    let answer = get(
        address,
        "/orders/4471",
        AUTHORITY,
        Some(&token(&["/orders/4471"], RUN)),
    );
    assert_eq!(status(&answer), "200", "{answer}");
    assert_eq!(upstream.seen().len(), 1);

    // A decision-log that can no longer be written is reported on stderr.
    fs::remove_file(folder.path.join(LOGS_FILE)).unwrap();
    fs::create_dir(folder.path.join(LOGS_FILE)).unwrap();
    assert_eq!(status(&get(address, "/x", AUTHORITY, None)), "500");
    command.child.kill().unwrap();
    let mut stderr = String::new();
    command
        .child
        .stderr
        .take()
        .unwrap()
        .read_to_string(&mut stderr)
        .unwrap();
    assert!(
        stderr.contains("gate: could not write the decision-log entry"),
        "{stderr}"
    );
}

#[test]
fn the_command_refuses_to_start_with_exit_code_2() {
    let output = Command::new(env!("CARGO_BIN_EXE_gate-service"))
        .args(["--run-id", "nope"])
        .output()
        .unwrap();
    assert_eq!(output.status.code(), Some(2));
    assert!(output.stdout.is_empty());
    assert!(String::from_utf8_lossy(&output.stderr).starts_with("refused: "));
    let output = Command::new(env!("CARGO_BIN_EXE_gate-service"))
        .arg("--help")
        .output()
        .unwrap();
    assert_eq!(output.status.code(), Some(0));
    assert!(String::from_utf8_lossy(&output.stdout).starts_with("gate-service -- "));
}
