//! The chat-completion body as the Python preflight validates it.
//!
//! `GatewayCompletionRequest` (apps/api/runledger_api/schemas/gateway.py) is a pydantic
//! model in lax mode: it coerces strings to numbers, numbers to strings and so on. The
//! engine accepts exactly the JSON types that need no coercion (and the two lossless
//! ones pydantic always applies: an integer for a float field becomes a float, a whole
//! float for an int field becomes an int). Anything else is a fallback, so the Python
//! preflight answers with whatever pydantic decides (often a 422).

use serde_json::{Map, Number, Value};

/// Fields of `GatewayCompletionRequest`, in declaration order (`model_dump` order).
const FIELDS: &[&str] = &[
    "model",
    "messages",
    "metadata",
    "fallback_aliases",
    "temperature",
    "max_tokens",
    "top_p",
    "frequency_penalty",
    "presence_penalty",
    "seed",
    "stop",
    "response_format",
    "tools",
    "tool_choice",
    "stream",
    "cache",
    "semantic_cache",
    "context_compiler",
    "intelligent_routing",
    "reasoning_effort",
    "guardrails",
    "prompt",
    "prompt_variables",
];

/// Request fields that change the answer; part of the cache key (`_CACHE_PARAM_FIELDS`;
/// `n`, `logit_bias` and `parallel_tool_calls` are not model fields, so never present).
const CACHE_PARAM_FIELDS: &[&str] = &[
    "tools",
    "tool_choice",
    "response_format",
    "temperature",
    "top_p",
    "seed",
    "max_tokens",
    "stop",
    "frequency_penalty",
    "presence_penalty",
    "reasoning_effort",
];

#[derive(Debug, Clone)]
pub struct Request {
    /// Every model field, normalized as pydantic stores it (None = null).
    values: Map<String, Value>,
    /// `[m.model_dump(exclude_none=True) for m in body.messages]`.
    pub messages: Vec<Map<String, Value>>,
}

fn float_value(v: &Value) -> Option<Value> {
    match v {
        Value::Null => Some(Value::Null),
        Value::Number(n) => n.as_f64().and_then(Number::from_f64).map(Value::Number),
        _ => None,
    }
}

fn int_value(v: &Value) -> Option<Value> {
    match v {
        Value::Null => Some(Value::Null),
        Value::Number(n) if n.is_i64() || n.is_u64() => Some(Value::Number(n.clone())),
        Value::Number(n) => {
            let f = n.as_f64()?;
            if f.fract() == 0.0 && f.abs() < 9.0e15 {
                Some(Value::from(f as i64))
            } else {
                None
            }
        }
        _ => None,
    }
}

fn opt<F: Fn(&Value) -> bool>(v: &Value, ok: F) -> Option<Value> {
    if v.is_null() || ok(v) {
        Some(v.clone())
    } else {
        None
    }
}

fn str_list(v: &Value) -> bool {
    v.as_array()
        .map(|a| a.iter().all(Value::is_string))
        .unwrap_or(false)
}

fn message(v: &Value) -> Option<Map<String, Value>> {
    let obj = v.as_object()?;
    let role = obj.get("role")?.as_str()?;
    let content = match obj.get("content") {
        None | Some(Value::Null) => Value::String(String::new()),
        Some(Value::String(s)) => Value::String(s.clone()),
        Some(Value::Array(a)) => Value::Array(a.clone()),
        Some(_) => return None,
    };
    let mut out = Map::new();
    out.insert("role".into(), Value::String(role.to_string()));
    out.insert("content".into(), content);
    for (k, v) in obj {
        if k != "role" && k != "content" && !v.is_null() {
            out.insert(k.clone(), v.clone());
        }
    }
    Some(out)
}

