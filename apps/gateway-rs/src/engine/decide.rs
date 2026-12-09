//! The gateway preflight, decided from the rule snapshot (W5-B).
//!
//! A line-by-line port of `routers/gateway_runtime._preflight` and the services it
//! calls, in the same order, with the same messages, headers and trace. Its contract is
//! the golden decision suite (`tests/golden`): on every case it answers what Python
//! answers, or it falls back.
//!
//! **Rust never guesses.** Whatever needs Postgres, a sidecar, live stats, randomness
//! or a counter that isn't in Redis returns [`Outcome::Fallback`] with a reason, and the
//! request takes the Python preflight. A fallback is always safe: the decision only
//! reads while it decides, and its changes (rate-limit slots, the TPM reservation, a
//! throttle hit) are applied afterwards from its [`Plan`], atomically and only if the
//! counters it read haven't moved.

use std::collections::{HashMap, HashSet};
use std::str::FromStr;

use chrono::{DateTime, Datelike, Duration, TimeZone, Utc};
use hmac::{Hmac, Mac};
use rust_decimal::{Decimal, RoundingStrategy};
use serde_json::{json, Map, Value};
use sha2::{Digest, Sha256};

use super::counters::{Io, Op, Plan, WindowPeek, WINDOW_MS};
use super::net::{self, Net};
use super::pyfmt;
use super::request::{truthy, Request};
use super::snapshot::{ApiKeyRule, Budget, BudgetTier, GuardrailRule, Route, Snapshot};

/// One gateway request, as gateway-rs receives it (the preflight request's fields).
#[derive(Debug, Clone, Default)]
pub struct Input {
    pub raw_key: String,
    pub body: Value,
    pub end_user_id: Option<String>,
    pub tags_header: Option<String>,
    pub region_header: Option<String>,
    pub headroom_header: Option<String>,
    pub timeout_ms: Option<i64>,
    pub completion_timeout_ms: Option<i64>,
    pub stream_timeout_ms: Option<i64>,
    pub client_ip: Option<String>,
}

/// A route host's addresses: Some(Err) when it can't be resolved, None when the answer
/// isn't known yet (the decision falls back).
pub type Resolver = dyn Fn(&str, u16) -> Option<Result<Vec<std::net::IpAddr>, ()>> + Send + Sync;

/// What the engine needs besides the snapshot and Redis.
pub struct Env<'a> {
    /// API_KEY_PEPPER (or SECRET_KEY): key hashes are HMAC-SHA256 with it.
    pub pepper: &'a str,
    /// Reads a provider key variable (the gateway's own environment).
    pub secret: &'a (dyn Fn(&str) -> Option<String> + Send + Sync),
    /// Resolves a route host for the SSRF check: Some(Err) when it can't be resolved,
    /// None when the answer isn't known yet (the decision falls back).
    pub resolve: &'a Resolver,
    pub now: DateTime<Utc>,
    pub request_id: String,
}

#[derive(Debug, Clone, PartialEq)]
pub enum Outcome {
    /// The preflight response (GatewayRuntimePreflightResponse as JSON).
    Allow(Value),
    Deny {
        status: u16,
        detail: String,
        headers: Vec<(String, String)>,
    },
    Fallback(String),
}

impl Outcome {
    pub fn kind(&self) -> &'static str {
        match self {
            Outcome::Allow(_) => "allow",
            Outcome::Deny { .. } => "deny",
            Outcome::Fallback(_) => "fallback",
        }
    }
}

/// What a decided request leaves to record: the pre-call guardrail events (one per
/// evaluated rule, as `guardrails.evaluate_guardrails` writes them) and the key whose
/// `last_used_at` the Python auth path stamps.
#[derive(Debug, Clone, Default, PartialEq)]
pub struct Record {
    pub workspace_id: String,
    pub api_key_id: Option<String>,
    pub guardrail_events: Vec<Value>,
    /// The exact-cache bookkeeping (Wave 5.5): `{"exact": "miss"}` or `{"exact": "hit",
    /// "hit": {...}}`; the gateway writer counts it and, for a hit, records the request
    /// (`gateway_engine._record_rust_cache`).
    pub cache: Option<Value>,
}

/// The Redis mirror of the exact cache (`services/gateway.XCACHE_PREFIX`).
pub fn xcache_key(workspace_id: &str, cache_key: &str) -> String {
    format!("rl:gateway:xcache:{}:{}", workspace_id, cache_key)
}

#[derive(Debug, Clone, PartialEq)]
pub struct Decision {
    pub outcome: Outcome,
    pub plan: Plan,
    pub record: Record,
}

enum Stop {
    Deny(u16, String, Vec<(String, String)>),
    Fallback(String),
}

type Step<T> = Result<T, Stop>;

fn fallback<T>(reason: &str) -> Step<T> {
    Err(Stop::Fallback(reason.to_string()))
}

fn deny<T>(status: u16, detail: impl Into<String>, headers: &[(&str, &str)]) -> Step<T> {
    Err(Stop::Deny(
        status,
        detail.into(),
        headers
            .iter()
            .map(|(k, v)| (k.to_string(), v.to_string()))
            .collect(),
    ))
}

impl From<redis::RedisError> for Stop {
    fn from(_: redis::RedisError) -> Stop {
        Stop::Fallback("redis_unavailable".to_string())
    }
}

pub fn key_hash(pepper: &str, raw_key: &str) -> String {
    let mut mac = Hmac::<Sha256>::new_from_slice(pepper.as_bytes()).expect("hmac key");
    mac.update(raw_key.as_bytes());
    hex::encode(mac.finalize().into_bytes())
}

fn sha256_hex(text: &str) -> String {
    hex::encode(Sha256::digest(text.as_bytes()))
}

fn short_nonce() -> String {
    uuid::Uuid::new_v4().simple().to_string()[..8].to_string()
}

/// `max(1, -(-ms // 1000))`
fn retry_after(ms: i64) -> String {
    let secs = if ms >= 0 {
        (ms + 999) / 1000
    } else {
        -((-ms) / 1000)
    };
    secs.max(1).to_string()
}

fn parse_time(value: &str) -> Option<DateTime<Utc>> {
    DateTime::parse_from_rfc3339(value)
        .ok()
        .map(|t| t.with_timezone(&Utc))
        .or_else(|| {
            chrono::NaiveDateTime::parse_from_str(value, "%Y-%m-%dT%H:%M:%S%.f")
                .ok()
                .map(|n| Utc.from_utc_datetime(&n))
        })
}

fn parse_decimal(value: &str) -> Option<Decimal> {
    let v = value.trim();
    Decimal::from_str(v)
        .ok()
        .or_else(|| Decimal::from_scientific(v).ok())
}

/// `budgets._period_key`.
fn period_key(period_type: &str, now: DateTime<Utc>) -> String {
    match period_type {
        "daily" => now.format("%Y-%m-%d").to_string(),
        "weekly" => {
            let w = now.iso_week();
            format!("{}-W{:02}", w.year(), w.week())
        }
        "monthly" => now.format("%Y-%m").to_string(),
        _ => "total".to_string(),
    }
}

/// `_metadata_text` / `workflow_attribution.first_value`: the first value not in
/// `empties`, as `str(value)[:255]`.
fn metadata_text(meta: &Map<String, Value>, keys: &[&str], empty_list: bool) -> Option<String> {
    for key in keys {
        match meta.get(*key) {
            None | Some(Value::Null) => continue,
            Some(Value::String(s)) if s.is_empty() => continue,
            Some(Value::Array(a)) if empty_list && a.is_empty() => continue,
            Some(v) => return Some(pyfmt::truncate(&pyfmt::py_str(v), 255)),
        }
    }
    None
}

fn feature_tag_from(meta: &Map<String, Value>, request_tags: &[String]) -> Option<String> {
    metadata_text(
        meta,
        &[
            "runledger.feature_tag",
            "feature_tag",
            "feature",
            "workflow",
            "workflow_type",
        ],
        true,
    )
    .or_else(|| request_tags.first().map(|t| pyfmt::truncate(t, 255)))
}

/// `gateway._normalize_tags`.
fn normalize_tags<I: IntoIterator<Item = String>>(tags: I) -> Vec<String> {
    let mut seen = HashSet::new();
    let mut out = Vec::new();
    for tag in tags {
        let value = pyfmt::strip(&tag).to_string();
        if value.is_empty() || !seen.insert(value.clone()) {
            continue;
        }
        out.push(value);
    }
    out
}

fn norm_uuid(value: &str) -> Option<String> {
    uuid::Uuid::parse_str(value.trim())
        .ok()
        .map(|u| u.hyphenated().to_string())
}

/// `tool_policy_engine.tool_names_from_request`.
fn tool_names(tools: Option<&Vec<Value>>) -> Vec<String> {
    let mut names = Vec::new();
    for tool in tools.into_iter().flatten() {
        let Some(obj) = tool.as_object() else {
            continue;
        };
        let from_fn = obj
            .get("function")
            .and_then(Value::as_object)
            .and_then(|f| f.get("name"))
            .filter(|v| truthy(v));
        let name = from_fn.or_else(|| obj.get("name").filter(|v| truthy(v)));
        if let Some(name) = name {
            names.push(pyfmt::py_str(name));
        }
    }
    names
}

const LOCAL_PROVIDERS: &[&str] = &["ollama", "vllm", "local", "lmstudio", "llamacpp"];
const STREAM_USAGE_PROVIDERS: &[&str] = &["openai", "azure", "vllm", "groq", "ollama", "local"];
const RESPONSE_MODES: &[&str] = &["post_call", "during_call", "both"];

#[derive(Debug, Clone, Default)]
struct BudgetCheck {
    allowed: bool,
    action: Option<String>,
    budget_id: Option<String>,
    downgrade_model: Option<String>,
    throttled: bool,
    reason: Option<String>,
}

impl BudgetCheck {
    fn ok() -> BudgetCheck {
        BudgetCheck {
            allowed: true,
            ..Default::default()
        }
    }
}

/// The decision trace (`services/gateway_decision.DecisionTrace`).
#[derive(Debug, Default)]
struct Trace {
    route: Map<String, Value>,
    cache: Map<String, Value>,
    budget: Map<String, Value>,
    guardrail: Map<String, Value>,
    candidates: Vec<Value>,
    skipped: Vec<Value>,
}

