//! Async write path (W5-D): queue finalize, route-result and mirror writes on a Redis
//! stream instead of waiting for the API after the provider answers.
//!
//! One Lua script per write adds the call to the Redis counters enforcement reads
//! (budget pending-spend hashes and the route's cost-cap token hashes, with an
//! in-flight marker) and `XADD`s the entry, atomically. The API's gateway writer
//! (`python -m runledger_api.workers.gateway_writer`) records it in Postgres,
//! idempotently by `event_id`, then clears the in-flight entries.
//!
//! Safety rules:
//! - The stream is only used while Redis can keep it: AOF on and a `maxmemory-policy`
//!   that never evicts keys without a TTL (`noeviction` / `volatile-*`), checked every
//!   few seconds (`RUNLEDGER_GATEWAY_WRITE_REQUIRE_DURABLE_REDIS=false` skips the check).
//! - Bounded: the script refuses to queue when the stream holds
//!   `RUNLEDGER_GATEWAY_WRITE_STREAM_MAX_LEN` entries (unacknowledged work; the writer
//!   trims what it acknowledged). Trimming with `MAXLEN` would drop unrecorded spend.
//! - Any failure (Redis down, slow, full, not durable) makes the caller fall back to
//!   the synchronous API call, so spend is never lost; the stream is then skipped for
//!   a few seconds and the mode is logged and reported on `/health/writes`.

use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{Arc, Mutex, RwLock};
use std::time::{Duration, Instant};

use chrono::Utc;
use redis::aio::{ConnectionManager, ConnectionManagerConfig};
use serde_json::{json, Value};
use tracing::{info, warn};

/// How long a failed write keeps the gateway on the synchronous path before the
/// monitor checks Redis again.
const BACKOFF: Duration = Duration::from_secs(5);
/// Cost-cap counters: seed TTL and in-flight marker TTL, as in the API's
/// `gateway_controls` (COST_CAP_SEED_TTL_S / COST_CAP_INFLIGHT_TTL_S).
const COSTCAP_SEED_TTL_S: u64 = 3600;
const COSTCAP_MARKER_TTL_S: u64 = 60;
/// Pending-spend hashes outlive any normal backlog; reconciliation clears old fields.
const PENDING_TTL_S: u64 = 2 * 24 * 3600;

/// KEYS = {stream, budget pending hashes…, cost-cap hashes…}
/// ARGV = {max_len, n_budget_keys, event_id, cost ('' = none), at_ms, tokens_in,
///         tokens_out, seed_ttl, marker_ttl, now_s, pending_ttl, field, value, …}
/// Returns the entry id, or the error FULL when the stream is at its bound.
const EMIT_SCRIPT: &str = r#"
if redis.call('XLEN', KEYS[1]) >= tonumber(ARGV[1]) then
  return redis.error_reply('FULL write stream at its bound')
end
local nb = tonumber(ARGV[2])
if ARGV[4] ~= '' then
  for i = 2, 1 + nb do
    redis.call('HSET', KEYS[i], ARGV[3], ARGV[4] .. ':' .. ARGV[5])
    redis.call('EXPIRE', KEYS[i], tonumber(ARGV[11]))
  end
end
for i = 2 + nb, #KEYS do
  local p = KEYS[i] .. ':p'
  redis.call('ZADD', p, ARGV[10], ARGV[3])
  redis.call('EXPIRE', p, tonumber(ARGV[9]))
  if redis.call('EXISTS', KEYS[i]) == 1 then
    redis.call('HINCRBY', KEYS[i], 'in', ARGV[6])
    redis.call('HINCRBY', KEYS[i], 'out', ARGV[7])
  else
    local v = KEYS[i] .. ':v'
    redis.call('INCR', v)
    redis.call('EXPIRE', v, tonumber(ARGV[8]))
  end
end
local fields = {}
for i = 12, #ARGV do fields[#fields + 1] = ARGV[i] end
return redis.call('XADD', KEYS[1], '*', unpack(fields))
"#;

