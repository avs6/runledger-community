//! The Redis counters a decision reads, and the plan that commits its changes.
//!
//! Every key and member format here is the Python preflight's, so both engines share
//! one set of counters (a request counts once, whichever engine decided it):
//!
//! * tier RPM/TPM: weighted sliding windows `rl:tier:rpm:<key>` / `rl:tier:tpm:<key>`
//!   (members `"<ts>:<weight>:<nonce>"`, `budget_tier_enforcement._WEIGHTED_WINDOW`),
//!   and the TPM reservation `rl:tier:tpm_res:<request_id>`;
//! * per-route RPM: `rl:gateway:rpm:<ws>:<route>:<subject>` (`gateway_controls._RPM_SCRIPT`);
//! * budget spend: `rl:budget:<id>:spend:<period>` plus the pending hash
//!   `rl:budget:<id>:pending:<period>` (`budgets._READ_SPEND`), and the throttle counter
//!   `rl:budget:<id>:throttle:<epoch minute>`;
//! * key tier spend verdict `rl:tier:<ws>:<key>`, runaway holds
//!   `rl:workspace:<ws>:runaway_holds`, route cost-cap hashes `rl:costcap:...` and the
//!   route health mirror `runledger:gw:route_health:<ws>`.
//!
//! A decision only reads while it decides (so a shadow decision changes nothing).
//! Everything Python would have changed is collected in a [`Plan`] and applied by one
//! Lua script that re-checks each read the decision depended on and applies all of it
//! or nothing: when another request moved a counter in between, the script refuses and
//! the request takes the Python preflight instead (`counter_race`).

use redis::aio::ConnectionManager;
use redis::RedisError;
use serde_json::{json, Value};

pub const WINDOW_MS: i64 = 60_000;

pub struct Io {
    pub conn: ConnectionManager,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct WindowPeek {
    pub allowed: bool,
    /// Milliseconds until a slot frees (the refusal's Retry-After), 0 when allowed.
    pub retry_ms: i64,
}

fn member_weight(member: &str) -> f64 {
    // Lua: tonumber(string.match(member, '^[^:]+:([^:]+):')) or 1
    let mut parts = member.splitn(3, ':');
    let (first, second, rest) = (parts.next(), parts.next(), parts.next());
    match (first, second, rest) {
        (Some(f), Some(s), Some(_)) if !f.is_empty() && !s.is_empty() => {
            s.trim().parse::<f64>().unwrap_or(1.0)
        }
        _ => 1.0,
    }
}

/// Lua number → Redis integer reply (truncated toward zero).
fn lua_int(f: f64) -> i64 {
    f.trunc() as i64
}

impl Io {
    async fn window(&mut self, key: &str, now_ms: i64) -> Result<Vec<(String, f64)>, RedisError> {
        // Members still inside the window: ZREMRANGEBYSCORE(-inf, now - window) leaves
        // score > now - window.
        redis::cmd("ZRANGEBYSCORE")
            .arg(key)
            .arg(format!("({}", now_ms - WINDOW_MS))
            .arg("+inf")
            .arg("WITHSCORES")
            .query_async(&mut self.conn)
            .await
    }

    /// `_WEIGHTED_WINDOW` without taking: would `weight` fit under `limit`?
    pub async fn peek_weighted(
        &mut self,
        key: &str,
        now_ms: i64,
        limit: i64,
        weight: i64,
    ) -> Result<WindowPeek, RedisError> {
        let members = self.window(key, now_ms).await?;
        let used: f64 = members.iter().map(|(m, _)| member_weight(m)).sum();
        if used + weight as f64 > limit as f64 {
            let retry = members
                .first()
                .map(|(_, score)| lua_int(score + WINDOW_MS as f64 - now_ms as f64))
                .unwrap_or(WINDOW_MS);
            return Ok(WindowPeek {
                allowed: false,
                retry_ms: retry,
            });
        }
        Ok(WindowPeek {
            allowed: true,
            retry_ms: 0,
        })
    }

    /// `_RPM_SCRIPT` without consuming.
    pub async fn peek_rpm(
        &mut self,
        key: &str,
        now_ms: i64,
        limit: i64,
    ) -> Result<WindowPeek, RedisError> {
        let members = self.window(key, now_ms).await?;
        if members.len() as i64 >= limit {
            let retry = members
                .first()
                .map(|(_, score)| lua_int(score + WINDOW_MS as f64 - now_ms as f64))
                .unwrap_or(WINDOW_MS);
            return Ok(WindowPeek {
                allowed: false,
                retry_ms: retry,
            });
        }
        Ok(WindowPeek {
            allowed: true,
            retry_ms: 0,
        })
    }

    pub async fn get(&mut self, key: &str) -> Result<Option<String>, RedisError> {
        redis::cmd("GET").arg(key).query_async(&mut self.conn).await
    }

    /// `budgets._READ_SPEND`: (cached period total, pending sum as "%.8f").
    pub async fn read_spend(
        &mut self,
        spend_key: &str,
        pending_key: &str,
    ) -> Result<(Option<String>, String), RedisError> {
        let (cached, pending): (Option<String>, Vec<String>) = redis::pipe()
            .cmd("GET")
            .arg(spend_key)
            .cmd("HVALS")
            .arg(pending_key)
            .query_async(&mut self.conn)
            .await?;
        let mut sum = 0f64;
        for item in pending {
            let head = item.split(':').next().unwrap_or("");
            sum += head.trim().parse::<f64>().unwrap_or(0.0);
        }
        Ok((cached, format!("{:.8}", sum)))
    }

    pub async fn hmget_in_out(
        &mut self,
        key: &str,
    ) -> Result<(Option<String>, Option<String>), RedisError> {
        redis::cmd("HMGET")
            .arg(key)
            .arg("in")
            .arg("out")
            .query_async(&mut self.conn)
            .await
    }