impl Trace {
    fn cache_summary(&self) -> &'static str {
        if self.cache.get("exact").and_then(Value::as_str) == Some("hit") {
            return "exact";
        }
        if self.cache.get("semantic").and_then(Value::as_str) == Some("hit") {
            return "semantic";
        }
        if self.cache.values().any(|v| v.as_str() == Some("miss")) {
            return "miss";
        }
        "off"
    }

    fn guardrail_summary(&self) -> &'static str {
        match self.guardrail.get("pre_call").and_then(Value::as_str) {
            None | Some("off") => "off",
            Some("modify") => "modified",
            Some(_) => "pass",
        }
    }

    fn as_dict(&self, request_id: &str, model_requested: &str) -> Value {
        let mut cache = Map::new();
        cache.insert("result".into(), json!(self.cache_summary()));
        cache.extend(self.cache.clone());
        let mut guardrail = Map::new();
        guardrail.insert("result".into(), json!(self.guardrail_summary()));
        guardrail.extend(self.guardrail.clone());
        let budget = if self.budget.is_empty() {
            json!({"status": "ok"})
        } else {
            Value::Object(self.budget.clone())
        };
        json!({
            "version": 1,
            "request_id": request_id,
            "model_requested": model_requested,
            "route": Value::Object(self.route.clone()),
            "cache": Value::Object(cache),
            "budget": budget,
            "guardrail": Value::Object(guardrail),
            "candidates": self.candidates.clone(),
            "skipped_routes": self.skipped.clone(),
        })
    }

    fn header(&self) -> String {
        let mut parts = Vec::new();
        let cache = self.cache_summary();
        if cache == "exact" || cache == "semantic" {
            parts.push("route=cache".to_string());
        }
        parts.push(format!("cache={}", cache));
        let status = self.budget.get("status").cloned().unwrap_or(json!("ok"));
        parts.push(format!("budget={}", header_token(&status)));
        parts.push(format!("guardrail={}", self.guardrail_summary()));
        parts.join("; ")
    }
}

/// `gateway_decision._token`.
fn header_token(value: &Value) -> String {
    let text = pyfmt::py_str(value);
    let safe: String = text
        .chars()
        .map(|c| {
            if c.is_ascii_alphanumeric() || "._:/@+-".contains(c) {
                c
            } else {
                '_'
            }
        })
        .collect();
    let cut = pyfmt::truncate(&safe, 80);
    if cut.is_empty() {
        "_".to_string()
    } else {
        cut
    }
}

/// A Python HTTPException kept for later (the last limit refusal of the route loop).
#[derive(Debug, Clone)]
struct Refusal {
    status: u16,
    detail: String,
    headers: Vec<(String, String)>,
}

impl Refusal {
    fn header(&self, name: &str) -> Option<&str> {
        self.headers
            .iter()
            .find(|(k, _)| k == name)
            .map(|(_, v)| v.as_str())
    }
}

struct Health {
    cooldown_ms: i64,
    failures: i64,
    checked: bool,
}

struct Decider<'a> {
    snap: &'a Snapshot,
    io: &'a mut Io,
    env: &'a Env<'a>,
    now_ms: i64,
    plan: Plan,
    record: Record,
    health: Option<HashMap<String, String>>,
    spend_cache: HashMap<String, Decimal>,
}

/// Decide one request. Never mutates Redis; the caller commits `plan` when it serves
/// the decision (rust mode) and drops it otherwise (shadow mode, fallback).
pub async fn decide(snap: &Snapshot, io: &mut Io, env: &Env<'_>, input: &Input) -> Decision {
    let mut decider = Decider {
        snap,
        io,
        env,
        now_ms: env.now.timestamp_millis(),
        plan: Plan::default(),
        record: Record {
            workspace_id: snap.workspace_id.clone(),
            ..Default::default()
        },
        health: None,
        spend_cache: HashMap::new(),
    };
    let result = decider.run(input).await;
    let outcome = match result {
        Ok(response) => Outcome::Allow(response),
        Err(Stop::Deny(status, detail, headers)) => Outcome::Deny {
            status,
            detail,
            headers,
        },
        Err(Stop::Fallback(reason)) => Outcome::Fallback(reason),
    };
    let (plan, record) = if matches!(outcome, Outcome::Fallback(_)) {
        (Plan::default(), Record::default())
    } else {
        (decider.plan, decider.record)
    };
    Decision {
        outcome,
        plan,
        record,
    }
}

impl<'a> Decider<'a> {
    // ── Routes ───────────────────────────────────────────────────────────────

