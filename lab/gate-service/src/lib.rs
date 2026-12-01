//! The gate service: the HTTP server that runs the gate in front of the lab's test-API.
//!
//! This crate holds the server's dependencies and nothing else yet. The gate logic lands
//! in a later change. It sits outside `crates/`: it does I/O, so it is not held to the core
//! crates' `no_std` rule, but the ban on proc-macros and the by-name list of build-script
//! crates in `deny.toml` still cover it.

// Named so the dependencies count as used until the server code needs them.
use hyper as _;
use hyper_util as _;
use tokio as _;
