---
title: "Infrastructure hardening"
description: "Network exposure, internal tokens, TLS and production checks for a self-hosted stack."
---

RunLedger ships infrastructure-hardening checks for local and self-hosted
environments. The application exposes the settings and policy
signals; storage, lifecycle, durability, and TLS remain infrastructure choices.

## Redis durability plan

Since W5-D, compose runs Redis **durable** by default: append-only persistence on
(`appendfsync everysec`) and `maxmemory-policy volatile-lru`, so keys without a TTL
(Celery queues, the gateway write stream) are never evicted while caches still are.
gateway-rs queues its post-call writes on a Redis stream only when Redis is durable like
this; with AOF off or an `allkeys-*` policy it writes synchronously through the API
instead (see [Gateway async writes](/gateway/async-writes)).

To run Redis as a pure ephemeral cache again (the gateway then always writes
synchronously):

```bash
RUNLEDGER_REDIS_APPENDONLY=no \
RUNLEDGER_REDIS_MAXMEMORY_POLICY=allkeys-lru \
docker compose up -d
```

Supported settings:

- `RUNLEDGER_REDIS_APPENDONLY` (default `yes`)
- `RUNLEDGER_REDIS_APPENDFSYNC` (default `everysec`)
- `RUNLEDGER_REDIS_MAXMEMORY_POLICY` (default `volatile-lru`)
- `RUNLEDGER_REDIS_MAXMEMORY` (default `256mb`)
- `RUNLEDGER_REDIS_SAVE`

The Settings operator surface now shows whether Redis is still ephemeral or
running in a durable mode.

## ClickHouse evaluation

RunLedger does **not** enable ClickHouse by default.

Decision:

- Keep Postgres as the system of record.
- Keep Redis for queue/cache state only.
- Revisit ClickHouse only when event volume or dashboard/export pressure makes
  Postgres analytics a bottleneck.

Recommended trigger for reevaluation:

- sustained high-cardinality analytics
- tens of millions of provider/tool/request records per month
- material dashboard or export contention on Postgres

## Object lifecycle rules

Backup and compliance buckets should be lifecycle-managed outside the app.
RunLedger now exposes lifecycle intent through config and policy evaluation:

- `OBJECT_LIFECYCLE_ENABLED`
- `OBJECT_LIFECYCLE_DAYS`
- `OBJECT_LIFECYCLE_NONCURRENT_DAYS`

Suggested baseline:

- current objects: 90 days
- non-current versions: 30 days
- compliance exports: 365 days

## Compliance export storage

Compliance artifacts can be pointed at dedicated object storage with:

- `COMPLIANCE_EXPORT_ENABLED`
- `COMPLIANCE_EXPORT_BUCKET`
- `COMPLIANCE_EXPORT_PREFIX`
- `COMPLIANCE_EXPORT_STORAGE_CLASS`
- `COMPLIANCE_EXPORT_RETENTION_DAYS`

The app owns destination awareness; bucket policy, KMS policy, lifecycle, and
replication remain infrastructure concerns.

## Feature flags (removed)

`FEATURE_FLAGS` and `GET /settings/ops/feature-flags` were removed: the flags were only displayed and
gated nothing. Optional features are switched by their own settings (`BACKUP_ENABLED`,
`EMAIL_ENABLED`, the `streaming` compose profile, …).

## Abuse and rate protection

RunLedger has a dedicated **system** rate-limit tier alongside ingest,
analytics, and management tiers. Every tier is a sliding 60-second window keyed by
API key id (client IP for anonymous callers), and all are on by default — see
[Configuration](/deployment/configuration#rate-limits).

Settings:

- `ABUSE_PROTECTION_ENABLED`
- `INGEST_RATE_LIMIT_PER_MINUTE`
- `ANALYTICS_RATE_LIMIT_PER_MINUTE`
- `MANAGEMENT_RATE_LIMIT_PER_MINUTE`
- `SYSTEM_RATE_LIMIT_PER_MINUTE`

The `/admin/*` surface now uses the system tier, so bootstrap and admin-secret
operations are not left unthrottled.

## Infra policy evaluation

The Settings operator surface now includes bring-up policy evaluation via:

- `GET /settings/ops/policy-evaluation`

It evaluates:

- Redis durability mode
- object lifecycle configuration
- compliance export storage readiness
- abuse protection status
- metrics-token isolation
- local TLS posture
- current deployment profile

Mode is controlled through `INFRA_POLICY_ENFORCEMENT_MODE` and defaults to
`advisory`.

## Local TLS

For local HTTPS, the stack includes `runledger-caddy`, using
Caddy with internal certificates. It starts with `docker compose up -d`.

Endpoints:

- `https://runledger.localhost:3443`
- `https://api.runledger.localhost:8443`

The certificates come from Caddy's local CA, kept in the `caddy_data` volume, and Caddy does not
install that CA anywhere itself. Export `/data/caddy/pki/authorities/local/root.crt` from the container
(`docker compose cp runledger-caddy:/data/caddy/pki/authorities/local/root.crt .`) and trust it on the
machines that open these URLs. Automatic HTTPS stays on (only the port-80 redirect is off): turning it
off with `auto_https off` stops Caddy from issuing the internal certificates, and every handshake fails.

Config: `infra/Caddyfile` in the repository. The ops policy check `local_tls` reports whether it is on.

This is for local HTTPS, not production certificate management.

## Deployment profiles

`docker compose up -d` starts every service. The only optional profile is `streaming`
(Redpanda and its console, for Kafka export to the bundled broker):

```bash
docker compose up -d
docker compose --profile streaming up -d
```


## Internal endpoints and per-channel secrets

- **Caddy** (`infra/Caddyfile`) answers 404 for `/gateway/runtime/internal/*` and `/internal/*` on the
  public API host. gateway-rs and the MCP gateway reach the API over the compose network instead.
- **Separate secrets per channel**: set `GATEWAY_INTERNAL_TOKEN` (gateway-rs) and `MCP_INTERNAL_TOKEN`
  (MCP gateway). Once set, `ADMIN_SECRET` no longer authorizes the runtime channel, and the MCP token can
  only resolve API keys. The optimization microservices keep their own `INTERNAL_SERVICE_TOKEN`.

## Secrets at rest and logs

- Stored credentials are encrypted with `SECRETS_MASTER_KEY` (Fernet) or AWS KMS envelope encryption
  (`SECRETS_KMS_KEY_ID`); see [configuration](/deployment/configuration#rotating-the-secrets-master-key).
  The API never returns a stored secret: it sends `••••••••` and keeps the value when the mask is sent back.
- API logs pass through a redaction processor (passwords, tokens, API keys, e-mails, IPs, payloads), and
  SQL echo is off unless `SQL_ECHO=1`.

## Row-level security

Tenant tables carry a Postgres RLS policy keyed on the caller's org (and workspace, for workload keys).
It only takes effect when the API connects as a non-superuser role; see
[configuration](/deployment/configuration#database-role-and-row-level-security).
`apps/api/tests/test_security_pg.py` checks the policy and fuzzes every `GET /…/{id}` route with another
workspace's ids against a real Postgres.