    /// Active routes of an alias, priority order (`ORDER BY priority, created_at, id`;
    /// the snapshot lists them alias, priority, created_at, id).
    fn alias_routes(&self, alias: &str) -> Vec<&'a Route> {
        self.snap
            .body
            .routes
            .iter()
            .filter(|r| r.alias == alias)
            .collect()
    }

    fn alias_groups(&self, alias: &str) -> Vec<&'a super::snapshot::RoutingGroup> {
        self.snap
            .body
            .routing_groups
            .iter()
            .filter(|g| g.alias == alias)
            .collect()
    }

    /// `gateway.select_routes`.
    fn select_routes(&self, alias: &str, tags: &[String], region: Option<&str>) -> Vec<&'a Route> {
        let groups = self.alias_groups(alias);
        let positive: HashSet<String> = normalize_tags(tags.iter().cloned())
            .into_iter()
            .filter(|t| !t.starts_with('!'))
            .collect();
        let mut matched: HashSet<&str> = HashSet::new();
        if !positive.is_empty() {
            for g in &groups {
                let required: HashSet<&String> =
                    g.match_tags.iter().filter(|t| !t.is_empty()).collect();
                if !required.is_empty() && required.iter().all(|t| positive.contains(*t)) {
                    matched.insert(g.routing_group_id.as_str());
                }
            }
        }
        let mut routes = self.alias_routes(alias);
        if !matched.is_empty() {
            routes.retain(|r| {
                r.routing_group_id
                    .as_deref()
                    .map(|g| matched.contains(g))
                    .unwrap_or(false)
            });
        }
        let mut filtered = routes.clone();
        if !tags.is_empty() {
            let tag_set: HashSet<&String> = tags.iter().collect();
            let positive_set: HashSet<&str> = tags
                .iter()
                .filter(|t| !t.starts_with('!'))
                .map(String::as_str)
                .collect();
            let dynamic_excluded: HashSet<&str> =
                tags.iter().filter_map(|t| t.strip_prefix('!')).collect();
            filtered = routes
                .into_iter()
                .filter(|r| {
                    let required: HashSet<&str> =
                        r.required_tags.iter().map(String::as_str).collect();
                    let excluded: HashSet<&str> =
                        r.excluded_tags.iter().map(String::as_str).collect();
                    if !required.is_empty() && !required.iter().all(|t| positive_set.contains(t)) {
                        return false;
                    }
                    if !excluded.is_empty()
                        && excluded.iter().any(|t| {
                            tag_set.iter().any(|x| x.as_str() == *t) || dynamic_excluded.contains(t)
                        })
                    {
                        return false;
                    }
                    true
                })
                .collect();
        }
        if let Some(pref) = region.filter(|p| !p.is_empty()) {
            let pref = pref.to_lowercase();
            let (matches, rest): (Vec<&Route>, Vec<&Route>) = filtered
                .iter()
                .partition(|r| r.region.as_deref().unwrap_or("").to_lowercase() == pref);
            if !matches.is_empty() {
                return matches.into_iter().chain(rest).collect();
            }
        }
        filtered
    }

    /// `gateway.choose_route_for_alias` (manual priority; anything stats- or
    /// randomness-based falls back).
    fn choose_route(
        &self,
        alias: &str,
        tags: &[String],
        region: Option<&str>,
    ) -> Step<Option<(&'a Route, String)>> {
        let filtered = self.select_routes(alias, tags, region);
        if filtered.is_empty() {
            return Ok(None);
        }
        let groups = self.alias_groups(alias);
        let top_group = filtered[0]
            .routing_group_id
            .as_deref()
            .and_then(|id| groups.iter().find(|g| g.routing_group_id == id).copied());
        if filtered
            .iter()
            .filter(|r| r.region.as_deref().map(|s| !s.is_empty()).unwrap_or(false))
            .count()
            >= 2
        {
            return fallback("region_latency_ranking");
        }
        let pref = region.filter(|p| !p.is_empty());
        if let Some(pref) = pref {
            let lower = pref.to_lowercase();
            let any = filtered
                .iter()
                .any(|r| r.region.as_deref().unwrap_or("").to_lowercase() == lower);
            if !any {
                let route = filtered[0];
                let to = route
                    .region
                    .as_deref()
                    .filter(|s| !s.is_empty())
                    .unwrap_or("default");
                return Ok(Some((
                    route,
                    format!("cross_region_fallback:{}->{}|priority", pref, to),
                )));
            }
        }
        if let Some(group) = top_group {
            if group.strategy_type == "latency_optimized" || group.strategy_type == "round_robin" {
                return fallback("routing_group_strategy");
            }
        }
        if self
            .snap
            .body
            .routing_policies
            .iter()
            .any(|p| p.alias == alias)
        {
            return fallback("routing_policy");
        }
        let all = self.alias_routes(alias);
        if let Some(first) = all.first() {
            if filtered.iter().any(|r| r.route_id == first.route_id) {
                return Ok(Some((
                    first,
                    format!(
                        "manual:priority-{} ({})",
                        first.priority, first.target_model
                    ),
                )));
            }
        }
        let route = filtered[0];
        let mut reason = "priority".to_string();
        if let Some(group) = top_group {
            reason = format!(
                "routing_group:{}|{}|{}",
                group.name, group.strategy_type, reason
            );
        }
        if let (Some(pref), Some(r)) = (pref, route.region.as_deref()) {
            if !r.is_empty() && r.to_lowercase() == pref.to_lowercase() {
                reason = format!("region_preferred:{}|priority", pref);
            }
        }
        Ok(Some((route, reason)))
    }

    // ── Budgets ──────────────────────────────────────────────────────────────

    /// The budget's limit now: the last active override (starts_at, id order) wins.
    fn budget_limit(&self, budget: &Budget) -> Step<Decimal> {
        let mut limit = budget.limit_usd.clone();
        for o in &self.snap.body.budget_overrides {
            if o.budget_id != budget.budget_id {
                continue;
            }
            let (Some(start), Some(end)) = (parse_time(&o.starts_at), parse_time(&o.expires_at))
            else {
                return fallback("snapshot_invalid");
            };
            if start <= self.env.now && end > self.env.now {
                limit = o.override_limit_usd.clone();
            }
        }
        match parse_decimal(&limit) {
            Some(d) => Ok(d),
            None => fallback("snapshot_invalid"),
        }
    }

    async fn budget_spend(&mut self, budget: &Budget) -> Step<Decimal> {
        let pk = period_key(&budget.period_type, self.env.now);
        let cache_key = format!("{}:{}", budget.budget_id, pk);
        if let Some(v) = self.spend_cache.get(&cache_key) {
            return Ok(*v);
        }
        let (cached, pending) = self
            .io
            .read_spend(
                &format!("rl:budget:{}:spend:{}", budget.budget_id, pk),
                &format!("rl:budget:{}:pending:{}", budget.budget_id, pk),
            )
            .await?;
        // A miss is filled from Postgres by the Python path.
        let Some(cached) = cached else {
            return fallback("budget_spend_uncached");
        };
        let (Some(total), Some(pending)) = (parse_decimal(&cached), parse_decimal(&pending)) else {
            return fallback("budget_spend_uncached");
        };
        let spend = total + pending;
        self.spend_cache.insert(cache_key, spend);
        Ok(spend)
    }

    /// `budgets._evaluate_matched`.
    async fn evaluate_budgets(&mut self, matched: &[&'a Budget]) -> Step<BudgetCheck> {
        let mut throttled_id: Option<String> = None;
        for b in matched {
            // notify budgets only log: their spend never changes the answer.
            if !matches!(
                b.action.as_str(),
                "block" | "downgrade" | "fallback" | "throttle"
            ) {
                continue;
            }
            let limit = self.budget_limit(b)?;
            let spend = self.budget_spend(b).await?;
            if spend >= limit {
                match b.action.as_str() {
                    "block" | "downgrade" | "fallback" => {
                        return Ok(BudgetCheck {
                            allowed: false,
                            action: Some(b.action.clone()),
                            budget_id: Some(b.budget_id.clone()),
                            downgrade_model: b.downgrade_to_model.clone(),
                            ..Default::default()
                        })
                    }
                    _ => throttled_id = Some(b.budget_id.clone()),
                }
            }
        }
        if let Some(id) = throttled_id {
            return Ok(BudgetCheck {
                allowed: true,
                action: Some("throttle".into()),
                budget_id: Some(id),
                throttled: true,
                ..Default::default()
            });
        }
        Ok(BudgetCheck::ok())
    }

    fn member_groups(&self, principal: Option<&str>) -> Vec<String> {
        let Some(user) = principal else {
            return Vec::new();
        };
        self.snap
            .body
            .access_groups
            .iter()
            .filter(|g| g.is_active && g.member_user_ids.iter().any(|m| m == user))
            .map(|g| g.access_group_id.clone())
            .collect()
    }

    /// `budgets._matching_budgets`.
    #[allow(clippy::too_many_arguments)]
    fn matching_budgets(
        budgets: &[&'a Budget],
        end_user_id: Option<&str>,
        feature_tag: Option<&str>,
        api_key_id: Option<&str>,
        groups: &[String],
        provider_profile_id: Option<&str>,
        model: Option<&str>,
    ) -> Vec<&'a Budget> {
        let model_matches = |pattern: &str| -> bool {
            let Some(model) = model.filter(|m| !m.is_empty()) else {
                return false;
            };
            if pattern.is_empty() {
                return false;
            }
            match pattern.strip_suffix('*') {
                Some(prefix) => model.starts_with(prefix),
                None => pattern == model,
            }
        };
        let eq = |scope: &Option<String>, value: Option<&str>| -> bool {
            matches!((scope.as_deref(), value), (Some(s), Some(v)) if !v.is_empty() && s == v)
        };
        budgets
            .iter()
            .copied()
            .filter(|b| match b.scope_type.as_str() {
                "workspace" => true,
                "end_user" => eq(&b.scope_id, end_user_id),
                "feature_tag" => eq(&b.scope_id, feature_tag),
                "app" => false,
                "api_key" => eq(&b.scope_id, api_key_id),
                "access_group" => b
                    .scope_id
                    .as_ref()
                    .map(|s| groups.contains(s))
                    .unwrap_or(false),
                "provider_profile" => eq(&b.scope_id, provider_profile_id),
                "model" => {
                    model_matches(b.scope_id.as_deref().unwrap_or(""))
                        && (b
                            .api_key_id
                            .as_deref()
                            .map(|k| k.is_empty())
                            .unwrap_or(true)
                            || b.api_key_id.as_deref() == api_key_id)
                }
                _ => false,
            })
            .collect()
    }

    fn key_tier(&self, key: &ApiKeyRule) -> Option<&'a BudgetTier> {
        let tiers = &self.snap.body.budget_tiers;
        if let Some(id) = key.budget_tier_id.as_deref() {
            if let Some(t) = tiers.iter().find(|t| t.budget_tier_id == id) {
                return Some(t);
            }
        }
        tiers.iter().find(|t| t.is_default)
    }

    // ── The preflight ────────────────────────────────────────────────────────

    async fn run(&mut self, input: &Input) -> Step<Value> {
        let snap = self.snap;
        let env = self.env;
        let body = &snap.body;
        let now = env.now;

        // Request validation (FastAPI answers 422 before anything else runs).
        if input.raw_key.is_empty() {
            return fallback("request_validation");
        }
        for t in [
            input.timeout_ms,
            input.completion_timeout_ms,
            input.stream_timeout_ms,
        ]
        .into_iter()
        .flatten()
        {
            if !(1000..=300_000).contains(&t) {
                return fallback("request_validation");
            }
        }
        let Some(req) = Request::parse(&input.body) else {
            return fallback("request_validation");
        };
        let model = req.model().to_string();
        let request_id = env.request_id.clone();

        // Auth: the key must be one of this workspace's (revoked / expired / session /
        // OIDC tokens take the Python path, which answers 401 or authenticates them).
        let hash = key_hash(env.pepper, &input.raw_key);
        let key = match body.api_keys.iter().find(|k| k.key_hash == hash) {
            Some(k) => k,
            None => {
                let legacy = sha256_hex(&input.raw_key);
                if body.api_keys.iter().any(|k| k.key_hash == legacy) {
                    // Python re-hashes a legacy key on first use.
                    return fallback("legacy_key_hash");
                }
                return fallback("unknown_api_key");
            }
        };
        if let Some(exp) = key.expires_at.as_deref() {
            match parse_time(exp) {
                Some(t) if t > now => {}
                _ => return fallback("unknown_api_key"),
            }
        }
        self.record.api_key_id = Some(key.api_key_id.clone());
        let scopes: Vec<&String> = key.scopes.iter().filter(|s| !s.is_empty()).collect();
        if !scopes.is_empty() && !scopes.iter().any(|s| s.as_str() == "gateway") {
            return deny(
                403,
                "API key scope does not allow this request (needs: gateway)",
                &[],
            );
        }
        match body.workspace.status.as_str() {
            "suspended" => return deny(403, "This workspace is suspended", &[]),
            "archived" => return deny(403, "This workspace is archived", &[]),
            _ => {}
        }
        if body.workspace.tenant_status.as_deref() == Some("suspended") {
            return deny(403, "This organization is suspended", &[]);
        }

        let metadata = req.metadata();
        let end_user_id = input.end_user_id.clone();
        let principal = key.principal_user_id.clone();
        if principal.is_none()
            && end_user_id
                .as_deref()
                .map(|e| !e.is_empty())
                .unwrap_or(false)
            && snap.has_marker("request", "end_user_principal")
        {
            // The end user may be a workspace member (a Postgres lookup) and
            // access-group rules exist that would then apply.
            return fallback("end_user_principal");
        }

        // IP ACL.
        self.ip_acl(key, principal.as_deref(), input.client_ip.as_deref())?;

        // Runaway holds.
        self.runaway_hold(&metadata).await?;

        // Required metadata.
        let mut missing_metadata = Vec::new();
        if !body.required_metadata.fields.is_empty() {
            for field in &body.required_metadata.fields {
                let empty = match metadata.get(field) {
                    None | Some(Value::Null) => true,
                    Some(Value::String(s)) => s.is_empty(),
                    Some(Value::Array(a)) => a.is_empty(),
                    _ => false,
                };
                if empty {
                    missing_metadata.push(field.clone());
                }
            }
            if !missing_metadata.is_empty() && body.required_metadata.mode == "reject" {
                return deny(
                    400,
                    format!(
                        "Missing required metadata fields: {}",
                        missing_metadata.join(", ")
                    ),
                    &[],
                );
            }
        }

        let mut messages = req.messages.clone();
        self.key_tier_limits(key, &model, &messages, req.max_tokens(), &request_id)
            .await?;

        // Request tags.
        let mut request_tags: Vec<String> = match metadata.get("tags") {
            Some(Value::Array(items)) => items
                .iter()
                .map(|t| pyfmt::strip(&pyfmt::py_str(t)).to_string())
                .collect(),
            _ => Vec::new(),
        };
        if let Some(header) = input.tags_header.as_deref().filter(|h| !h.is_empty()) {
            for t in header.split(',') {
                let t = pyfmt::strip(t);
                if !t.is_empty() {
                    request_tags.push(t.to_string());
                }
            }
        }
        let mut request_tags = normalize_tags(request_tags);
        if request_tags.is_empty() {
            let defaults: Vec<String> = self
                .alias_groups(&model)
                .iter()
                .flat_map(|g| g.default_tags.iter().cloned())
                .collect();
            request_tags = normalize_tags(defaults);
        }
        let preferred_region: Option<String> = input
            .region_header
            .as_deref()
            .filter(|h| !h.is_empty())
            .map(|h| pyfmt::strip(h).to_string());
        let region = preferred_region.as_deref();
        let api_key_id = key.api_key_id.clone();
        let workflow = feature_tag_from(&metadata, &request_tags);

        if req
            .str_field("prompt")
            .map(|p| !p.is_empty())
            .unwrap_or(false)
        {
            return fallback("prompt_ref");
        }

        // Guardrails.
        let guardrails_enabled = !body.workspace.guardrail_bypass
            && !key
                .guardrail_config
                .get("disabled")
                .map(truthy)
                .unwrap_or(false);
        let mut trace = Trace::default();
        if guardrails_enabled {
            if !body.guardrails.partner.is_empty() {
                return fallback("partner_guardrail");
            }
            let decision = self
                .guardrails(
                    &req,
                    key,
                    &messages,
                    &model,
                    principal.as_deref(),
                    end_user_id.as_deref(),
                    &api_key_id,
                    workflow.as_deref(),
                    &request_id,
                )
                .await?;
            trace.guardrail.insert("pre_call".into(), json!(decision.0));
            trace.guardrail.insert("checked".into(), json!(decision.1));
            if let Some(reason) = decision.2 {
                return deny(451, reason, &[]);
            }
        } else {
            trace.guardrail.insert("pre_call".into(), json!("off"));
        }

        // Tool policy: governed tools need the Python policy engine (and may hold).
        let names = tool_names(req.tools());
        if !names.is_empty() && !body.tool_policies.is_empty() {
            return fallback("tool_policies");
        }
        let effective_tools = req.get("tools").clone();
        let stream = req.flag("stream");
        let mut buffer_reasons: Vec<&str> = Vec::new();
        let response_rules = body
            .guardrails
            .rules
            .iter()
            .any(|r| RESPONSE_MODES.contains(&r.mode.as_str()));
        if stream && guardrails_enabled && response_rules {
            buffer_reasons.push("post-call guardrails are active");
        }
        let upstream_stream = stream && buffer_reasons.is_empty();
        if !buffer_reasons.is_empty() {
            trace.guardrail.insert("stream".into(), json!("buffered"));
        }

        let seed_routes = self.select_routes(&model, &request_tags, region);
        if seed_routes
            .first()
            .map(|r| r.pii_redaction_enabled)
            .unwrap_or(false)
        {
            messages = self.redact(&messages)?;
        }
        let cache_params = req.cache_params();
        let rpm_subject = match end_user_id.as_deref().filter(|e| !e.is_empty()) {
            Some(eu) => format!("user:{}", eu),
            None => format!("key:{}", api_key_id),
        };
        let cache_key = sha256_hex(&pyfmt::json_dumps(
            &json!({"model": model, "messages": messages, "params": cache_params}),
            true,
        ));
        let p_hash = sha256_hex(&pyfmt::json_dumps(
            &Value::Object(cache_params.clone()),
            true,
        ));
        let semantic_scope = format!(
            "key:{}|user:{}|params:{}",
            api_key_id,
            end_user_id.as_deref().unwrap_or(""),
            &p_hash[..16]
        );

        let cache = req.flag("cache");
        if cache && !stream && body.cache_profile.allows(&model) {
            // Exact cache (Wave 5.5): read the Redis mirror of the entry Python stored
            // (`services/gateway.mirror_cache_entry`); a missing mirror entry is a miss.
            let raw = self
                .io
                .get(&xcache_key(&snap.workspace_id, &cache_key))
                .await?;
            let entry = raw
                .and_then(|r| serde_json::from_str::<Value>(&r).ok())
                .filter(|e| e.get("response").map(Value::is_object).unwrap_or(false));
            if let Some(entry) = entry {
                let cached_model = entry.get("model").and_then(Value::as_str).unwrap_or("");
                // Cache hits still count against the per-user RPM of the alias's first
                // route (`_cache_hit_rate_limit`, G-05).
                if let Some(route) = seed_routes.first() {
                    if let Some(limit) = route.per_user_rpm_limit.filter(|l| *l != 0) {
                        let rkey = format!(
                            "rl:gateway:rpm:{}:{}:{}",
                            snap.workspace_id, route.route_id, rpm_subject
                        );
                        let peek = self.io.peek_rpm(&rkey, self.now_ms, limit).await?;
                        self.plan.ops.push(Op::Rpm {
                            key: rkey,
                            now_ms: self.now_ms,
                            limit,
                            member: format!("{}:{}", self.now_ms, short_nonce()),
                            expect_allowed: peek.allowed,
                            consume: true,
                        });
                        if !peek.allowed {
                            let retry = retry_after(peek.retry_ms);
                            return deny(
                                429,
                                "Per-user rate limit exceeded for this route",
                                &[("Retry-After", retry.as_str())],
                            );
                        }
                    }
                }
                // The route whose price the hit saved (`_cache_savings_route`).
                let savings_route = seed_routes
                    .iter()
                    .find(|r| r.target_model == cached_model || r.alias == cached_model)
                    .or(seed_routes.first());
                trace.cache.insert("exact".into(), json!("hit"));
                trace.route = json!({"alias": model, "reason": "cache_hit"})
                    .as_object()
                    .cloned()
                    .unwrap_or_default();
                trace.budget = json!({"status": "skipped"})
                    .as_object()
                    .cloned()
                    .unwrap_or_default();
                let decision = trace.as_dict(&request_id, &model);
                let header = trace.header();
                self.record.cache = Some(json!({
                    "exact": "hit",
                    "hit": {
                        "entry_id": entry.get("id"),
                        "model": cached_model,
                        "model_requested": model,
                        "prompt_tokens": entry.get("prompt_tokens"),
                        "completion_tokens": entry.get("completion_tokens"),
                        "provider": savings_route.map(|r| r.provider.clone()),
                        "target_model": savings_route.map(|r| r.target_model.clone()),
                        "request_id": request_id,
                        "workflow": workflow,
                        "decision": decision,
                    },
                }));
                return Ok(json!({
                    "api_key_id": api_key_id,
                    "workspace_id": snap.workspace_id,
                    "tenant_id": body.workspace.tenant_id,
                    "auth_mode": "api_key",
                    "model_requested": model,
                    "route_alias": model,
                    "preferred_region": preferred_region,
                    "request_tags": request_tags,
                    "missing_metadata": missing_metadata,
                    "cache_hit_kind": "exact",
                    "cached_response": entry.get("response"),
                    "cache_key": cache_key,
                    "prepared_messages": messages,
                    "effective_tools": effective_tools,
                    "effective_reasoning_effort": req.get("reasoning_effort"),
                    "decision_reason": "cache_hit",
                    "execution_steps": [],
                    "request_id": request_id,
                    "decision": decision,
                    "decision_header": header,
                    // The rest at GatewayRuntimePreflightResponse's defaults, as Python's
                    // hit answer leaves them (shadow parity compares every field).
                    "semantic_scope": null,
                    "compiler_enabled": false,
                    "compiler_config": null,
                    "semantic_cache_enabled": false,
                    "guardrails_enabled": true,
                    "ir_decision": null,
                    "buffer_stream": false,
                    "buffer_stream_reason": null,
                    "spend_plan": null,
                    "post_call_checks": true,
                    "tool_call_rules": true,
                }));
            }
            trace.cache.insert("exact".into(), json!("miss"));
            self.record.cache = Some(json!({"exact": "miss"}));
        } else {
            trace.cache.insert("exact".into(), json!("off"));
        }
        if req.flag("semantic_cache") {
            return fallback("semantic_cache");
        }
        let mut semantic_enabled = false;
        if !stream {
            semantic_enabled = seed_routes
                .first()
                .map(|r| r.semantic_cache_enabled)
                .unwrap_or(false);
        }
        if !cache {
            semantic_enabled = false;
        }
        if semantic_enabled {
            return fallback("semantic_cache");
        }
        trace.cache.insert("semantic".into(), json!("off"));

        // Sidecars (context compiler / Headroom, intelligent routing).
        if req.flag("context_compiler")
            || seed_routes
                .first()
                .map(|r| r.context_compiler_enabled)
                .unwrap_or(false)
            || input
                .headroom_header
                .as_deref()
                .map(|h| !pyfmt::strip(h).is_empty())
                .unwrap_or(false)
        {
            return fallback("context_compiler");
        }
        if req.flag("intelligent_routing")
            || seed_routes
                .first()
                .map(|r| r.intelligent_routing_enabled)
                .unwrap_or(false)
        {
            return fallback("intelligent_routing");
        }

        // Request budgets.
        let mut route_alias = model.clone();
        let alias_before_budget = route_alias.clone();
        let mut budget_note: Option<String> = None;
        let check = self
            .request_budgets(
                key,
                end_user_id.as_deref(),
                workflow.as_deref(),
                principal.as_deref(),
            )
            .await?;
        if !(check.allowed && !check.throttled) {
            if check.action.as_deref() == Some("block") {
                let tier = check.reason.clone().unwrap_or_default();
                if tier.starts_with("budget_tier:") {
                    return deny(
                        429,
                        format!("Key budget tier spend cap reached ({})", tier),
                        &[
                            ("X-Cost-Cap-Reason", "budget_tier_exceeded"),
                            ("X-RunLedger-Spend-Control", "key_tier"),
                        ],
                    );
                }
                return Err(budget_refusal(
                    check.budget_id.as_deref(),
                    "Budget limit reached",
                ));
            }
            if matches!(
                check.action.as_deref(),
                Some("downgrade") | Some("fallback")
            ) {
                let target = check.downgrade_model.clone();
                let alias = match target.as_deref().filter(|t| !t.is_empty()) {
                    Some(t) => self.route_alias_for_model(t, &request_tags, region),
                    None => None,
                };
                let Some(alias) = alias else {
                    return Err(budget_refusal(
                        check.budget_id.as_deref(),
                        &format!(
                            "Budget limit reached and no active route serves the downgrade model '{}'",
                            target.unwrap_or_else(|| "None".to_string())
                        ),
                    ));
                };
                route_alias = alias;
                budget_note = Some(format!(
                    "budget_{}:{}",
                    check.action.as_deref().unwrap_or(""),
                    check.budget_id.as_deref().unwrap_or("None")
                ));
            } else if check.throttled && check.budget_id.is_some() {
                let id = check.budget_id.clone().unwrap_or_default();
                let rpm = body.deployment.budget_throttle_rpm.unwrap_or(5);
                let key_name = format!("rl:budget:{}:throttle:{}", id, now.timestamp() / 60);
                let current: i64 = self
                    .io
                    .get(&key_name)
                    .await?
                    .and_then(|v| v.trim().parse().ok())
                    .unwrap_or(0);
                let over = current + 1 > rpm;
                self.plan.ops.push(Op::Throttle {
                    key: key_name,
                    limit: rpm,
                    over,
                });
                if over {
                    let mut refusal =
                        budget_refusal_parts(Some(&id), "Budget limit reached: request throttled");
                    refusal.2.push(("Retry-After".into(), "60".into()));
                    return Err(Stop::Deny(refusal.0, refusal.1, refusal.2));
                }
                budget_note = Some(format!("budget_throttle:{}", id));
            }
        }

        // Agent policy.
        if let Some(note) = self.agent_policy(&metadata, &model)? {
            budget_note = Some(match budget_note {
                Some(b) => format!("{}|{}", b, note),
                None => note,
            });
        }

        let Some((primary_route, primary_reason)) =
            self.choose_route(&route_alias, &request_tags, region)?
        else {
            return deny(
                502,
                format!(
                    "No active gateway routes configured for alias '{}'",
                    route_alias
                ),
                &[],
            );
        };
        let mut decision_reason = primary_reason;
        trace.budget = json!({"status": "ok"})
            .as_object()
            .cloned()
            .unwrap_or_default();
        if let Some(note) = &budget_note {
            decision_reason = format!("{}|{}", decision_reason, note);
            let (action, budget_id) = match note.split_once(':') {
                Some((a, b)) => (a.to_string(), b.to_string()),
                None => (note.clone(), String::new()),
            };
            let status = action
                .strip_prefix("budget_")
                .unwrap_or(&action)
                .to_string();
            let mut b = Map::new();
            b.insert("status".into(), json!(status));
            b.insert(
                "budget_id".into(),
                if budget_id.is_empty() {
                    Value::Null
                } else {
                    json!(budget_id)
                },
            );
            b.insert(
                "rerouted_from".into(),
                if route_alias != alias_before_budget {
                    json!(alias_before_budget)
                } else {
                    Value::Null
                },
            );
            trace.budget = b;
        }
        if !missing_metadata.is_empty() {
            decision_reason = format!(
                "{}|metadata_warn:{}",
                decision_reason,
                missing_metadata.join(",")
            );
        }

        // The fallback queue.
        struct QueueItem {
            alias: String,
            rule: Option<Map<String, Value>>,
            trigger: &'static str,
        }
        let mut queue = vec![QueueItem {
            alias: route_alias.clone(),
            rule: None,
            trigger: "primary",
        }];
        let mut visited: HashSet<String> = HashSet::from([route_alias.clone()]);
        let fallback_cfg = &primary_route.fallback_config;
        let fallback_rules: Vec<Map<String, Value>> = match fallback_cfg.get("fallbacks") {
            None => Vec::new(),
            Some(Value::Array(items)) => items
                .iter()
                .filter_map(|r| r.as_object())
                .filter(|r| {
                    r.get("alias")
                        .and_then(Value::as_str)
                        .map(|a| !a.is_empty())
                        .unwrap_or(false)
                })
                .cloned()
                .collect(),
            Some(Value::Object(_)) | Some(Value::String(_)) => Vec::new(),
            Some(_) => return fallback("route_config"),
        };
        let configured: Vec<String> = match fallback_cfg.get("aliases") {
            None => Vec::new(),
            Some(Value::Array(items)) => items
                .iter()
                .filter_map(|a| a.as_str().map(str::to_string))
                .collect(),
            Some(Value::Object(o)) => o.keys().cloned().collect(),
            Some(Value::String(s)) => s.chars().map(|c| c.to_string()).collect(),
            Some(_) => return fallback("route_config"),
        };
        for alias in configured {
            if !alias.is_empty() && !visited.contains(&alias) {
                visited.insert(alias.clone());
                queue.push(QueueItem {
                    alias,
                    rule: None,
                    trigger: "configured",
                });
            }
        }
        if let Some(Value::Array(items)) = Some(req.get("fallback_aliases")) {
            for a in items {
                if let Some(alias) = a.as_str() {
                    if !alias.is_empty() && !visited.contains(alias) {
                        visited.insert(alias.to_string());
                        queue.push(QueueItem {
                            alias: alias.to_string(),
                            rule: None,
                            trigger: "request",
                        });
                    }
                }
            }
        }

        let mut steps: Vec<Value> = Vec::new();
        let mut provider_budget_blocked = false;
        let mut limit_refusal: Option<Refusal> = None;
        let all_budgets: Vec<&Budget> = body.budgets.iter().collect();
        let route_budgets: Vec<&Budget> = all_budgets
            .iter()
            .copied()
            .filter(|b| b.scope_type == "provider_profile" || b.scope_type == "model")
            .collect();
        let base_dump = req.dump();

        let mut index = 0;
        while index < queue.len() {
            let alias_to_try = queue[index].alias.clone();
            let rule = queue[index].rule.clone();
            let trigger = queue[index].trigger;
            index += 1;
            let step_messages = apply_prompt_overrides(&messages, rule.as_ref());
            let override_value = |base: &Value, key: &str| -> Value {
                match rule.as_ref().and_then(|r| r.get(key)) {
                    Some(v) => v.clone(),
                    None => base.clone(),
                }
            };
            let mut timeout_override: Option<i64> = if upstream_stream {
                input.stream_timeout_ms
            } else {
                input
                    .completion_timeout_ms
                    .filter(|v| *v != 0)
                    .or(input.timeout_ms)
            };
            if let Some(r) = rule.as_ref() {
                if let Some(v) = r.get("completion_timeout_ms").filter(|v| !v.is_null()) {
                    if !upstream_stream {
                        timeout_override =
                            Some(py_int(v).ok_or(Stop::Fallback("route_config".into()))?);
                    }
                }
            }
            let Some((selected, selected_reason)) =
                self.choose_route(&alias_to_try, &request_tags, region)?
            else {
                continue;
            };
            let routes_for_alias = self.select_routes(&alias_to_try, &request_tags, region);
            if routes_for_alias.is_empty() {
                continue;
            }
            let mut ordered: Vec<&Route> = vec![selected];
            ordered.extend(
                routes_for_alias
                    .iter()
                    .copied()
                    .filter(|r| r.route_id != selected.route_id),
            );
            if trigger == "primary" {
                for fr in &fallback_rules {
                    let fa = fr
                        .get("alias")
                        .and_then(Value::as_str)
                        .unwrap_or("")
                        .to_string();
                    if !visited.contains(&fa) {
                        visited.insert(fa.clone());
                        queue.push(QueueItem {
                            alias: fa,
                            rule: Some(fr.clone()),
                            trigger: "policy",
                        });
                    }
                }
            }
            for route in ordered {
                let health = self.route_health(route).await?;
                if health.cooldown_ms > self.now_ms {
                    continue;
                }
                // Cost cap, provider budgets, per-user RPM: a 429 skips the route.
                let refused = match self.cost_cap(route).await? {
                    Some(r) => Some(r),
                    None => {
                        let matched = {
                            let model_budgets: Vec<&Budget> = route_budgets
                                .iter()
                                .copied()
                                .filter(|b| b.scope_type == "model")
                                .collect();
                            let mut m = Self::matching_budgets(
                                &model_budgets,
                                None,
                                None,
                                Some(&api_key_id),
                                &[],
                                None,
                                Some(&route.target_model),
                            );
                            if route_budgets
                                .iter()
                                .any(|b| b.scope_type == "provider_profile")
                            {
                                if let Some(profile) = route.provider_profile_id.as_deref() {
                                    m.extend(route_budgets.iter().copied().filter(|b| {
                                        b.scope_type == "provider_profile"
                                            && b.scope_id.as_deref() == Some(profile)
                                    }));
                                }
                            }
                            m
                        };
                        let result = if route_budgets.is_empty() {
                            BudgetCheck::ok()
                        } else {
                            self.evaluate_budgets(&matched).await?
                        };
                        if !result.allowed {
                            provider_budget_blocked = true;
                            continue;
                        }
                        match route.per_user_rpm_limit.filter(|l| *l != 0) {
                            Some(limit) => {
                                let rkey = format!(
                                    "rl:gateway:rpm:{}:{}:{}",
                                    snap.workspace_id, route.route_id, rpm_subject
                                );
                                let peek: WindowPeek =
                                    self.io.peek_rpm(&rkey, self.now_ms, limit).await?;
                                let consume = steps.is_empty();
                                self.plan.ops.push(Op::Rpm {
                                    key: rkey,
                                    now_ms: self.now_ms,
                                    limit,
                                    member: format!("{}:{}", self.now_ms, short_nonce()),
                                    expect_allowed: peek.allowed,
                                    consume,
                                });
                                if peek.allowed {
                                    None
                                } else {
                                    Some(Refusal {
                                        status: 429,
                                        detail: "Per-user rate limit exceeded for this route"
                                            .into(),
                                        headers: vec![(
                                            "Retry-After".into(),
                                            retry_after(peek.retry_ms),
                                        )],
                                    })
                                }
                            }
                            None => None,
                        }
                    }
                };
                if let Some(r) = refused {
                    if r.status == 429 {
                        let why = r
                            .header("X-Cost-Cap-Reason")
                            .map(str::to_string)
                            .unwrap_or_else(|| pyfmt::truncate(&r.detail, 80));
                        trace.skipped.push(
                            json!({"route_id": route.route_id, "alias": alias_to_try, "why": why}),
                        );
                        limit_refusal = Some(r);
                    }
                    continue;
                }

                let step_forward = if route.pii_redaction_enabled {
                    self.redact(&step_messages)?
                } else {
                    step_messages.clone()
                };
                let mut request_body = base_dump.clone();
                request_body.insert("model".into(), json!(route.target_model));
                request_body.insert("messages".into(), json!(step_forward));
                request_body.insert("tools".into(), override_value(&effective_tools, "tools"));
                request_body.insert(
                    "reasoning_effort".into(),
                    override_value(req.get("reasoning_effort"), "reasoning_effort"),
                );
                for field in [
                    "temperature",
                    "max_tokens",
                    "top_p",
                    "frequency_penalty",
                    "presence_penalty",
                    "seed",
                    "stop",
                    "response_format",
                    "tool_choice",
                ] {
                    request_body.insert(field.into(), override_value(req.get(field), field));
                }
                request_body.insert("stream".into(), json!(upstream_stream));
                let provider = route.provider.to_lowercase();
                if upstream_stream && STREAM_USAGE_PROVIDERS.contains(&provider.as_str()) {
                    request_body.insert("stream_options".into(), json!({"include_usage": true}));
                }

                let target = route.provider_target.clone().unwrap_or_default();
                // SSRF guard: raised out of the preflight (502), as Python does.
                self.egress_check(route, &target)?;
                let (execution_mode, request_url, request_headers) = match target.mode.as_str() {
                    "direct_http" => {
                        let mut headers = Map::new();
                        let key_value = target
                            .key_env_var
                            .as_deref()
                            .and_then(|name| (env.secret)(name))
                            .filter(|v| !v.is_empty())
                            .unwrap_or_else(|| "none".to_string());
                        if target.auth.as_deref() == Some("azure") {
                            headers.insert("api-key".into(), json!(key_value));
                            headers.insert("Content-Type".into(), json!("application/json"));
                        } else {
                            headers.insert("Content-Type".into(), json!("application/json"));
                            if key_value != "none" {
                                headers.insert(
                                    "Authorization".into(),
                                    json!(format!("Bearer {}", key_value)),
                                );
                            }
                        }
                        ("direct_http", json!(target.url), Value::Object(headers))
                    }
                    "python_adapter" => ("python_adapter", Value::Null, json!({})),
                    _ => return fallback("provider_adapter"),
                };
                let Some(retry_count) = route.retry_count else {
                    return fallback("route_config");
                };
                let required_error_triggers: Vec<Value> =
                    if ["policy", "timeout", "content_policy", "context_window"].contains(&trigger)
                    {
                        let items: Vec<Value> = match rule.as_ref().and_then(|r| r.get("on")) {
                            None => Vec::new(),
                            Some(Value::Array(a)) => a.clone(),
                            Some(Value::String(s)) => {
                                s.chars().map(|c| json!(c.to_string())).collect()
                            }
                            Some(Value::Object(o)) => o.keys().map(|k| json!(k)).collect(),
                            Some(_) => return fallback("route_config"),
                        };
                        items
                            .iter()
                            .map(|i| pyfmt::strip(&pyfmt::py_str(i)).to_string())
                            .filter(|s| !s.is_empty())
                            .map(Value::String)
                            .collect()
                    } else {
                        Vec::new()
                    };
                let deployment_status = if health.cooldown_ms > self.now_ms {
                    "degraded"
                } else if health.failures >= 3 {
                    "down"
                } else if health.failures > 0 {
                    "degraded"
                } else if health.checked {
                    "healthy"
                } else {
                    "unknown"
                };
                let timeout = timeout_override.filter(|v| *v != 0).or(route.timeout_ms);
                steps.push(json!({
                    "route_id": route.route_id,
                    "alias": alias_to_try,
                    "provider": route.provider,
                    "target_model": route.target_model,
                    "execution_mode": execution_mode,
                    "base_url": route.base_url,
                    "api_key_env_var": route.api_key_env_var,
                    "priority": route.priority,
                    "timeout_ms": timeout,
                    "retry_count": retry_count,
                    "region": route.region,
                    "deployment_status": deployment_status,
                    "trigger": trigger,
                    "required_error_triggers": required_error_triggers,
                    "decision_reason": if trigger == "primary" { decision_reason.clone() } else { format!("{}:{}", trigger, selected_reason) },
                    "request_method": "POST",
                    "request_url": request_url,
                    "request_headers": request_headers,
                    "request_body": Value::Object(request_body),
                    "mirror_sample_pct": mirror_sample_pct(&route.mirror_config),
                }));
                trace.candidates.push(json!({
                    "route_id": route.route_id,
                    "alias": alias_to_try,
                    "provider": route.provider,
                    "target_model": route.target_model,
                    "trigger": trigger,
                    "region": route.region,
                }));
            }
        }

        if steps.is_empty() {
            if let Some(r) = limit_refusal {
                return Err(Stop::Deny(r.status, r.detail, r.headers));
            }
            if provider_budget_blocked {
                return Err(budget_refusal(
                    None,
                    "Provider budget limit reached for every route serving this request",
                ));
            }
            return deny(
                502,
                format!(
                    "No runnable gateway routes remained for alias '{}'",
                    route_alias
                ),
                &[],
            );
        }

        trace.route = json!({
            "alias": route_alias,
            "requested": model,
            "reason": decision_reason,
            "primary_route_id": primary_route.route_id,
        })
        .as_object()
        .cloned()
        .unwrap_or_default();

        let spend_plan = self.spend_plan(
            &steps,
            &api_key_id,
            end_user_id.as_deref(),
            workflow.as_deref(),
            principal.as_deref(),
        );
        let post_call_checks = guardrails_enabled && response_rules;
        let tool_call_rules = !body.tool_policies.is_empty();
        let decision = trace.as_dict(&request_id, &model);
        let header = trace.header();
        Ok(json!({
            "api_key_id": api_key_id,
            "workspace_id": snap.workspace_id,
            "tenant_id": body.workspace.tenant_id,
            "auth_mode": "api_key",
            "model_requested": model,
            "route_alias": route_alias,
            "preferred_region": preferred_region,
            "request_tags": request_tags,
            "missing_metadata": missing_metadata,
            "cache_hit_kind": null,
            "cached_response": null,
            "cache_key": cache_key,
            "semantic_scope": semantic_scope,
            "prepared_messages": messages,
            "effective_tools": effective_tools,
            "effective_reasoning_effort": req.get("reasoning_effort"),
            "compiler_enabled": false,
            "compiler_config": null,
            "semantic_cache_enabled": semantic_enabled,
            "guardrails_enabled": guardrails_enabled,
            "ir_decision": null,
            "decision_reason": decision_reason,
            "execution_steps": steps,
            "request_id": request_id,
            "decision": decision,
            "decision_header": header,
            "buffer_stream": !buffer_reasons.is_empty(),
            "buffer_stream_reason": if buffer_reasons.is_empty() { Value::Null } else { json!(buffer_reasons.join("; ")) },
            "spend_plan": spend_plan,
            "post_call_checks": post_call_checks,
            "tool_call_rules": tool_call_rules,
        }))
    }

    // ── Steps of the preflight ───────────────────────────────────────────────

    /// `services/security.evaluate_ip_acl`.
    fn ip_acl(
        &self,
        key: &ApiKeyRule,
        principal: Option<&str>,
        client_ip: Option<&str>,
    ) -> Step<()> {
        let body = &self.snap.body;
        let rules: Vec<_> = body
            .ip_acl
            .iter()
            .filter(|r| {
                r.api_key_id
                    .as_deref()
                    .map(|k| k == key.api_key_id)
                    .unwrap_or(true)
            })
            .collect();
        let member_of: HashSet<&str> = match principal {
            Some(user) => body
                .access_groups
                .iter()
                .filter(|g| g.member_user_ids.iter().any(|m| m == user))
                .map(|g| g.access_group_id.as_str())
                .collect(),
            None => HashSet::new(),
        };
        let applicable: Vec<_> = rules
            .into_iter()
            .filter(|r| match r.access_group_id.as_deref() {
                None => true,
                Some(g) => member_of.contains(g),
            })
            .collect();
        if applicable.is_empty() {
            return Ok(());
        }
        let Some(ip_text) = client_ip.filter(|c| !c.is_empty()) else {
            return deny(403, "Client IP required when ACL is active", &[]);
        };
        let Some(ip) = net::parse_ip(pyfmt::strip(ip_text)) else {
            return deny(403, "Client IP is not a valid address", &[]);
        };
        for rule in &applicable {
            let Some(network) = Net::parse(&rule.cidr) else {
                continue;
            };
            if network.contains(&ip) {
                if rule.action == "allow" {
                    return Ok(());
                }
                return deny(403, "Client IP is denied by policy", &[]);
            }
        }
        if applicable.iter().any(|r| r.action == "allow") {
            return deny(403, "Client IP is not on the allow list", &[]);
        }
        Ok(())
    }

    /// `gateway_controls.enforce_runaway_hold` from the holds cache.
    async fn runaway_hold(&mut self, meta: &Map<String, Value>) -> Step<()> {
        let first = |keys: &[&str]| -> Option<String> {
            for k in keys {
                let text = match meta.get(*k) {
                    Some(Value::String(s)) => s.clone(),
                    Some(v @ Value::Number(n)) if n.is_i64() || n.is_u64() => pyfmt::py_str(v),
                    Some(v @ Value::Bool(_)) => pyfmt::py_str(v),
                    _ => continue,
                };
                let stripped = pyfmt::strip(&text);
                if !stripped.is_empty() {
                    return Some(stripped.to_string());
                }
            }
            None
        };
        let run_id = first(&["runledger.run_id", "run_id"]);
        let session_id = first(&["runledger.session_id", "session_id", "session"]);
        if run_id.is_none() && session_id.is_none() {
            return Ok(());
        }
        let cached = self
            .io
            .get(&format!(
                "rl:workspace:{}:runaway_holds",
                self.snap.workspace_id
            ))
            .await?;
        let Some(cached) = cached else {
            return fallback("runaway_hold_lookup");
        };
        let Ok(held) = serde_json::from_str::<Vec<String>>(&cached) else {
            return fallback("runaway_hold_lookup");
        };
        for subject in [
            run_id.map(|r| format!("run:{}", r)),
            session_id.map(|s| format!("session:{}", s)),
        ]
        .into_iter()
        .flatten()
        {
            if held.contains(&subject) {
                return deny(
                    429,
                    format!("Runaway protection: {} is on hold", subject),
                    &[
                        ("X-Cost-Cap-Reason", "runaway_hold"),
                        ("Retry-After", "300"),
                    ],
                );
            }
        }
        Ok(())
    }

    /// `budget_tier_enforcement.enforce_key_tier`.
    async fn key_tier_limits(
        &mut self,
        key: &ApiKeyRule,
        model: &str,
        messages: &[Map<String, Value>],
        max_tokens: Option<i64>,
        request_id: &str,
    ) -> Step<()> {
        let Some(tier) = self.key_tier(key) else {
            return Ok(());
        };
        if !tier.allowed_models.is_empty() && !tier.allowed_models.iter().any(|m| m == model) {
            return deny(
                403,
                format!(
                    "Model '{}' is not allowed by budget tier '{}'",
                    model, tier.name
                ),
                &[("X-RunLedger-Limit-Reason", "model_not_allowed")],
            );
        }
        if let Some(limit) = tier.rpm_limit.filter(|l| *l != 0) {
            let wkey = format!("rl:tier:rpm:{}", key.api_key_id);
            let peek = self.io.peek_weighted(&wkey, self.now_ms, limit, 1).await?;
            self.plan.ops.push(Op::Weighted {
                key: wkey,
                now_ms: self.now_ms,
                limit,
                weight: 1,
                member: format!("{}:1:{}", self.now_ms, short_nonce()),
                take: peek.allowed,
            });
            if !peek.allowed {
                return deny(
                    429,
                    format!("Budget tier '{}' allows {} requests/min", tier.name, limit),
                    &[
                        ("Retry-After", retry_after(peek.retry_ms).as_str()),
                        ("X-RunLedger-Limit-Reason", "tier_rpm"),
                    ],
                );
            }
        }
        if let Some(limit) = tier.tpm_limit.filter(|l| *l != 0) {
            let tokens = estimate_tokens(messages, max_tokens);
            let wkey = format!("rl:tier:tpm:{}", key.api_key_id);
            let peek = self
                .io
                .peek_weighted(&wkey, self.now_ms, limit, tokens)
                .await?;
            self.plan.ops.push(Op::Weighted {
                key: wkey.clone(),
                now_ms: self.now_ms,
                limit,
                weight: tokens,
                member: format!("{}:{}:{}", self.now_ms, tokens, short_nonce()),
                take: peek.allowed,
            });
            if !peek.allowed {
                return deny(
                    429,
                    format!("Budget tier '{}' allows {} tokens/min", tier.name, limit),
                    &[
                        ("Retry-After", retry_after(peek.retry_ms).as_str()),
                        ("X-RunLedger-Limit-Reason", "tier_tpm"),
                    ],
                );
            }
            self.plan.ops.push(Op::Set {
                key: format!("rl:tier:tpm_res:{}", request_id),
                value: pyfmt::json_dumps(
                    &json!({"key": wkey, "ts": self.now_ms, "est": tokens}),
                    false,
                ),
                px: WINDOW_MS,
            });
        }
        Ok(())
    }

    /// `guardrails.evaluate_guardrails` for the pre-call builtin filters. Returns
    /// (decision, rules checked, block reason).
    #[allow(clippy::too_many_arguments)]
    async fn guardrails(
        &mut self,
        req: &Request,
        key: &ApiKeyRule,
        messages: &[Map<String, Value>],
        model: &str,
        principal: Option<&str>,
        end_user_id: Option<&str>,
        api_key_id: &str,
        workflow: Option<&str>,
        request_id: &str,
    ) -> Step<(String, usize, Option<String>)> {
        let body = &self.snap.body;
        let ids_value = match req.get("guardrails") {
            Value::Array(a) if !a.is_empty() => Some(Value::Array(a.clone())),
            _ => key
                .guardrail_config
                .get("guardrail_ids")
                .filter(|v| truthy(v))
                .cloned(),
        };
        let ids: Option<HashSet<String>> = match ids_value {
            None => None,
            Some(Value::Array(items)) => {
                let mut set = HashSet::new();
                for item in items {
                    let Some(s) = item.as_str() else {
                        return fallback("request_validation");
                    };
                    let Some(id) = norm_uuid(s) else {
                        return fallback("request_validation");
                    };
                    set.insert(id);
                }
                Some(set)
            }
            Some(_) => return fallback("request_validation"),
        };
        let mut rules: Vec<(usize, &GuardrailRule)> = body
            .guardrails
            .rules
            .iter()
            .enumerate()
            .filter(|(_, r)| r.mode == "pre_call" || r.mode == "both")
            .filter(|(_, r)| match &ids {
                Some(set) if !set.is_empty() => set.contains(&r.guardrail_id),
                _ => true,
            })
            .collect();
        if let Some(user) = principal {
            let mut names: Vec<String> = Vec::new();
            for g in &body.access_groups {
                if !g.is_active || !g.member_user_ids.iter().any(|m| m == user) {
                    continue;
                }
                if let Some(p) = g.guardrail_profile.as_deref().filter(|p| !p.is_empty()) {
                    if let Some(rest) = p.strip_prefix("rule:") {
                        names.push(pyfmt::strip(rest).to_string());
                    }
                }
            }
            if !names.is_empty() {
                let known: HashSet<&str> =
                    rules.iter().map(|(_, r)| r.guardrail_id.as_str()).collect();
                let extra: Vec<(usize, &GuardrailRule)> = body
                    .guardrails
                    .rules
                    .iter()
                    .enumerate()
                    .filter(|(_, r)| {
                        (r.mode == "pre_call" || r.mode == "both") && names.contains(&r.name)
                    })
                    .filter(|(_, r)| !known.contains(r.guardrail_id.as_str()))
                    .collect();
                rules.extend(extra);
                rules.sort_by_key(|(_, r)| r.priority);
            }
        }
        let texts: Vec<String> = messages
            .iter()
            .filter_map(|m| m.get("content").and_then(Value::as_str))
            .filter(|s| !s.is_empty())
            .map(str::to_string)
            .collect();
        let mut decision = "allow".to_string();
        let mut checked = 0usize;
        let mut blocked: Option<String> = None;
        for (index, rule) in rules {
            let mut eval_texts = texts.clone();
            if rule.skip_system_messages && !messages.is_empty() {
                let mut picked = Vec::new();
                for m in messages {
                    if m.get("role").and_then(Value::as_str) == Some("system") {
                        continue;
                    }
                    match m.get("content") {
                        Some(Value::String(s)) if !s.is_empty() => picked.push(s.clone()),
                        Some(v) if truthy(v) => return fallback("guardrail_input"),
                        _ => {}
                    }
                }
                if !picked.is_empty() {
                    eval_texts = picked;
                }
            }
            let (result, reason): (&str, Option<String>) = if rule.rule_type == "builtin_filter" {
                self.builtin_filter(index, rule, &eval_texts)?
            } else if !rule.evaluable {
                return fallback("custom_guardrail_logic");
            } else {
                ("allow", None)
            };
            checked += 1;
            self.record.guardrail_events.push(json!({
                "guardrail_rule_id": rule.guardrail_id,
                "guardrail_name": rule.name,
                "mode": "pre_call",
                "decision": result,
                "reason": reason,
                "model": model,
                "user_id": principal,
                "end_user_id": end_user_id,
                "gateway_request_id": request_id,
                "api_key_id": api_key_id,
                "workflow": workflow,
            }));
            if result == "block" {
                decision = "block".into();
                blocked = Some(reason.unwrap_or_else(|| "Blocked by guardrail".into()));
                break;
            }
        }
        Ok((decision, checked, blocked))
    }

    /// `guardrails.evaluate_builtin_filter`.
    fn builtin_filter(
        &self,
        index: usize,
        rule: &GuardrailRule,
        texts: &[String],
    ) -> Step<(&'static str, Option<String>)> {
        if rule.severity == "off" {
            return Ok(("allow", None));
        }
        let Some(filter) = rule.builtin_filter.as_ref().filter(|f| f.known) else {
            return Ok(("allow", None));
        };
        let Some(threshold) = rule.threshold else {
            return Ok(("allow", None));
        };
        let joined = texts.join(" ");
        let lowered = joined.to_lowercase();
        let mut hits = 0i64;
        let mut reasons: Vec<String> = Vec::new();
        for kw in &filter.keywords {
            if lowered.contains(&kw.to_lowercase()) {
                hits += 1;
                reasons.push(format!("keyword: {}", kw));
            }
        }
        let compiled = self.snap.compiled.guardrail_patterns.get(index);
        for (i, _) in filter.patterns.iter().enumerate() {
            let Some(Some(re)) = compiled.and_then(|c| c.get(i)) else {
                return fallback("guardrail_pattern");
            };
            match re.is_match(&joined) {
                Ok(true) => {
                    hits += 1;
                    reasons.push("pattern match".into());
                }
                Ok(false) => {}
                Err(_) => return fallback("guardrail_pattern"),
            }
        }
        if hits >= threshold {
            let shown: Vec<&String> = reasons.iter().take(3).collect();
            let joined_reasons = shown
                .iter()
                .map(|s| s.as_str())
                .collect::<Vec<_>>()
                .join("; ");
            return Ok((
                "block",
                Some(format!("{}: {}", filter.display_name, joined_reasons)),
            ));
        }
        Ok(("allow", None))
    }

    fn redact_text(&self, text: &str) -> Step<String> {
        let mut out = text.to_string();
        for (re, replacement) in &self.snap.compiled.pii {
            let Some(re) = re else {
                return fallback("pii_pattern");
            };
            let mut result = String::with_capacity(out.len());
            let mut last = 0;
            for m in re.find_iter(&out) {
                let Ok(m) = m else {
                    return fallback("pii_pattern");
                };
                result.push_str(&out[last..m.start()]);
                result.push_str(replacement);
                last = m.end();
            }
            result.push_str(&out[last..]);
            out = result;
        }
        Ok(out)
    }

    /// `gateway_redact.redact_messages`.
    fn redact(&self, messages: &[Map<String, Value>]) -> Step<Vec<Map<String, Value>>> {
        let mut out = Vec::with_capacity(messages.len());
        for m in messages {
            let mut msg = m.clone();
            if let Some(content) = msg.get("content").cloned() {
                let new = match content {
                    Value::String(s) => Value::String(self.redact_text(&s)?),
                    Value::Array(parts) => {
                        let mut redacted = Vec::with_capacity(parts.len());
                        for part in parts {
                            match part {
                                Value::Object(mut p) => {
                                    if let Some(Value::String(t)) = p.get("text").cloned() {
                                        p.insert(
                                            "text".into(),
                                            Value::String(self.redact_text(&t)?),
                                        );
                                    }
                                    redacted.push(Value::Object(p));
                                }
                                other => redacted.push(other),
                            }
                        }
                        Value::Array(redacted)
                    }
                    other => other,
                };
                msg.insert("content".into(), new);
            }
            out.push(msg);
        }
        Ok(out)
    }

    /// `budgets.check_request_budgets` (request-scope budgets, then the key tier cap).
    async fn request_budgets(
        &mut self,
        key: &ApiKeyRule,
        end_user_id: Option<&str>,
        feature_tag: Option<&str>,
        principal: Option<&str>,
    ) -> Step<BudgetCheck> {
        let body = &self.snap.body;
        let request_budgets: Vec<&Budget> = body
            .budgets
            .iter()
            .filter(|b| b.scope_type != "provider_profile" && b.scope_type != "model")
            .collect();
        let mut result = BudgetCheck::ok();
        if !request_budgets.is_empty() {
            let groups = if request_budgets
                .iter()
                .any(|b| b.scope_type == "access_group")
            {
                self.member_groups(principal)
            } else {
                Vec::new()
            };
            let matched = Self::matching_budgets(
                &request_budgets,
                end_user_id,
                feature_tag,
                Some(&key.api_key_id),
                &groups,
                None,
                None,
            );
            result = self.evaluate_budgets(&matched).await?;
            if !result.allowed {
                return Ok(result);
            }
        }
        // Key tier spend cap: the 30 s verdict cache (a miss is computed in Postgres).
        let cache_key = format!("rl:tier:{}:{}", self.snap.workspace_id, key.api_key_id);
        match self.io.get(&cache_key).await? {
            Some(v) if v == "-" => {}
            Some(v) => {
                return Ok(BudgetCheck {
                    allowed: false,
                    action: Some("block".into()),
                    reason: Some(v),
                    ..Default::default()
                })
            }
            None => {
                if self
                    .key_tier(key)
                    .map(|t| t.max_spend_usd.is_some())
                    .unwrap_or(false)
                {
                    return fallback("key_tier_spend_uncached");
                }
            }
        }
        Ok(result)
    }

    /// `_route_alias_for_model`: the downgrade model as an alias, or the alias of the
    /// first active route serving it (priority, alias, created_at, id).
    fn route_alias_for_model(
        &self,
        model: &str,
        tags: &[String],
        region: Option<&str>,
    ) -> Option<String> {
        if !self.select_routes(model, tags, region).is_empty() {
            return Some(model.to_string());
        }
        let mut serving: Vec<&Route> = self
            .snap
            .body
            .routes
            .iter()
            .filter(|r| r.target_model == model)
            .collect();
        serving.sort_by(|a, b| {
            a.priority
                .cmp(&b.priority)
                .then_with(|| a.alias.cmp(&b.alias))
        });
        serving
            .first()
            .map(|r| r.alias.clone())
            .filter(|a| !a.is_empty())
    }

    /// `agent_policy.enforce_agent_policy_for_request`.
    fn agent_policy(&self, meta: &Map<String, Value>, route_alias: &str) -> Step<Option<String>> {
        let agents = &self.snap.body.agents;
        let ref_id = metadata_text(
            meta,
            &["runledger.agent.id", "runledger.agent_id", "agent_id"],
            false,
        );
        let mut name = metadata_text(
            meta,
            &[
                "runledger.agent",
                "runledger.agent.name",
                "gen_ai.agent.name",
                "agent_name",
            ],
            false,
        );
        let mut found = None;
        if let Some(r) = ref_id.as_deref() {
            match norm_uuid(r) {
                Some(id) => found = agents.iter().find(|a| a.agent_id == id),
                None => {
                    if name.is_none() {
                        name = Some(r.to_string());
                    }
                }
            }
        }
        if found.is_none() {
            if let Some(n) = name.as_deref().filter(|n| !n.is_empty()) {
                let n = pyfmt::strip(n);
                found = agents
                    .iter()
                    .find(|a| a.name == n && a.status == "active")
                    .or_else(|| agents.iter().find(|a| a.name == n));
            }
        }
        let Some(agent) = found else { return Ok(None) };
        if agent.status != "active" {
            return deny(
                403,
                format!("Agent policy: agent '{}' is {}", agent.name, agent.status),
                &[("X-Agent-Policy-Reason", "agent_inactive")],
            );
        }
        if !route_alias.is_empty()
            && !agent.allowed_aliases.is_empty()
            && !agent.allowed_aliases.iter().any(|a| a == route_alias)
        {
            return deny(
                403,
                format!(
                    "Agent policy: agent '{}' may not call alias '{}'",
                    agent.name, route_alias
                ),
                &[("X-Agent-Policy-Reason", "alias_not_allowed")],
            );
        }
        if agent.budget_envelope_usd.is_some() {
            return fallback("agent_envelope");
        }
        Ok(Some(format!("agent:{}", agent.agent_id)))
    }

    async fn route_health(&mut self, route: &Route) -> Step<Health> {
        if self.health.is_none() {
            let map = self
                .io
                .hgetall(&format!(
                    "runledger:gw:route_health:{}",
                    self.snap.workspace_id
                ))
                .await?;
            self.health = Some(map);
        }
        let map = self.health.as_ref().expect("health loaded");
        if !map.contains_key("_at") {
            return fallback("route_health_missing");
        }
        let Some(raw) = map.get(&route.route_id) else {
            return fallback("route_health_missing");
        };
        let parts: Vec<&str> = raw.split(':').collect();
        if parts.len() != 3 {
            return fallback("route_health_missing");
        }
        Ok(Health {
            cooldown_ms: parts[0].parse().unwrap_or(0),
            failures: parts[1].parse().unwrap_or(0),
            checked: parts[2] == "1",
        })
    }

    /// `gateway_controls.check_cost_cap` from the seeded Redis token counters.
    async fn cost_cap(&mut self, route: &Route) -> Step<Option<Refusal>> {
        let daily = route.daily_cost_limit_usd.as_deref();
        let monthly = route.monthly_cost_limit_usd.as_deref();
        if daily.is_none() && monthly.is_none() {
            return Ok(None);
        }
        let now = self.env.now;
        let base = format!("rl:costcap:{}:{}", self.snap.workspace_id, route.route_id);
        let month_key = format!("{}:m:{}", base, now.format("%Y%m"));
        let day_key = format!("{}:d:{}", base, now.format("%Y%m%d"));
        let read = |v: (Option<String>, Option<String>)| -> Option<(i64, i64)> {
            Some((v.0?.trim().parse().ok()?, v.1?.trim().parse().ok()?))
        };
        // Counters first: while they are unseeded the Python path seeds them (and a
        // hosted model without a price, which Python skips, keeps falling back).
        let Some(month) = read(self.io.hmget_in_out(&month_key).await?) else {
            return fallback("route_cost_cap");
        };
        let Some(day) = read(self.io.hmget_in_out(&day_key).await?) else {
            return fallback("route_cost_cap");
        };
        let rates = match &route.price {
            Some(p) => match (
                parse_decimal(&p.input_per_1m),
                parse_decimal(&p.output_per_1m),
            ) {
                (Some(i), Some(o)) => (i, o),
                _ => return fallback("route_cost_cap"),
            },
            None if LOCAL_PROVIDERS.contains(&route.provider.to_lowercase().as_str()) => {
                (Decimal::ZERO, Decimal::ZERO)
            }
            None => return Ok(None),
        };
        let price = |(tin, tout): (i64, i64)| -> Option<Decimal> {
            let million = Decimal::from(1_000_000);
            let cost = Decimal::from(tin.max(0)).checked_mul(rates.0)? / million
                + Decimal::from(tout.max(0)).checked_mul(rates.1)? / million;
            Some(cost.round_dp_with_strategy(8, RoundingStrategy::MidpointAwayFromZero))
        };
        // Local providers without a price cost nothing (the ledger's rule).
        let local_unpriced = route.price.is_none();
        if let Some(limit) = daily {
            let Some(limit) = parse_decimal(limit) else {
                return fallback("route_cost_cap");
            };
            let cost = if local_unpriced {
                Decimal::ZERO
            } else {
                price(day).ok_or(Stop::Fallback("route_cost_cap".into()))?
            };
            if cost >= limit {
                let start = Utc
                    .with_ymd_and_hms(now.year(), now.month(), now.day(), 0, 0, 0)
                    .single();
                let end = start.map(|s| s + Duration::days(1));
                return Ok(Some(route_cap_refusal(
                    "Daily cost cap reached for this route",
                    "daily_limit_exceeded",
                    end,
                    now,
                )));
            }
        }
        if let Some(limit) = monthly {
            let Some(limit) = parse_decimal(limit) else {
                return fallback("route_cost_cap");
            };
            let cost = if local_unpriced {
                Decimal::ZERO
            } else {
                price(month).ok_or(Stop::Fallback("route_cost_cap".into()))?
            };
            if cost >= limit {
                let (y, m) = if now.month() == 12 {
                    (now.year() + 1, 1)
                } else {
                    (now.year(), now.month() + 1)
                };
                let end = Utc.with_ymd_and_hms(y, m, 1, 0, 0, 0).single();
                return Ok(Some(route_cap_refusal(
                    "Monthly cost cap reached for this route",
                    "monthly_limit_exceeded",
                    end,
                    now,
                )));
            }
        }
        Ok(None)
    }

    /// `_check_route_host`: the SSRF check of the route's base_url.
    fn egress_check(&self, route: &Route, target: &super::snapshot::ProviderTarget) -> Step<()> {
        let refuse = |msg: String| -> Step<()> {
            deny(
                502,
                format!(
                    "Route {} points at a host that is not allowed: {}",
                    pyfmt::repr_str(&route.alias),
                    msg
                ),
                &[],
            )
        };
        if let Some(err) = target.egress_error.as_deref() {
            return refuse(err.to_string());
        }
        if !target.egress_check {
            return Ok(());
        }
        let Some(host) = target.egress_host.as_deref() else {
            return fallback("snapshot_invalid");
        };
        let port = target.egress_port.unwrap_or(443);
        match (self.env.resolve)(host, port) {
            None => fallback("egress_unresolved"),
            Some(Err(())) => refuse(format!("Destination host '{}' could not be resolved", host)),
            Some(Ok(ips)) => {
                if ips.iter().any(net::blocked_ip) {
                    refuse(format!(
                        "Destination '{}' resolves to a private or internal address, which is not allowed",
                        host
                    ))
                } else {
                    Ok(())
                }
            }
        }
    }

    /// `gateway_writes.build_spend_plan`.
    fn spend_plan(
        &self,
        steps: &[Value],
        api_key_id: &str,
        end_user_id: Option<&str>,
        feature_tag: Option<&str>,
        principal: Option<&str>,
    ) -> Value {
        let budgets: Vec<&Budget> = self.snap.body.budgets.iter().collect();
        if budgets.is_empty() {
            return Value::Null;
        }
        let groups = if budgets.iter().any(|b| b.scope_type == "access_group") {
            self.member_groups(principal)
        } else {
            Vec::new()
        };
        let mut plan = Map::new();
        for step in steps {
            let route_id = step["route_id"].as_str().unwrap_or("").to_string();
            if plan.contains_key(&route_id) {
                continue;
            }
            let Some(route) = self
                .snap
                .body
                .routes
                .iter()
                .find(|r| r.route_id == route_id)
            else {
                continue;
            };
            let profile = if budgets.iter().any(|b| b.scope_type == "provider_profile") {
                route.provider_profile_id.as_deref()
            } else {
                None
            };
            let matched = Self::matching_budgets(
                &budgets,
                end_user_id,
                feature_tag,
                Some(api_key_id),
                &groups,
                profile,
                Some(&route.target_model),
            );
            if matched.is_empty() {
                continue;
            }
            let Some(price) = route.price.as_ref() else {
                continue;
            };
            let keys: Vec<Value> = matched
                .iter()
                .map(|b| {
                    json!(format!(
                        "rl:budget:{}:pending:{}",
                        b.budget_id,
                        period_key(&b.period_type, self.env.now)
                    ))
                })
                .collect();
            plan.insert(
                route_id,
                json!({"input_per_1m": price.input_per_1m, "output_per_1m": price.output_per_1m, "budget_keys": keys}),
            );
        }
        if plan.is_empty() {
            Value::Null
        } else {
            json!({"steps": Value::Object(plan)})
        }
    }
}

