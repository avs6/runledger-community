//! Shadow mode: compare the Rust decision with the Python preflight's answer.
//!
//! In `shadow` the Rust engine decides first (reads only, no counter changes), then the
//! Python preflight decides and its answer is served. The two answers are compared here
//! and the outcome is counted per workspace in Redis (`runledger:gw:engine:*`), where
//! System Status and `GET /gateway/runtime/engine` read it. A workspace may only be
//! switched to `rust` once its shadow traffic shows no mismatch.
//!
//! What is compared: the outcome (allow / deny); for a deny the status, the detail and
//! the decision headers (`x-*`, `retry-after`; Retry-After within 2 s); for an allow the
//! whole preflight response except what differs by design: the request id (minted per
//! engine), provider credentials in the step headers (each process reads its own
//! environment) and `compiler_config` while the compiler is off (Python fills it from
//! its own CONTEXT_COMPILER_URL setting; nothing reads it then).

use serde_json::{Map, Value};

/// One decision in comparable form.
#[derive(Debug, Clone, PartialEq)]
pub enum Answer {
    Allow(Value),
    Deny {
        status: u16,
        detail: String,
        headers: Vec<(String, String)>,
    },
}

fn decision_headers(headers: &[(String, String)]) -> Vec<(String, String)> {
    let mut out: Vec<(String, String)> = headers
        .iter()
        .map(|(k, v)| (k.to_ascii_lowercase(), v.clone()))
        .filter(|(k, _)| {
            (k.starts_with("x-") || k == "retry-after")
                && !matches!(
                    k.as_str(),
                    "x-content-type-options" | "x-frame-options" | "x-request-id"
                )
                && !k.starts_with("x-ratelimit")
                && !k.starts_with("x-xss")
        })
        .collect();
    out.sort();
    out
}

/// The allow payload without the fields that differ by design.
pub fn comparable(payload: &Value) -> Value {
    let mut v = payload.clone();
    if let Some(obj) = v.as_object_mut() {
        obj.remove("request_id");
        obj.remove("outcome");
        let compiler_on = obj
            .get("compiler_enabled")
            .and_then(Value::as_bool)
            .unwrap_or(false);
        if !compiler_on {
            obj.remove("compiler_config");
        }
        if let Some(Value::Object(decision)) = obj.get_mut("decision") {
            decision.remove("request_id");
        }
        if let Some(Value::Array(steps)) = obj.get_mut("execution_steps") {
            for step in steps {
                if let Some(s) = step.as_object_mut() {
                    if let Some(Value::Object(h)) = s.get("request_headers") {
                        let names: Vec<Value> = h
                            .keys()
                            .map(|k| Value::String(k.to_ascii_lowercase()))
                            .collect();
                        s.insert("request_headers".into(), Value::Array(names));
                    }
                }
            }
        }
    }
    v
}

fn diff(path: &str, a: &Value, b: &Value, out: &mut Vec<String>) {
    if out.len() >= 20 {
        return;
    }
    match (a, b) {
        (Value::Object(x), Value::Object(y)) => {
            let mut keys: Vec<&String> = x.keys().chain(y.keys()).collect();
            keys.sort();
            keys.dedup();
            for k in keys {
                let p = if path.is_empty() {
                    k.clone()
                } else {
                    format!("{}.{}", path, k)
                };
                match (x.get(k), y.get(k)) {
                    (Some(l), Some(r)) => diff(&p, l, r, out),
                    _ => out.push(p),
                }
            }
        }
        (Value::Array(x), Value::Array(y)) => {
            if x.len() != y.len() {
                out.push(format!("{}[len]", path));
                return;
            }
            for (i, (l, r)) in x.iter().zip(y).enumerate() {
                diff(&format!("{}[{}]", path, i), l, r, out);
            }
        }
        (Value::Number(x), Value::Number(y)) => {
            if x.as_f64() != y.as_f64() {
                out.push(path.to_string());
            }
        }
        _ => {
            if a != b {
                out.push(path.to_string());
            }
        }
    }
}

/// Paths (never values) where the two answers differ; empty when they agree.
pub fn compare(rust: &Answer, python: &Answer) -> Vec<String> {
    match (rust, python) {
        (Answer::Allow(r), Answer::Allow(p)) => {
            let mut out = Vec::new();
            diff("", &comparable(r), &comparable(p), &mut out);
            out
        }
        (
            Answer::Deny {
                status: rs,
                detail: rd,
                headers: rh,
            },
            Answer::Deny {
                status: ps,
                detail: pd,
                headers: ph,
            },
        ) => {
            let mut out = Vec::new();
            if rs != ps {
                out.push("status".into());
            }
            if rd != pd {
                out.push("detail".into());
            }
            let (rh, ph) = (decision_headers(rh), decision_headers(ph));
            let keys: std::collections::BTreeSet<&String> =
                rh.iter().chain(ph.iter()).map(|(k, _)| k).collect();
            for k in keys {
                let l = rh.iter().find(|(x, _)| x == k).map(|(_, v)| v);
                let r = ph.iter().find(|(x, _)| x == k).map(|(_, v)| v);
                let same = match (l, r) {
                    (Some(a), Some(b)) if k == "retry-after" => {
                        match (a.parse::<i64>(), b.parse::<i64>()) {
                            (Ok(x), Ok(y)) => (x - y).abs() <= 2,
                            _ => a == b,
                        }
                    }
                    (a, b) => a == b,
                };
                if !same {
                    out.push(format!("headers.{}", k));
                }
            }
            out
        }
        (Answer::Allow(_), Answer::Deny { .. }) | (Answer::Deny { .. }, Answer::Allow(_)) => {
            vec!["outcome".into()]
        }
    }
}

/// A Python deny body's `detail` as the comparison sees it (a string, or the JSON).
pub fn detail_text(body: &Value) -> String {
    match body.get("detail") {
        Some(Value::String(s)) => s.clone(),
        Some(other) => super::pyfmt::json_dumps(other, true),
        None => body.to_string(),
    }
}

pub fn headers_of(map: &Map<String, Value>) -> Vec<(String, String)> {
    map.iter()
        .filter_map(|(k, v)| v.as_str().map(|s| (k.clone(), s.to_string())))
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn ignores_by_design_fields() {
        let a = json!({"request_id": "1", "decision": {"request_id": "1", "x": 1}, "compiler_enabled": false,
            "compiler_config": {"a": 1}, "execution_steps": [{"request_headers": {"Authorization": "Bearer a"}}]});
        let b = json!({"request_id": "2", "decision": {"request_id": "2", "x": 1}, "compiler_enabled": false,
            "compiler_config": null, "execution_steps": [{"request_headers": {"authorization": "Bearer b"}}]});
        assert!(compare(&Answer::Allow(a), &Answer::Allow(b)).is_empty());
    }

    #[test]
    fn reports_paths() {
        let a = json!({"route_alias": "chat", "x": 1.0});
        let b = json!({"route_alias": "mini", "x": 1});
        assert_eq!(
            compare(&Answer::Allow(a), &Answer::Allow(b)),
            vec!["route_alias".to_string()]
        );
        let d1 = Answer::Deny {
            status: 429,
            detail: "x".into(),
            headers: vec![("Retry-After".into(), "30".into())],
        };
        let d2 = Answer::Deny {
            status: 429,
            detail: "x".into(),
            headers: vec![("retry-after".into(), "31".into())],
        };
        assert!(compare(&d1, &d2).is_empty());
    }
}
