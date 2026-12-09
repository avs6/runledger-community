mod writes;

use runledger_gateway_rs::engine::decide::{self as engine_decide, Outcome};
use runledger_gateway_rs::engine::shadow::{self, Answer};
use runledger_gateway_rs::engine::store::{Mode, Resolved, Store};

use std::collections::HashMap;
use std::env;
use std::net::{IpAddr, SocketAddr};
use std::sync::{Arc, Mutex};
use std::time::Instant;

use axum::body::Body;
use axum::extract::{ConnectInfo, State};
use axum::http::{HeaderMap, HeaderValue, StatusCode};
use axum::response::{IntoResponse, Response};
use axum::routing::{get, post};
use axum::{Json, Router};
use chrono::Utc;
use futures_util::StreamExt;
use hmac::{Hmac, Mac};
use reqwest::Client;
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use sha2::Sha256;
use tracing::{error, info};
use uuid::Uuid;

type HmacSha256 = Hmac<Sha256>;

#[derive(Clone)]
struct AppState {
    http: Client,
    control_plane_url: String,
    /// Secret sent on control-plane calls (the dedicated internal token when set).
    admin_secret: String,
    /// Header that carries it: x-gateway-internal-token, or legacy x-admin-secret.
    internal_auth_header: &'static str,
    event_signing_secret: String,
    /// Proxies whose X-Forwarded-For is believed (RUNLEDGER_GATEWAY_TRUSTED_PROXIES).
    trusted_proxies: Vec<IpNet>,
    /// Ceiling for control-plane calls (preflight, finalize, events…), so a stuck API
    /// can't hang requests forever (RUNLEDGER_CONTROL_PLANE_TIMEOUT_MS; review G-22).
    control_plane_timeout: std::time::Duration,
    /// The async write path (W5-D): None = every write is a synchronous API call.
    writes: Option<Arc<writes::WriteStream>>,
    /// Last queued route success per route, so a busy route queues at most one per
    /// second; cleared when this gateway reports a failure for the route.
    route_success_sent: Arc<Mutex<HashMap<String, Instant>>>,
    /// The Rust decision engine (W5-B): None = every request takes the Python preflight.
    engine: Option<Arc<Store>>,
    /// Last `last_used_at` stamp sent per API key for Rust-decided requests (one per
    /// five minutes, the API's own throttle).
    last_used_sent: Arc<Mutex<HashMap<String, Instant>>>,
}

#[derive(Debug, Clone, Serialize)]
struct RuntimePreflightRequest {
    raw_key: String,
    body: Value,
    end_user_id: Option<String>,
    tags_header: Option<String>,
    region_header: Option<String>,
    /// X-RunLedger-Headroom (off | cache | token | agent): per-request Headroom override,
    /// validated by the API (W4-A).
    headroom_header: Option<String>,
    timeout_ms: Option<i64>,
    completion_timeout_ms: Option<i64>,
    stream_timeout_ms: Option<i64>,
    client_ip: Option<String>,
}

// Mirrors the API's preflight payload; not every field is read here.
#[allow(dead_code)]
#[derive(Debug, Deserialize)]
struct RuntimeExecutionStep {
    route_id: String,
    alias: String,
    provider: String,
    target_model: String,
    execution_mode: String,
    base_url: Option<String>,
    api_key_env_var: Option<String>,
    priority: i64,
    timeout_ms: Option<i64>,
    retry_count: i64,
    region: Option<String>,
    deployment_status: String,
    trigger: String,
    required_error_triggers: Vec<String>,
    decision_reason: Option<String>,
    request_method: String,
    request_url: Option<String>,
    request_headers: std::collections::HashMap<String, String>,
    request_body: Value,
    #[serde(default)]
    response_format: Option<String>,
    #[serde(default)]
    provider_stream_format: Option<String>,
    #[serde(default)]
    mirror_sample_pct: f64,
}

// Mirrors the API's preflight payload; not every field is read here.
#[allow(dead_code)]
#[derive(Debug, Deserialize)]
struct RuntimePreflightResponse {
    api_key_id: Option<String>,
    workspace_id: String,
    tenant_id: String,
    auth_mode: String,
    model_requested: String,
    route_alias: String,
    preferred_region: Option<String>,
    request_tags: Vec<String>,
    missing_metadata: Vec<String>,
    cache_hit_kind: Option<String>,
    cached_response: Option<Value>,
    // Echoed on finalize so cache lookup and store use the same key and scope.
    #[serde(default)]
    cache_key: Option<String>,
    #[serde(default)]
    semantic_scope: Option<String>,
    prepared_messages: Vec<Value>,
    effective_tools: Option<Vec<Value>>,
    effective_reasoning_effort: Option<String>,
    compiler_enabled: bool,
    compiler_config: Option<Value>,
    semantic_cache_enabled: bool,
    guardrails_enabled: bool,
    ir_decision: Option<Value>,
    decision_reason: Option<String>,
    execution_steps: Vec<RuntimeExecutionStep>,
    /// Minted by preflight; echoed on finalize, mirror and runtime events so the
    /// request row, its guardrail events and its run share one id (review G-19).
    #[serde(default)]
    request_id: Option<String>,
    /// Structured "why" record, echoed on finalize and stored on the run.
    #[serde(default)]
    decision: Option<Value>,
    /// `cache=…; budget=…; guardrail=…`, completed with the served route below.
    #[serde(default)]
    decision_header: Option<String>,
    /// The client asked for a stream but a rule can only be enforced on the whole answer
    /// (post-call guardrails, an argument-only tool block): call the provider without
    /// streaming, finalize (which may 451/202), then send the answer as SSE (W3.5 #10).
    #[serde(default)]
    buffer_stream: bool,
    #[serde(default)]
    buffer_stream_reason: Option<String>,
    /// W5-D: per route id, the price and budget pending-spend keys to add a call to.
    #[serde(default)]
    spend_plan: Option<Value>,
    /// W5-D: finalize runs response guardrails, so it decides the answer: await it.
    /// Defaults to true, so an older API never gets its finalize queued.
    #[serde(default = "default_true")]
    post_call_checks: bool,
    /// W5-D: tool policies exist, so an answer with tool calls awaits finalize.
    #[serde(default = "default_true")]
    tool_call_rules: bool,
    /// W5-B: what Rust's decision would have had the Python preflight write (guardrail
    /// events, the key's usage stamp). Rides on this request's finalize, so it is one
    /// write; sent on its own if the request ends without one. Never from the API.
    #[serde(skip)]
    decision_record: Option<Value>,
}

fn default_true() -> bool {
    true
}

#[derive(Debug, Clone, Serialize)]
struct RuntimeFinalizeRequest {
    workspace_id: String,
    route_id: String,
    api_key_id: Option<String>,
    model_requested: String,
    prepared_messages: Vec<Value>,
    response_json: Value,
    request_metadata: Value,
    request_tags: Vec<String>,
    latency_ms: Option<i64>,
    total_wall_ms: Option<i64>,
    decision_reason: Option<String>,
    end_user_id: Option<String>,
    cache: bool,
    semantic_cache_enabled: bool,
    guardrails_enabled: bool,
    compiler_enabled: bool,
    compiler_config: Option<Value>,
    ir_decision: Option<Value>,
    cache_key: Option<String>,
    semantic_scope: Option<String>,
    request_id: Option<String>,
    decision: Option<Value>,
    /// Idempotency key: the API records this write once (W5-D).
    event_id: Option<String>,
    /// stream | sync | sync_fallback: how the write reached the API.
    write_source: Option<String>,
    /// W5-B: the decision record of a request Rust decided (see RuntimePreflightResponse).
    #[serde(skip_serializing_if = "Option::is_none")]
    decision_record: Option<Value>,
}

#[derive(Debug, Serialize)]
struct RuntimeProviderExecuteRequest {
    route_id: String,
    request_body: Value,
    stream: bool,
    timeout_ms: Option<i64>,
}

#[derive(Debug, Serialize)]
struct RuntimeRouteResultRequest {
    route_id: String,
    success: bool,
    transient: bool,
    error_detail: Option<String>,
    /// When the gateway saw the result (epoch ms); a stale queued success is skipped.
    at_ms: Option<i64>,
}

#[derive(Debug, Serialize)]
struct RuntimeMirrorRequest {
    workspace_id: String,
    route_id: String,
    model_requested: String,
    request_body: Value,
    response_json: Value,
    request_tags: Vec<String>,
    preferred_region: Option<String>,
    sampled: bool,
    api_key_id: Option<String>,
    end_user_id: Option<String>,
    request_metadata: Value,
    request_id: Option<String>,
    /// Idempotency key: the shadow call is recorded once (W5-D).
    event_id: Option<String>,
}

#[derive(Serialize)]
struct RuntimeEventBatch {
    workspace_id: String,
    source_service: String,
    events: Vec<Value>,
}

struct ProviderFailure {
    upstream_status: Option<u16>,
    body: String,
    transient: bool,
    classified_triggers: Vec<String>,
    /// Provider's Retry-After, in milliseconds, when it sent one.
    retry_after_ms: Option<u64>,
}

enum ProviderSuccess {
    Json {
        response_json: Value,
        latency_ms: i64,
    },
    Stream {
        response: Response,
        latency_ms: i64,
    },
}

// ── Response normalizers ────────────────────────────────────────────────────────

fn normalize_bedrock_converse(raw: &Value, model: &str) -> Value {
    let output = raw.get("output").unwrap_or(&Value::Null);
    let message = output.get("message").unwrap_or(&Value::Null);
    let content_blocks = message.get("content").and_then(|c| c.as_array());
    let text = content_blocks
        .map(|blocks| {
            blocks
                .iter()
                .filter_map(|b| b.get("text").and_then(|t| t.as_str()))
                .collect::<Vec<_>>()
                .join(" ")
        })
        .unwrap_or_default();
    let usage = raw.get("usage").unwrap_or(&Value::Null);
    let input_tokens = usage
        .get("inputTokens")
        .and_then(|v| v.as_u64())
        .unwrap_or(0);
    let output_tokens = usage
        .get("outputTokens")
        .and_then(|v| v.as_u64())
        .unwrap_or(0);
    let stop_reason = raw
        .get("stopReason")
        .and_then(|v| v.as_str())
        .unwrap_or("end_turn");
    let finish_reason = match stop_reason {
        "end_turn" | "stop_sequence" => "stop",
        "max_tokens" => "length",
        other => other,
    };
    openai_response(model, &text, input_tokens, output_tokens, finish_reason)
}

fn normalize_gemini(raw: &Value, model: &str) -> Value {
    let candidates = raw.get("candidates").and_then(|c| c.as_array());
    let first = candidates.and_then(|c| c.first()).unwrap_or(&Value::Null);
    let parts = first
        .get("content")
        .and_then(|c| c.get("parts"))
        .and_then(|p| p.as_array());
    let text = parts
        .map(|ps| {
            ps.iter()
                .filter_map(|p| p.get("text").and_then(|t| t.as_str()))
                .collect::<Vec<_>>()
                .join("")
        })
        .unwrap_or_default();
    let finish_raw = first
        .get("finishReason")
        .and_then(|v| v.as_str())
        .unwrap_or("STOP");
    let finish_reason = match finish_raw {
        "STOP" => "stop",
        "MAX_TOKENS" => "length",
        "SAFETY" => "content_filter",
        other => other,
    };
    let meta = raw.get("usageMetadata").unwrap_or(&Value::Null);
    let input_tokens = meta
        .get("promptTokenCount")
        .and_then(|v| v.as_u64())
        .unwrap_or(0);
    let output_tokens = meta
        .get("candidatesTokenCount")
        .and_then(|v| v.as_u64())
        .unwrap_or(0);
    openai_response(model, &text, input_tokens, output_tokens, finish_reason)
}

fn openai_response(
    model: &str,
    content: &str,
    input_tokens: u64,
    output_tokens: u64,
    finish_reason: &str,
) -> Value {
    json!({
        "id": format!("rl-gw-{}", Uuid::new_v4().simple()),
        "object": "chat.completion",
        "model": model,
        "choices": [{
            "index": 0,
            "message": {"role": "assistant", "content": content},
            "finish_reason": finish_reason,
        }],
        "usage": {
            "prompt_tokens": input_tokens,
            "completion_tokens": output_tokens,
            "total_tokens": input_tokens + output_tokens,
        }
    })
}

fn maybe_normalize_response(raw: Value, step: &RuntimeExecutionStep) -> Value {
    match step.response_format.as_deref() {
        Some("bedrock_converse") => normalize_bedrock_converse(&raw, &step.target_model),
        Some("gemini") => normalize_gemini(&raw, &step.target_model),
        _ => raw,
    }
}

// ── Streaming format converters ─────────────────────────────────────────────────

fn sse_chunk(content: &str, model: &str, finish: bool) -> Vec<u8> {
    let chunk = json!({
        "id": "rl-gw-chunk",
        "object": "chat.completion.chunk",
        "model": model,
        "choices": [{
            "index": 0,
            "delta": if finish { json!({}) } else { json!({"content": content}) },
            "finish_reason": if finish { Value::String("stop".into()) } else { Value::Null },
        }]
    });
    format!("data: {}\n\n", chunk).into_bytes()
}

fn convert_gemini_sse_to_openai(line: &str, model: &str) -> Option<Vec<u8>> {
    if !line.starts_with("data: ") {
        return None;
    }
    let raw_str = line[6..].trim();
    if raw_str.is_empty() || raw_str == "[DONE]" {
        return None;
    }
    let raw: Value = serde_json::from_str(raw_str).ok()?;
    let candidates = raw.get("candidates")?.as_array()?;
    let first = candidates.first()?;
    let parts = first.get("content")?.get("parts")?.as_array()?;
    let text: String = parts
        .iter()
        .filter_map(|p| p.get("text").and_then(|t| t.as_str()))
        .collect();
    if text.is_empty() {
        return None;
    }
    Some(sse_chunk(&text, model, false))
}

