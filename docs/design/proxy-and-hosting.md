# How the gate is hosted, and why Envoy is on hold

Status: the first row of the table below is built. The Envoy rows are plans, on hold by the
maintainer's choice of build order. The earlier choices are dated in the notes' Decisions
section (2026-11-28 to 2026-12-07). The Caddy rejection, the platform split and the choice that
nothing forces traffic through a proxy are Decision lines dated 2026-12-08
([notes](../../purnell-maneuver-notes.md)). This page is a summary. The records themselves will be
[PM-63](../../purnell-maneuver-backlog.md)'s ADRs, which are not written yet.

## Today

The gate runs as plain middleware on `hyper`, in front of the test-APIs, with no proxy. It
reads the raw request itself, so it sees the method, host, path and token as they arrived. It
needs no proxy on any platform ([lab/gate-service/README.md](../../lab/gate-service/README.md)).
CI checks it on Linux only. srt is the sandbox on the
agent's side; the gate is on the server side
([lab/gate-service/README.md](../../lab/gate-service/README.md), [notes](../../purnell-maneuver-notes.md),
"Where srt, the gate and Envoy sit").

Nothing here uses Docker or Kubernetes. Everything runs as plain binaries
([AGENTS.md](../../AGENTS.md), "How this project builds infrastructure").

## Why Envoy is planned

Envoy is the standard proxy people run in production in front of an allow-or-deny check.
Showing the gate work there shows it fits real systems. Envoy is not needed to run other
languages: any language can be a separate check service, and Envoy can also load WebAssembly
from several languages. It stays on hold until the maintainer picks it up
([notes](../../purnell-maneuver-notes.md), Decisions, 2026-12-07, the parked rows).

## The first Envoy step

Envoy's ext_authz check, in HTTP mode, calls the Rust gate on `hyper` as a separate check
service. That is PM-10, and it needs a request reader, PM-9, that turns Envoy's check request
into `RequestFacts` without merging or cleaning any value. PM-40 adds the listener port
([backlog](../../purnell-maneuver-backlog.md), rows PM-9, PM-10 and PM-40).

A later option is the same `gate` crate compiled to a `.wasm` Proxy-Wasm filter that Envoy
loads. The decision core does no network, clock or random work, which fits that
([AGENTS.md](../../AGENTS.md), "The decision core stays tiny and pure"; the note on
`MAX_INPUT_LEN` in [crates/gate/src/lib.rs](../../crates/gate/src/lib.rs)).

The Rust code is the same either way. The decision core is shared; only the request reader
differs per proxy.

## How Envoy runs without a container

Envoy is a plain binary started with a YAML config. When Envoy comes off hold, the plan is,
all on `127.0.0.1`: a listener on one port, an ext_authz filter in HTTP mode that asks the gate
on another port ([notes](../../purnell-maneuver-notes.md), "Envoy's ext_authz check runs in HTTP
mode"), then a route to the order service. None of this is built.
A sidecar is a Kubernetes pattern, a copy of Envoy in the same pod as each app. It is not a
different Envoy.

What a sidecar setup adds that this one does not: pod network rules usually force all traffic
through Envoy. Here nothing forces traffic through the proxy, on purpose. The door, a route
that skips the gate, is what the project studies ([README.md](../../README.md), the door
entry in the terms table).

## Where Envoy runs

| Platform | When Envoy comes off hold |
|---|---|
| Linux and WSL | The pinned official release binary, checked against its SHA-256 by a fetch script ([notes](../../purnell-maneuver-notes.md), "Envoy runs as a pinned release binary"). |
| Mac | The Envoy release has only Linux binaries (same note). Homebrew is the likely path. It needs its own pin and check, decided before use. |
| Windows | Envoy ended official Windows support on 2023-08-31 ([Envoy FAQ](https://envoyproxy.io/docs/envoy/latest/faq/windows/win_not_supported_features)). Use the `hyper` gate directly (CI checks it on Linux only), or WSL with Envoy. |

## Caddy, considered and rejected

Caddy was considered for plain Windows. Three reasons against:

- It would add a second request reader and its tests.
- Its `forward_auth` sends a description of the request in `X-Forwarded-*` headers, not the
  request itself.
- It can normalize paths before the gate sees them. That is the escaped-slash bypass shape
  already in [docs/what-it-does.md](../what-it-does.md) (CVE-2021-29492 for Envoy).

The `hyper` gate needs no proxy on Windows. Reopen only with new evidence.