fn route_cap_refusal(
    detail: &str,
    reason: &str,
    end: Option<DateTime<Utc>>,
    now: DateTime<Utc>,
) -> Refusal {
    let secs = end
        .map(|e| (e - now).num_milliseconds() / 1000)
        .unwrap_or(1)
        .max(1);
    Refusal {
        status: 429,
        detail: detail.to_string(),
        headers: vec![
            ("X-Cost-Cap-Reason".into(), reason.into()),
            ("X-RunLedger-Spend-Control".into(), "route_cap".into()),
            ("Retry-After".into(), secs.to_string()),
        ],
    }
}

fn budget_refusal_parts(
    budget_id: Option<&str>,
    detail: &str,
) -> (u16, String, Vec<(String, String)>) {
    let mut headers = vec![
        (
            "X-Cost-Cap-Reason".to_string(),
            "budget_exceeded".to_string(),
        ),
        (
            "X-RunLedger-Spend-Control".to_string(),
            "budget".to_string(),
        ),
    ];
    if let Some(id) = budget_id.filter(|i| !i.is_empty()) {
        headers.push(("X-Budget-Id".into(), id.into()));
    }
    (429, detail.to_string(), headers)
}

fn budget_refusal(budget_id: Option<&str>, detail: &str) -> Stop {
    let (s, d, h) = budget_refusal_parts(budget_id, detail);
    Stop::Deny(s, d, h)
}