fn parse_bedrock_event_stream_chunk(data: &[u8]) -> Vec<(String, Vec<u8>)> {
    let mut events = Vec::new();
    let mut offset = 0;
    while offset + 12 <= data.len() {
        let total_len = u32::from_be_bytes([
            data[offset],
            data[offset + 1],
            data[offset + 2],
            data[offset + 3],
        ]) as usize;
        if total_len < 16 || offset + total_len > data.len() {
            break;
        }
        let headers_len = u32::from_be_bytes([
            data[offset + 4],
            data[offset + 5],
            data[offset + 6],
            data[offset + 7],
        ]) as usize;
        let headers_start = offset + 12;
        let headers_end = headers_start + headers_len;
        if headers_end > offset + total_len {
            break;
        }
        let mut event_type = String::new();
        let mut hdr_offset = headers_start;
        while hdr_offset < headers_end {
            if hdr_offset >= data.len() {
                break;
            }
            let name_len = data[hdr_offset] as usize;
            hdr_offset += 1;
            if hdr_offset + name_len > headers_end {
                break;
            }
            let name =
                String::from_utf8_lossy(&data[hdr_offset..hdr_offset + name_len]).to_string();
            hdr_offset += name_len;
            if hdr_offset + 3 > headers_end {
                break;
            }
            let _header_type = data[hdr_offset];
            hdr_offset += 1;
            let value_len = u16::from_be_bytes([data[hdr_offset], data[hdr_offset + 1]]) as usize;
            hdr_offset += 2;
            if hdr_offset + value_len > headers_end {
                break;
            }
            let value =
                String::from_utf8_lossy(&data[hdr_offset..hdr_offset + value_len]).to_string();
            hdr_offset += value_len;
            if name == ":event-type" {
                event_type = value;
            }
        }
        let payload_start = headers_end;
        let payload_end = offset + total_len - 4;
        let payload = if payload_end > payload_start {
            data[payload_start..payload_end].to_vec()
        } else {
            Vec::new()
        };
        events.push((event_type, payload));
        offset += total_len;
    }
    events
}

fn bedrock_event_to_openai_sse(event_type: &str, payload: &[u8], model: &str) -> Option<Vec<u8>> {
    match event_type {
        "contentBlockDelta" => {
            let v: Value = serde_json::from_slice(payload).ok()?;
            let text = v.get("delta")?.get("text")?.as_str()?;
            if text.is_empty() {
                return None;
            }
            Some(sse_chunk(text, model, false))
        }
        "messageStop" => Some(sse_chunk("", model, true)),
        _ => None,
    }
}

// ── Main ────────────────────────────────────────────────────────────────────────

#[tokio::main]
async fn main() {
    tracing_subscriber::fmt()
        .with_env_filter(
            env::var("RUST_LOG")
                .unwrap_or_else(|_| "runledger_gateway_rs=info,tower_http=info".to_string()),
        )
        .init();

    let control_plane_url = env::var("RUNLEDGER_CONTROL_PLANE_URL")
        .unwrap_or_else(|_| "http://runledger-api:8000".to_string())
        .trim_end_matches('/')
        .to_string();
    // Control-plane channel secret (review tr-security / cd:S-05): a dedicated
    // RUNLEDGER_GATEWAY_INTERNAL_TOKEN, sent as x-gateway-internal-token. The shared
    // admin secret is only a fallback for deployments that have not set one yet.
    let admin_secret_fallback = env::var("RUNLEDGER_CONTROL_PLANE_ADMIN_SECRET")
        .or_else(|_| env::var("ADMIN_SECRET"))
        .ok()
        .filter(|v| !v.is_empty());
    let (internal_auth_header, admin_secret) = match env::var("RUNLEDGER_GATEWAY_INTERNAL_TOKEN")
        .ok()
        .filter(|v| !v.is_empty())
    {
        Some(token) => ("x-gateway-internal-token", token),
        None => (
            "x-admin-secret",
            admin_secret_fallback
                .clone()
                .expect("RUNLEDGER_GATEWAY_INTERNAL_TOKEN (or legacy ADMIN_SECRET) must be set"),
        ),
    };
    let event_signing_secret = env::var("RUNLEDGER_GATEWAY_EVENT_SIGNING_SECRET")
        .ok()
        .filter(|v| !v.is_empty())
        .or(admin_secret_fallback)
        .unwrap_or_else(|| admin_secret.clone());
    let bind = env::var("RUNLEDGER_GATEWAY_BIND").unwrap_or_else(|_| "0.0.0.0:8210".to_string());
    let trusted_proxies =
        parse_trusted_proxies(&env::var("RUNLEDGER_GATEWAY_TRUSTED_PROXIES").unwrap_or_default());
    info!(
        "trusted proxies for X-Forwarded-For: {}",
        trusted_proxies.len()
    );

    let control_plane_timeout = std::time::Duration::from_millis(
        env::var("RUNLEDGER_CONTROL_PLANE_TIMEOUT_MS")
            .ok()
            .and_then(|v| v.parse::<u64>().ok())
            .filter(|ms| *ms > 0)
            .unwrap_or(30_000),
    );
    let http = Client::builder()
        .connect_timeout(std::time::Duration::from_secs(5))
        .pool_idle_timeout(std::time::Duration::from_secs(90))
        .build()
        .expect("http client");

    let writes = writes::WriteStream::from_env();
    if let Some(writes) = &writes {
        writes.check().await;
        writes.spawn_monitor();
    }
    let engine = Store::from_env(&event_signing_secret);
    if let Some(engine) = &engine {
        engine.spawn_invalidation_listener();
    }
    let state = Arc::new(AppState {
        http,
        control_plane_url,
        admin_secret,
        internal_auth_header,
        event_signing_secret,
        trusted_proxies,
        control_plane_timeout,
        writes,
        route_success_sent: Arc::new(Mutex::new(HashMap::new())),
        engine,
        last_used_sent: Arc::new(Mutex::new(HashMap::new())),
    });

    let app = Router::new()
        .route("/health/live", get(health_live))
        .route("/health/ready", get(health_ready))
        .route("/health/writes", get(health_writes))
        .route("/gateway/chat/completions", post(gateway_chat_completions))
        .with_state(state);

    let listener = tokio::net::TcpListener::bind(&bind)
        .await
        .unwrap_or_else(|err| panic!("failed to bind {}: {}", bind, err));
    info!("runledger-gateway-rs listening on {}", bind);
    serve(listener, app).await.unwrap();
}

/// Serve with TCP_NODELAY on every accepted socket. Without it Nagle's algorithm holds
/// the last small write of a streamed response (the chunked terminator) until the
/// client's delayed ACK arrives: +43 ms at the end of every stream (W5-0, spike #1).
async fn serve(listener: tokio::net::TcpListener, app: Router) -> std::io::Result<()> {
    axum::serve(
        listener,
        app.into_make_service_with_connect_info::<SocketAddr>(),
    )
    .tcp_nodelay(true)
    .await
}

async fn health_live() -> impl IntoResponse {
    Json(json!({"ok": true, "service": "runledger-gateway-rs"}))
}

/// The write path's mode (stream | sync_fallback | sync) and counters (W5-D); the API's
/// System Status page shows it.
async fn health_writes(State(state): State<Arc<AppState>>) -> Response {
    match &state.writes {
        Some(writes) => Json(writes.status_json()).into_response(),
        None => Json(json!({"mode": "sync", "reason": "write stream disabled"})).into_response(),
    }
}

async fn health_ready(State(state): State<Arc<AppState>>) -> Response {
    let url = format!("{}/health/live", state.control_plane_url);
    match state
        .http
        .get(url)
        .timeout(state.control_plane_timeout)
        .send()
        .await
    {
        Ok(resp) if resp.status().is_success() => {
            Json(json!({"ok": true, "ready": true})).into_response()
        }
        Ok(resp) => (
            StatusCode::SERVICE_UNAVAILABLE,
            Json(json!({"ok": false, "detail": format!("control plane unhealthy: {}", resp.status())})),
        )
            .into_response(),
        Err(err) => (
            StatusCode::SERVICE_UNAVAILABLE,
            Json(json!({"ok": false, "detail": format!("control plane unreachable: {}", err)})),
        )
            .into_response(),
    }
}

async fn gateway_chat_completions(
    State(state): State<Arc<AppState>>,
    ConnectInfo(peer): ConnectInfo<SocketAddr>,
    headers: HeaderMap,
    Json(body): Json<Value>,
) -> Response {
    // Whole-request clock: total_wall_ms minus provider latency is the gateway's own
    // overhead (preflight, routing, control-plane hops) (review G-15).
    let request_started = Instant::now();
    let auth_header = match headers
        .get("authorization")
        .and_then(|value| value.to_str().ok())
    {
        Some(value) if value.starts_with("Bearer ") => value.to_string(),
        _ => {
            return (
                StatusCode::UNAUTHORIZED,
                Json(json!({"detail": "Missing bearer token"})),
            )
                .into_response()
        }
    };
    let raw_key = auth_header.trim_start_matches("Bearer ").trim().to_string();
    let stream = body
        .get("stream")
        .and_then(|value| value.as_bool())
        .unwrap_or(false);
    let end_user_id = header_value(&headers, "x-runledger-end-user-id");
    let tags_header = header_value(&headers, "x-runledger-tags");
    let region_header = header_value(&headers, "x-runledger-region");
    let headroom_header = header_value(&headers, "x-runledger-headroom");
    let timeout_ms =
        header_value(&headers, "x-runledger-timeout-ms").and_then(|v| v.parse::<i64>().ok());
    let completion_timeout_ms = header_value(&headers, "x-runledger-completion-timeout-ms")
        .and_then(|v| v.parse::<i64>().ok());
    let stream_timeout_ms =
        header_value(&headers, "x-runledger-stream-timeout-ms").and_then(|v| v.parse::<i64>().ok());
    // The socket peer, or — only when the peer is a trusted proxy — the right-most
    // untrusted X-Forwarded-For hop, so clients can't claim an allow-listed IP (G-18).
    let client_ip = Some(
        client_ip_from(
            peer.ip(),
            header_value(&headers, "x-forwarded-for").as_deref(),
            &state.trusted_proxies,
        )
        .to_string(),
    );

    let preflight = match decide_preflight(
        &state,
        RuntimePreflightRequest {
            raw_key,
            body: body.clone(),
            end_user_id: end_user_id.clone(),
            tags_header,
            region_header,
            headroom_header,
            timeout_ms,
            completion_timeout_ms,
            stream_timeout_ms,
            client_ip,
        },
    )
    .await
    {
        Ok(preflight) => preflight,
        Err(response) => return response,
    };

    if preflight.cached_response.is_some() || preflight.execution_steps.is_empty() {
        // No finalize will carry it.
        emit_decision_record(&state, preflight.decision_record.clone());
    }
    if let Some(cached) = preflight.cached_response {
        let mut response = (StatusCode::OK, Json(cached)).into_response();
        let kind = preflight.cache_hit_kind.as_deref().unwrap_or("exact");
        if let Ok(value) = HeaderValue::from_str(kind) {
            response.headers_mut().insert("x-runledger-cache", value);
        }
        set_decision_header(&mut response, preflight.decision_header.as_deref(), None);
        return response;
    }
    if preflight.execution_steps.is_empty() {
        return (
            StatusCode::BAD_GATEWAY,
            Json(json!({"detail": "gateway preflight returned no execution steps"})),
        )
            .into_response();
    }

    let mut last_error_body = String::new();
    let mut last_upstream_status = None;
    let mut last_route_id = None;
    let mut last_error_triggers: Vec<String> = Vec::new();
    // After a non-transient failure (400/403/413…) only steps whose error triggers match
    // it can help; plain fallbacks are skipped and, if none matches, the provider's
    // status is returned instead of 502 (review G-11).
    let mut last_failure_transient = true;
    let started_at = Utc::now().to_rfc3339();
    let request_id = preflight.request_id.clone().unwrap_or_else(uuid_like);
    // A buffered stream runs the provider call like a JSON one; only the reply is SSE.
    let upstream_stream = stream && !preflight.buffer_stream;

    for step in &preflight.execution_steps {
        if !step_runs_after(
            &step.required_error_triggers,
            &last_error_triggers,
            last_failure_transient,
        ) {
            continue;
        }
        last_route_id = Some(step.route_id.clone());
        let max_attempts = std::cmp::max(1_i64, step.retry_count + 1);
        for attempt in 0..max_attempts {
            match execute_step(&state, step, upstream_stream).await {
                Ok(ProviderSuccess::Stream {
                    response,
                    latency_ms,
                }) => {
                    let event = request_completed_event(
                        &request_id,
                        &preflight,
                        step,
                        latency_ms,
                        &started_at,
                        &Utc::now().to_rfc3339(),
                    );
                    // Off the time-to-first-byte path (W5-0, spike #3): the event is sent in
                    // the background, and the stream's finalize waits for it, so the API
                    // still sees the event (which may create the request row) before the
                    // finalize that completes that row.
                    let events_state = state.clone();
                    let workspace_id = preflight.workspace_id.clone();
                    let event_sent = tokio::spawn(async move {
                        if let Err(err) =
                            emit_runtime_events(&events_state, &workspace_id, vec![event]).await
                        {
                            error!("runtime event emit failed: {}", err);
                        }
                    });
                    // Meter streamed calls (review G-03): tee the stream and, once it ends
                    // (or the client disconnects), finalize with the reassembled completion.
                    let finalize_template = RuntimeFinalizeRequest {
                        workspace_id: preflight.workspace_id.clone(),
                        route_id: step.route_id.clone(),
                        api_key_id: preflight.api_key_id.clone(),
                        model_requested: preflight.model_requested.clone(),
                        prepared_messages: preflight.prepared_messages.clone(),
                        response_json: Value::Null,
                        request_metadata: body
                            .get("metadata")
                            .cloned()
                            .unwrap_or_else(|| json!({})),
                        request_tags: preflight.request_tags.clone(),
                        latency_ms: Some(latency_ms),
                        total_wall_ms: Some(request_started.elapsed().as_millis() as i64),
                        decision_reason: step
                            .decision_reason
                            .clone()
                            .or(preflight.decision_reason.clone()),
                        end_user_id: end_user_id.clone(),
                        // Streamed answers aren't written to the response cache, and the
                        // answer is already delivered, so post-call guardrails can't block
                        // it — finalize only records the call.
                        cache: false,
                        semantic_cache_enabled: false,
                        guardrails_enabled: false,
                        compiler_enabled: preflight.compiler_enabled,
                        compiler_config: preflight.compiler_config.clone(),
                        ir_decision: preflight.ir_decision.clone(),
                        cache_key: preflight.cache_key.clone(),
                        semantic_scope: preflight.semantic_scope.clone(),
                        request_id: Some(request_id.clone()),
                        decision: preflight.decision.clone(),
                        event_id: Some(uuid_like()),
                        write_source: None,
                        decision_record: preflight.decision_record.clone(),
                    };
                    let mut streamed = tee_stream_for_finalize(
                        response,
                        state.clone(),
                        finalize_template,
                        step.target_model.clone(),
                        Some(event_sent),
                        plan_step(&preflight, &step.route_id),
                    );
                    set_decision_header(
                        &mut streamed,
                        preflight.decision_header.as_deref(),
                        Some(step),
                    );
                    return streamed;
                }
                Ok(ProviderSuccess::Json {
                    response_json,
                    latency_ms,
                }) => {
                    // Queue the finalize (W5-D) unless it can still change the answer:
                    // response guardrails, or tool policies and an answer with tool calls.
                    let may_queue = !preflight.post_call_checks
                        && !(preflight.tool_call_rules && has_tool_calls(&response_json));
                    match finalize_call(
                        &state,
                        RuntimeFinalizeRequest {
                            workspace_id: preflight.workspace_id.clone(),
                            route_id: step.route_id.clone(),
                            api_key_id: preflight.api_key_id.clone(),
                            model_requested: preflight.model_requested.clone(),
                            prepared_messages: preflight.prepared_messages.clone(),
                            response_json: response_json.clone(),
                            request_metadata: body
                                .get("metadata")
                                .cloned()
                                .unwrap_or_else(|| json!({})),
                            request_tags: preflight.request_tags.clone(),
                            latency_ms: Some(latency_ms),
                            total_wall_ms: Some(request_started.elapsed().as_millis() as i64),
                            decision_reason: step
                                .decision_reason
                                .clone()
                                .or(preflight.decision_reason.clone()),
                            end_user_id: end_user_id.clone(),
                            // Streamed answers (buffered ones too) aren't cached.
                            cache: !stream
                                && body
                                    .get("cache")
                                    .and_then(|value| value.as_bool())
                                    .unwrap_or(true),
                            semantic_cache_enabled: preflight.semantic_cache_enabled,
                            guardrails_enabled: preflight.guardrails_enabled,
                            compiler_enabled: preflight.compiler_enabled,
                            compiler_config: preflight.compiler_config.clone(),
                            ir_decision: preflight.ir_decision.clone(),
                            cache_key: preflight.cache_key.clone(),
                            semantic_scope: preflight.semantic_scope.clone(),
                            request_id: Some(request_id.clone()),
                            decision: preflight.decision.clone(),
                            event_id: Some(uuid_like()),
                            write_source: None,
                            decision_record: preflight.decision_record.clone(),
                        },
                        plan_step(&preflight, &step.route_id).as_ref(),
                        may_queue,
                    )
                    .await
                    {
                        Ok(()) => {
                            // Shadow traffic: sample here and fire it in the background,
                            // so the user never waits for the mirror model (review G-12).
                            if mirror_sampled(step.mirror_sample_pct) {
                                let mirror_state = state.clone();
                                let payload = RuntimeMirrorRequest {
                                    workspace_id: preflight.workspace_id.clone(),
                                    route_id: step.route_id.clone(),
                                    model_requested: preflight.model_requested.clone(),
                                    request_body: step.request_body.clone(),
                                    response_json: response_json.clone(),
                                    request_tags: preflight.request_tags.clone(),
                                    preferred_region: preflight.preferred_region.clone(),
                                    sampled: true,
                                    api_key_id: preflight.api_key_id.clone(),
                                    end_user_id: end_user_id.clone(),
                                    request_metadata: body
                                        .get("metadata")
                                        .cloned()
                                        .unwrap_or_else(|| json!({})),
                                    request_id: Some(request_id.clone()),
                                    event_id: Some(uuid_like()),
                                };
                                tokio::spawn(async move {
                                    queue_or_call_mirror(&mirror_state, payload).await;
                                });
                            }
                            let mut ok = if stream {
                                buffered_sse_response(
                                    &response_json,
                                    preflight.buffer_stream_reason.as_deref(),
                                )
                            } else {
                                (StatusCode::OK, Json(response_json)).into_response()
                            };
                            set_decision_header(
                                &mut ok,
                                preflight.decision_header.as_deref(),
                                Some(step),
                            );
                            return ok;
                        }
                        Err(response) => return response,
                    }
                }
                Err(failure) => {
                    last_upstream_status = failure.upstream_status;
                    last_error_body = failure.body;
                    last_error_triggers = failure.classified_triggers;
                    last_failure_transient = failure.transient;
                    if !failure.transient {
                        // Retrying the same route won't change a non-transient answer.
                        break;
                    }
                    if attempt + 1 < max_attempts {
                        tokio::time::sleep(retry_delay(attempt as u32, failure.retry_after_ms))
                            .await;
                    }
                }
            }
        }
    }

    // Every step failed: no finalize carried the decision record.
    emit_decision_record(&state, preflight.decision_record.clone());
    let event = request_rejected_event(
        &request_id,
        &preflight,
        last_route_id.as_deref(),
        stream,
        &started_at,
        &Utc::now().to_rfc3339(),
    );
    if let Err(err) = emit_runtime_events(&state, &preflight.workspace_id, vec![event]).await {
        error!("runtime error event emit failed: {}", err);
    }
    let mut failed = (
        failure_status(last_upstream_status, last_failure_transient),
        Json(json!({
            "detail": if last_failure_transient {
                "all gateway routes failed"
            } else {
                "provider request failed"
            },
            "upstream_status": last_upstream_status,
            "upstream_body": last_error_body,
            "error_triggers": last_error_triggers
        })),
    )
        .into_response();
    set_decision_header(&mut failed, preflight.decision_header.as_deref(), None);
    failed
}

