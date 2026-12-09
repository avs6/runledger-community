//! The W5-A rule snapshot as the decision engine reads it.
//!
//! `docs/gateway/rule-snapshot.mdx` is the contract. The envelope is verified as raw
//! bytes (HMAC-SHA256 over `"{workspace}.{version}.{built_at}." + body`) before the body
//! is parsed; a schema version this engine doesn't know, a bad signature or a body that
//! doesn't parse is never used (the caller falls back to the Python preflight).
//! Unknown fields are ignored, as the schema's additive-change rule asks.

use std::collections::HashMap;

use hmac::{Hmac, Mac};
use serde::Deserialize;
use serde_json::{Map, Value};
use sha2::Sha256;

pub const SCHEMA_NAME: &str = "runledger.gateway.rule_snapshot";
pub const SCHEMA_VERSION: i64 = 1;

#[derive(Debug, Clone, Deserialize)]
pub struct Envelope {
    #[serde(default, rename = "schema")]
    pub schema_name: String,
    #[serde(deserialize_with = "int_or_string")]
    pub schema_version: i64,
    pub workspace_id: String,
    #[serde(deserialize_with = "int_or_string")]
    pub version: i64,
    pub built_at: String,
    #[serde(default)]
    pub content_hash: String,
    pub signature: String,
    pub body: String,
}

/// The envelope is stored as a Redis hash, so its numbers may arrive as strings.
fn int_or_string<'de, D: serde::Deserializer<'de>>(d: D) -> Result<i64, D::Error> {
    match Value::deserialize(d)? {
        Value::Number(n) => n
            .as_i64()
            .ok_or_else(|| serde::de::Error::custom("not an integer")),
        Value::String(s) => s.trim().parse().map_err(serde::de::Error::custom),
        _ => Err(serde::de::Error::custom("expected an integer")),
    }
}

#[derive(Debug, Clone, Default, Deserialize)]
#[serde(default)]
pub struct WorkspaceSection {
    pub workspace_id: String,
    pub tenant_id: String,
    pub status: String,
    pub tenant_status: Option<String>,
    pub is_restricted: bool,
    pub guardrail_bypass: bool,
    pub decision_engine: Option<String>,
}

#[derive(Debug, Clone, Default, Deserialize)]
#[serde(default)]
pub struct DeploymentSection {
    pub trusted_proxies: Vec<String>,
    pub budget_throttle_rpm: Option<i64>,
}

#[derive(Debug, Clone, Default, Deserialize)]
#[serde(default)]
pub struct ApiKeyRule {
    pub api_key_id: String,
    pub key_prefix: String,
    pub key_hash: String,
    pub scopes: Vec<String>,
    pub expires_at: Option<String>,
    pub ownership_type: Option<String>,
    pub principal_user_id: Option<String>,
    pub budget_tier_id: Option<String>,
    pub guardrail_config: Map<String, Value>,
}

#[derive(Debug, Clone, Default, Deserialize)]
#[serde(default)]
pub struct IpAclRule {
    pub rule_id: String,
    pub workspace_id: Option<String>,
    pub api_key_id: Option<String>,
    pub access_group_id: Option<String>,
    pub cidr: String,
    pub action: String,
    pub priority: i64,
}

#[derive(Debug, Clone, Default, Deserialize)]
#[serde(default)]
pub struct AccessGroup {
    pub access_group_id: String,
    pub name: String,
    pub is_active: bool,
    pub guardrail_profile: Option<String>,
    pub member_user_ids: Vec<String>,
}

#[derive(Debug, Clone, Default, Deserialize)]
#[serde(default)]
pub struct RequiredMetadata {
    pub fields: Vec<String>,
    pub mode: String,
}

#[derive(Debug, Clone, Default, Deserialize)]
#[serde(default)]
pub struct BudgetTier {
    pub budget_tier_id: String,
    pub name: String,
    pub max_spend_usd: Option<String>,
    pub period_type: Option<String>,
    pub rpm_limit: Option<i64>,
    pub tpm_limit: Option<i64>,
    pub allowed_models: Vec<String>,
    pub is_default: bool,
}

#[derive(Debug, Clone, Default, Deserialize)]
#[serde(default)]
pub struct Budget {
    pub budget_id: String,
    pub scope_type: String,
    pub scope_id: Option<String>,
    pub api_key_id: Option<String>,
    pub period_type: String,
    pub limit_usd: String,
    pub action: String,
    pub downgrade_to_model: Option<String>,
}

#[derive(Debug, Clone, Default, Deserialize)]
#[serde(default)]
pub struct BudgetOverride {
    pub override_id: String,
    pub budget_id: String,
    pub override_limit_usd: String,
    pub starts_at: String,
    pub expires_at: String,
}

#[derive(Debug, Clone, Default, Deserialize)]
#[serde(default)]
pub struct RoutingGroup {
    pub routing_group_id: String,
    pub alias: String,
    pub name: String,
    pub match_tags: Vec<String>,
    pub default_tags: Vec<String>,
    pub strategy_type: String,
    pub strategy_config: Map<String, Value>,
}

