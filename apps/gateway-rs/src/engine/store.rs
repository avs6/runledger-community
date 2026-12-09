//! The engine's state in gateway-rs: the snapshot cache, the engine mode, DNS answers
//! for the SSRF check, and the shadow / fallback statistics.
//!
//! Snapshots are read from Redis (`runledger:gw:snapshot:<ws>`, published by the API,
//! see docs/gateway/rule-snapshot.mdx), verified, compiled once and cached. A cached
//! snapshot is dropped on an invalidation message and its version is re-checked at most
//! every [`RECHECK`]. A bearer key is mapped to its workspace through the key index
//! (`runledger:gw:snapshot:keys`), cached for [`KEY_TTL`].
//!
//! Statistics (read by `GET /gateway/runtime/engine` and System Status):
//!
//! | Key | Type | Contents |
//! |---|---|---|
//! | `runledger:gw:engine:stats:<ws>` | hash | counters since the start (below) |
//! | `runledger:gw:engine:stats:<ws>:<YYYYMMDD>` | hash | the same per UTC day, kept 8 days |
//! | `runledger:gw:engine:latency:<ws>` | list | the last 1000 decision times (µs) |
//! | `runledger:gw:engine:mismatches:<ws>` | list | the last 50 shadow mismatches (paths only) |
//!
//! Counters: `shadow_compared`, `shadow_mismatch`, `rust_served`, `fallback` and
//! `fallback:<reason>`. Every key expires 30 days after its last write (the per-day
//! hashes after 8), so a deleted workspace's statistics go away on their own.

use std::collections::HashMap;
use std::net::IpAddr;
use std::sync::{Arc, RwLock};
use std::time::{Duration, Instant};

use chrono::Utc;
use futures_util::StreamExt;
use redis::aio::{ConnectionManager, ConnectionManagerConfig};
use serde_json::{json, Value};
use tokio::sync::RwLock as AsyncRwLock;
use tracing::{info, warn};

use super::decide::key_hash;
use super::snapshot::{Envelope, Snapshot};

pub const SNAPSHOT_PREFIX: &str = "runledger:gw:snapshot:";
pub const KEY_INDEX: &str = "runledger:gw:snapshot:keys";
pub const INVALIDATE_CHANNEL: &str = "runledger:gw:snapshot:invalidate";
pub const STATS_PREFIX: &str = "runledger:gw:engine:stats:";
pub const LATENCY_PREFIX: &str = "runledger:gw:engine:latency:";
pub const MISMATCH_PREFIX: &str = "runledger:gw:engine:mismatches:";

/// How long a cached snapshot is trusted before its version is checked again.
const RECHECK: Duration = Duration::from_secs(5);
/// How long a key → workspace answer is cached (an invalidation clears it sooner).
const KEY_TTL: Duration = Duration::from_secs(60);
/// How long a resolved route host is trusted.
const DNS_TTL: Duration = Duration::from_secs(30);
const DAY_TTL_SECONDS: i64 = 8 * 86_400;
/// The other statistics keys outlive a deleted workspace by at most this long.
const IDLE_TTL_SECONDS: i64 = 30 * 86_400;

/// RUNLEDGER_GATEWAY_DECISION_ENGINE.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum EngineSetting {
    /// Each workspace's own `gateway_decision_engine` decides (the default).
    PerWorkspace,
    /// Shadow every `python` workspace (a rollout's first step); `shadow` and `rust`
    /// workspaces keep their own setting.
    ShadowAll,
}

/// What the engine does for one workspace.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Mode {
    Python,
    Shadow,
    Rust,
}

impl Mode {
    pub fn as_str(&self) -> &'static str {
        match self {
            Mode::Python => "python",
            Mode::Shadow => "shadow",
            Mode::Rust => "rust",
        }
    }
}

pub enum Resolved {
    Snapshot(Arc<Snapshot>),
    /// Not decidable here: (workspace if known, reason).
    Fallback(Option<String>, String),
}

type DnsCache = HashMap<(String, u16), (Result<Vec<IpAddr>, ()>, Instant)>;

struct Cached {
    snapshot: Arc<Snapshot>,
    checked: Instant,
}

pub struct Store {
    setting: EngineSetting,
    client: redis::Client,
    conn: AsyncRwLock<Option<ConnectionManager>>,
    signing_secret: String,
    pepper: String,
    snapshots: RwLock<HashMap<String, Cached>>,
    keys: RwLock<HashMap<String, (Option<String>, Instant)>>,
    dns: Arc<RwLock<DnsCache>>,
    /// Workspaces whose snapshot is missing and already requested from the API.
    requested: RwLock<HashMap<String, Instant>>,
}