/// Counters a finalize adds to on the request path.
#[derive(Debug, Default, Clone, PartialEq)]
pub struct Counters {
    /// `rl:budget:<id>:pending:<period>` hashes of the budgets the call counts against.
    pub budget_keys: Vec<String>,
    /// The call's estimated cost (USD, 8 decimals); None leaves the budgets alone.
    pub cost_usd: Option<String>,
    /// The route's daily and monthly cost-cap token hashes.
    pub costcap_keys: Vec<String>,
    pub input_tokens: i64,
    pub output_tokens: i64,
}

impl Counters {
    /// Counters for one finished call: priced with the step's rates from the preflight
    /// spend plan (`input_per_1m` / `output_per_1m`), the route's cost-cap keys for
    /// today (UTC) when it used tokens.
    pub fn for_call(
        workspace_id: &str,
        route_id: &str,
        usage: Option<&Value>,
        plan_step: Option<&Value>,
    ) -> Self {
        let tokens = |name: &str| {
            usage
                .and_then(|u| u.get(name))
                .and_then(|v| v.as_i64())
                .unwrap_or(0)
                .max(0)
        };
        let (input_tokens, output_tokens) = (tokens("prompt_tokens"), tokens("completion_tokens"));
        let mut counters = Counters {
            input_tokens,
            output_tokens,
            ..Default::default()
        };
        if input_tokens > 0 || output_tokens > 0 {
            let now = Utc::now();
            let base = format!("rl:costcap:{}:{}", workspace_id, route_id);
            counters.costcap_keys = vec![
                format!("{}:d:{}", base, now.format("%Y%m%d")),
                format!("{}:m:{}", base, now.format("%Y%m")),
            ];
        }
        if let Some(step) = plan_step {
            let rate = |name: &str| {
                step.get(name).and_then(|v| match v {
                    Value::String(s) => s.parse::<f64>().ok(),
                    Value::Number(n) => n.as_f64(),
                    _ => None,
                })
            };
            if let (Some(rate_in), Some(rate_out)) = (rate("input_per_1m"), rate("output_per_1m")) {
                let cost =
                    (input_tokens as f64 * rate_in + output_tokens as f64 * rate_out) / 1_000_000.0;
                let keys: Vec<String> = step
                    .get("budget_keys")
                    .and_then(|v| v.as_array())
                    .map(|a| {
                        a.iter()
                            .filter_map(|k| k.as_str())
                            .filter(|k| k.starts_with("rl:budget:") && k.contains(":pending:"))
                            .map(str::to_string)
                            .collect()
                    })
                    .unwrap_or_default();
                if cost > 0.0 && !keys.is_empty() {
                    counters.cost_usd = Some(format!("{:.8}", cost));
                    counters.budget_keys = keys;
                }
            }
        }
        counters
    }

    /// What the writer needs to clear once the durable write lands (the entry's
    /// `counters` field). Budget keys only when spend was added.
    pub fn applied_json(&self) -> String {
        let budget_keys: &[String] = if self.cost_usd.is_some() {
            &self.budget_keys
        } else {
            &[]
        };
        json!({"budget_keys": budget_keys, "costcap_keys": self.costcap_keys}).to_string()
    }
}

pub struct WriteStream {
    client: redis::Client,
    conn: RwLock<Option<ConnectionManager>>,
    pub stream: String,
    max_len: u64,
    timeout: Duration,
    require_durable: bool,
    /// Redis is reachable and durable enough to hold writes.
    healthy: AtomicBool,
    /// Skip the stream until this instant after a failed write.
    backoff_until: Mutex<Option<Instant>>,
    reason: Mutex<String>,
    script: redis::Script,
    pub queued: AtomicU64,
    pub fallbacks: AtomicU64,
}