#[derive(Debug, Clone, Default, Deserialize)]
#[serde(default)]
pub struct RoutePrice {
    pub input_per_1m: String,
    pub output_per_1m: String,
}

#[derive(Debug, Clone, Default, Deserialize)]
#[serde(default)]
pub struct ProviderTarget {
    pub mode: String,
    pub url: Option<String>,
    pub auth: Option<String>,
    pub key_env_var: Option<String>,
    pub egress_check: bool,
    pub egress_host: Option<String>,
    pub egress_port: Option<u16>,
    pub egress_error: Option<String>,
}

#[derive(Debug, Clone, Default, Deserialize)]
#[serde(default)]
pub struct Route {
    pub route_id: String,
    pub alias: String,
    pub routing_group_id: Option<String>,
    pub provider: String,
    pub target_model: String,
    pub base_url: Option<String>,
    pub api_key_env_var: Option<String>,
    pub priority: i64,
    pub region: Option<String>,
    pub required_tags: Vec<String>,
    pub excluded_tags: Vec<String>,
    pub retry_count: Option<i64>,
    pub timeout_ms: Option<i64>,
    pub cooldown_seconds: Option<i64>,
    pub config: Map<String, Value>,
    pub fallback_config: Map<String, Value>,
    pub mirror_config: Map<String, Value>,
    pub semantic_cache_enabled: bool,
    pub context_compiler_enabled: bool,
    pub context_compiler_config: Map<String, Value>,
    pub intelligent_routing_enabled: bool,
    pub routing_config: Map<String, Value>,
    pub pii_redaction_enabled: bool,
    pub per_user_rpm_limit: Option<i64>,
    pub daily_cost_limit_usd: Option<String>,
    pub monthly_cost_limit_usd: Option<String>,
    pub provider_profile_id: Option<String>,
    pub price: Option<RoutePrice>,
    pub provider_target: Option<ProviderTarget>,
}

#[derive(Debug, Clone, Default, Deserialize)]
#[serde(default)]
pub struct RoutingPolicy {
    pub policy_id: String,
    pub alias: String,
    pub policy_type: String,
}

#[derive(Debug, Clone, Default, Deserialize)]
#[serde(default)]
pub struct BuiltinFilter {
    pub name: String,
    pub display_name: String,
    pub known: bool,
    pub keywords: Vec<String>,
    pub patterns: Vec<String>,
}

#[derive(Debug, Clone, Default, Deserialize)]
#[serde(default)]
pub struct GuardrailRule {
    pub guardrail_id: String,
    pub name: String,
    pub mode: String,
    pub rule_type: String,
    pub template_id: Option<String>,
    pub severity: String,
    pub priority: i64,
    pub skip_system_messages: bool,
    pub evaluable: bool,
    pub builtin_filter: Option<BuiltinFilter>,
    pub threshold: Option<i64>,
}

#[derive(Debug, Clone, Default, Deserialize)]
#[serde(default)]
pub struct PartnerGuardrail {
    pub partner_guardrail_id: String,
    pub provider: String,
    pub mode: String,
}

#[derive(Debug, Clone, Default, Deserialize)]
#[serde(default)]
pub struct GuardrailsSection {
    pub rules: Vec<GuardrailRule>,
    pub partner: Vec<PartnerGuardrail>,
    pub severity_thresholds: HashMap<String, i64>,
}

#[derive(Debug, Clone, Default, Deserialize)]
#[serde(default)]
pub struct RedactionPattern {
    pub name: String,
    pub pattern: String,
    pub replacement: String,
}

#[derive(Debug, Clone, Default, Deserialize)]
#[serde(default)]
pub struct PiiRedaction {
    pub patterns: Vec<RedactionPattern>,
}

#[derive(Debug, Clone, Default, Deserialize)]
#[serde(default)]
pub struct Agent {
    pub agent_id: String,
    pub name: String,
    pub status: String,
    pub allowed_aliases: Vec<String>,
    pub budget_envelope_usd: Option<String>,
}

#[derive(Debug, Clone, Default, Deserialize)]
#[serde(default)]
pub struct ToolPolicy {
    pub tool_policy_id: String,
    pub tool_name: String,
}

#[derive(Debug, Clone, Default, Deserialize)]
#[serde(default)]
pub struct CacheProfile {
    pub is_enabled: bool,
    pub scope_models: Vec<String>,
}

impl CacheProfile {
    /// `gateway_cache.CacheProfile.allows`.
    pub fn allows(&self, model: &str) -> bool {
        if !self.is_enabled {
            return false;
        }
        if !self.scope_models.is_empty() {
            return self.scope_models.iter().any(|m| m == model);
        }
        true
    }
}

#[derive(Debug, Clone, Default, Deserialize)]
#[serde(default)]
pub struct FallbackMarker {
    pub scope: String,
    pub r#ref: Option<String>,
    pub reason: String,
}

