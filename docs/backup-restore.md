---
title: "Backup and restore"
description: "Platform-managed backups, restore drills and scheduled infrastructure backups for the control-plane database and auxiliary stores."
---

RunLedger has two backup paths:

- **platform-managed backup operations** under **Admin › Platform Settings › Backup & Restore** (`/settings?tab=backup`) for manual runs, history, connectivity checks, and restore drills
- **infrastructure-level scheduled backups** for Helm, MinIO/S3, and restore automation

This document covers both.

> **Backups are off by default, in production too.** RunLedger doesn't guess where your backups should go, so `BACKUP_ENABLED` defaults to `false` in compose and `.env.example`, and `backup.enabled` defaults to `false` in the Helm chart. A production install has no scheduled backups until you turn them on. Configure a target, set `BACKUP_ENABLED=true` (compose) or `backup.enabled: true` (Helm), run one backup and a restore drill (see [Connectivity checks and restore drills](#connectivity-checks-and-restore-drills)), or rely on your database provider's managed backups and point-in-time recovery instead.

## What should be backed up

The control-plane PostgreSQL database is the system of record and should always be backed up. Depending on your deployment, you may also want to include:

| Store | Purpose | Recommendation |
|---|---|---|
| Control-plane Postgres | routes, runs, ledger, prompts, approvals, policies, budgets, analytics inputs | Always back up |
| Memory DB | long-lived memory / agent state | Back up if enabled |
| Kuzu graph | knowledge-graph state | Back up if you use it |
| Skill registry storage | durable skill content | Back up if you use it |
| Qdrant | semantic cache and vector artifacts | Optional, depending on recovery goals |

Redis and model caches are generally treated as rebuildable.

## Product-managed backup operations

**Admin › Platform Settings › Backup & Restore** gives platform admins:

- saved S3-compatible target configuration
- scheduled backup cadence, hour, and retention settings
- manual **Run backup now**
- backup run history
- snapshot inventory with checksum and artifact metadata
- **Test backup connectivity**
- **Run restore drill**
- checksum and artifact metadata for every run

These flows are backed by the `backup_runs` table and the backup operations service in the API.

### Local helper path

For operators without the dashboard, `scripts/ops/backup.py` runs the same backup code
(`runledger_api.services.pg_backup`: network `pg_dump` / `pg_restore` against `DATABASE_URL` and
`MEMORY_DB_URL`) against any S3-compatible store:

```bash
cd apps/api
export DATABASE_URL=postgresql://runledger:...@localhost:5432/runledger
uv run python ../../scripts/ops/backup.py ensure-bucket
uv run python ../../scripts/ops/backup.py backup
uv run python ../../scripts/ops/backup.py list
uv run python ../../scripts/ops/backup.py restore --confirm-restore
```

The backup helper emits structured summary metadata, including:

- per-artifact name
- artifact size in bytes
- per-artifact checksum
- total size
- aggregate checksum

That metadata is recorded into backup history when the RunLedger backup service invokes the helper.

## Local Docker Compose backup profile

The compose stack includes MinIO (`runledger-minio`) as a local backup target; it starts with
`docker compose up -d`. To start only MinIO:

```bash
docker compose up -d runledger-minio
```

Default local ports:

- S3 API: `http://localhost:9010`
- MinIO console: `http://localhost:9011`

Default local credentials are driven from `.env`:

- `RUNLEDGER_BACKUP_ACCESS_KEY_ID`
- `RUNLEDGER_BACKUP_SECRET_ACCESS_KEY`
- `RUNLEDGER_BACKUP_ENDPOINT_URL`
- `RUNLEDGER_LOCALAI_S3_BUCKET`

## Bring your own S3-compatible storage

Use the Settings page to configure:

- bucket
- region
- endpoint URL
- access key
- secret key
- path-style vs virtual-host behavior
- schedule cadence
- retention days
- encryption mode

This works for:

- AWS S3
- MinIO
- Ceph RGW
- other S3-compatible object stores

For MinIO and many local object stores, keep path-style URLs enabled.

## Helm and infrastructure-managed backups

For Kubernetes deployments, use the Helm backup CronJob and object storage.

Example values:

```yaml
backup:
  enabled: true
  schedule: "0 2 * * *"
  s3Bucket: "s3://my-bucket/runledger-backups"
  awsRegion: us-east-1
  retainDays: 30
  stores:
    memoryDb: { enabled: true }
    qdrant: { enabled: false }
    kuzu: { enabled: true }
    skills: { enabled: true }
```

Recommended methods by store:

| Store | Method |
|---|---|
| Control-plane Postgres | `pg_dump --format=custom` |
| Memory DB | `pg_dump --format=custom` |
| Qdrant | snapshot API |
| Kuzu / skill storage | archive the mounted data volume (the Helm backup job mounts the kg-svc PVC; with a ReadWriteOnce volume the job must run on the kg-svc pod's node, otherwise use a ReadWriteMany class) |

## Restore procedures

### Product restore drill

The dashboard restore drill is intended to validate that backup inventory is reachable and that operators can rehearse recovery safely. It is not a full destructive restore in-place.

Use it as a regular validation step before relying on any backup schedule.

### How backups run

Dashboard and scheduled backups run `python -m runledger_api.services.pg_backup backup` inside the
API/worker image. It dumps Postgres over the network with `pg_dump` using `DATABASE_URL` (and
`MEMORY_DB_URL` for the Letta memory DB when set), so it works in Compose, Kubernetes and on a
laptop; the image ships the PostgreSQL 17 client. Nothing uses `docker exec`.

Restore drills (`POST /settings/backups/restore-drill`) and the restore command are refused while
`BACKUP_ENABLED=false`, the same gate as running a backup. Restore also needs `--confirm-restore`.

### Local restore helper

For local restore using the bundled helper (needs `DATABASE_URL` and `BACKUP_ENABLED=true`):

```bash
cd apps/api && uv run python ../../scripts/ops/backup.py restore --confirm-restore
```

Restart API, worker, and beat after restore so all processes reload state.

### Full Postgres restore

Restore from a `pg_dump` archive:

```bash
pg_restore \
  --host=<host> \
  --port=5432 \
  --username=<user> \
  --dbname=runledger \
  --no-owner \
  --no-acl \
  --verbose \
  runledger-20260324T020000Z.dump
```

When restoring into a live environment:

1. stop API and worker writes
2. restore the target database
3. run pending migrations if needed
4. restart the services

## Connectivity checks and restore drills

Before enabling scheduled backup workflows in any serious environment:

1. verify the target bucket or object store is reachable
2. run at least one successful backup
3. verify checksum and artifact metadata are being recorded
4. run a restore drill against a safe environment
5. confirm operators know the recovery path

## Encryption

RunLedger currently supports a product-managed server-side encryption mode for S3-compatible uploads using AES256 headers where the target accepts them.

Use `Server-side AES256` in the Settings page for the default path.

## Recovery guidance

Use managed database PITR where available. Scheduled dumps are useful, but point-in-time recovery is still the better option for tighter recovery objectives.

| Scenario | Typical guidance |
|---|---|
| Single service restart | restart the service |
| DB failover with managed Postgres | prefer provider failover / PITR |
| Reset a local Compose stack | `docker compose down -v` (deletes every volume), then `docker compose up -d` and `/setup` |
| Full environment recovery | restore Postgres first, then durable auxiliary stores |

## Related docs

- [Helm](/helm) (scheduled backup CronJob)
- [High availability](/ha)
- `scripts/ops/README.md` in the repository (operator tools)