/// `X-RunLedger-Decision`: the route that served (alias/provider:model and the step's
/// trigger — primary, configured, policy, …) followed by preflight's cache, budget and
/// guardrail summary. Without a served route it is preflight's summary alone.
fn decision_header(base: Option<&str>, step: Option<&RuntimeExecutionStep>) -> Option<String> {
    let mut parts: Vec<String> = Vec::new();
    if let Some(step) = step {
        parts.push(format!(
            "route={}/{}:{}",
            step.alias, step.provider, step.target_model
        ));
        parts.push(format!("trigger={}", step.trigger));
    }
    if let Some(base) = base.filter(|b| !b.is_empty()) {
        parts.push(base.to_string());
    }
    if parts.is_empty() {
        return None;
    }
    // Header values must be visible ASCII; anything else becomes '_'.
    Some(
        parts
            .join("; ")
            .chars()
            .map(|c| {
                if c.is_ascii_graphic() || c == ' ' {
                    c
                } else {
                    '_'
                }
            })
            .collect(),
    )
}

/// A finalized chat completion as the server-sent events a streaming client expects:
/// one chunk per choice with the whole message as its delta, a finish chunk, the usage
/// chunk (as OpenAI sends with `include_usage`) and `[DONE]` (Wave 3.5 item 10).
fn completion_to_sse(completion: &Value) -> String {
    let id = completion
        .get("id")
        .cloned()
        .unwrap_or_else(|| json!(uuid_like()));
    let model = completion.get("model").cloned().unwrap_or(Value::Null);
    let created = completion
        .get("created")
        .cloned()
        .unwrap_or_else(|| json!(Utc::now().timestamp()));
    let chunk = |choices: Value, usage: Option<&Value>| {
        let mut c = json!({
            "id": id,
            "object": "chat.completion.chunk",
            "created": created,
            "model": model,
            "choices": choices,
        });
        if let Some(u) = usage {
            c["usage"] = u.clone();
        }
        format!("data: {}\n\n", c)
    };
    let mut out = String::new();
    let choices = completion
        .get("choices")
        .and_then(|v| v.as_array())
        .cloned()
        .unwrap_or_default();
    for (pos, choice) in choices.iter().enumerate() {
        let index = choice.get("index").cloned().unwrap_or_else(|| json!(pos));
        let message = choice.get("message").cloned().unwrap_or_else(|| json!({}));
        let role = message
            .get("role")
            .cloned()
            .unwrap_or_else(|| json!("assistant"));
        let mut delta = json!({ "role": role });
        if let Some(content) = message.get("content") {
            delta["content"] = content.clone();
        }
        if let Some(calls) = message.get("tool_calls").and_then(|v| v.as_array()) {
            let indexed: Vec<Value> = calls
                .iter()
                .enumerate()
                .map(|(i, call)| {
                    let mut call = call.clone();
                    call["index"] = json!(i);
                    call
                })
                .collect();
            delta["tool_calls"] = Value::Array(indexed);
        }
        let finish = choice
            .get("finish_reason")
            .cloned()
            .unwrap_or_else(|| json!("stop"));
        out.push_str(&chunk(
            json!([{"index": index, "delta": delta, "finish_reason": Value::Null}]),
            None,
        ));
        out.push_str(&chunk(
            json!([{"index": index, "delta": {}, "finish_reason": finish}]),
            None,
        ));
    }
    if let Some(usage) = completion.get("usage") {
        out.push_str(&chunk(json!([]), Some(usage)));
    }
    out.push_str("data: [DONE]\n\n");
    out
}

fn buffered_sse_response(completion: &Value, reason: Option<&str>) -> Response {
    let mut response = Response::builder()
        .status(StatusCode::OK)
        .header("content-type", "text/event-stream")
        .header("cache-control", "no-cache")
        .header("x-runledger-stream", "buffered")
        .body(Body::from(completion_to_sse(completion)))
        .unwrap_or_else(|_| {
            (
                StatusCode::INTERNAL_SERVER_ERROR,
                Json(json!({"detail": "failed to build buffered stream"})),
            )
                .into_response()
        });
    if let Some(value) = reason.and_then(|r| HeaderValue::from_str(r).ok()) {
        response
            .headers_mut()
            .insert("x-runledger-stream-buffered-reason", value);
    }
    response
}

fn set_decision_header(
    response: &mut Response,
    base: Option<&str>,
    step: Option<&RuntimeExecutionStep>,
) {
    if let Some(value) = decision_header(base, step) {
        if let Ok(header) = HeaderValue::from_str(&value) {
            response
                .headers_mut()
                .insert("x-runledger-decision", header);
        }
    }
}

/// Delay before retrying the same route: the provider's Retry-After when given,
/// otherwise exponential backoff from 250 ms; capped at 5 s so a request never stalls
/// long on one route when fallbacks exist (review G-11).
fn retry_delay(attempt: u32, retry_after_ms: Option<u64>) -> std::time::Duration {
    let backoff = 250_u64.saturating_mul(1_u64 << attempt.min(10));
    std::time::Duration::from_millis(retry_after_ms.unwrap_or(backoff).min(5_000))
}

/// Retry-After in seconds (the HTTP-date form is ignored), as milliseconds.
fn parse_retry_after(headers: &reqwest::header::HeaderMap) -> Option<u64> {
    headers
        .get(reqwest::header::RETRY_AFTER)
        .and_then(|value| value.to_str().ok())
        .and_then(|value| value.trim().parse::<f64>().ok())
        .filter(|secs| secs.is_finite() && *secs >= 0.0)
        .map(|secs| (secs * 1000.0) as u64)
}

/// A CIDR block (IPv4 or IPv6) for the trusted-proxy list.
#[derive(Debug, Clone, Copy, PartialEq)]
struct IpNet {
    addr: IpAddr,
    prefix: u8,
}

impl IpNet {
    fn parse(text: &str) -> Option<IpNet> {
        let text = text.trim();
        let (addr_text, prefix_text) = match text.split_once('/') {
            Some((a, p)) => (a, Some(p)),
            None => (text, None),
        };
        let addr: IpAddr = addr_text.trim().parse().ok()?;
        let max = if addr.is_ipv4() { 32 } else { 128 };
        let prefix = match prefix_text {
            Some(p) => p.trim().parse::<u8>().ok().filter(|p| *p <= max)?,
            None => max,
        };
        Some(IpNet { addr, prefix })
    }

    fn contains(&self, ip: IpAddr) -> bool {
        match (self.addr, ip) {
            (IpAddr::V4(net), IpAddr::V4(ip)) => {
                let mask = if self.prefix == 0 {
                    0
                } else {
                    u32::MAX << (32 - self.prefix)
                };
                u32::from(net) & mask == u32::from(ip) & mask
            }
            (IpAddr::V6(net), IpAddr::V6(ip)) => {
                let mask = if self.prefix == 0 {
                    0
                } else {
                    u128::MAX << (128 - self.prefix)
                };
                u128::from(net) & mask == u128::from(ip) & mask
            }
            (IpAddr::V4(_), IpAddr::V6(ip)) => match ip.to_ipv4_mapped() {
                Some(v4) => self.contains(IpAddr::V4(v4)),
                None => false,
            },
            _ => false,
        }
    }
}

fn parse_trusted_proxies(value: &str) -> Vec<IpNet> {
    value
        .split(',')
        .filter(|part| !part.trim().is_empty())
        .filter_map(|part| {
            let parsed = IpNet::parse(part);
            if parsed.is_none() {
                error!("ignoring invalid trusted proxy entry: {}", part.trim());
            }
            parsed
        })
        .collect()
}

/// The client address for IP ACLs: the socket peer unless it is a trusted proxy, in
/// which case X-Forwarded-For is walked from the right, skipping trusted hops, and the
/// first untrusted address wins. Spoofed left-most entries are never used (G-18).
fn client_ip_from(peer: IpAddr, forwarded_for: Option<&str>, trusted: &[IpNet]) -> IpAddr {
    let is_trusted = |ip: IpAddr| trusted.iter().any(|net| net.contains(ip));
    if !is_trusted(peer) {
        return peer;
    }
    let mut client = peer;
    for hop in forwarded_for.unwrap_or("").split(',').rev() {
        match hop.trim().parse::<IpAddr>() {
            Ok(ip) => {
                client = ip;
                if !is_trusted(ip) {
                    break;
                }
            }
            Err(_) => break,
        }
    }
    client
}

/// Whether to mirror this request: `pct` is the route's sample rate (0–1).
fn mirror_sampled(pct: f64) -> bool {
    if pct.is_nan() || pct <= 0.0 {
        return false;
    }
    if pct >= 1.0 {
        return true;
    }
    let draw = (uuid::Uuid::new_v4().as_u128() % 1_000_000) as f64 / 1_000_000.0;
    draw < pct
}