fn env_first(names: &[&str]) -> Option<String> {
    names
        .iter()
        .filter_map(|n| std::env::var(n).ok())
        .map(|v| v.trim().to_string())
        .find(|v| !v.is_empty())
}

impl Store {
    /// None when the engine is off (RUNLEDGER_GATEWAY_DECISION_ENGINE=off), or when
    /// Redis or the key pepper isn't configured: every request then takes the Python
    /// preflight, as before W5-B.
    pub fn from_env(signing_secret: &str) -> Option<Arc<Store>> {
        let setting = match env_first(&["RUNLEDGER_GATEWAY_DECISION_ENGINE"])
            .unwrap_or_else(|| "per_workspace".into())
            .to_ascii_lowercase()
            .as_str()
        {
            "off" | "python" | "false" | "0" => {
                info!("decision engine: off (RUNLEDGER_GATEWAY_DECISION_ENGINE)");
                return None;
            }
            "shadow_all" | "shadow" => EngineSetting::ShadowAll,
            _ => EngineSetting::PerWorkspace,
        };
        let Some(url) = env_first(&["RUNLEDGER_GATEWAY_REDIS_URL", "REDIS_URL"]) else {
            warn!("decision engine: off (no RUNLEDGER_GATEWAY_REDIS_URL / REDIS_URL)");
            return None;
        };
        let Some(pepper) = env_first(&[
            "RUNLEDGER_GATEWAY_API_KEY_PEPPER",
            "API_KEY_PEPPER",
            "SECRET_KEY",
        ]) else {
            warn!("decision engine: off (no RUNLEDGER_GATEWAY_API_KEY_PEPPER / API_KEY_PEPPER / SECRET_KEY)");
            return None;
        };
        let client = match redis::Client::open(url) {
            Ok(c) => c,
            Err(err) => {
                warn!("decision engine: off (bad Redis URL: {})", err);
                return None;
            }
        };
        info!("decision engine: {:?}", setting);
        Some(Arc::new(Store {
            setting,
            client,
            conn: AsyncRwLock::new(None),
            signing_secret: signing_secret.to_string(),
            pepper,
            snapshots: RwLock::new(HashMap::new()),
            keys: RwLock::new(HashMap::new()),
            dns: Arc::new(RwLock::new(HashMap::new())),
            requested: RwLock::new(HashMap::new()),
        }))
    }

    pub fn setting(&self) -> EngineSetting {
        self.setting
    }

    /// The workspace's switch wins; `shadow_all` only shadows the `python` ones.
    pub fn mode_for(&self, snapshot: &Snapshot) -> Mode {
        match snapshot.decision_engine() {
            "rust" => Mode::Rust,
            "shadow" => Mode::Shadow,
            _ if self.setting == EngineSetting::ShadowAll => Mode::Shadow,
            _ => Mode::Python,
        }
    }

    pub fn pepper(&self) -> &str {
        &self.pepper
    }

    /// A Redis connection (created on first use; None while Redis is down).
    pub async fn connection(&self) -> Option<ConnectionManager> {
        if let Some(conn) = self.conn.read().await.as_ref() {
            return Some(conn.clone());
        }
        let mut slot = self.conn.write().await;
        if let Some(conn) = slot.as_ref() {
            return Some(conn.clone());
        }
        let config = ConnectionManagerConfig::new()
            .set_connection_timeout(Duration::from_millis(500))
            .set_response_timeout(Duration::from_millis(500))
            .set_number_of_retries(1);
        match tokio::time::timeout(
            Duration::from_secs(2),
            ConnectionManager::new_with_config(self.client.clone(), config),
        )
        .await
        {
            Ok(Ok(conn)) => {
                *slot = Some(conn.clone());
                Some(conn)
            }
            _ => None,
        }
    }

    /// Listen for snapshot invalidations (reconnecting forever).
    pub fn spawn_invalidation_listener(self: &Arc<Self>) {
        let store = Arc::clone(self);
        tokio::spawn(async move {
            loop {
                match store.client.get_async_pubsub().await {
                    Ok(mut pubsub) => {
                        if pubsub.subscribe(INVALIDATE_CHANNEL).await.is_ok() {
                            // Anything published while unsubscribed is unknown: start clean.
                            store.clear();
                            let mut messages = pubsub.on_message();
                            while let Some(msg) = messages.next().await {
                                let payload: String = msg.get_payload().unwrap_or_default();
                                store.invalidate(&payload);
                            }
                        }
                    }
                    Err(err) => warn!("decision engine: invalidation channel unavailable: {}", err),
                }
                store.clear();
                tokio::time::sleep(Duration::from_secs(2)).await;
            }
        });
    }

    fn clear(&self) {
        self.snapshots.write().expect("snapshots").clear();
        self.keys.write().expect("keys").clear();
    }

