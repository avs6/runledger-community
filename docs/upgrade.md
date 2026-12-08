---
title: "Upgrades"
description: "Upgrade a RunLedger deployment without downtime: order, migrations and rollback."
---

RunLedger uses Alembic for database migrations and supports zero-downtime upgrades for most schema changes. This guide explains the strategy, constraints, and step-by-step procedure.

## Upgrading to 1.0.0-beta.2 (Waves 0–3)

From `v1beta1` images:

1. **Set the new production secrets** before upgrading: `SECRETS_MASTER_KEY`, `GATEWAY_INTERNAL_TOKEN` and
   `MCP_INTERNAL_TOKEN` (the Helm chart refuses to render in production without them), and give gateway-rs and
   mcp-gateway the same tokens. See [Configuration](/deployment/configuration).
2. **Run the migrations** (`alembic upgrade head`; the chart's pre-upgrade Job does it). They encrypt stored secrets and add the audit
   hash chain and row-level security, drop the retired `projects`, `project_keys` and `team_models` tables, add session refresh columns to `api_keys`, add rollup
   columns to `usage_hourly`, and add the preferences and notification tables.
3. **Expect one sign-in.** Dashboard sessions are now 15-minute keys renewed with a refresh token. Existing
   sessions work until their old 7-day expiry and then sign in again.
4. **Update bookmarks and runbooks** if they use old dashboard URLs; they redirect (308), and the full map is in
   [Dashboard navigation](/reference/navigation).
5. **Demo seeding was removed**: `/settings/demo-seed`, `/settings/demo-status` and `/settings/demo-reset` were removed and return 404. Use the separate [`runledger-demo`](https://github.com/avs6/runledger-demo) repository for sample traffic.
6. **Pin the image tag** in Helm (`image.tag`, `webImage.tag`): the chart's default is its `appVersion`, which has
   images only once `v1.0.0-beta.2` is tagged ([Versioning policy](/versioning-policy)).
7. **The compression service is gone** (Wave 4): stop and remove the `runledger-compression` container
   (`docker compose up -d --remove-orphans`) and drop `COMPRESSION_PORT` / `COMPRESSION_MODEL` from `.env`.
   [Headroom](/optimization/headroom) replaces it inside the Context Compiler, whose memory limit rises to
   1.5 GB (compose `CONTEXT_COMPILER_MEMORY_LIMIT`, Helm `optimizationServices.context-compiler.resources`).
   Routes that set the old `tool_output` / `compress` stages keep working; those keys are ignored.

## Upgrade philosophy

> **All migrations must be backwards-compatible with the previous application version.**

This means the N+1 version of the code must run safely against the N schema (before migration) AND the N+1 schema (after migration). This allows a rolling deployment where some pods run the old code and some run the new code simultaneously.

### What this means in practice

| Change | Safe for zero-downtime? | Notes |
|--------|------------------------|-------|
| Add nullable column | ✅ Yes | Old code ignores it; new code reads `None` |
| Add column with default | ✅ Yes | Old code still inserts successfully |
| Add new table | ✅ Yes | Old code never reads it |
| Add index | ✅ Yes (with `CONCURRENTLY`) | Use `op.create_index(..., postgresql_concurrently=True)` |
| Rename column | ⚠️ Two-phase | Add new column → deploy → backfill → drop old column |
| Drop column | ⚠️ Two-phase | Deploy code without the column first → then drop |
| Add NOT NULL without default | ❌ Requires maintenance | Old code can't insert; must backfill first |
| Change column type | ⚠️ Two-phase | Add new column → backfill → switch reads → drop old |

## Standard upgrade procedure (Kubernetes / Helm)

### 1. Migrations run automatically

The Helm chart runs `alembic upgrade head` as a `pre-upgrade` Job before any pods restart:

```yaml
migrations:
  enabled: true
  backoffLimit: 3
```

The migration Job runs to completion before Helm proceeds to update the Deployments.

### 2. Rolling pod replacement

After migrations succeed, Kubernetes performs a rolling update:

```
Old: [API v1] [API v1] [API v1]
         ↓
Mid: [API v1] [API v1] [API v2]   ← new schema, both versions running
         ↓
New: [API v2] [API v2] [API v2]
```

During the transition, both v1 and v2 pods are live. The migration must be compatible with both versions.

### 3. Upgrade command

```bash
# Update image tags in your values file, then:
helm upgrade runledger ./infra/helm/runledger \
  --namespace runledger \
  --values my-values.yaml \
  --atomic \            # Rollback automatically if upgrade fails
  --timeout 5m
```

`--atomic` ensures that if the migration Job fails or the new pods don't become ready within the timeout, Helm rolls back the Deployment to the previous version. The migration itself is not automatically rolled back — see rollback section below.

## Manual upgrade (Docker Compose)

```bash
# 1. Pull the new image
docker compose pull

# 2. Run migrations (against live database, with app still running)
docker compose run --rm api alembic upgrade head

# 3. Rolling restart (one replica at a time if using multiple)
docker compose up -d --no-deps api worker beat web
```

## Rollback

### Application rollback (no schema change)

If the new image has a bug unrelated to schema:

```bash
# Helm — rollback to previous release
helm rollback runledger --namespace runledger

# Or Docker Compose — pin to previous tag
docker compose up -d --no-deps api   # with old image tag in compose.yml
```

### Schema rollback (Alembic downgrade)

Alembic supports `downgrade` but RunLedger migrations are generally **not written as reversible** because:
1. Dropping data (removed columns/tables) is permanent.
2. The risk of downgrade is usually higher than the risk of forward fix.

For reversible migrations, the `downgrade()` function is implemented. For destructive ones, it's a `pass`.

To check if a downgrade is available:

```bash
# Check migration history
docker compose run --rm api alembic history

# Attempt downgrade (read the migration carefully first!)
docker compose run --rm api alembic downgrade -1
```

### Emergency: last-resort rollback with data loss risk

If a migration added a NOT NULL column with a default and you need to roll back:

```sql
-- Manually remove the column added by the migration
ALTER TABLE my_table DROP COLUMN IF EXISTS new_column;

-- Update the alembic_version table to reflect the prior revision
UPDATE alembic_version SET version_num = '<previous revision>';
```

Then redeploy the old application image.

## Multi-phase migration pattern

For breaking changes (column rename, type change, NOT NULL addition), use a two-phase approach:

### Phase 1: Add (deploy with N+1 code that writes both old + new)

```python
# Migration 042_add_new_column.py
def upgrade():
    op.add_column('my_table', sa.Column('new_col', sa.Text(), nullable=True))
    # Backfill existing rows
    op.execute("UPDATE my_table SET new_col = old_col WHERE new_col IS NULL")
```

Deploy application code that writes to both `old_col` and `new_col`.

### Phase 2: Remove (after all pods run the new code)

```python
# Migration 043_drop_old_column.py (next release)
def upgrade():
    op.drop_column('my_table', 'old_col')
```

Deploy application code that only reads `new_col`.

## Index migrations

Always create indexes concurrently to avoid table locks:

```python
def upgrade():
    op.create_index(
        'ix_agent_runs_workspace_started',
        'agent_runs',
        ['workspace_id', 'started_at'],
        postgresql_concurrently=True,
    )
```

Note: `CONCURRENTLY` cannot run inside a transaction. Alembic handles this by detecting `postgresql_concurrently=True` and running outside the implicit transaction.

## Checking migration status

```bash
# What version is the database at?
docker compose run --rm api alembic current

# What migrations are pending?
docker compose run --rm api alembic heads
docker compose run --rm api alembic history --verbose

# Kubernetes
kubectl exec -n runledger deployment/runledger-api -- alembic current
```

## Health check during upgrade

Monitor the readiness endpoint during upgrades:

```bash
watch -n 2 'kubectl get pods -n runledger -l app.kubernetes.io/name=runledger'
```

A pod in `Running` state but failing readiness probes will be temporarily removed from the Service's endpoint list and receive no traffic until it passes both `/health/live` and `/health/ready`.