/// Whether an execution step runs given the previous failure. Trigger-gated steps run
/// only when the previous failure produced one of their triggers; plain steps run unless
/// the previous failure was non-transient (another route won't fix a bad request).
fn step_runs_after(
    required_triggers: &[String],
    last_triggers: &[String],
    last_failure_transient: bool,
) -> bool {
    if required_triggers.is_empty() {
        return last_failure_transient;
    }
    required_triggers
        .iter()
        .any(|trigger| last_triggers.iter().any(|seen| seen == trigger))
}

/// Status returned when no step succeeded: the provider's own 4xx for a non-transient
/// failure (so clients see 400/413, not 502), 429 when rate limited, otherwise 502.
fn failure_status(upstream: Option<u16>, transient: bool) -> StatusCode {
    match upstream {
        Some(429) => StatusCode::TOO_MANY_REQUESTS,
        Some(code) if !transient && (400..500).contains(&code) => {
            StatusCode::from_u16(code).unwrap_or(StatusCode::BAD_GATEWAY)
        }
        _ => StatusCode::BAD_GATEWAY,
    }
}

// ── Control-plane calls ─────────────────────────────────────────────────────────

/// The Python preflight's answer as served: (status, JSON body, refusal headers).
/// Err only when the control plane can't be reached.
async fn call_preflight_raw(
    state: &AppState,
    payload: &RuntimePreflightRequest,
) -> Result<(u16, Value, Vec<(String, String)>), Response> {
    let url = format!(
        "{}/gateway/runtime/internal/preflight",
        state.control_plane_url
    );
    let resp = state
        .http
        .post(url)
        .timeout(state.control_plane_timeout)
        .header(state.internal_auth_header, &state.admin_secret)
        .json(payload)
        .send()
        .await
        .map_err(|err| {
            (
                StatusCode::BAD_GATEWAY,
                Json(json!({"detail": format!("gateway preflight failed: {}", err)})),
            )
                .into_response()
        })?;
    let status = resp.status().as_u16();
    let headers: Vec<(String, String)> = FORWARDED_REFUSAL_HEADERS
        .iter()
        .filter_map(|name| {
            let value = resp.headers().get(*name)?.to_str().ok()?;
            Some((name.to_string(), value.to_string()))
        })
        .collect();
    let bytes = resp.bytes().await.map_err(|err| {
        (
            StatusCode::BAD_GATEWAY,
            Json(json!({"detail": format!("upstream response read failed: {}", err)})),
        )
            .into_response()
    })?;
    let body = serde_json::from_slice::<Value>(&bytes)
        .unwrap_or_else(|_| json!({"detail": String::from_utf8_lossy(&bytes).to_string()}));
    Ok((status, body, headers))
}

#[allow(clippy::result_large_err)]
/// A served preflight answer: the parsed response, or the refusal to return as is.
/// 202 = an approval hold from tool policy (W1-H): forwarded, not parsed.
fn preflight_from_answer(
    status: u16,
    body: Value,
    headers: &[(String, String)],
) -> Result<RuntimePreflightResponse, Response> {
    if !(200..300).contains(&status) || status == 202 {
        return Err(refusal_response(status, body, headers));
    }
    serde_json::from_value::<RuntimePreflightResponse>(body).map_err(|err| {
        (
            StatusCode::BAD_GATEWAY,
            Json(json!({"detail": format!("gateway preflight parse failed: {}", err)})),
        )
            .into_response()
    })
}

fn refusal_response(status: u16, body: Value, headers: &[(String, String)]) -> Response {
    let status = StatusCode::from_u16(status).unwrap_or(StatusCode::BAD_GATEWAY);
    let mut response = (status, Json(body)).into_response();
    for (name, value) in headers {
        let lower = name.to_ascii_lowercase();
        if !FORWARDED_REFUSAL_HEADERS.contains(&lower.as_str()) {
            continue;
        }
        if let (Ok(n), Ok(v)) = (
            axum::http::HeaderName::from_bytes(lower.as_bytes()),
            HeaderValue::from_str(value),
        ) {
            response.headers_mut().insert(n, v);
        }
    }
    response
}

async fn call_preflight(
    state: &AppState,
    payload: &RuntimePreflightRequest,
) -> Result<RuntimePreflightResponse, Response> {
    let (status, body, headers) = call_preflight_raw(state, payload).await?;
    preflight_from_answer(status, body, &headers)
}

/// The preflight decision, by the engine the workspace runs (W5-B):
///
/// * `python` — the Python preflight decides (one control-plane call).
/// * `shadow` — Rust decides first without changing anything, then Python decides and
///   is served; the two answers are compared and counted.
/// * `rust`   — Rust decides and is served; its counter changes are committed
///   atomically. Anything it can't decide (a fallback, a counter race, Redis down)
///   takes the Python preflight, so the request is never refused for that.
async fn decide_preflight(
    state: &Arc<AppState>,
    payload: RuntimePreflightRequest,
) -> Result<RuntimePreflightResponse, Response> {
    let Some(engine) = state.engine.clone() else {
        return call_preflight(state, &payload).await;
    };
    let snapshot = match engine.resolve(&payload.raw_key).await {
        Resolved::Snapshot(snapshot) => snapshot,
        Resolved::Fallback(workspace, reason) => {
            if let Some(ws) = workspace {
                if reason == "snapshot_missing" && engine.should_request(&ws) {
                    request_snapshot(state, &ws);
                }
                engine.record_fallback(&ws, &reason, None);
            }
            return call_preflight(state, &payload).await;
        }
    };
    let mode = engine.mode_for(&snapshot);
    if mode == Mode::Python {
        return call_preflight(state, &payload).await;
    }
    let ws = snapshot.workspace_id.clone();
    let Some(conn) = engine.connection().await else {
        engine.record_fallback(&ws, "redis_unavailable", None);
        return call_preflight(state, &payload).await;
    };
    let mut io = runledger_gateway_rs::engine::counters::Io { conn };
    let input = engine_decide::Input {
        raw_key: payload.raw_key.clone(),
        body: payload.body.clone(),
        end_user_id: payload.end_user_id.clone(),
        tags_header: payload.tags_header.clone(),
        region_header: payload.region_header.clone(),
        headroom_header: payload.headroom_header.clone(),
        timeout_ms: payload.timeout_ms,
        completion_timeout_ms: payload.completion_timeout_ms,
        stream_timeout_ms: payload.stream_timeout_ms,
        client_ip: payload.client_ip.clone(),
    };
    let secret = |name: &str| env::var(name).ok();
    let resolver = Arc::clone(&engine);
    let resolve = move |host: &str, port: u16| resolver.resolve_host(host, port);
    let env_ = engine_decide::Env {
        pepper: engine.pepper(),
        secret: &secret,
        resolve: &resolve,
        now: Utc::now(),
        request_id: Uuid::new_v4().to_string(),
    };
    let started = Instant::now();
    let decision = engine_decide::decide(&snapshot, &mut io, &env_, &input).await;

    if mode == Mode::Shadow {
        let decide_us = started.elapsed().as_micros();
        let (status, body, headers) = call_preflight_raw(state, &payload).await?;
        match &decision.outcome {
            Outcome::Fallback(reason) => engine.record_fallback(&ws, reason, Some(decide_us)),
            outcome => {
                let rust = match outcome {
                    Outcome::Allow(v) => Answer::Allow(v.clone()),
                    Outcome::Deny {
                        status,
                        detail,
                        headers,
                    } => Answer::Deny {
                        status: *status,
                        detail: detail.clone(),
                        headers: headers.clone(),
                    },
                    Outcome::Fallback(_) => unreachable!(),
                };
                let python = if status == 200 {
                    Answer::Allow(body.clone())
                } else {
                    Answer::Deny {
                        status,
                        detail: shadow::detail_text(&body),
                        headers: headers.clone(),
                    }
                };
                // A tool-policy approval hold (202) is never a Rust answer.
                let paths = if status == 202 {
                    vec!["outcome".to_string()]
                } else {
                    shadow::compare(&rust, &python)
                };
                let mut counters = vec!["shadow_compared".to_string()];
                let mismatch = if paths.is_empty() {
                    None
                } else {
                    counters.push("shadow_mismatch".into());
                    let request_id = body.get("request_id").and_then(Value::as_str).unwrap_or("");
                    let python_kind = if status == 200 { "allow" } else { "deny" };
                    tracing::warn!(workspace = %ws, ?paths, "decision engine: shadow mismatch");
                    Some(Store::mismatch_entry(
                        request_id,
                        outcome.kind(),
                        python_kind,
                        &paths,
                    ))
                };
                engine.record(&ws, counters, Some(decide_us), mismatch);
            }
        }
        return preflight_from_answer(status, body, &headers);
    }

    // rust
    if let Outcome::Fallback(reason) = &decision.outcome {
        engine.record_fallback(&ws, reason, Some(started.elapsed().as_micros()));
        return call_preflight(state, &payload).await;
    }
    match decision.plan.commit(&mut io).await {
        Ok(true) => {}
        Ok(false) => {
            engine.record_fallback(&ws, "counter_race", Some(started.elapsed().as_micros()));
            return call_preflight(state, &payload).await;
        }
        Err(_) => {
            engine.record_fallback(
                &ws,
                "redis_unavailable",
                Some(started.elapsed().as_micros()),
            );
            return call_preflight(state, &payload).await;
        }
    }
    engine.record(
        &ws,
        vec!["rust_served".into()],
        Some(started.elapsed().as_micros()),
        None,
    );
    let record = decision_record_payload(state, &decision.record);
    match decision.outcome {
        Outcome::Allow(value) => {
            let mut preflight = preflight_from_answer(200, value, &[]);
            match preflight.as_mut() {
                Ok(p) => p.decision_record = record,
                Err(_) => emit_decision_record(state, record),
            }
            preflight
        }
        Outcome::Deny {
            status,
            detail,
            headers,
        } => {
            emit_decision_record(state, record);
            Err(refusal_response(
                status,
                json!({"detail": detail}),
                &headers,
            ))
        }
        Outcome::Fallback(_) => unreachable!(),
    }
}

/// A workspace whose snapshot isn't in Redis: ask the API to publish it (once a
/// minute); this request already took the Python preflight.
fn request_snapshot(state: &Arc<AppState>, workspace_id: &str) {
    let state = Arc::clone(state);
    let url = format!(
        "{}/gateway/runtime/internal/snapshot?workspace_id={}",
        state.control_plane_url, workspace_id
    );
    tokio::spawn(async move {
        let _ = state
            .http
            .get(url)
            .timeout(state.control_plane_timeout)
            .header(state.internal_auth_header, &state.admin_secret)
            .send()
            .await;
    });
}

/// What the Python preflight writes while deciding, for a request Rust decided: the
/// pre-call guardrail events and the key's `last_used_at` stamp (at most once per five
/// minutes per key). None when there is nothing to write.
///
/// An allowed request carries it on its finalize (one stream entry, one transaction);
/// a refused one, or one that ends without a finalize, sends it with
/// `emit_decision_record`.
fn decision_record_payload(state: &AppState, record: &engine_decide::Record) -> Option<Value> {
    let stamp = match &record.api_key_id {
        Some(key) => {
            let mut sent = state.last_used_sent.lock().expect("last_used_sent");
            match sent.get(key) {
                Some(at) if at.elapsed() < std::time::Duration::from_secs(300) => false,
                _ => {
                    sent.insert(key.clone(), Instant::now());
                    true
                }
            }
        }
        None => false,
    };
    if record.guardrail_events.is_empty() && !stamp && record.cache.is_none() {
        return None;
    }
    Some(json!({
        "workspace_id": record.workspace_id,
        "api_key_id": record.api_key_id,
        "stamp_last_used": stamp,
        "guardrail_events": record.guardrail_events,
        // Exact-cache hit or miss (Wave 5.5), counted by the gateway writer.
        "cache": record.cache,
    }))
}

/// Send a decision record on its own: queued on the write stream (kind `decision`;
/// the gateway writer records it once and links the events to the request's run in
/// either order), or posted to the API when there is no stream.
fn emit_decision_record(state: &Arc<AppState>, payload: Option<Value>) {
    let Some(payload) = payload else {
        return;
    };
    let state = Arc::clone(state);
    tokio::spawn(async move {
        if let Some(writes) = state.writes.as_ref() {
            if writes
                .emit("decision", &uuid_like(), &payload, None)
                .await
                .is_ok()
            {
                return;
            }
        }
        let url = format!(
            "{}/gateway/runtime/internal/decision-record",
            state.control_plane_url
        );
        let result = state
            .http
            .post(url)
            .timeout(state.control_plane_timeout)
            .header(state.internal_auth_header, &state.admin_secret)
            .json(&payload)
            .send()
            .await;
        match result {
            Ok(resp) if resp.status().is_success() => {}
            Ok(resp) => error!("decision record refused: {}", resp.status()),
            Err(err) => error!("decision record failed: {}", err),
        }
    });
}

async fn call_finalize(state: &AppState, payload: RuntimeFinalizeRequest) -> Result<(), Response> {
    let url = format!(
        "{}/gateway/runtime/internal/finalize",
        state.control_plane_url
    );
    let resp = state
        .http
        .post(url)
        .timeout(state.control_plane_timeout)
        .header(state.internal_auth_header, &state.admin_secret)
        .json(&payload)
        .send()
        .await
        .map_err(|err| {
            (
                StatusCode::BAD_GATEWAY,
                Json(json!({"detail": format!("gateway finalize failed: {}", err)})),
            )
                .into_response()
        })?;
    // 202 = an approval hold from tool policy (W1-H): forward it, don't parse it.
    if !resp.status().is_success() || resp.status() == reqwest::StatusCode::ACCEPTED {
        return Err(response_from_upstream(resp).await);
    }
    Ok(())
}