impl Request {
    /// Validate like pydantic; None when the engine can't be sure of pydantic's answer.
    pub fn parse(body: &Value) -> Option<Request> {
        let obj = body.as_object()?;
        let null = Value::Null;
        let get = |k: &str| obj.get(k).unwrap_or(&null);
        let mut values = Map::new();
        for field in FIELDS {
            let raw = get(field);
            let value = match *field {
                "model" => Some(raw.clone()).filter(Value::is_string),
                "messages" => {
                    let list = raw.as_array()?;
                    let mut dumped = Vec::with_capacity(list.len());
                    for m in list {
                        dumped.push(Value::Object(message(m)?));
                    }
                    Some(Value::Array(dumped))
                }
                "metadata" | "response_format" | "prompt_variables" => opt(raw, Value::is_object),
                "fallback_aliases" | "guardrails" => opt(raw, str_list),
                "temperature" | "top_p" | "frequency_penalty" | "presence_penalty" => {
                    float_value(raw)
                }
                "max_tokens" | "seed" => int_value(raw),
                "stop" => opt(raw, |v| v.is_string() || str_list(v)),
                "tools" => opt(raw, |v| {
                    v.as_array()
                        .map(|a| a.iter().all(Value::is_object))
                        .unwrap_or(false)
                }),
                "tool_choice" => opt(raw, |v| v.is_string() || v.is_object()),
                "reasoning_effort" => opt(raw, Value::is_string),
                "prompt" => opt(raw, |v| {
                    v.as_str()
                        .map(|s| s.chars().count() <= 300)
                        .unwrap_or(false)
                }),
                "stream" | "semantic_cache" | "context_compiler" | "intelligent_routing" => {
                    match obj.get(*field) {
                        None => Some(Value::Bool(false)),
                        Some(Value::Bool(b)) => Some(Value::Bool(*b)),
                        Some(_) => None,
                    }
                }
                "cache" => match obj.get("cache") {
                    None => Some(Value::Bool(true)),
                    Some(Value::Bool(b)) => Some(Value::Bool(*b)),
                    Some(_) => None,
                },
                _ => None,
            }?;
            values.insert((*field).to_string(), value);
        }
        let messages = values["messages"]
            .as_array()
            .map(|a| a.iter().filter_map(|m| m.as_object().cloned()).collect())
            .unwrap_or_default();
        Some(Request { values, messages })
    }

    pub fn get(&self, field: &str) -> &Value {
        static NULL: Value = Value::Null;
        self.values.get(field).unwrap_or(&NULL)
    }

    pub fn model(&self) -> &str {
        self.get("model").as_str().unwrap_or("")
    }

    pub fn flag(&self, field: &str) -> bool {
        self.get(field).as_bool().unwrap_or(false)
    }

    pub fn str_field(&self, field: &str) -> Option<&str> {
        self.get(field).as_str()
    }

    pub fn metadata(&self) -> Map<String, Value> {
        self.get("metadata")
            .as_object()
            .cloned()
            .unwrap_or_default()
    }

    pub fn max_tokens(&self) -> Option<i64> {
        self.get("max_tokens").as_i64()
    }

    pub fn tools(&self) -> Option<&Vec<Value>> {
        self.get("tools").as_array()
    }

    /// `body.model_dump(mode="json")`: every field, nulls included, in field order.
    pub fn dump(&self) -> Map<String, Value> {
        self.values.clone()
    }

    /// `_cache_params(body)`: the answer-changing parameters that are set.
    pub fn cache_params(&self) -> Map<String, Value> {
        let mut out = Map::new();
        for field in CACHE_PARAM_FIELDS {
            let v = self.get(field);
            if !v.is_null() {
                out.insert((*field).to_string(), v.clone());
            }
        }
        out
    }
}

/// Python truthiness of a JSON value.
pub fn truthy(v: &Value) -> bool {
    match v {
        Value::Null => false,
        Value::Bool(b) => *b,
        Value::Number(n) => n.as_f64().map(|f| f != 0.0).unwrap_or(true),
        Value::String(s) => !s.is_empty(),
        Value::Array(a) => !a.is_empty(),
        Value::Object(o) => !o.is_empty(),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn normalizes_like_pydantic() {
        let r = Request::parse(&json!({
            "model": "m",
            "messages": [{"role": "user", "content": null, "x": null, "y": {"a": null}}],
            "temperature": 1,
            "max_tokens": 100.0,
            "unknown": 5
        }))
        .unwrap();
        assert_eq!(
            Value::Object(r.messages[0].clone()),
            json!({"role": "user", "content": "", "y": {"a": null}})
        );
        assert_eq!(r.get("temperature"), &json!(1.0));
        assert_eq!(r.get("max_tokens"), &json!(100));
        assert!(r.dump().get("unknown").is_none());
        assert_eq!(r.get("cache"), &json!(true));
    }

    #[test]
    fn refuses_coercions() {
        assert!(
            Request::parse(&json!({"model": "m", "messages": [], "temperature": "0.5"})).is_none()
        );
        assert!(Request::parse(&json!({"model": "m", "messages": [], "stream": "true"})).is_none());
        assert!(Request::parse(&json!({"model": 5, "messages": []})).is_none());
        assert!(Request::parse(&json!({"model": "m", "messages": [{"content": "x"}]})).is_none());
    }
}
