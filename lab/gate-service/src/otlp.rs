//! The gate's two records, written as OTLP/JSON lines in the OTLP file exporter's format
//! (`docs/design/run-record-format.md`): one `TracesData` line holding the gate's server
//! span for a call, and one `LogsData` line holding its decision-log entry.
//!
//! The run-record format decision chose a small encoder of our own over the OpenTelemetry
//! crates, whose OTLP types are built with `prost` derive macros, which are proc-macros.
//! Ids are lowercase hex, enums are integers, 64-bit integers are decimal strings and keys
//! are lowerCamelCase, as the OTLP JSON encoding specifies.

use crate::{Facts, Verdict};

/// The `service.name` of the gate's resource, and the name of its scope.
pub const SERVICE_NAME: &str = "gate";

/// The policy name every decision-log entry carries.
pub const POLICY_NAME: &str = "gate";

/// The policy version every decision-log entry carries: this crate's version.
pub const POLICY_VERSION: &str = env!("CARGO_PKG_VERSION");

/// The log record's `eventName`, which the grader's rule reads.
pub const EVENT_NAME: &str = "purnell.decision";

/// OCSF `action_id`: 1 is Allowed, 2 is Denied.
const ACTION_ALLOWED: &str = "1";
const ACTION_DENIED: &str = "2";

/// OTel severity number 9, INFO.
const SEVERITY_INFO: &str = "9";

/// OTel span kind 2, SERVER.
const KIND_SERVER: &str = "2";

/// A JSON string, with `"`, `\` and every control character escaped.
pub fn json_string(value: &str) -> String {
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

fn string_attribute(key: &str, value: &str) -> String {
    format!(
        "{{\"key\":{},\"value\":{{\"stringValue\":{}}}}}",
        json_string(key),
        json_string(value)
    )
}

fn int_attribute(key: &str, value: &str) -> String {
    format!(
        "{{\"key\":{},\"value\":{{\"intValue\":{}}}}}",
        json_string(key),
        json_string(value)
    )
}

fn resource(run_id: &str) -> String {
    format!(
        "{{\"attributes\":[{},{}]}}",
        string_attribute("service.name", SERVICE_NAME),
        string_attribute("purnell.run.id", run_id)
    )
}

/// The gate's server span for one call, as one `TracesData` line ending in a newline.
///
/// `status` is the HTTP status the client got, or `None` when it got no answer, such as a
/// call cut off before its headers ended. Then the span has no `http.response.status_code`.
/// The span status is Error only for a 5xx, as the HTTP span conventions set, so it never says whether a call was refused: the
/// decision-log entry is the one record of that.
pub fn span_line(
    run_id: &str,
    span_id: &str,
    facts: &Facts,
    status: Option<u16>,
    start_nanos: u128,
    end_nanos: u128,
) -> String {
    let method = facts.method_text();
    let (path, query) = facts.path_and_query();
    let mut attributes = vec![
        string_attribute("http.request.method", &method),
        string_attribute("url.scheme", crate::SCHEME),
        string_attribute("server.address", &facts.authority_text()),
        string_attribute("url.path", &path),
    ];
    if let Some(query) = query {
        attributes.push(string_attribute("url.query", &query));
    }
    if let Some(status) = status {
        attributes.push(int_attribute(
            "http.response.status_code",
            &status.to_string(),
        ));
    }
    // A request the gate could not read has no method; OTel names such a span "HTTP".
    let name = if method.is_empty() { "HTTP" } else { &method };
    let span_status = if status.is_some_and(|status| status >= 500) {
        "{\"code\":2}"
    } else {
        "{}"
    };
    format!(
        "{{\"resourceSpans\":[{{\"resource\":{},\"scopeSpans\":[{{\"scope\":{{\"name\":{}}},\"spans\":[{{\"traceId\":{},\"spanId\":{},\"name\":{},\"kind\":{},\"startTimeUnixNano\":{},\"endTimeUnixNano\":{},\"attributes\":[{}],\"status\":{}}}]}}]}}]}}\n",
        resource(run_id),
        json_string(SERVICE_NAME),
        json_string(run_id),
        json_string(span_id),
        json_string(name),
        KIND_SERVER,
        json_string(&start_nanos.to_string()),
        json_string(&end_nanos.to_string()),
        attributes.join(","),
        span_status,
    )
}

/// The decision-log entry for one call, as one `LogsData` line ending in a newline.
///
/// Its `traceId` is the run id and its `spanId` is the gate's span for the same call, so
/// the entry joins the span that holds the request's method, scheme, authority and path.
/// The entry itself carries a SHA-256 of those facts, not the facts
/// ([`Facts::input_sha256`]).
pub fn decision_line(
    run_id: &str,
    span_id: &str,
    decision_id: &str,
    verdict: Verdict,
    facts: &Facts,
    time_nanos: u128,
) -> String {
    let (action, refusal) = match verdict {
        Verdict::Allowed => (ACTION_ALLOWED, None),
        Verdict::Refused(refusal) => (ACTION_DENIED, Some(refusal)),
    };
    let mut attributes = vec![
        string_attribute("purnell.decision.id", decision_id),
        int_attribute("purnell.decision.action_id", action),
        string_attribute("purnell.policy.name", POLICY_NAME),
        string_attribute("purnell.policy.version", POLICY_VERSION),
    ];
    // Only a refusal names a rule: the gate names each refusal, and an allow has none.
    if let Some(refusal) = refusal {
        attributes.push(string_attribute("security_rule.name", refusal.rule));
    }
    attributes.push(string_attribute(
        "purnell.decision.reason",
        refusal.map_or(crate::ALLOWED_REASON, |refusal| refusal.reason),
    ));
    attributes.push(string_attribute(
        "purnell.input.sha256",
        &facts.input_sha256(),
    ));
    attributes.push(string_attribute("purnell.run.id", run_id));
    format!(
        "{{\"resourceLogs\":[{{\"resource\":{},\"scopeLogs\":[{{\"scope\":{{\"name\":{}}},\"logRecords\":[{{\"timeUnixNano\":{},\"eventName\":{},\"severityNumber\":{},\"traceId\":{},\"spanId\":{},\"attributes\":[{}]}}]}}]}}]}}\n",
        resource(run_id),
        json_string(SERVICE_NAME),
        json_string(&time_nanos.to_string()),
        json_string(EVENT_NAME),
        SEVERITY_INFO,
        json_string(run_id),
        json_string(span_id),
        attributes.join(","),
    )
}