async fn call_provider_execute(
    state: &Arc<AppState>,
    step: &RuntimeExecutionStep,
    stream: bool,
) -> Result<ProviderSuccess, ProviderFailure> {
    let url = format!(
        "{}/gateway/runtime/internal/provider-execute",
        state.control_plane_url
    );
    let started = Instant::now();
    let mut builder = state.http.post(url);
    if !stream {
        // The control plane makes the provider call with the step's timeout; allow a
        // little more for the hop itself (review G-22).
        builder = builder.timeout(std::time::Duration::from_millis(
            step.timeout_ms.unwrap_or(120_000).max(1) as u64 + 5_000,
        ));
    }
    let resp = builder
        .header(state.internal_auth_header, &state.admin_secret)
        .json(&RuntimeProviderExecuteRequest {
            route_id: step.route_id.clone(),
            request_body: step.request_body.clone(),
            stream,
            timeout_ms: step.timeout_ms,
        })
        .send()
        .await
        .map_err(|err| ProviderFailure {
            upstream_status: None,
            body: err.to_string(),
            transient: true,
            classified_triggers: vec!["timeout".to_string()],
            retry_after_ms: None,
        })?;
    let latency_ms = started.elapsed().as_millis() as i64;
    if stream && resp.status().is_success() {
        spawn_route_success(state, &step.route_id);
        let content_type = resp
            .headers()
            .get("content-type")
            .and_then(|value| value.to_str().ok())
            .unwrap_or("text/event-stream")
            .to_string();
        let stream_body = resp
            .bytes_stream()
            .map(|chunk| chunk.map_err(|err| std::io::Error::other(err.to_string())));
        let body = Body::from_stream(stream_body);
        let response = Response::builder()
            .status(StatusCode::OK)
            .header("content-type", content_type)
            .body(body)
            .unwrap_or_else(|_| {
                (
                    StatusCode::INTERNAL_SERVER_ERROR,
                    Json(json!({"detail": "failed to build streaming response"})),
                )
                    .into_response()
            });
        return Ok(ProviderSuccess::Stream {
            response,
            latency_ms,
        });
    }
    if resp.status().is_success() {
        spawn_route_success(state, &step.route_id);
        return resp
            .json::<Value>()
            .await
            .map(|response_json| ProviderSuccess::Json {
                response_json,
                latency_ms,
            })
            .map_err(|err| ProviderFailure {
                upstream_status: Some(StatusCode::BAD_GATEWAY.as_u16()),
                body: format!("provider response parse failed: {}", err),
                transient: false,
                classified_triggers: Vec::new(),
                retry_after_ms: None,
            });
    }
    let status_code = resp.status().as_u16();
    let retry_after_ms = parse_retry_after(resp.headers());
    let body = resp.text().await.unwrap_or_default();
    let triggers = classify_error_triggers(Some(status_code), &body);
    let transient = matches!(status_code, 429 | 500 | 502 | 503 | 504);
    let _ = call_route_result(state, &step.route_id, false, transient, Some(body.clone())).await;
    Err(ProviderFailure {
        upstream_status: Some(status_code),
        body,
        transient,
        classified_triggers: triggers,
        retry_after_ms,
    })
}

// ── Provider execution ──────────────────────────────────────────────────────────

async fn execute_step(
    state: &Arc<AppState>,
    step: &RuntimeExecutionStep,
    stream: bool,
) -> Result<ProviderSuccess, ProviderFailure> {
    if step.execution_mode == "python_adapter" {
        return call_provider_execute(state, step, stream).await;
    }
    let request_url = match &step.request_url {
        Some(url) => url.clone(),
        None => {
            return Err(ProviderFailure {
                upstream_status: None,
                body: "missing direct request url".to_string(),
                transient: false,
                classified_triggers: Vec::new(),
                retry_after_ms: None,
            })
        }
    };
    let started = Instant::now();
    let mut upstream_headers = HeaderMap::new();
    for (key, value) in &step.request_headers {
        if let Ok(header_name) = axum::http::header::HeaderName::from_bytes(key.as_bytes()) {
            if let Ok(header_value) = HeaderValue::from_str(value) {
                upstream_headers.insert(header_name, header_value);
            }
        }
    }
    if !upstream_headers.contains_key("content-type") {
        upstream_headers.insert("content-type", HeaderValue::from_static("application/json"));
    }
    let request_builder = state
        .http
        .request(
            reqwest::Method::from_bytes(step.request_method.as_bytes())
                .unwrap_or(reqwest::Method::POST),
            &request_url,
        )
        .headers(upstream_headers)
        .timeout(std::time::Duration::from_millis(
            step.timeout_ms.unwrap_or(120_000).max(1) as u64,
        ))
        .json(&step.request_body);
    let resp = match request_builder.send().await {
        Ok(resp) => resp,
        Err(err) => {
            let err_text = err.to_string();
            let _ =
                call_route_result(state, &step.route_id, false, true, Some(err_text.clone())).await;
            return Err(ProviderFailure {
                upstream_status: None,
                body: err_text,
                transient: true,
                classified_triggers: vec!["timeout".to_string()],
                retry_after_ms: None,
            });
        }
    };
    let latency_ms = started.elapsed().as_millis() as i64;

    if stream && resp.status().is_success() {
        spawn_route_success(state, &step.route_id);
        return execute_streaming_response(resp, step, latency_ms).await;
    }

    if resp.status().is_success() {
        spawn_route_success(state, &step.route_id);
        return resp
            .json::<Value>()
            .await
            .map(|raw| {
                let response_json = maybe_normalize_response(raw, step);
                ProviderSuccess::Json {
                    response_json,
                    latency_ms,
                }
            })
            .map_err(|err| ProviderFailure {
                upstream_status: Some(StatusCode::BAD_GATEWAY.as_u16()),
                body: format!("provider response parse failed: {}", err),
                transient: false,
                classified_triggers: Vec::new(),
                retry_after_ms: None,
            });
    }
    let status_code = resp.status().as_u16();
    let retry_after_ms = parse_retry_after(resp.headers());
    let body = resp.text().await.unwrap_or_default();
    let triggers = classify_error_triggers(Some(status_code), &body);
    let transient = matches!(status_code, 429 | 500 | 502 | 503 | 504);
    let _ = call_route_result(state, &step.route_id, false, transient, Some(body.clone())).await;
    Err(ProviderFailure {
        upstream_status: Some(status_code),
        body,
        transient,
        classified_triggers: triggers,
        retry_after_ms,
    })
}

async fn execute_streaming_response(
    resp: reqwest::Response,
    step: &RuntimeExecutionStep,
    latency_ms: i64,
) -> Result<ProviderSuccess, ProviderFailure> {
    let stream_format = step.provider_stream_format.as_deref();
    match stream_format {
        Some("bedrock_eventstream") => {
            let model = step.target_model.clone();
            let all_bytes = resp.bytes().await.map_err(|err| ProviderFailure {
                upstream_status: None,
                body: format!("bedrock stream read failed: {}", err),
                transient: true,
                classified_triggers: vec!["timeout".to_string()],
                retry_after_ms: None,
            })?;
            let events = parse_bedrock_event_stream_chunk(&all_bytes);
            let mut chunks: Vec<Vec<u8>> = Vec::new();
            for (event_type, payload) in &events {
                if let Some(sse_bytes) = bedrock_event_to_openai_sse(event_type, payload, &model) {
                    chunks.push(sse_bytes);
                }
            }
            chunks.push(sse_chunk("", &model, true));
            chunks.push(b"data: [DONE]\n\n".to_vec());
            let body_bytes: Vec<u8> = chunks.into_iter().flatten().collect();
            let body = Body::from(body_bytes);
            let response = Response::builder()
                .status(StatusCode::OK)
                .header("content-type", "text/event-stream")
                .body(body)
                .unwrap_or_else(|_| {
                    (
                        StatusCode::INTERNAL_SERVER_ERROR,
                        Json(json!({"detail": "failed to build streaming response"})),
                    )
                        .into_response()
                });
            Ok(ProviderSuccess::Stream {
                response,
                latency_ms,
            })
        }
        Some("gemini_sse") => {
            let model = step.target_model.clone();
            let stream_body = resp.bytes_stream().map(move |chunk| match chunk {
                Ok(bytes) => {
                    let text = String::from_utf8_lossy(&bytes);
                    let mut output = Vec::new();
                    for line in text.lines() {
                        if let Some(sse_bytes) = convert_gemini_sse_to_openai(line, &model) {
                            output.extend_from_slice(&sse_bytes);
                        }
                    }
                    if output.is_empty() {
                        Ok(bytes::Bytes::new())
                    } else {
                        Ok(bytes::Bytes::from(output))
                    }
                }
                Err(err) => Err(std::io::Error::other(err.to_string())),
            });
            let body = Body::from_stream(stream_body);
            let response = Response::builder()
                .status(StatusCode::OK)
                .header("content-type", "text/event-stream")
                .body(body)
                .unwrap_or_else(|_| {
                    (
                        StatusCode::INTERNAL_SERVER_ERROR,
                        Json(json!({"detail": "failed to build streaming response"})),
                    )
                        .into_response()
                });
            Ok(ProviderSuccess::Stream {
                response,
                latency_ms,
            })
        }
        _ => {
            let content_type = resp
                .headers()
                .get("content-type")
                .and_then(|value| value.to_str().ok())
                .unwrap_or("text/event-stream")
                .to_string();
            let stream_body = resp
                .bytes_stream()
                .map(|chunk| chunk.map_err(|err| std::io::Error::other(err.to_string())));
            let body = Body::from_stream(stream_body);
            let response = Response::builder()
                .status(StatusCode::OK)
                .header("content-type", content_type)
                .body(body)
                .unwrap_or_else(|_| {
                    (
                        StatusCode::INTERNAL_SERVER_ERROR,
                        Json(json!({"detail": "failed to build streaming response"})),
                    )
                        .into_response()
                });
            Ok(ProviderSuccess::Stream {
                response,
                latency_ms,
            })
        }
    }
}

// ── Route health ────────────────────────────────────────────────────────────────

/// Report a successful provider call in the background (W5-0, spike #2): the client
/// never waits for it, and the API writes the route row only when this clears a failure
/// or cooldown. Failures are still reported inline (`call_route_result(...).await`), so
/// the next request's preflight already sees the failure count and cooldown.
///
/// With the write stream (W5-D) the success is queued instead of sent, and a route
/// queues at most one success per second: the API writes only when a success clears a
/// failure, and a failure this gateway reports resets the limit for its route.
fn spawn_route_success(state: &Arc<AppState>, route_id: &str) {
    let state = state.clone();
    let route_id = route_id.to_string();
    tokio::spawn(async move {
        if let Some(writes) = state.writes.as_ref() {
            {
                let mut sent = state.route_success_sent.lock().unwrap();
                let now = Instant::now();
                if let Some(last) = sent.get(&route_id) {
                    if now.duration_since(*last) < std::time::Duration::from_secs(1) {
                        return;
                    }
                }
                sent.insert(route_id.clone(), now);
            }
            let body = json!(RuntimeRouteResultRequest {
                route_id: route_id.clone(),
                success: true,
                transient: false,
                error_detail: None,
                at_ms: Some(Utc::now().timestamp_millis()),
            });
            if writes
                .emit("route_result", &uuid_like(), &body, None)
                .await
                .is_ok()
            {
                return;
            }
        }
        if let Err(err) = call_route_result(&state, &route_id, true, false, None).await {
            error!("route-result report failed: {}", err);
        }
    });
}

/// Mirror (shadow) traffic: queued for the writer, which calls the mirror model and
/// records it (W5-D); the synchronous call when the stream is unavailable.
async fn queue_or_call_mirror(state: &AppState, payload: RuntimeMirrorRequest) {
    if let Some(writes) = state.writes.as_ref() {
        let event_id = payload.event_id.clone().unwrap_or_else(uuid_like);
        if let Ok(body) = serde_json::to_value(&payload) {
            if writes.emit("mirror", &event_id, &body, None).await.is_ok() {
                return;
            }
        }
    }
    if let Err(err) = call_mirror(state, payload).await {
        error!("mirror call failed: {}", err);
    }
}

/// The spend-plan entry (price, budget keys) of the route that served (W5-D).
fn plan_step(preflight: &RuntimePreflightResponse, route_id: &str) -> Option<Value> {
    preflight
        .spend_plan
        .as_ref()
        .and_then(|plan| plan.get("steps"))
        .and_then(|steps| steps.get(route_id))
        .cloned()
}

fn has_tool_calls(response_json: &Value) -> bool {
    response_json
        .get("choices")
        .and_then(|c| c.as_array())
        .map(|choices| {
            choices.iter().any(|choice| {
                choice
                    .pointer("/message/tool_calls")
                    .and_then(|t| t.as_array())
                    .is_some_and(|t| !t.is_empty())
            })
        })
        .unwrap_or(false)
}

/// Record a finished call (W5-D). Queued on the write stream when `may_queue` (and
/// the stream is up): the counters enforcement reads are updated in the same Redis
/// script and the API is not awaited. Otherwise, or when queueing fails, the
/// synchronous finalize, whose answer (451, 202) the caller must honour. The event id
/// travels both ways, so a write that reaches the API twice is recorded once.
async fn finalize_call(
    state: &AppState,
    mut payload: RuntimeFinalizeRequest,
    plan_step: Option<&Value>,
    may_queue: bool,
) -> Result<(), Response> {
    let event_id = payload.event_id.get_or_insert_with(uuid_like).clone();
    payload.write_source = Some("sync".to_string());
    if let (Some(writes), true) = (state.writes.as_ref(), may_queue) {
        let counters = writes::Counters::for_call(
            &payload.workspace_id,
            &payload.route_id,
            payload.response_json.get("usage"),
            plan_step,
        );
        payload.write_source = Some("stream".to_string());
        if let Ok(body) = serde_json::to_value(&payload) {
            if writes
                .emit("finalize", &event_id, &body, Some(&counters))
                .await
                .is_ok()
            {
                return Ok(());
            }
        }
        payload.write_source = Some("sync_fallback".to_string());
    }
    call_finalize(state, payload).await
}

async fn call_route_result(
    state: &AppState,
    route_id: &str,
    success: bool,
    transient: bool,
    error_detail: Option<String>,
) -> Result<(), String> {
    if !success {
        // The next success on this route must reach the API to lift the failure.
        state.route_success_sent.lock().unwrap().remove(route_id);
    }
    let url = format!(
        "{}/gateway/runtime/internal/route-result",
        state.control_plane_url
    );
    state
        .http
        .post(url)
        .timeout(state.control_plane_timeout)
        .header(state.internal_auth_header, &state.admin_secret)
        .json(&RuntimeRouteResultRequest {
            route_id: route_id.to_string(),
            success,
            transient,
            error_detail,
            at_ms: Some(Utc::now().timestamp_millis()),
        })
        .send()
        .await
        .map_err(|err| err.to_string())?;
    Ok(())
}