    fn invalidate(&self, payload: &str) {
        let parsed: Value = serde_json::from_str(payload).unwrap_or(Value::Null);
        let Some(ws) = parsed.get("workspace_id").and_then(Value::as_str) else {
            self.clear();
            return;
        };
        let version = parsed.get("version").and_then(|v| match v {
            Value::Number(n) => n.as_i64(),
            Value::String(s) => s.parse().ok(),
            _ => None,
        });
        let mut snapshots = self.snapshots.write().expect("snapshots");
        let keep = match (snapshots.get(ws), version) {
            (Some(c), Some(v)) => c.snapshot.version >= v && parsed.get("deleted").is_none(),
            _ => false,
        };
        if !keep {
            snapshots.remove(ws);
        }
        drop(snapshots);
        // Key changes (new, revoked, moved) arrive with the workspace's snapshot.
        self.keys
            .write()
            .expect("keys")
            .retain(|_, (w, _)| w.as_deref().map(|w| w != ws).unwrap_or(false));
        self.requested.write().expect("requested").remove(ws);
    }

    /// The snapshot of the workspace that owns this bearer key.
    pub async fn resolve(&self, raw_key: &str) -> Resolved {
        let hash = key_hash(&self.pepper, raw_key);
        let Some(mut conn) = self.connection().await else {
            return Resolved::Fallback(None, "redis_unavailable".into());
        };
        let cached_ws = self
            .keys
            .read()
            .expect("keys")
            .get(&hash)
            .filter(|(_, at)| at.elapsed() < KEY_TTL)
            .map(|(ws, _)| ws.clone());
        let workspace = match cached_ws {
            Some(ws) => ws,
            None => {
                let ws: Option<String> = match redis::cmd("HGET")
                    .arg(KEY_INDEX)
                    .arg(&hash)
                    .query_async(&mut conn)
                    .await
                {
                    Ok(v) => v,
                    Err(_) => return Resolved::Fallback(None, "redis_unavailable".into()),
                };
                self.keys
                    .write()
                    .expect("keys")
                    .insert(hash.clone(), (ws.clone(), Instant::now()));
                ws
            }
        };
        // Not a published key: a session token, an OIDC token, a key whose workspace
        // has no snapshot yet, or no key at all — Python answers.
        let Some(ws) = workspace else {
            return Resolved::Fallback(None, "unknown_api_key".into());
        };
        let fresh = {
            let snapshots = self.snapshots.read().expect("snapshots");
            snapshots
                .get(&ws)
                .map(|c| (Arc::clone(&c.snapshot), c.checked.elapsed() < RECHECK))
        };
        if let Some((snapshot, true)) = &fresh {
            return Resolved::Snapshot(Arc::clone(snapshot));
        }
        let key = format!("{}{}", SNAPSHOT_PREFIX, ws);
        if let Some((snapshot, false)) = &fresh {
            let version: Option<String> = match redis::cmd("HGET")
                .arg(&key)
                .arg("version")
                .query_async(&mut conn)
                .await
            {
                Ok(v) => v,
                Err(_) => return Resolved::Fallback(Some(ws), "redis_unavailable".into()),
            };
            if version
                .as_deref()
                .and_then(|v| v.trim().parse::<i64>().ok())
                == Some(snapshot.version)
            {
                if let Some(c) = self.snapshots.write().expect("snapshots").get_mut(&ws) {
                    c.checked = Instant::now();
                }
                return Resolved::Snapshot(Arc::clone(snapshot));
            }
        }
        let fields: HashMap<String, String> =
            match redis::cmd("HGETALL").arg(&key).query_async(&mut conn).await {
                Ok(v) => v,
                Err(_) => return Resolved::Fallback(Some(ws), "redis_unavailable".into()),
            };
        if fields.is_empty() {
            self.snapshots.write().expect("snapshots").remove(&ws);
            return Resolved::Fallback(Some(ws), "snapshot_missing".into());
        }
        let as_json: serde_json::Map<String, Value> = fields
            .into_iter()
            .map(|(k, v)| (k, Value::String(v)))
            .collect();
        let envelope: Envelope = match serde_json::from_value(Value::Object(as_json)) {
            Ok(e) => e,
            Err(_) => return Resolved::Fallback(Some(ws), "snapshot_invalid".into()),
        };
        if envelope.workspace_id != ws {
            return Resolved::Fallback(Some(ws), "snapshot_invalid".into());
        }
        match Snapshot::load(&envelope, &self.signing_secret) {
            Ok(snapshot) => {
                let snapshot = Arc::new(snapshot);
                self.prewarm_dns(&snapshot);
                self.snapshots.write().expect("snapshots").insert(
                    ws,
                    Cached {
                        snapshot: Arc::clone(&snapshot),
                        checked: Instant::now(),
                    },
                );
                Resolved::Snapshot(snapshot)
            }
            Err(err) => {
                warn!("decision engine: snapshot of {} refused: {:?}", ws, err);
                Resolved::Fallback(Some(ws), err.reason().to_string())
            }
        }
    }