/// `int(value)` for a JSON value (a fallback rule's completion_timeout_ms).
fn py_int(v: &Value) -> Option<i64> {
    match v {
        Value::Number(n) => n.as_i64().or_else(|| {
            n.as_f64()
                .filter(|f| f.is_finite())
                .map(|f| f.trunc() as i64)
        }),
        Value::Bool(b) => Some(*b as i64),
        Value::String(s) => pyfmt::strip(s).replace('_', "").parse().ok(),
        _ => None,
    }
}

/// `budget_tier_enforcement.estimate_tokens`.
fn estimate_tokens(messages: &[Map<String, Value>], max_tokens: Option<i64>) -> i64 {
    let mut chars: i64 = 0;
    for m in messages {
        match m.get("content") {
            Some(Value::String(s)) => chars += s.chars().count() as i64,
            Some(Value::Array(parts)) => {
                for p in parts {
                    if let Some(obj) = p.as_object() {
                        let text = obj.get("text").map(pyfmt::py_str).unwrap_or_default();
                        chars += text.chars().count() as i64;
                    }
                }
            }
            _ => {}
        }
    }
    let out = match max_tokens {
        Some(t) if t != 0 => t,
        _ => 256,
    };
    (chars / 4).max(1) + out
}

/// `gateway._apply_prompt_overrides`.
fn apply_prompt_overrides(
    messages: &[Map<String, Value>],
    rule: Option<&Map<String, Value>>,
) -> Vec<Map<String, Value>> {
    let Some(rule) = rule.filter(|r| !r.is_empty()) else {
        return messages.to_vec();
    };
    let mut patched = messages.to_vec();
    if let Some(Value::String(system)) = rule.get("system_message") {
        let s = pyfmt::strip(system);
        if !s.is_empty() {
            let mut m = Map::new();
            m.insert("role".into(), json!("system"));
            m.insert("content".into(), json!(s));
            patched.insert(0, m);
        }
    }
    let prefix = rule
        .get("prompt_prefix")
        .and_then(Value::as_str)
        .filter(|s| !s.is_empty());
    let suffix = rule
        .get("prompt_suffix")
        .and_then(Value::as_str)
        .filter(|s| !s.is_empty());
    for m in patched.iter_mut().rev() {
        if m.get("role").and_then(Value::as_str) == Some("user") {
            if let Some(Value::String(content)) = m.get("content").cloned() {
                let mut c = content;
                if let Some(p) = prefix {
                    c = format!("{}\n{}", p, c);
                }
                if let Some(s) = suffix {
                    c = format!("{}\n{}", c, s);
                }
                m.insert("content".into(), json!(c));
                break;
            }
        }
    }
    patched
}