async fn call_mirror(state: &AppState, payload: RuntimeMirrorRequest) -> Result<(), String> {
    let url = format!(
        "{}/gateway/runtime/internal/mirror",
        state.control_plane_url
    );
    state
        .http
        .post(url)
        .timeout(std::time::Duration::from_secs(300))
        .header(state.internal_auth_header, &state.admin_secret)
        .json(&payload)
        .send()
        .await
        .map_err(|err| err.to_string())?;
    Ok(())
}

// ── Error classification ────────────────────────────────────────────────────────

fn classify_error_triggers(status_code: Option<u16>, body: &str) -> Vec<String> {
    let mut triggers = Vec::new();
    let lowered = body.to_lowercase();
    if matches!(status_code, Some(400) | Some(403))
        && [
            "content policy",
            "content_filter",
            "safety",
            "moderation",
            "policy",
        ]
        .iter()
        .any(|token| lowered.contains(token))
    {
        triggers.push("content_policy".to_string());
    }
    if matches!(status_code, Some(400) | Some(413))
        && [
            "context",
            "maximum context",
            "context length",
            "too many tokens",
            "prompt too long",
        ]
        .iter()
        .any(|token| lowered.contains(token))
    {
        triggers.push("context_window".to_string());
    }
    triggers
}

// ── Utilities ───────────────────────────────────────────────────────────────────

/// Control-plane response headers that tell a client why it was refused and when to
/// retry; forwarded with the status and body (review G-13).
const FORWARDED_REFUSAL_HEADERS: [&str; 7] = [
    "retry-after",
    "x-cost-cap-reason",
    "x-budget-id",
    "x-agent-policy-reason",
    "x-runledger-approval-id",
    // Budget-tier refusals (allowed_models, tier_rpm, tier_tpm; review G-02).
    "x-runledger-limit-reason",
    // Which spend control refused: budget, key_tier, agent_envelope or route_cap (Wave 3.5 item 26).
    "x-runledger-spend-control",
];

async fn response_from_upstream(resp: reqwest::Response) -> Response {
    let status = StatusCode::from_u16(resp.status().as_u16()).unwrap_or(StatusCode::BAD_GATEWAY);
    let forwarded: Vec<(axum::http::HeaderName, axum::http::HeaderValue)> =
        FORWARDED_REFUSAL_HEADERS
            .iter()
            .filter_map(|name| {
                let value = resp.headers().get(*name)?.to_str().ok()?;
                Some((
                    axum::http::HeaderName::from_static(name),
                    axum::http::HeaderValue::from_str(value).ok()?,
                ))
            })
            .collect();
    let mut response = match resp.bytes().await {
        Ok(bytes) => match serde_json::from_slice::<Value>(&bytes) {
            Ok(body) => (status, Json(body)).into_response(),
            Err(_) => (
                status,
                Json(json!({"detail": String::from_utf8_lossy(&bytes).to_string()})),
            )
                .into_response(),
        },
        Err(err) => (
            StatusCode::BAD_GATEWAY,
            Json(json!({"detail": format!("upstream response read failed: {}", err)})),
        )
            .into_response(),
    };
    for (name, value) in forwarded {
        response.headers_mut().insert(name, value);
    }
    response
}

fn header_value(headers: &HeaderMap, name: &str) -> Option<String> {
    headers
        .get(name)
        .and_then(|value| value.to_str().ok())
        .map(|value| value.to_string())
}

async fn emit_runtime_events(
    state: &AppState,
    workspace_id: &str,
    events: Vec<Value>,
) -> Result<(), String> {
    let payload = RuntimeEventBatch {
        workspace_id: workspace_id.to_string(),
        source_service: "runledger-gateway-rs".to_string(),
        events,
    };
    let body = serde_json::to_vec(&payload).map_err(|err| err.to_string())?;
    let timestamp = Utc::now().to_rfc3339_opts(chrono::SecondsFormat::Secs, true);
    let mut mac = HmacSha256::new_from_slice(state.event_signing_secret.as_bytes())
        .map_err(|err| err.to_string())?;
    mac.update(workspace_id.as_bytes());
    mac.update(b".");
    mac.update(timestamp.as_bytes());
    mac.update(b".");
    mac.update(&body);
    let signature = hex::encode(mac.finalize().into_bytes());

    let url = format!("{}/gateway/runtime/events/signed", state.control_plane_url);
    let resp = state
        .http
        .post(url)
        .timeout(state.control_plane_timeout)
        .header("x-runledger-timestamp", timestamp)
        .header("x-runledger-signature", signature)
        .header("content-type", "application/json")
        .body(body)
        .send()
        .await
        .map_err(|err| err.to_string())?;
    if resp.status().is_success() {
        Ok(())
    } else {
        Err(format!("event ingest failed with status {}", resp.status()))
    }
}

/// `gateway.request.completed` runtime event for a streamed call (the API's
/// `GatewayRuntimeEvent`; pinned by the contract fixtures in `contract/`).
fn request_completed_event(
    request_id: &str,
    preflight: &RuntimePreflightResponse,
    step: &RuntimeExecutionStep,
    latency_ms: i64,
    started_at: &str,
    completed_at: &str,
) -> Value {
    json!({
        "event_type": "gateway.request.completed",
        "request_id": request_id,
        "workspace_id": preflight.workspace_id,
        "route_id": step.route_id,
        "model_requested": preflight.model_requested,
        "model_used": step.target_model,
        "provider": step.provider,
        "status": "success",
        "decision_reason": step.decision_reason.clone().or(preflight.decision_reason.clone()),
        "cache_hit": false,
        "semantic_cache_hit": false,
        "stream": true,
        "latency_ms": latency_ms,
        "started_at": started_at,
        "completed_at": completed_at
    })
}

/// `gateway.request.rejected` runtime event when every route failed.
fn request_rejected_event(
    request_id: &str,
    preflight: &RuntimePreflightResponse,
    route_id: Option<&str>,
    stream: bool,
    started_at: &str,
    completed_at: &str,
) -> Value {
    json!({
        "event_type": "gateway.request.rejected",
        "request_id": request_id,
        "workspace_id": preflight.workspace_id,
        "route_id": route_id,
        "model_requested": preflight.model_requested,
        "model_used": Value::Null,
        "provider": Value::Null,
        "status": "error",
        "decision_reason": preflight.decision_reason,
        "cache_hit": false,
        "semantic_cache_hit": false,
        "stream": stream,
        "started_at": started_at,
        "completed_at": completed_at
    })
}

fn uuid_like() -> String {
    // A real UUID: the control plane validates event request ids as UUIDs, and the
    // old "gw_<hex>" form made every runtime event fail with 400 (review G-03).
    Uuid::new_v4().to_string()
}

const STREAM_CAPTURE_LIMIT: usize = 2 * 1024 * 1024;

/// Calls finalize with whatever was captured when dropped — at the normal end of the
/// stream and when the client disconnects early.
struct StreamFinalizer {
    captured: Vec<u8>,
    state: Option<Arc<AppState>>,
    template: Option<RuntimeFinalizeRequest>,
    model: String,
    started: Instant,
    /// Background work that must reach the API before this finalize does (the stream's
    /// `gateway.request.completed` event).
    after: Option<tokio::task::JoinHandle<()>>,
    /// The serving route's spend-plan entry, for the Redis counters (W5-D).
    plan_step: Option<Value>,
}

impl Drop for StreamFinalizer {
    fn drop(&mut self) {
        let (Some(state), Some(mut request)) = (self.state.take(), self.template.take()) else {
            return;
        };
        let response_json = sse_to_completion(&self.captured, &self.model);
        // The provider is busy until the last chunk, so the stream's duration counts
        // toward both provider latency and total wall time; their difference stays the
        // gateway's own overhead (review G-15).
        let stream_ms = self.started.elapsed().as_millis() as i64;
        request.response_json = response_json;
        let provider_ms = request.latency_ms.unwrap_or(0) + stream_ms;
        request.latency_ms = Some(provider_ms);
        request.total_wall_ms =
            Some((request.total_wall_ms.unwrap_or(0) + stream_ms).max(provider_ms));
        let after = self.after.take();
        let plan_step = self.plan_step.take();
        if let Ok(handle) = tokio::runtime::Handle::try_current() {
            handle.spawn(async move {
                if let Some(after) = after {
                    let _ = after.await;
                }
                // The answer is already delivered: always queue when the stream is up.
                if let Err(resp) = finalize_call(&state, request, plan_step.as_ref(), true).await {
                    error!("stream finalize failed: status {}", resp.status());
                }
            });
        }
    }
}

/// Forward the streamed body unchanged while keeping a bounded copy for metering.
fn tee_stream_for_finalize(
    response: Response,
    state: Arc<AppState>,
    template: RuntimeFinalizeRequest,
    model: String,
    after: Option<tokio::task::JoinHandle<()>>,
    plan_step: Option<Value>,
) -> Response {
    let (parts, body) = response.into_parts();
    let upstream = body.into_data_stream();
    let finalizer = StreamFinalizer {
        captured: Vec::new(),
        state: Some(state),
        template: Some(template),
        model,
        started: Instant::now(),
        after,
        plan_step,
    };
    let teed = futures_util::stream::unfold(
        (upstream, finalizer),
        |(mut upstream, mut finalizer)| async move {
            match upstream.next().await {
                Some(Ok(chunk)) => {
                    let room = STREAM_CAPTURE_LIMIT.saturating_sub(finalizer.captured.len());
                    if room > 0 {
                        let take = room.min(chunk.len());
                        finalizer.captured.extend_from_slice(&chunk[..take]);
                    }
                    Some((
                        Ok::<bytes::Bytes, axum::Error>(chunk),
                        (upstream, finalizer),
                    ))
                }
                Some(Err(err)) => Some((Err(err), (upstream, finalizer))),
                None => None, // dropping the state runs the finalizer
            }
        },
    );
    Response::from_parts(parts, Body::from_stream(teed))
}

/// Rebuild an OpenAI-style chat completion from captured server-sent events.
/// Understands OpenAI chunks (choices[].delta, usage in the last chunk) and
/// Anthropic events (message_start / content_block_delta / message_delta).
fn sse_to_completion(raw: &[u8], fallback_model: &str) -> Value {
    let text = String::from_utf8_lossy(raw);
    let mut content = String::new();
    let mut id: Option<String> = None;
    let mut model: Option<String> = None;
    let mut finish_reason: Option<String> = None;
    let mut prompt_tokens: Option<i64> = None;
    let mut completion_tokens: Option<i64> = None;
    let mut cached_tokens: Option<i64> = None;
    for line in text.lines() {
        let line = line.trim();
        let Some(data) = line.strip_prefix("data:") else {
            continue;
        };
        let data = data.trim();
        if data.is_empty() || data == "[DONE]" {
            continue;
        }
        let Ok(event) = serde_json::from_str::<Value>(data) else {
            continue;
        };
        if id.is_none() {
            id = event.get("id").and_then(Value::as_str).map(str::to_string);
        }
        if model.is_none() {
            model = event
                .get("model")
                .and_then(Value::as_str)
                .map(str::to_string);
        }
        // OpenAI-compatible chunk
        if let Some(choices) = event.get("choices").and_then(Value::as_array) {
            for choice in choices {
                if let Some(piece) = choice.pointer("/delta/content").and_then(Value::as_str) {
                    content.push_str(piece);
                }
                if let Some(reason) = choice.get("finish_reason").and_then(Value::as_str) {
                    finish_reason = Some(reason.to_string());
                }
            }
        }
        if let Some(usage) = event.get("usage").filter(|u| u.is_object()) {
            if let Some(v) = usage.get("prompt_tokens").and_then(Value::as_i64) {
                prompt_tokens = Some(v);
            }
            if let Some(v) = usage.get("completion_tokens").and_then(Value::as_i64) {
                completion_tokens = Some(v);
            }
            if let Some(v) = usage
                .pointer("/prompt_tokens_details/cached_tokens")
                .and_then(Value::as_i64)
            {
                cached_tokens = Some(v);
            }
            // Anthropic message_delta usage
            if let Some(v) = usage.get("output_tokens").and_then(Value::as_i64) {
                completion_tokens = Some(v);
            }
        }
        // Anthropic events
        match event.get("type").and_then(Value::as_str) {
            Some("message_start") => {
                if let Some(msg) = event.get("message") {
                    id = id.or_else(|| msg.get("id").and_then(Value::as_str).map(str::to_string));
                    model = model
                        .or_else(|| msg.get("model").and_then(Value::as_str).map(str::to_string));
                    if let Some(v) = msg.pointer("/usage/input_tokens").and_then(Value::as_i64) {
                        prompt_tokens = Some(v);
                    }
                    if let Some(v) = msg
                        .pointer("/usage/cache_read_input_tokens")
                        .and_then(Value::as_i64)
                    {
                        cached_tokens = Some(v);
                    }
                }
            }
            Some("content_block_delta") => {
                if let Some(piece) = event.pointer("/delta/text").and_then(Value::as_str) {
                    content.push_str(piece);
                }
            }
            Some("message_delta") => {
                if let Some(reason) = event.pointer("/delta/stop_reason").and_then(Value::as_str) {
                    finish_reason = Some(reason.to_string());
                }
            }
            _ => {}
        }
    }
    let mut completion = json!({
        "id": id.unwrap_or_else(uuid_like),
        "object": "chat.completion",
        "model": model.unwrap_or_else(|| fallback_model.to_string()),
        "choices": [{
            "index": 0,
            "message": {"role": "assistant", "content": content},
            "finish_reason": finish_reason.unwrap_or_else(|| "stop".to_string()),
        }],
        "x_runledger_streamed": true,
    });
    if prompt_tokens.is_some() || completion_tokens.is_some() {
        let p = prompt_tokens.unwrap_or(0);
        let c = completion_tokens.unwrap_or(0);
        let mut usage = json!({"prompt_tokens": p, "completion_tokens": c, "total_tokens": p + c});
        if let Some(cached) = cached_tokens {
            usage["prompt_tokens_details"] = json!({"cached_tokens": cached});
        }
        completion["usage"] = usage;
    }
    completion
}

#[cfg(test)]
mod stream_tests {
    use super::*;