impl WriteStream {
    /// From the environment; None when the write stream is off
    /// (`RUNLEDGER_GATEWAY_WRITE_MODE=sync`) or no Redis URL is set.
    pub fn from_env() -> Option<Arc<Self>> {
        let mode = std::env::var("RUNLEDGER_GATEWAY_WRITE_MODE")
            .unwrap_or_else(|_| "stream".to_string())
            .to_lowercase();
        if mode == "sync" {
            info!("write path: synchronous (RUNLEDGER_GATEWAY_WRITE_MODE=sync)");
            return None;
        }
        let url = std::env::var("RUNLEDGER_GATEWAY_REDIS_URL")
            .or_else(|_| std::env::var("REDIS_URL"))
            .ok()
            .filter(|v| !v.is_empty());
        let Some(url) = url else {
            info!("write path: synchronous (no RUNLEDGER_GATEWAY_REDIS_URL)");
            return None;
        };
        let env_u64 = |name: &str, default: u64| {
            std::env::var(name)
                .ok()
                .and_then(|v| v.parse::<u64>().ok())
                .filter(|v| *v > 0)
                .unwrap_or(default)
        };
        let stream = std::env::var("RUNLEDGER_GATEWAY_WRITE_STREAM")
            .ok()
            .filter(|v| !v.is_empty())
            .unwrap_or_else(|| "rl:gateway:writes".to_string());
        let require_durable = std::env::var("RUNLEDGER_GATEWAY_WRITE_REQUIRE_DURABLE_REDIS")
            .map(|v| !matches!(v.to_lowercase().as_str(), "0" | "false" | "no" | "off"))
            .unwrap_or(true);
        match Self::new(
            &url,
            stream,
            env_u64("RUNLEDGER_GATEWAY_WRITE_STREAM_MAX_LEN", 20_000),
            Duration::from_millis(env_u64("RUNLEDGER_GATEWAY_WRITE_TIMEOUT_MS", 250)),
            require_durable,
        ) {
            Ok(writes) => Some(writes),
            Err(err) => {
                warn!("write path: synchronous (bad Redis URL: {})", err);
                None
            }
        }
    }

    pub fn new(
        url: &str,
        stream: String,
        max_len: u64,
        timeout: Duration,
        require_durable: bool,
    ) -> Result<Arc<Self>, String> {
        let client = redis::Client::open(url).map_err(|err| err.to_string())?;
        Ok(Arc::new(WriteStream {
            client,
            conn: RwLock::new(None),
            stream,
            max_len,
            timeout,
            require_durable,
            healthy: AtomicBool::new(false),
            backoff_until: Mutex::new(None),
            reason: Mutex::new("starting".to_string()),
            script: redis::Script::new(EMIT_SCRIPT),
            queued: AtomicU64::new(0),
            fallbacks: AtomicU64::new(0),
        }))
    }

    /// Whether a write should try the stream now.
    pub fn available(&self) -> bool {
        if !self.healthy.load(Ordering::Relaxed) {
            return false;
        }
        match *self.backoff_until.lock().unwrap() {
            Some(until) => Instant::now() >= until,
            None => true,
        }
    }

