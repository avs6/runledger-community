# Golden decision tests

A golden case pins one gateway decision: **request + rule snapshot + counter state →
decision, status, headers and the `X-RunLedger-Decision` trace.** Every case runs against
the current Python preflight and must pass. The same cases are the acceptance test for a
second decision engine (the Rust hot path, W5-B): it plugs in through the
[engine contract](#engine-contract) below, without changes to the cases.

```bash
# A throwaway Postgres + Redis you own, migrated to head (never the shared stack):
export DATABASE_URL=postgresql+asyncpg://runledger:runledger@127.0.0.1:55433/runledger
export REDIS_URL=redis://127.0.0.1:56380/0
(cd apps/api && uv run alembic upgrade head)

uv run pytest tests/golden                                  # Python preflight
uv run pytest tests/golden -k acl                           # some cases
RUNLEDGER_GOLDEN_DUMP=1 uv run pytest tests/golden -s -k allow-basic   # print what the engine said
# The Rust engine (W5-B), built with the code gateway-rs runs:
cargo build --release --manifest-path apps/gateway-rs/Cargo.toml
uv run pytest tests/golden --golden-engine "cmd:apps/gateway-rs/target/release/golden-engine"
# ...and shadow parity: Rust decides without committing, Python decides the same state,
# and gateway-rs's shadow comparator must find the two full answers equal
uv run pytest tests/golden --golden-engine "cmd:apps/gateway-rs/target/release/golden-engine" --golden-parity
```

The tests skip when `DATABASE_URL` is unreachable (with `RUNLEDGER_GOLDEN_REQUIRE_DB=1` they
fail instead). CI runs them in the `golden` job on all three engines: Python, the Rust
`golden-engine` and `--golden-parity`.

## What a run does

For each case the harness ([`harness.py`](harness.py)):

1. **Materializes the snapshot fixture** as rows of a fresh tenant and workspace (API keys,
   routes, budgets, guardrails…), through the ORM, exactly as an operator's changes would
   land. Ids are random; the case names everything by `ref`.
2. **Builds and publishes the real snapshot** (`services/gateway_snapshot.publish_workspace`),
   reads the signed envelope back from Redis and checks its signature. Cases can assert
   which `requires_python` markers the snapshot carries.
3. **Sets the counter state** (budget spend, tier and per-route RPM windows, runaway
   holds) in Redis/Postgres through the functions the API itself uses, so a second engine
   reading Redis sees exactly what Python saw.
4. **Asks the engine to decide**, normalizes the answer (every UUID back to its `ref`) and
   compares it with `expect`.
5. **Removes the tenant**, its users and its Redis snapshot.

## Case format

Cases live in `cases/*.json` as `{"cases": [ ... ]}`. Ids are unique across files.

```jsonc
{
  "id": "deny-tier-rpm-at-limit",
  "description": "Tier RPM: window full, 429 tier_rpm with Retry-After.",
  "snapshot": {                       // rows to create; every list is optional
    "workspace": {"guardrail_bypass": false},
    "trusted_proxies": ["10.0.0.0/8"],  // TRUSTED_PROXIES for this case (also in the snapshot)
    "users": [{"ref": "user_a"}],
    "budget_tiers": [{"ref": "tier", "name": "bronze", "rpm_limit": 3}],
    "api_keys": [{"ref": "key", "budget_tier": "tier", "user": "user_a"}],
    "access_groups": [{"ref": "grp", "name": "ops", "members": ["user_a"]}],
    "routing_groups": [{"ref": "g", "alias": "chat", "name": "g", "strategy_type": "priority"}],
    "routes": [{"ref": "r1", "alias": "chat", "provider": "openai", "target_model": "m",
                "priority": 1, "routing_group": "g", "cooldown": false}],
    "routing_policies": [{"alias": "chat", "policy_type": "cost_optimized"}],
    "ip_acl": [{"cidr": "203.0.113.0/24", "action": "allow", "priority": 10,
                "api_key": "key", "access_group": "grp"}],
    "budgets": [{"ref": "b", "scope_type": "api_key", "scope": "key", "period_type": "daily",
                 "limit_usd": 1, "action": "downgrade", "downgrade_to_model": "m-mini"}],
    "guardrails": [{"ref": "gf", "name": "fin", "rule_type": "builtin_filter",
                    "template_id": "denied_financial_advice", "mode": "pre_call",
                    "severity": "high", "status": "active"}],
    "partner_guardrails": [], "agents": [], "tool_policies": [], "auto_tag_rules": [],
    "required_metadata": {"fields": ["workflow"], "mode": "reject"},
    "cache_profile": {"name": "golden", "is_enabled": false}   // default: off
  },
  "counters": {
    "budget_spend": {"b": 5},                         // USD spent this period
    "tier_rpm_used": {"key": 3}, "tier_tpm_used": {"key": 999},
    "route_rpm_used": {"r1": {"subject": "key:key", "count": 2, "limit": 2}},
    "runaway_holds": [{"subject_type": "run", "subject_id": "run-42"}],
    // exact-cache entries, stored with store_cache (Postgres and the Redis mirror) under
    // the key this request body makes
    "cache_entries": [{"body": {"model": "chat", "messages": [{"role": "user", "content": "hello"}], "cache": true},
                       "model": "m", "response": {"choices": []}, "prompt_tokens": 5, "completion_tokens": 2}]
  },
  "request": {
    "api_key": "key",                 // or "raw_key": "…" for an unknown key
    "peer_ip": "203.0.113.10", "x_forwarded_for": null,
    "end_user_id": null, "tags_header": null, "region_header": null,
    "body": {"model": "chat", "messages": [{"role": "user", "content": "hello"}], "cache": false}
  },
  "expect": {
    "outcome": "deny", "status": 429,
    "detail": "Budget tier 'bronze' allows 3 requests/min",
    "headers": {"x-runledger-limit-reason": "tier_rpm"},
    "snapshot_markers": ["custom_guardrail_logic", "request:tool_policies"],
    "snapshot_markers_absent": ["route_cost_cap"],
    "rust": {"fallback": "custom_guardrail_logic"}   // omit (= "decide") when Rust must decide
  }
}
```

Field values other than `ref`, `routing_group`, `budget_tier`, `user`, `api_key`,
`access_group`, `scope`, `members` and `cooldown` are model columns, passed as is.

**Comparison.** Objects are compared on the keys the case names (a subset), lists and
scalars exactly. `<key>_contains` checks a substring. The normalized decision has these
keys:

| outcome | keys |
| --- | --- |
| `allow` (200) | `route_alias`, `decision_reason`, `decision_header` (the `X-RunLedger-Decision` value), `steps` (`route`, `alias`, `trigger` = primary / configured / request / policy, `provider`, `target_model`), `missing_metadata`, `request_tags`, `prepared_messages`, `effective_tools`, `buffer_stream`, `guardrails_enabled`, `trace` (`route`, `budget`, `guardrail`, `cache`, `skipped_routes`) |
| `deny` (4xx/5xx) | `status`, `detail`, `headers` (lower-case `x-*` and `retry-after`) |
| `hold` (202) | as deny (a tool approval hold) |
| `fallback` | `fallback_reason`: only a non-Python engine may answer this |

**`snapshot_markers`** are `requires_python[].reason` values of non-request scope, and
`request:<reason>` for the static request-scoped ones (see
`docs/gateway/rule-snapshot.mdx`).

**`rust`.** Python always decides. Another engine must answer
`{"outcome": "fallback", "fallback_reason": "<reason>"}` where the case says
`"rust": {"fallback": "<reason>"}`, and must match `expect` exactly everywhere else. A
fallback the case does not allow is a failure, and so is deciding where the case says to
fall back.

## Engine contract

`--golden-engine` (or `RUNLEDGER_GOLDEN_ENGINE`) is `python` (default) or
`cmd:<command>`. A command engine is started once per case with one JSON document on
stdin and must print one JSON document on stdout, exit 0 (non-zero fails the case with
its stderr).

stdin:

```jsonc
{
  "contract": 1,
  "case_id": "deny-tier-rpm-at-limit",
  "snapshot": { /* the signed envelope exactly as in Redis / GET /gateway/runtime/internal/snapshot:
                   schema, schema_version, workspace_id, version, built_at,
                   content_hash, signature, body (canonical JSON text) */ },
  "request": {
    "raw_key": "rl_dev_…",            // the bearer token; hash it with the API key pepper
    "peer_ip": "10.0.0.5", "x_forwarded_for": "198.51.100.7, 203.0.113.10",
    "end_user_id": null, "tags_header": null, "region_header": null,
    "body": { /* the OpenAI-style request body */ }
  },
  "redis_url": "redis://127.0.0.1:56380/0",   // counters: tier windows, budget spend, RPM, holds
  "now": "2026-12-08T16:00:00+00:00"
}
```

The engine resolves the client address from `peer_ip` / `x_forwarded_for` with the
snapshot's `deployment.trusted_proxies` (same walk as `services/security.get_client_ip`),
verifies the signature with the gateway signing secret, and reads counters from Redis
under the same keys the Python services use. It must not touch Postgres.

stdout, one of:

```jsonc
{"outcome": "allow", "route_alias": "chat", "decision_reason": "…", "decision_header": "cache=off; budget=ok; guardrail=pass",
 "execution_steps": [{"route_id": "…", "alias": "chat", "trigger": "primary", "provider": "openai", "target_model": "m"}],
 "missing_metadata": [], "request_tags": [], "prepared_messages": [...], "effective_tools": null,
 "buffer_stream": false, "guardrails_enabled": true,
 "decision": {"route": {...}, "budget": {...}, "guardrail": {...}, "cache": {...}, "skipped_routes": [...]}}
{"outcome": "deny", "status": 429, "detail": "…", "headers": {"Retry-After": "12", "X-RunLedger-Limit-Reason": "tier_rpm"}}
{"outcome": "fallback", "fallback_reason": "custom_guardrail_logic"}
```

The allow shape is the subset of `GatewayRuntimePreflightResponse` the harness compares,
so an engine can return its preflight response as is. Route ids are the real UUIDs from
the snapshot; the harness maps them back to refs.

With `--golden-parity` (or `RUNLEDGER_GOLDEN_PARITY=1`) the stdin document also carries
`"dry_run": true` (decide, but commit no counter change), and the engine is called a second
time per decided case with `{"contract": 1, "mode": "compare", "rust": <its answer>,
"python": {"status", "body", "headers"}}`; it prints `{"mismatches": [paths]}`, which must be
empty.

## Adding a case

Add it to the file for its area (`allow`, `fallback_order`, `access`, `limits`,
`guardrails`, `agents`, `python_only`), run it with `RUNLEDGER_GOLDEN_DUMP=1 -s`, and check
the observed decision against the code before writing `expect`: a golden case records
what the preflight does, so a surprising answer is a finding, not an expectation to copy.