    #[test]
    fn openai_chunks_reassemble_with_usage() {
        let raw = b"data: {\"id\":\"c1\",\"model\":\"gpt-4o-mini\",\"choices\":[{\"delta\":{\"content\":\"Hel\"}}]}\n\n\
data: {\"choices\":[{\"delta\":{\"content\":\"lo\"},\"finish_reason\":\"stop\"}]}\n\n\
data: {\"choices\":[],\"usage\":{\"prompt_tokens\":12,\"completion_tokens\":3,\"prompt_tokens_details\":{\"cached_tokens\":4}}}\n\n\
data: [DONE]\n\n";
        let out = sse_to_completion(raw, "fallback");
        assert_eq!(out["choices"][0]["message"]["content"], "Hello");
        assert_eq!(out["model"], "gpt-4o-mini");
        assert_eq!(out["usage"]["prompt_tokens"], 12);
        assert_eq!(out["usage"]["completion_tokens"], 3);
        assert_eq!(out["usage"]["total_tokens"], 15);
        assert_eq!(out["usage"]["prompt_tokens_details"]["cached_tokens"], 4);
    }

    #[test]
    fn anthropic_events_reassemble_with_usage() {
        let raw = b"event: message_start\ndata: {\"type\":\"message_start\",\"message\":{\"id\":\"m1\",\"model\":\"claude-x\",\"usage\":{\"input_tokens\":20}}}\n\n\
data: {\"type\":\"content_block_delta\",\"delta\":{\"type\":\"text_delta\",\"text\":\"Hi\"}}\n\n\
data: {\"type\":\"message_delta\",\"delta\":{\"stop_reason\":\"end_turn\"},\"usage\":{\"output_tokens\":5}}\n\n";
        let out = sse_to_completion(raw, "fallback");
        assert_eq!(out["choices"][0]["message"]["content"], "Hi");
        assert_eq!(out["usage"]["prompt_tokens"], 20);
        assert_eq!(out["usage"]["completion_tokens"], 5);
        assert_eq!(out["choices"][0]["finish_reason"], "end_turn");
    }

    #[test]
    fn no_usage_means_no_usage_block() {
        let out = sse_to_completion(
            b"data: {\"choices\":[{\"delta\":{\"content\":\"x\"}}]}\n",
            "m",
        );
        assert!(out.get("usage").is_none());
        assert_eq!(out["model"], "m");
    }

    #[test]
    fn decision_header_names_the_served_route() {
        let step: RuntimeExecutionStep = serde_json::from_value(json!({
            "route_id": "r1", "alias": "chat", "provider": "openai", "target_model": "gpt-4o-mini",
            "execution_mode": "direct_http", "base_url": null, "api_key_env_var": null,
            "priority": 1, "timeout_ms": null, "retry_count": 0, "region": null,
            "deployment_status": "healthy", "trigger": "policy", "required_error_triggers": [],
            "decision_reason": null, "request_method": "POST", "request_url": null,
            "request_headers": {}, "request_body": {}
        }))
        .unwrap();
        let value =
            decision_header(Some("cache=miss; budget=ok; guardrail=pass"), Some(&step)).unwrap();
        assert_eq!(
            value,
            "route=chat/openai:gpt-4o-mini; trigger=policy; cache=miss; budget=ok; guardrail=pass"
        );
        assert_eq!(
            decision_header(Some("route=cache; cache=exact"), None).as_deref(),
            Some("route=cache; cache=exact")
        );
        assert!(decision_header(None, None).is_none());
        assert_eq!(
            decision_header(Some("prompt=caf\u{e9}@1"), None).as_deref(),
            Some("prompt=caf_@1")
        );
    }

    #[test]
    fn uuid_like_is_a_uuid() {
        assert!(Uuid::parse_str(&uuid_like()).is_ok());
    }
}

#[cfg(test)]
mod fallback_tests {
    use super::*;

    fn v(items: &[&str]) -> Vec<String> {
        items.iter().map(|s| s.to_string()).collect()
    }

    #[test]
    fn trigger_steps_run_only_after_a_matching_failure() {
        let ctx = v(&["context_window"]);
        assert!(!step_runs_after(&ctx, &[], true), "no failure yet");
        assert!(step_runs_after(&ctx, &v(&["context_window"]), false));
        assert!(!step_runs_after(&ctx, &v(&["content_policy"]), false));
    }

    #[test]
    fn plain_steps_skip_after_non_transient_failure() {
        assert!(step_runs_after(&[], &[], true));
        assert!(!step_runs_after(&[], &v(&["content_policy"]), false));
    }

    #[test]
    fn non_transient_failures_keep_the_provider_status() {
        assert_eq!(failure_status(Some(400), false), StatusCode::BAD_REQUEST);
        assert_eq!(
            failure_status(Some(413), false),
            StatusCode::PAYLOAD_TOO_LARGE
        );
        assert_eq!(
            failure_status(Some(429), true),
            StatusCode::TOO_MANY_REQUESTS
        );
        assert_eq!(failure_status(Some(503), true), StatusCode::BAD_GATEWAY);
        assert_eq!(failure_status(None, true), StatusCode::BAD_GATEWAY);
    }

    #[test]
    fn retry_delay_backs_off_and_respects_retry_after() {
        use std::time::Duration;
        assert_eq!(retry_delay(0, None), Duration::from_millis(250));
        assert_eq!(retry_delay(2, None), Duration::from_millis(1000));
        assert_eq!(retry_delay(9, None), Duration::from_millis(5000));
        assert_eq!(retry_delay(0, Some(1500)), Duration::from_millis(1500));
        assert_eq!(retry_delay(0, Some(60_000)), Duration::from_millis(5000));
        let mut headers = reqwest::header::HeaderMap::new();
        headers.insert(reqwest::header::RETRY_AFTER, "2".parse().unwrap());
        assert_eq!(parse_retry_after(&headers), Some(2000));
        headers.insert(
            reqwest::header::RETRY_AFTER,
            "Wed, 21 Oct 2015 07:28:00 GMT".parse().unwrap(),
        );
        assert_eq!(parse_retry_after(&headers), None);
    }

    #[test]
    fn mirror_sampling_respects_the_rate() {
        assert!(!mirror_sampled(0.0));
        assert!(!mirror_sampled(f64::NAN));
        assert!(mirror_sampled(1.0));
        let hits = (0..10_000).filter(|_| mirror_sampled(0.25)).count();
        assert!((2_000..3_000).contains(&hits), "{hits}");
    }

    #[test]
    fn client_ip_ignores_spoofed_forwarded_for() {
        let ip = |s: &str| s.parse::<IpAddr>().unwrap();
        let trusted = parse_trusted_proxies("172.16.0.0/12, 10.0.0.1");
        // Untrusted peer: X-Forwarded-For is ignored entirely.
        assert_eq!(
            client_ip_from(ip("203.0.113.9"), Some("10.9.9.9"), &trusted),
            ip("203.0.113.9")
        );
        // Trusted proxy: the right-most untrusted hop, not the client-supplied left one.
        assert_eq!(
            client_ip_from(ip("172.18.0.5"), Some("1.2.3.4, 198.51.100.7"), &trusted),
            ip("198.51.100.7")
        );
        // Chain of trusted proxies is skipped.
        assert_eq!(
            client_ip_from(ip("172.18.0.5"), Some("198.51.100.7, 10.0.0.1"), &trusted),
            ip("198.51.100.7")
        );
        // Trusted proxy without the header: the proxy itself.
        assert_eq!(
            client_ip_from(ip("172.18.0.5"), None, &trusted),
            ip("172.18.0.5")
        );
        assert!(parse_trusted_proxies("nope, 10.0.0.0/40").is_empty());
        assert!(IpNet::parse("::ffff:0:0/96").is_some());
    }

    #[test]
    fn classifies_context_window_and_content_policy() {
        assert_eq!(
            classify_error_triggers(Some(400), "maximum context length exceeded"),
            v(&["context_window"])
        );
        assert_eq!(
            classify_error_triggers(Some(400), "blocked by content_filter"),
            v(&["content_policy"])
        );
        assert!(classify_error_triggers(Some(500), "context").is_empty());
    }
}

#[cfg(test)]
mod buffered_stream_tests {
    use super::*;

    fn events(sse: &str) -> Vec<String> {
        sse.split("\n\n")
            .filter(|e| !e.is_empty())
            .map(|e| e.trim_start_matches("data: ").to_string())
            .collect()
    }

    #[test]
    fn completion_becomes_chunks_then_done() {
        let completion = json!({
            "id": "chatcmpl-1", "model": "m", "created": 1,
            "choices": [{"index": 0, "finish_reason": "stop",
                         "message": {"role": "assistant", "content": "hello"}}],
            "usage": {"prompt_tokens": 3, "completion_tokens": 1, "total_tokens": 4}
        });
        let ev = events(&completion_to_sse(&completion));
        assert_eq!(ev.len(), 4);
        let first: Value = serde_json::from_str(&ev[0]).unwrap();
        assert_eq!(first["object"], "chat.completion.chunk");
        assert_eq!(first["choices"][0]["delta"]["content"], "hello");
        assert_eq!(first["choices"][0]["delta"]["role"], "assistant");
        let finish: Value = serde_json::from_str(&ev[1]).unwrap();
        assert_eq!(finish["choices"][0]["finish_reason"], "stop");
        let usage: Value = serde_json::from_str(&ev[2]).unwrap();
        assert_eq!(usage["usage"]["total_tokens"], 4);
        assert_eq!(ev[3], "[DONE]");
    }

    #[test]
    fn tool_calls_get_stream_indexes() {
        let completion = json!({
            "choices": [{"finish_reason": "tool_calls", "message": {"role": "assistant",
              "content": null, "tool_calls": [
                {"id": "a", "type": "function", "function": {"name": "x", "arguments": "{}"}},
                {"id": "b", "type": "function", "function": {"name": "y", "arguments": "{}"}}]}}]
        });
        let ev = events(&completion_to_sse(&completion));
        let first: Value = serde_json::from_str(&ev[0]).unwrap();
        let calls = first["choices"][0]["delta"]["tool_calls"]
            .as_array()
            .unwrap();
        assert_eq!(calls[1]["index"], 1);
        assert_eq!(calls[1]["function"]["name"], "y");
        assert_eq!(ev.last().unwrap(), "[DONE]");
    }

    #[test]
    fn buffered_response_is_sse_with_reason() {
        let r = buffered_sse_response(
            &json!({"choices": []}),
            Some("post-call guardrails are active"),
        );
        assert_eq!(r.headers()["content-type"], "text/event-stream");
        assert_eq!(r.headers()["x-runledger-stream"], "buffered");
        assert_eq!(
            r.headers()["x-runledger-stream-buffered-reason"],
            "post-call guardrails are active"
        );
    }
}

/// Contract with the control plane (Wave 3.5 item 28). Every payload gateway-rs sends is
/// built from its real structs / event builders and compared with the JSON fixtures in
/// `contract/`; `apps/api/tests/test_contract_gateway_rs.py` validates the same files
/// against the API's Pydantic schemas, and the API's preflight response fixture must
/// deserialize here. Regenerate after an intended change with
/// `UPDATE_CONTRACT=1 cargo test contract`, then run the API test.
#[cfg(test)]
mod contract {
    use super::*;
    use std::path::PathBuf;

    const WS: &str = "00000000-0000-4000-8000-000000000001";
    const ROUTE: &str = "00000000-0000-4000-8000-000000000002";
    const KEY: &str = "00000000-0000-4000-8000-000000000003";
    const REQ: &str = "00000000-0000-4000-8000-000000000004";
    const EVENT: &str = "00000000-0000-4000-8000-000000000005";
    const T0: &str = "2026-12-01T00:00:00+00:00";
    const T1: &str = "2026-12-01T00:00:01+00:00";

    fn fixture_path(name: &str) -> PathBuf {
        PathBuf::from(env!("CARGO_MANIFEST_DIR"))
            .join("contract")
            .join(name)
    }

    fn check(name: &str, value: Value) {
        let path = fixture_path(name);
        let pretty = serde_json::to_string_pretty(&value).unwrap() + "\n";
        if std::env::var("UPDATE_CONTRACT").is_ok() {
            std::fs::write(&path, pretty).unwrap();
            return;
        }
        let stored = std::fs::read_to_string(&path).unwrap_or_else(|_| {
            panic!("missing {name}; run UPDATE_CONTRACT=1 cargo test contract")
        });
        let stored: Value = serde_json::from_str(&stored).unwrap();
        assert_eq!(
            stored, value,
            "{name} changed: update the fixture (UPDATE_CONTRACT=1) and the API schema together"
        );
    }

    fn preflight() -> RuntimePreflightResponse {
        let raw = std::fs::read_to_string(fixture_path("preflight_response.json")).unwrap();
        serde_json::from_str(&raw).expect("the API's preflight response must deserialize")
    }

    #[test]
    fn preflight_response_from_the_api_deserializes() {
        let p = preflight();
        assert_eq!(p.workspace_id, WS);
        assert_eq!(p.execution_steps.len(), 1);
        assert_eq!(p.execution_steps[0].route_id, ROUTE);
        assert!(p.buffer_stream);
        // W5-D: the spend plan prices the serving route for the Redis counters.
        assert!(!p.post_call_checks && !p.tool_call_rules);
        let step = plan_step(&p, ROUTE).expect("spend plan entry for the route");
        let usage = json!({"prompt_tokens": 1_000_000, "completion_tokens": 0});
        let counters = writes::Counters::for_call(WS, ROUTE, Some(&usage), Some(&step));
        assert_eq!(counters.cost_usd.as_deref(), Some("0.15000000"));
        assert_eq!(counters.budget_keys.len(), 1);
    }

    #[test]
    fn preflight_request() {
        let v = serde_json::to_value(RuntimePreflightRequest {
            raw_key: "rl_test_contract".into(),
            body: json!({"model": "gpt-4o-mini", "messages": [{"role": "user", "content": "hi"}], "stream": true}),
            end_user_id: Some("user-1".into()),
            tags_header: Some("a,b".into()),
            region_header: Some("eu".into()),
            headroom_header: Some("token".into()),
            timeout_ms: Some(30000),
            completion_timeout_ms: Some(30000),
            stream_timeout_ms: Some(60000),
            client_ip: Some("10.0.0.1".into()),
        })
        .unwrap();
        check("preflight_request.json", v);
    }

