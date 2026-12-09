//! The golden decision tests' engine (tests/golden/README.md › Engine contract).
//!
//! Reads one JSON request on stdin — the signed snapshot envelope, the request and the
//! Redis URL — decides it with the same engine gateway-rs runs in `rust` mode (commit
//! plan included) and prints the decision on stdout:
//!
//! * `{"outcome": "allow", ...preflight response}`
//! * `{"outcome": "deny", "status", "detail", "headers"}`
//! * `{"outcome": "fallback", "fallback_reason"}`
//!
//! With `"dry_run": true` the decision's counter changes are not committed (shadow mode).
//! With `"mode": "compare"` it compares a Rust answer (`rust`, this program's output)
//! with a Python preflight answer (`python`: {status, body, headers}) using the shadow
//! comparator and prints `{"mismatches": [paths]}`.
//!
//! Secrets come from the environment like the gateway's: the snapshot signing secret
//! (`RUNLEDGER_GATEWAY_EVENT_SIGNING_SECRET`, else `INGEST_SIGNING_SECRET`, else
//! `ADMIN_SECRET`) and the API key pepper (`RUNLEDGER_GATEWAY_API_KEY_PEPPER`, else
//! `API_KEY_PEPPER`, else `SECRET_KEY`).

use std::io::Read;
use std::net::ToSocketAddrs;

use chrono::Utc;
use runledger_gateway_rs::engine::counters::Io;
use runledger_gateway_rs::engine::decide::{self, Env, Input, Outcome};
use runledger_gateway_rs::engine::net;
use runledger_gateway_rs::engine::shadow::{self, Answer};
use runledger_gateway_rs::engine::snapshot::{Envelope, Snapshot};
use serde_json::{json, Value};

fn env_first(names: &[&str]) -> Option<String> {
    names
        .iter()
        .filter_map(|n| std::env::var(n).ok())
        .find(|v| !v.is_empty())
}

fn opt_str(v: &Value) -> Option<String> {
    v.as_str().map(str::to_string)
}

fn print(value: Value) {
    println!("{}", value);
}

#[tokio::main(flavor = "current_thread")]
async fn main() {
    let mut raw = String::new();
    std::io::stdin().read_to_string(&mut raw).expect("stdin");
    let payload: Value = serde_json::from_str(&raw).expect("contract JSON");
    if payload["mode"].as_str() == Some("compare") {
        return print(json!({"mismatches": compare(&payload["rust"], &payload["python"])}));
    }
    let secret = env_first(&[
        "RUNLEDGER_GATEWAY_EVENT_SIGNING_SECRET",
        "INGEST_SIGNING_SECRET",
        "ADMIN_SECRET",
    ])
    .expect("a snapshot signing secret");
    let pepper = env_first(&[
        "RUNLEDGER_GATEWAY_API_KEY_PEPPER",
        "API_KEY_PEPPER",
        "SECRET_KEY",
    ])
    .expect("an API key pepper");

    let envelope: Envelope = match serde_json::from_value(payload["snapshot"].clone()) {
        Ok(e) => e,
        Err(e) => {
            eprintln!("snapshot envelope: {}", e);
            return print(json!({"outcome": "fallback", "fallback_reason": "snapshot_invalid"}));
        }
    };
    let snapshot = match Snapshot::load(&envelope, &secret) {
        Ok(s) => s,
        Err(e) => {
            eprintln!("snapshot: {:?}", e);
            return print(json!({"outcome": "fallback", "fallback_reason": e.reason()}));
        }
    };

    let req = &payload["request"];
    let trusted = net::parse_networks(&snapshot.body.deployment.trusted_proxies);
    let client_ip = net::client_ip(
        req["x_forwarded_for"].as_str(),
        req["peer_ip"].as_str(),
        &trusted,
    );
    let input = Input {
        raw_key: req["raw_key"].as_str().unwrap_or("").to_string(),
        body: req["body"].clone(),
        end_user_id: opt_str(&req["end_user_id"]),
        tags_header: opt_str(&req["tags_header"]),
        region_header: opt_str(&req["region_header"]),
        headroom_header: None,
        timeout_ms: None,
        completion_timeout_ms: None,
        stream_timeout_ms: None,
        client_ip,
    };

    let redis_url = payload["redis_url"]
        .as_str()
        .unwrap_or("redis://127.0.0.1:6379/0");
    let client = redis::Client::open(redis_url).expect("redis url");
    let conn = match redis::aio::ConnectionManager::new(client).await {
        Ok(c) => c,
        Err(_) => {
            return print(json!({"outcome": "fallback", "fallback_reason": "redis_unavailable"}))
        }
    };
    let mut io = Io { conn };
    let secret_lookup = |name: &str| std::env::var(name).ok();
    let resolve = |host: &str, port: u16| -> Option<Result<Vec<std::net::IpAddr>, ()>> {
        Some(
            (host, port)
                .to_socket_addrs()
                .map(|addrs| addrs.map(|a| a.ip()).collect())
                .map_err(|_| ()),
        )
    };
    let env = Env {
        pepper: &pepper,
        secret: &secret_lookup,
        resolve: &resolve,
        now: Utc::now(),
        request_id: uuid::Uuid::new_v4().to_string(),
    };
    let decision = decide::decide(&snapshot, &mut io, &env, &input).await;
    let dry_run = payload["dry_run"].as_bool().unwrap_or(false);
    if !dry_run && !matches!(decision.outcome, Outcome::Fallback(_)) {
        match decision.plan.commit(&mut io).await {
            Ok(true) => {}
            Ok(false) => {
                return print(json!({"outcome": "fallback", "fallback_reason": "counter_race"}))
            }
            Err(_) => {
                return print(
                    json!({"outcome": "fallback", "fallback_reason": "redis_unavailable"}),
                )
            }
        }
    }
    match decision.outcome {
        Outcome::Allow(mut response) => {
            if let Some(obj) = response.as_object_mut() {
                obj.insert("outcome".into(), json!("allow"));
            }
            print(response)
        }
        Outcome::Deny {
            status,
            detail,
            headers,
        } => {
            let headers: serde_json::Map<String, Value> = headers
                .into_iter()
                .map(|(k, v)| (k, Value::String(v)))
                .collect();
            print(
                json!({"outcome": "deny", "status": status, "detail": detail, "headers": headers}),
            )
        }
        Outcome::Fallback(reason) => {
            print(json!({"outcome": "fallback", "fallback_reason": reason}))
        }
    }
}

fn answer_from_rust(out: &Value) -> Option<Answer> {
    match out["outcome"].as_str()? {
        "allow" => Some(Answer::Allow(out.clone())),
        "deny" => Some(Answer::Deny {
            status: out["status"].as_u64()? as u16,
            detail: out["detail"].as_str().unwrap_or("").to_string(),
            headers: out["headers"]
                .as_object()
                .map(shadow::headers_of)
                .unwrap_or_default(),
        }),
        _ => None,
    }
}

fn answer_from_python(py: &Value) -> Option<Answer> {
    let status = py["status"].as_u64()? as u16;
    if status == 200 {
        return Some(Answer::Allow(py["body"].clone()));
    }
    Some(Answer::Deny {
        status,
        detail: shadow::detail_text(&py["body"]),
        headers: py["headers"]
            .as_object()
            .map(shadow::headers_of)
            .unwrap_or_default(),
    })
}

fn compare(rust: &Value, python: &Value) -> Vec<String> {
    match (answer_from_rust(rust), answer_from_python(python)) {
        (Some(r), Some(p)) => shadow::compare(&r, &p),
        _ => vec!["outcome".to_string()],
    }
}
