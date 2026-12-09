//! The gateway decision engine (W5-B): the Python preflight's rules, decided in
//! gateway-rs from the W5-A rule snapshot. See `docs/gateway/decision-engine.mdx`.

pub mod counters;
pub mod decide;
pub mod net;
pub mod pyfmt;
pub mod request;
pub mod shadow;
pub mod snapshot;
pub mod store;