    #[test]
    fn finalize_request() {
        let v = serde_json::to_value(RuntimeFinalizeRequest {
            workspace_id: WS.into(),
            route_id: ROUTE.into(),
            api_key_id: Some(KEY.into()),
            model_requested: "gpt-4o-mini".into(),
            prepared_messages: vec![json!({"role": "user", "content": "hi"})],
            response_json: json!({"choices": [{"message": {"role": "assistant", "content": "ok"}}]}),
            request_metadata: json!({"feature_tag": "support"}),
            request_tags: vec!["a".into()],
            latency_ms: Some(120),
            total_wall_ms: Some(140),
            decision_reason: Some("primary".into()),
            end_user_id: Some("user-1".into()),
            cache: false,
            semantic_cache_enabled: false,
            guardrails_enabled: true,
            compiler_enabled: false,
            compiler_config: None,
            ir_decision: None,
            cache_key: Some("k".into()),
            semantic_scope: None,
            request_id: Some(REQ.into()),
            decision: Some(json!({"route": {"alias": "gpt-4o-mini"}})),
            event_id: Some(EVENT.into()),
            write_source: Some("stream".into()),
            decision_record: Some(json!({
                "workspace_id": WS,
                "api_key_id": null,
                "stamp_last_used": false,
                "guardrail_events": [],
            })),
        })
        .unwrap();
        check("finalize_request.json", v);
    }

    #[test]
    fn provider_execute_route_result_and_mirror() {
        check(
            "provider_execute_request.json",
            serde_json::to_value(RuntimeProviderExecuteRequest {
                route_id: ROUTE.into(),
                request_body: json!({"model": "m", "messages": []}),
                stream: false,
                timeout_ms: Some(30000),
            })
            .unwrap(),
        );
        check(
            "route_result_request.json",
            serde_json::to_value(RuntimeRouteResultRequest {
                route_id: ROUTE.into(),
                success: false,
                transient: true,
                error_detail: Some("HTTP 503".into()),
                at_ms: Some(1_765_152_000_000),
            })
            .unwrap(),
        );
        check(
            "mirror_request.json",
            serde_json::to_value(RuntimeMirrorRequest {
                workspace_id: WS.into(),
                route_id: ROUTE.into(),
                model_requested: "gpt-4o-mini".into(),
                request_body: json!({"model": "m"}),
                response_json: json!({"choices": []}),
                request_tags: vec![],
                preferred_region: None,
                sampled: true,
                api_key_id: Some(KEY.into()),
                end_user_id: None,
                request_metadata: json!({}),
                request_id: Some(REQ.into()),
                event_id: Some(EVENT.into()),
            })
            .unwrap(),
        );
    }

    #[test]
    fn runtime_event_batch() {
        let p = preflight();
        let completed = request_completed_event(REQ, &p, &p.execution_steps[0], 120, T0, T1);
        let rejected = request_rejected_event(REQ, &p, Some(ROUTE), true, T0, T1);
        let batch = serde_json::to_value(RuntimeEventBatch {
            workspace_id: WS.into(),
            source_service: "runledger-gateway-rs".into(),
            events: vec![completed, rejected],
        })
        .unwrap();
        check("runtime_event_batch.json", batch);
    }
}

#[cfg(test)]
mod background_tests {
    use super::*;
    use std::sync::Mutex;

    /// A fake control plane that records the order calls arrive in; events/signed and
    /// route-result answer slowly, the way a busy API would.
    async fn fake_control_plane() -> (String, Arc<Mutex<Vec<String>>>) {
        let seen: Arc<Mutex<Vec<String>>> = Arc::new(Mutex::new(Vec::new()));
        let (s1, s2, s3) = (seen.clone(), seen.clone(), seen.clone());
        let app = Router::new()
            .route(
                "/gateway/runtime/events/signed",
                post(move || {
                    let seen = s1.clone();
                    async move {
                        tokio::time::sleep(std::time::Duration::from_millis(150)).await;
                        seen.lock().unwrap().push("events".to_string());
                        (StatusCode::ACCEPTED, Json(json!({"accepted": 1})))
                    }
                }),
            )
            .route(
                "/gateway/runtime/internal/finalize",
                post(move |Json(body): Json<Value>| {
                    let seen = s2.clone();
                    async move {
                        let source = body["write_source"].as_str().unwrap_or("none").to_string();
                        seen.lock().unwrap().push(format!("finalize:{}", source));
                        Json(json!({"ok": true}))
                    }
                }),
            )
            .route(
                "/gateway/runtime/internal/route-result",
                post(move || {
                    let seen = s3.clone();
                    async move {
                        tokio::time::sleep(std::time::Duration::from_millis(150)).await;
                        seen.lock().unwrap().push("route-result".to_string());
                        Json(json!({"ok": true}))
                    }
                }),
            );
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let url = format!("http://{}", listener.local_addr().unwrap());
        tokio::spawn(async move {
            axum::serve(listener, app).await.unwrap();
        });
        (url, seen)
    }

    fn state(url: String) -> Arc<AppState> {
        Arc::new(AppState {
            http: Client::new(),
            control_plane_url: url,
            admin_secret: "secret".into(),
            internal_auth_header: "x-gateway-internal-token",
            event_signing_secret: "signing".into(),
            trusted_proxies: Vec::new(),
            control_plane_timeout: std::time::Duration::from_secs(5),
            writes: None,
            route_success_sent: Arc::new(Mutex::new(HashMap::new())),
            engine: None,
            last_used_sent: Arc::new(Mutex::new(HashMap::new())),
        })
    }

    fn template() -> RuntimeFinalizeRequest {
        RuntimeFinalizeRequest {
            workspace_id: "ws".into(),
            route_id: "route".into(),
            api_key_id: None,
            model_requested: "m".into(),
            prepared_messages: Vec::new(),
            response_json: Value::Null,
            request_metadata: json!({}),
            request_tags: Vec::new(),
            latency_ms: Some(1),
            total_wall_ms: Some(2),
            decision_reason: None,
            end_user_id: None,
            cache: false,
            semantic_cache_enabled: false,
            guardrails_enabled: false,
            compiler_enabled: false,
            compiler_config: None,
            ir_decision: None,
            cache_key: None,
            semantic_scope: None,
            request_id: None,
            decision: None,
            event_id: None,
            write_source: None,
            decision_record: None,
        }
    }

    async fn wait_for(seen: &Arc<Mutex<Vec<String>>>, n: usize) -> Vec<String> {
        for _ in 0..100 {
            if seen.lock().unwrap().len() >= n {
                break;
            }
            tokio::time::sleep(std::time::Duration::from_millis(20)).await;
        }
        seen.lock().unwrap().clone()
    }

    #[tokio::test]
    async fn stream_is_returned_before_its_event_and_finalized_after_it() {
        let (url, seen) = fake_control_plane().await;
        let state = state(url);
        let events_state = state.clone();
        let started = Instant::now();
        let event_sent = tokio::spawn(async move {
            emit_runtime_events(&events_state, "ws", vec![json!({"event_type": "x"})])
                .await
                .unwrap();
        });
        let upstream = Response::new(Body::from("data: {}\n\ndata: [DONE]\n\n"));
        let streamed = tee_stream_for_finalize(
            upstream,
            state,
            template(),
            "m".into(),
            Some(event_sent),
            None,
        );
        let body = axum::body::to_bytes(streamed.into_body(), usize::MAX)
            .await
            .unwrap();
        // The whole stream reached the client while the event was still in flight.
        assert!(started.elapsed() < std::time::Duration::from_millis(150));
        assert!(body.ends_with(b"[DONE]\n\n"));
        assert!(seen.lock().unwrap().is_empty());
        assert_eq!(wait_for(&seen, 2).await, vec!["events", "finalize:sync"]);
    }

    #[tokio::test]
    async fn route_success_is_reported_in_the_background() {
        let (url, seen) = fake_control_plane().await;
        let state = state(url);
        let started = Instant::now();
        spawn_route_success(&state, "route");
        assert!(started.elapsed() < std::time::Duration::from_millis(50));
        assert_eq!(wait_for(&seen, 1).await, vec!["route-result"]);
    }

    /// A write stream whose Redis is down: nothing listens on this port.
    fn unreachable_writes() -> Arc<writes::WriteStream> {
        writes::WriteStream::new(
            "redis://127.0.0.1:1/0",
            "rl:test:writes".into(),
            100,
            std::time::Duration::from_millis(100),
            true,
        )
        .unwrap()
    }

    fn state_with_writes(url: String, writes: Arc<writes::WriteStream>) -> Arc<AppState> {
        let base = state(url);
        let mut owned = (*base).clone();
        owned.writes = Some(writes);
        Arc::new(owned)
    }

    #[tokio::test]
    async fn redis_down_falls_back_to_the_synchronous_finalize() {
        let (url, seen) = fake_control_plane().await;
        let writes = unreachable_writes();
        writes.check().await;
        assert!(!writes.available());
        let state = state_with_writes(url, writes.clone());
        let mut payload = template();
        payload.response_json = json!({"usage": {"prompt_tokens": 3, "completion_tokens": 2}});
        finalize_call(&state, payload, None, true).await.unwrap();
        assert_eq!(seen.lock().unwrap().clone(), vec!["finalize:sync_fallback"]);
        assert_eq!(writes.status_json()["mode"], "sync_fallback");
        assert_eq!(writes.status_json()["sync_fallbacks"], 1);
    }

    #[tokio::test]
    async fn post_call_checks_keep_the_finalize_synchronous() {
        let (url, seen) = fake_control_plane().await;
        let state = state_with_writes(url, unreachable_writes());
        finalize_call(&state, template(), None, false)
            .await
            .unwrap();
        assert_eq!(seen.lock().unwrap().clone(), vec!["finalize:sync"]);
    }

    #[test]
    fn tool_calls_are_detected_in_the_answer() {
        assert!(has_tool_calls(
            &json!({"choices": [{"message": {"tool_calls": [{"id": "1"}]}}]})
        ));
        assert!(!has_tool_calls(
            &json!({"choices": [{"message": {"tool_calls": []}}]})
        ));
        assert!(!has_tool_calls(
            &json!({"choices": [{"message": {"content": "hi"}}]})
        ));
    }

    /// Against a real Redis (set RUNLEDGER_TEST_REDIS_URL, e.g. redis://127.0.0.1:6399/15):
    /// one script queues the entry and adds the call to the counters enforcement reads.
    #[tokio::test]
    async fn queued_finalize_updates_the_counters_in_the_same_script() {
        let Ok(url) = std::env::var("RUNLEDGER_TEST_REDIS_URL") else {
            eprintln!("skipped: RUNLEDGER_TEST_REDIS_URL not set");
            return;
        };
        let stream = format!("rl:test:writes:{}", uuid_like());
        let writes = writes::WriteStream::new(
            &url,
            stream.clone(),
            2,
            std::time::Duration::from_millis(500),
            false,
        )
        .unwrap();
        writes.check().await;
        assert!(writes.available(), "{}", writes.status_json());
        let client = redis::Client::open(url.as_str()).unwrap();
        let mut conn = client.get_multiplexed_async_connection().await.unwrap();
        let ws = uuid_like();
        let pending = format!("rl:budget:{}:pending:2026-12", uuid_like());
        let usage = json!({"prompt_tokens": 1000, "completion_tokens": 500});
        let plan = json!({"input_per_1m": "1", "output_per_1m": "2", "budget_keys": [pending]});
        let counters = writes::Counters::for_call(&ws, "route", Some(&usage), Some(&plan));
        // Seed the daily cost-cap hash; the monthly one stays unseeded.
        let day = counters.costcap_keys[0].clone();
        let month = counters.costcap_keys[1].clone();
        let _: () = redis::cmd("HSET")
            .arg(&day)
            .arg("in")
            .arg(10)
            .arg("out")
            .arg(20)
            .query_async(&mut conn)
            .await
            .unwrap();
        let event = uuid_like();
        writes
            .emit(
                "finalize",
                &event,
                &json!({"workspace_id": ws}),
                Some(&counters),
            )
            .await
            .unwrap();
        let cost: String = redis::cmd("HGET")
            .arg(&pending)
            .arg(&event)
            .query_async(&mut conn)
            .await
            .unwrap();
        assert!(cost.starts_with("0.00200000:"), "{}", cost);
        let tokens: Vec<i64> = redis::cmd("HMGET")
            .arg(&day)
            .arg("in")
            .arg("out")
            .query_async(&mut conn)
            .await
            .unwrap();
        assert_eq!(tokens, vec![1010, 520]);
        let month_exists: bool = redis::cmd("EXISTS")
            .arg(&month)
            .query_async(&mut conn)
            .await
            .unwrap();
        assert!(!month_exists, "an unseeded counter is never created");
        let version: i64 = redis::cmd("GET")
            .arg(format!("{}:v", month))
            .query_async(&mut conn)
            .await
            .unwrap();
        assert_eq!(version, 1);
        let marker: Option<f64> = redis::cmd("ZSCORE")
            .arg(format!("{}:p", day))
            .arg(&event)
            .query_async(&mut conn)
            .await
            .unwrap();
        assert!(marker.is_some(), "in-flight marker set");
        let entries: Vec<(String, Vec<(String, String)>)> = redis::cmd("XRANGE")
            .arg(&stream)
            .arg("-")
            .arg("+")
            .query_async(&mut conn)
            .await
            .unwrap();
        assert_eq!(entries.len(), 1);
        let fields: HashMap<String, String> = entries[0].1.iter().cloned().collect();
        assert_eq!(fields["kind"], "finalize");
        assert_eq!(fields["event_id"], event);
        assert!(fields["counters"].contains(&pending));
        // Bounded: a full stream refuses the write (the caller then goes synchronous)
        // and changes no counter.
        writes
            .emit("route_result", &uuid_like(), &json!({}), None)
            .await
            .unwrap();
        let refused = writes
            .emit("finalize", &uuid_like(), &json!({}), Some(&counters))
            .await
            .unwrap_err();
        assert!(refused.contains("FULL"), "{}", refused);
        let tokens: Vec<i64> = redis::cmd("HMGET")
            .arg(&day)
            .arg("in")
            .arg("out")
            .query_async(&mut conn)
            .await
            .unwrap();
        assert_eq!(tokens, vec![1010, 520]);
        let _: () = redis::cmd("DEL")
            .arg(&stream)
            .arg(&pending)
            .arg(&day)
            .arg(format!("{}:p", day))
            .arg(format!("{}:v", month))
            .arg(format!("{}:p", month))
            .query_async(&mut conn)
            .await
            .unwrap();
    }
}