    /// True once per minute per workspace: the caller asks the API to publish it.
    pub fn should_request(&self, ws: &str) -> bool {
        let mut requested = self.requested.write().expect("requested");
        match requested.get(ws) {
            Some(at) if at.elapsed() < Duration::from_secs(60) => false,
            _ => {
                requested.insert(ws.to_string(), Instant::now());
                true
            }
        }
    }

    // ── DNS for the SSRF check ───────────────────────────────────────────────

    fn prewarm_dns(&self, snapshot: &Snapshot) {
        for route in &snapshot.body.routes {
            if let Some(t) = &route.provider_target {
                if t.egress_check {
                    if let Some(host) = &t.egress_host {
                        self.spawn_lookup(host.clone(), t.egress_port.unwrap_or(443));
                    }
                }
            }
        }
    }

    fn spawn_lookup(&self, host: String, port: u16) {
        let dns = Arc::clone(&self.dns);
        tokio::spawn(async move {
            let answer = match tokio::net::lookup_host((host.as_str(), port)).await {
                Ok(addrs) => Ok(addrs.map(|a| a.ip()).collect::<Vec<_>>()),
                Err(_) => Err(()),
            };
            dns.write()
                .expect("dns")
                .insert((host, port), (answer, Instant::now()));
        });
    }

    /// The cached answer; None (and a background lookup) when missing or expired.
    pub fn resolve_host(&self, host: &str, port: u16) -> Option<Result<Vec<IpAddr>, ()>> {
        let key = (host.to_string(), port);
        let hit = self
            .dns
            .read()
            .expect("dns")
            .get(&key)
            .filter(|(_, at)| at.elapsed() < DNS_TTL)
            .map(|(answer, _)| answer.clone());
        if hit.is_none() {
            self.spawn_lookup(key.0, port);
        }
        hit
    }

    // ── Statistics ───────────────────────────────────────────────────────────

    /// Count one decision (fire and forget).
    pub fn record(
        self: &Arc<Self>,
        ws: &str,
        counters: Vec<String>,
        latency_us: Option<u128>,
        mismatch: Option<Value>,
    ) {
        let store = Arc::clone(self);
        let ws = ws.to_string();
        tokio::spawn(async move {
            let Some(mut conn) = store.connection().await else {
                return;
            };
            let day = format!("{}{}:{}", STATS_PREFIX, ws, Utc::now().format("%Y%m%d"));
            let total = format!("{}{}", STATS_PREFIX, ws);
            let mut pipe = redis::pipe();
            for field in &counters {
                pipe.cmd("HINCRBY").arg(&total).arg(field).arg(1).ignore();
                pipe.cmd("HINCRBY").arg(&day).arg(field).arg(1).ignore();
            }
            pipe.cmd("EXPIRE").arg(&day).arg(DAY_TTL_SECONDS).ignore();
            pipe.cmd("EXPIRE")
                .arg(&total)
                .arg(IDLE_TTL_SECONDS)
                .ignore();
            if let Some(us) = latency_us {
                let key = format!("{}{}", LATENCY_PREFIX, ws);
                pipe.cmd("LPUSH").arg(&key).arg(us as u64).ignore();
                pipe.cmd("LTRIM").arg(&key).arg(0).arg(999).ignore();
                pipe.cmd("EXPIRE").arg(&key).arg(IDLE_TTL_SECONDS).ignore();
            }
            if let Some(m) = mismatch {
                let key = format!("{}{}", MISMATCH_PREFIX, ws);
                pipe.cmd("LPUSH").arg(&key).arg(m.to_string()).ignore();
                pipe.cmd("LTRIM").arg(&key).arg(0).arg(49).ignore();
                pipe.cmd("EXPIRE").arg(&key).arg(IDLE_TTL_SECONDS).ignore();
            }
            let _: Result<(), _> = pipe.query_async(&mut conn).await;
        });
    }

    pub fn record_fallback(self: &Arc<Self>, ws: &str, reason: &str, latency_us: Option<u128>) {
        self.record(
            ws,
            vec!["fallback".into(), format!("fallback:{}", reason)],
            latency_us,
            None,
        );
    }

    pub fn mismatch_entry(request_id: &str, rust: &str, python: &str, paths: &[String]) -> Value {
        json!({
            "at": Utc::now().to_rfc3339(),
            "request_id": request_id,
            "rust": rust,
            "python": python,
            "paths": paths,
        })
    }
}