    pub async fn hgetall(
        &mut self,
        key: &str,
    ) -> Result<std::collections::HashMap<String, String>, RedisError> {
        redis::cmd("HGETALL")
            .arg(key)
            .query_async(&mut self.conn)
            .await
    }
}

// ── The commit plan ──────────────────────────────────────────────────────────

/// One change (or one re-check) the commit script performs.
#[derive(Debug, Clone, PartialEq)]
pub enum Op {
    /// `_WEIGHTED_WINDOW`: expect the take to be allowed (and take it) or refused.
    Weighted {
        key: String,
        now_ms: i64,
        limit: i64,
        weight: i64,
        member: String,
        take: bool,
    },
    /// `_RPM_SCRIPT`: expect allowed (consume or just check) or refused.
    Rpm {
        key: String,
        now_ms: i64,
        limit: i64,
        member: String,
        expect_allowed: bool,
        consume: bool,
    },
    /// `check_budget_throttle`: INCR (+EXPIRE 60 on the first hit); expect over or not.
    Throttle { key: String, limit: i64, over: bool },
    /// SET key value PX ms.
    Set { key: String, value: String, px: i64 },
}

#[derive(Debug, Clone, Default, PartialEq)]
pub struct Plan {
    pub ops: Vec<Op>,
}

/// KEYS = one per op; ARGV[1] = JSON list of op specs. Phase one re-checks every op
/// against the live counters (a refusal returns 0 and changes nothing); phase two
/// applies them. Returns 1 when applied.
pub const COMMIT_SCRIPT: &str = r#"
local ops = cjson.decode(ARGV[1])
local function window_used(key, now, window, weighted)
  redis.call('ZREMRANGEBYSCORE', key, '-inf', now - window)
  local members = redis.call('ZRANGE', key, 0, -1, 'WITHSCORES')
  local used = 0
  if weighted then
    for i = 1, #members, 2 do
      local n = tonumber(string.match(members[i], '^[^:]+:([^:]+):'))
      used = used + (n or 1)
    end
  else
    used = #members / 2
  end
  return used
end
for i, op in ipairs(ops) do
  local key = KEYS[i]
  if op.t == 'w' then
    local used = window_used(key, op.now, op.win, true)
    local ok = used + op.weight <= op.limit
    if ok ~= op.take then return 0 end
  elseif op.t == 'r' then
    local used = window_used(key, op.now, op.win, false)
    local ok = used < op.limit
    if ok ~= op.ok then return 0 end
  elseif op.t == 'i' then
    local cur = tonumber(redis.call('GET', key) or '0') or 0
    if (cur + 1 > op.limit) ~= op.over then return 0 end
  end
end
for i, op in ipairs(ops) do
  local key = KEYS[i]
  if op.t == 'w' and op.take then
    redis.call('ZADD', key, op.now, op.member)
    redis.call('PEXPIRE', key, op.win)
  elseif op.t == 'r' and op.consume and op.ok then
    redis.call('ZADD', key, op.now, op.member)
    redis.call('PEXPIRE', key, op.win)
  elseif op.t == 'i' then
    local n = redis.call('INCR', key)
    if n == 1 then redis.call('EXPIRE', key, 60) end
  elseif op.t == 's' then
    redis.call('SET', key, op.value, 'PX', op.px)
  end
end
return 1
"#;

impl Plan {
    pub fn is_empty(&self) -> bool {
        self.ops.is_empty()
    }

    fn spec(&self) -> (Vec<String>, String) {
        let mut keys = Vec::with_capacity(self.ops.len());
        let mut specs = Vec::with_capacity(self.ops.len());
        for op in &self.ops {
            match op {
                Op::Weighted {
                    key,
                    now_ms,
                    limit,
                    weight,
                    member,
                    take,
                } => {
                    keys.push(key.clone());
                    specs.push(
                        json!({"t": "w", "now": now_ms, "win": WINDOW_MS, "limit": limit,
                        "weight": weight, "member": member, "take": take}),
                    );
                }
                Op::Rpm {
                    key,
                    now_ms,
                    limit,
                    member,
                    expect_allowed,
                    consume,
                } => {
                    keys.push(key.clone());
                    specs.push(
                        json!({"t": "r", "now": now_ms, "win": WINDOW_MS, "limit": limit,
                        "member": member, "ok": expect_allowed, "consume": consume}),
                    );
                }
                Op::Throttle { key, limit, over } => {
                    keys.push(key.clone());
                    specs.push(json!({"t": "i", "limit": limit, "over": over}));
                }
                Op::Set { key, value, px } => {
                    keys.push(key.clone());
                    specs.push(json!({"t": "s", "value": value, "px": px}));
                }
            }
        }
        (keys, Value::Array(specs).to_string())
    }

    /// Apply the plan atomically. Ok(false) when a counter moved since the decision.
    pub async fn commit(&self, io: &mut Io) -> Result<bool, RedisError> {
        if self.ops.is_empty() {
            return Ok(true);
        }
        let (keys, argv) = self.spec();
        let script = redis::Script::new(COMMIT_SCRIPT);
        let mut invocation = script.prepare_invoke();
        for key in &keys {
            invocation.key(key);
        }
        invocation.arg(argv);
        let applied: i64 = invocation.invoke_async(&mut io.conn).await?;
        Ok(applied == 1)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn member_weights() {
        assert_eq!(member_weight("1700000000000:5:abcd1234"), 5.0);
        assert_eq!(member_weight("1700000000000:-3:abcd"), -3.0);
        assert_eq!(member_weight("garbage"), 1.0);
    }
}