    pub fn mode(&self) -> &'static str {
        if self.available() {
            "stream"
        } else {
            "sync_fallback"
        }
    }

    fn set_state(&self, healthy: bool, reason: String) {
        let was = self.healthy.swap(healthy, Ordering::Relaxed);
        let mut current = self.reason.lock().unwrap();
        if was != healthy || *current != reason {
            if healthy {
                info!("write path: stream {} ({})", self.stream, reason);
            } else {
                warn!(
                    "write path: synchronous fallback ({}); finalize, route-result and mirror call the API",
                    reason
                );
            }
        }
        *current = reason;
    }

    /// Check Redis every few seconds: connect, and require AOF and a non-evicting
    /// policy for keys without a TTL (unless explicitly not required).
    pub fn spawn_monitor(self: &Arc<Self>) {
        let this = self.clone();
        tokio::spawn(async move {
            loop {
                this.check().await;
                tokio::time::sleep(BACKOFF).await;
            }
        });
    }

    async fn connection(&self) -> Option<ConnectionManager> {
        if let Some(conn) = self.conn.read().unwrap().as_ref() {
            return Some(conn.clone());
        }
        // Short connect timeout and few retries: a Redis that is down (or came back on
        // another address) must not hold the monitor for minutes.
        let config = ConnectionManagerConfig::new()
            .set_connection_timeout(Duration::from_secs(1))
            .set_number_of_retries(2)
            .set_max_delay(1000);
        let conn = tokio::time::timeout(
            Duration::from_secs(3),
            ConnectionManager::new_with_config(self.client.clone(), config),
        )
        .await
        .ok()?
        .ok()?;
        *self.conn.write().unwrap() = Some(conn.clone());
        Some(conn)
    }

    pub async fn check(&self) {
        let Some(mut conn) = self.connection().await else {
            self.set_state(false, "Redis unreachable".to_string());
            return;
        };
        let info: Result<String, _> = tokio::time::timeout(
            Duration::from_secs(2),
            redis::cmd("INFO")
                .arg("persistence")
                .arg("memory")
                .query_async(&mut conn),
        )
        .await
        .unwrap_or_else(|_| {
            Err(redis::RedisError::from((
                redis::ErrorKind::IoError,
                "timeout",
            )))
        });
        let info = match info {
            Ok(info) => info,
            Err(err) => {
                // Rebuild the connection on the next check (fresh DNS lookup and connect)
                // instead of waiting for this manager's own reconnect.
                *self.conn.write().unwrap() = None;
                self.set_state(false, format!("Redis INFO failed: {}", err));
                return;
            }
        };
        match durability_problem(&info) {
            Some(problem) if self.require_durable => self.set_state(false, problem),
            Some(problem) => self.set_state(true, format!("durability not required: {}", problem)),
            None => self.set_state(
                true,
                "Redis durable (AOF, no eviction of the stream)".to_string(),
            ),
        }
        *self.backoff_until.lock().unwrap() = None;
    }

    /// Queue one write. Err means the caller must make the synchronous call instead.
    pub async fn emit(
        &self,
        kind: &str,
        event_id: &str,
        body: &Value,
        counters: Option<&Counters>,
    ) -> Result<String, String> {
        if !self.available() {
            self.fallbacks.fetch_add(1, Ordering::Relaxed);
            return Err(format!(
                "write stream unavailable: {}",
                self.reason.lock().unwrap()
            ));
        }
        let result = self.try_emit(kind, event_id, body, counters).await;
        match &result {
            Ok(_) => {
                self.queued.fetch_add(1, Ordering::Relaxed);
            }
            Err(err) => {
                self.fallbacks.fetch_add(1, Ordering::Relaxed);
                *self.backoff_until.lock().unwrap() = Some(Instant::now() + BACKOFF);
                if err.contains("FULL") {
                    warn!(
                        "write path: stream at its bound ({}), writing synchronously",
                        self.max_len
                    );
                } else {
                    // A dead connection is rebuilt by the monitor.
                    *self.conn.write().unwrap() = None;
                    warn!("write path: XADD failed ({}), writing synchronously", err);
                }
                *self.reason.lock().unwrap() = format!("last write failed: {}", err);
            }
        }
        result
    }

    async fn try_emit(
        &self,
        kind: &str,
        event_id: &str,
        body: &Value,
        counters: Option<&Counters>,
    ) -> Result<String, String> {
        let mut conn = self
            .conn
            .read()
            .unwrap()
            .as_ref()
            .cloned()
            .ok_or_else(|| "not connected".to_string())?;
        let at_ms = Utc::now().timestamp_millis();
        let empty = Counters::default();
        let c = counters.unwrap_or(&empty);
        let budget_keys: &[String] = if c.cost_usd.is_some() {
            &c.budget_keys
        } else {
            &[]
        };
        let mut invocation = self.script.prepare_invoke();
        invocation.key(&self.stream);
        for key in budget_keys {
            invocation.key(key);
        }
        for key in &c.costcap_keys {
            invocation.key(key);
        }
        invocation
            .arg(self.max_len)
            .arg(budget_keys.len())
            .arg(event_id)
            .arg(c.cost_usd.clone().unwrap_or_default())
            .arg(at_ms)
            .arg(c.input_tokens)
            .arg(c.output_tokens)
            .arg(COSTCAP_SEED_TTL_S)
            .arg(COSTCAP_MARKER_TTL_S)
            .arg(format!("{:.3}", at_ms as f64 / 1000.0))
            .arg(PENDING_TTL_S)
            .arg("kind")
            .arg(kind)
            .arg("event_id")
            .arg(event_id)
            .arg("at_ms")
            .arg(at_ms.to_string())
            .arg("body")
            .arg(body.to_string());
        if counters.is_some() {
            invocation.arg("counters").arg(c.applied_json());
        }
        tokio::time::timeout(self.timeout, invocation.invoke_async::<String>(&mut conn))
            .await
            .map_err(|_| format!("timed out after {} ms", self.timeout.as_millis()))?
            .map_err(|err| err.to_string())
    }

    pub fn status_json(&self) -> Value {
        json!({
            "mode": self.mode(),
            "stream": self.stream,
            "max_len": self.max_len,
            "redis_healthy": self.healthy.load(Ordering::Relaxed),
            "reason": self.reason.lock().unwrap().clone(),
            "queued": self.queued.load(Ordering::Relaxed),
            "sync_fallbacks": self.fallbacks.load(Ordering::Relaxed),
        })
    }
}