/// `_mirror_sample_pct`.
fn mirror_sample_pct(cfg: &Map<String, Value>) -> f64 {
    if !cfg.get("alias").map(truthy).unwrap_or(false) {
        return 0.0;
    }
    let raw = cfg.get("sample_pct").filter(|v| truthy(v));
    let value = match raw {
        None => 0.0,
        Some(Value::Number(n)) => n.as_f64().unwrap_or(0.0),
        Some(Value::Bool(b)) => {
            if *b {
                1.0
            } else {
                0.0
            }
        }
        Some(Value::String(s)) => match pyfmt::strip(s).parse::<f64>() {
            Ok(f) => f,
            Err(_) => return 0.0,
        },
        Some(_) => return 0.0,
    };
    value.clamp(0.0, 1.0)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn retry_after_rounds_up() {
        assert_eq!(retry_after(0), "1");
        assert_eq!(retry_after(1001), "2");
        assert_eq!(retry_after(60_000), "60");
    }

    #[test]
    fn tokens() {
        let mut m = Map::new();
        m.insert("content".into(), json!("hello"));
        assert_eq!(estimate_tokens(&[m], None), 1 + 256);
    }

    #[test]
    fn periods() {
        let t = Utc.with_ymd_and_hms(2026, 11, 22, 10, 0, 0).unwrap();
        assert_eq!(period_key("daily", t), "2026-11-22");
        assert_eq!(period_key("weekly", t), "2026-W47");
        assert_eq!(period_key("monthly", t), "2026-11");
        assert_eq!(period_key("total", t), "total");
    }
}