#[derive(Debug, Clone, Default, Deserialize)]
#[serde(default)]
pub struct Body {
    #[serde(rename = "schema")]
    pub schema_name: String,
    pub schema_version: i64,
    pub workspace: WorkspaceSection,
    pub deployment: DeploymentSection,
    pub api_keys: Vec<ApiKeyRule>,
    pub ip_acl: Vec<IpAclRule>,
    pub access_groups: Vec<AccessGroup>,
    pub required_metadata: RequiredMetadata,
    pub budget_tiers: Vec<BudgetTier>,
    pub budgets: Vec<Budget>,
    pub budget_overrides: Vec<BudgetOverride>,
    pub routing_groups: Vec<RoutingGroup>,
    pub routes: Vec<Route>,
    pub routing_policies: Vec<RoutingPolicy>,
    pub guardrails: GuardrailsSection,
    pub pii_redaction: PiiRedaction,
    pub agents: Vec<Agent>,
    pub tool_policies: Vec<ToolPolicy>,
    pub cache_profile: CacheProfile,
    pub requires_python: Vec<FallbackMarker>,
}

/// Regexes compiled once per snapshot. A pattern this engine can't compile is kept as
/// None: a request that needs it falls back to the Python preflight.
#[derive(Debug, Default)]
pub struct Compiled {
    /// Per guardrail rule (by index): the builtin filter's patterns.
    pub guardrail_patterns: Vec<Vec<Option<fancy_regex::Regex>>>,
    pub pii: Vec<(Option<fancy_regex::Regex>, String)>,
}

#[derive(Debug)]
pub struct Snapshot {
    pub workspace_id: String,
    pub version: i64,
    pub built_at: String,
    pub content_hash: String,
    pub body: Body,
    pub compiled: Compiled,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum LoadError {
    UnknownSchema,
    BadSignature,
    BadBody(String),
}

impl LoadError {
    pub fn reason(&self) -> &'static str {
        match self {
            LoadError::UnknownSchema => "snapshot_schema",
            LoadError::BadSignature => "snapshot_signature",
            LoadError::BadBody(_) => "snapshot_invalid",
        }
    }
}

pub fn signature(secret: &str, ws: &str, version: i64, built_at: &str, body: &str) -> String {
    let mut mac = Hmac::<Sha256>::new_from_slice(secret.as_bytes()).expect("hmac key");
    mac.update(format!("{}.{}.{}.", ws, version, built_at).as_bytes());
    mac.update(body.as_bytes());
    hex::encode(mac.finalize().into_bytes())
}

fn constant_eq(a: &str, b: &str) -> bool {
    if a.len() != b.len() {
        return false;
    }
    a.bytes()
        .zip(b.bytes())
        .fold(0u8, |acc, (x, y)| acc | (x ^ y))
        == 0
}

/// Python `re` syntax that fancy-regex reads differently: `\Z` (end of string) is `\z`.
pub fn python_regex(pattern: &str) -> Option<fancy_regex::Regex> {
    let translated = pattern.replace("\\Z", "\\z");
    fancy_regex::Regex::new(&translated).ok()
}

impl Snapshot {
    /// Verify and parse an envelope.
    pub fn load(envelope: &Envelope, secret: &str) -> Result<Snapshot, LoadError> {
        if envelope.schema_version != SCHEMA_VERSION
            || (!envelope.schema_name.is_empty() && envelope.schema_name != SCHEMA_NAME)
        {
            return Err(LoadError::UnknownSchema);
        }
        let want = signature(
            secret,
            &envelope.workspace_id,
            envelope.version,
            &envelope.built_at,
            &envelope.body,
        );
        if !constant_eq(&want, &envelope.signature.to_ascii_lowercase()) {
            return Err(LoadError::BadSignature);
        }
        let body: Body =
            serde_json::from_str(&envelope.body).map_err(|e| LoadError::BadBody(e.to_string()))?;
        if body.schema_version != SCHEMA_VERSION {
            return Err(LoadError::UnknownSchema);
        }
        if body.workspace.workspace_id != envelope.workspace_id {
            return Err(LoadError::BadBody("workspace mismatch".into()));
        }
        let compiled = Compiled {
            guardrail_patterns: body
                .guardrails
                .rules
                .iter()
                .map(|r| {
                    r.builtin_filter
                        .as_ref()
                        .map(|f| f.patterns.iter().map(|p| python_regex(p)).collect())
                        .unwrap_or_default()
                })
                .collect(),
            pii: body
                .pii_redaction
                .patterns
                .iter()
                .map(|p| (python_regex(&p.pattern), p.replacement.clone()))
                .collect(),
        };
        Ok(Snapshot {
            workspace_id: envelope.workspace_id.clone(),
            version: envelope.version,
            built_at: envelope.built_at.clone(),
            content_hash: envelope.content_hash.clone(),
            body,
            compiled,
        })
    }

    /// The decision engine this workspace runs (python | shadow | rust).
    pub fn decision_engine(&self) -> &str {
        self.body
            .workspace
            .decision_engine
            .as_deref()
            .unwrap_or("python")
    }

    pub fn has_marker(&self, scope: &str, reason: &str) -> bool {
        self.body
            .requires_python
            .iter()
            .any(|m| m.scope == scope && m.reason == reason)
    }
}