/// Why Redis can't hold the write stream safely, from `INFO persistence` + `memory`:
/// None when AOF is on and keys without a TTL are never evicted.
pub fn durability_problem(info: &str) -> Option<String> {
    let field = |name: &str| {
        info.lines()
            .find_map(|line| line.trim().strip_prefix(&format!("{}:", name)))
            .map(|v| v.trim().to_string())
    };
    if field("aof_enabled").as_deref() != Some("1") {
        return Some(
            "Redis AOF is off (appendonly no): a crash would lose queued writes".to_string(),
        );
    }
    let policy = field("maxmemory_policy").unwrap_or_default();
    if !(policy == "noeviction" || policy.starts_with("volatile-")) {
        return Some(format!(
            "Redis maxmemory-policy {} can evict the write stream",
            if policy.is_empty() {
                "unknown"
            } else {
                &policy
            }
        ));
    }
    None
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn durable_redis_needs_aof_and_no_eviction_of_persistent_keys() {
        let ok = "# Persistence\r\naof_enabled:1\r\n# Memory\r\nmaxmemory_policy:volatile-lru\r\n";
        assert_eq!(durability_problem(ok), None);
        let noeviction = "aof_enabled:1\nmaxmemory_policy:noeviction\n";
        assert_eq!(durability_problem(noeviction), None);
        let no_aof = "aof_enabled:0\nmaxmemory_policy:noeviction\n";
        assert!(durability_problem(no_aof).unwrap().contains("AOF"));
        let lru = "aof_enabled:1\nmaxmemory_policy:allkeys-lru\n";
        assert!(durability_problem(lru).unwrap().contains("allkeys-lru"));
    }

    #[test]
    fn counters_price_the_call_and_name_the_route_cost_cap_keys() {
        let usage = json!({"prompt_tokens": 1000, "completion_tokens": 500});
        let step = json!({
            "input_per_1m": "2.50",
            "output_per_1m": "10",
            "budget_keys": ["rl:budget:b1:pending:2026-12", "not-a-budget-key"]
        });
        let c = Counters::for_call("ws", "route", Some(&usage), Some(&step));
        // 1000 * 2.5 / 1e6 + 500 * 10 / 1e6 = 0.0025 + 0.005
        assert_eq!(c.cost_usd.as_deref(), Some("0.00750000"));
        assert_eq!(
            c.budget_keys,
            vec!["rl:budget:b1:pending:2026-12".to_string()]
        );
        assert_eq!(c.costcap_keys.len(), 2);
        assert!(c.costcap_keys[0].starts_with("rl:costcap:ws:route:d:"));
        assert!(c.costcap_keys[1].starts_with("rl:costcap:ws:route:m:"));
        let applied: Value = serde_json::from_str(&c.applied_json()).unwrap();
        assert_eq!(applied["budget_keys"].as_array().unwrap().len(), 1);
    }

    #[test]
    fn no_price_or_no_usage_adds_no_spend() {
        let step = json!({"budget_keys": ["rl:budget:b1:pending:2026-12"]});
        let usage = json!({"prompt_tokens": 10, "completion_tokens": 5});
        let unpriced = Counters::for_call("ws", "r", Some(&usage), Some(&step));
        assert_eq!(unpriced.cost_usd, None);
        assert!(unpriced.budget_keys.is_empty());
        assert_eq!(unpriced.costcap_keys.len(), 2);
        let applied: Value = serde_json::from_str(&unpriced.applied_json()).unwrap();
        assert!(applied["budget_keys"].as_array().unwrap().is_empty());
        let no_usage = Counters::for_call("ws", "r", None, None);
        assert!(no_usage.costcap_keys.is_empty());
        assert_eq!(no_usage.input_tokens, 0);
    }
}
