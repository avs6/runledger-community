---
title: "Helm chart"
description: "Deploy RunLedger to Kubernetes with the Helm chart: values, secrets, images, backups."
---

RunLedger ships an official Helm chart for production Kubernetes deployments. The chart deploys the full stack — the control plane (API, Celery worker, Celery beat, Next.js web) and the optimization layer (the stateless microservices, each with an HPA + PDB, plus the pluggable stateful stores) — along with an optional pre-install migration Job and a multi-store backup CronJob.

Two modes, one chart:

- **Self-hosted / dev** — leave the stores in-cluster; a single `helm install` brings up everything (including optional in-cluster Postgres + Redis), no external dependencies.
- **Production / HA** — set each store `external: true` with a managed URL; the stateless services still autoscale in-cluster. See [ha.md](/ha) for the scaling model.

Every image (api, web, gateway-rs and the optimization microservices) is built and pushed to `docker.io/abijith13/runledger-<name>` by the `Build & Push Images` workflow with immutable tags: `sha-<git sha>` on every build and `<version>` for a `v*` tag. Nothing is tagged `latest`; the chart uses its `appVersion` unless you pin `image.tag`, and refuses `latest`. Override `optimization.imageRegistry` / `optimization.imageTag` to use your own registry.

Celery beat keeps its schedule file on an `emptyDir` (`--schedule=/var/lib/celery/celerybeat-schedule`); daily jobs use crontab schedules, so a rescheduled beat pod doesn't shift them. The chart fails to render without `secrets.secretKey` (or `secrets.existingSecret`). `ci/ci-values.yaml` shows the minimum values.

## Prerequisites

- Kubernetes 1.27+
- Helm 3.12+
- An external PostgreSQL 16 database
- An external Redis 7 instance
- (Optional) cert-manager for automatic TLS

## Quick start

```bash
# Add the chart (or use the local path from the repo)
helm install runledger ./infra/helm/runledger \
  --namespace runledger \
  --create-namespace \
  --set externalDatabase.url="postgresql+asyncpg://user:pass@pg-host:5432/runledger" \
  --set externalRedis.url="redis://redis-host:6379/0" \
  --set secrets.secretKey="$(openssl rand -hex 32)" \
  --set secrets.nextauthSecret="$(openssl rand -hex 32)" \
  --set secrets.secretsMasterKey="$(openssl rand -hex 32)" \
  --set secrets.gatewayInternalToken="$(openssl rand -hex 32)" \
  --set secrets.mcpInternalToken="$(openssl rand -hex 32)" \
  --set ingress.enabled=true \
  --set ingress.hosts.api.host=api.example.com \
  --set ingress.hosts.web.host=app.example.com
```

## Production values file

For production, store secrets in a pre-created Kubernetes Secret and reference it by name:

```bash
kubectl create secret generic runledger-secrets \
  --namespace runledger \
  --from-literal=DATABASE_URL="postgresql+asyncpg://user:pass@pg-host:5432/runledger" \
  --from-literal=REDIS_URL="redis://redis-host:6379/0" \
  --from-literal=SECRET_KEY="$(openssl rand -hex 32)" \
  --from-literal=ADMIN_SECRET="$(openssl rand -hex 32)" \
  --from-literal=METRICS_TOKEN="$(openssl rand -hex 24)" \
  --from-literal=NEXTAUTH_SECRET="$(openssl rand -hex 32)" \
  --from-literal=SECRETS_MASTER_KEY="$(openssl rand -hex 32)" \
  --from-literal=GATEWAY_INTERNAL_TOKEN="$(openssl rand -hex 32)" \
  --from-literal=MCP_INTERNAL_TOKEN="$(openssl rand -hex 32)"
```

In production the chart refuses to render without `SECRETS_MASTER_KEY`, `GATEWAY_INTERNAL_TOKEN` and
`MCP_INTERNAL_TOKEN` (`secrets.requireProductionSecrets`). gateway-rs and the MCP gateway aren't part of
this chart. Give them the same two tokens (`RUNLEDGER_GATEWAY_INTERNAL_TOKEN`, `RUNLEDGER_MCP_INTERNAL_TOKEN`).

Then in your values override file:

```yaml
# my-values.yaml
image:
  repository: ghcr.io/avs6/runledger-api
  tag: "0.1.0"

webImage:
  repository: ghcr.io/avs6/runledger-web
  tag: "0.1.0"

secrets:
  existingSecret: runledger-secrets

ingress:
  enabled: true
  className: nginx
  annotations:
    cert-manager.io/cluster-issuer: letsencrypt-prod
  hosts:
    api:
      host: api.example.com
      tls: true
      secretName: runledger-api-tls
    web:
      host: app.example.com
      tls: true
      secretName: runledger-web-tls

api:
  replicaCount: 3

worker:
  replicaCount: 4

autoscaling:
  api:
    enabled: true
    minReplicas: 2
    maxReplicas: 10
  worker:
    enabled: true
    minReplicas: 2
    maxReplicas: 20
```

```bash
helm upgrade --install runledger ./infra/helm/runledger \
  --namespace runledger \
  --values my-values.yaml
```

## KMS / BYOK

To use AWS KMS for envelope encryption instead of the default local Fernet:

```yaml
secrets:
  existingSecret: runledger-secrets   # must contain AWS_KMS_KEY_ID
  kmsProvider: aws_kms
  awsKmsKeyId: "arn:aws:kms:us-east-1:123456789:key/mrk-..."
  awsKmsRegion: us-east-1

serviceAccount:
  annotations:
    eks.amazonaws.com/role-arn: arn:aws:iam::123456789:role/runledger-kms
```

For HashiCorp Vault Transit:

```yaml
secrets:
  kmsProvider: vault
  vaultAddr: "https://vault.example.com"
  vaultToken: ""           # or use existingSecret key VAULT_TOKEN
  vaultTransitKey: runledger
```

The referenced Secret must carry the provider credentials (`AWS_KMS_KEY_ID` for KMS, or `VAULT_TOKEN` for Vault Transit); grant the ServiceAccount the matching IAM role (EKS IRSA) or Vault policy.

## Backup CronJob

The chart includes an optional nightly **multi-store** backup CronJob → S3. It is **off by default** (`backup.enabled: false`), production included: turn it on, or rely on your database provider's managed backups. The control-plane Postgres is always dumped; the optimization-layer durable stores are toggled individually:

```yaml
backup:
  enabled: true
  schedule: "0 2 * * *"
  s3Bucket: "s3://my-bucket/runledger-backups"
  awsRegion: us-east-1
  retainDays: 30
  stores:
    memoryDb: { enabled: true }   # pg_dump the Letta memory Postgres
    qdrant:   { enabled: false }  # Qdrant snapshot (largely regenerable)
    kuzu:     { enabled: true }   # tar the knowledge-graph PVC
    skills:   { enabled: true }   # tar the skill-registry PVC
```

The backup pod uses the `postgres:16-alpine` image and requires AWS credentials. Use IRSA (EKS) or a `kube2iam` annotation on the ServiceAccount. See [backup-restore.md](/backup-restore) for the store matrix and restore procedures (`scripts/ops/restore.sh`).

## Migrations

By default, `helm install` / `helm upgrade` runs an `alembic upgrade head` Job before the pods start (`pre-install,pre-upgrade` hook). To disable (e.g., you manage migrations separately):

```yaml
migrations:
  enabled: false
```

See [upgrade.md](/upgrade) for zero-downtime migration strategy.

## Monitoring

Expose the Prometheus metrics endpoint to your scraper:

```yaml
podAnnotations:
  prometheus.io/scrape: "true"
  prometheus.io/path: /metrics
  prometheus.io/port: "8000"

secrets:
  metricsToken: "your-scrape-token"
```

Prometheus scrape config:

```yaml
- job_name: runledger
  static_configs:
    - targets: ["runledger-api.runledger.svc.cluster.local:8000"]
  authorization:
    type: Bearer
    credentials: <METRICS_TOKEN>
```

Import the dashboard JSON from `docs/grafana-dashboard.json` (see [ha.md](/ha) for the full Grafana setup).

## Values reference

| Key | Default | Description |
|-----|---------|-------------|
| `environment` | `production` | `ENVIRONMENT` for api/worker/beat: production runs the startup validation (refuses default secrets, passwordless Redis, `*` CORS) and seeds no account (the development bootstrap admin exists only in `development`) |
| `image.repository` | `docker.io/abijith13/runledger-api` | API, worker and beat image (one image, so they can't skew) |
| `image.tag` | `""` (chart `appVersion`) | Immutable tag from CI: a release version or `sha-<git sha>`. `latest` is refused at render time |
| `webImage.repository` / `webImage.tag` | `docker.io/abijith13/runledger-web` / `""` | Dashboard image, same tag rules |
| `worker.concurrency` / `worker.queues` | `4` / `celery,maintenance,ingest` | Prefork pool size and the Celery queues the worker Deployment consumes |
| `api.replicaCount` | `2` | API pod count |
| `worker.replicaCount` | `2` | Worker pod count |
| `beat.replicaCount` | `1` | Beat pod count — **always 1** |
| `gatewayWriter.enabled` / `gatewayWriter.replicaCount` | `true` / `1` | Gateway writer Deployment: records the writes gateway-rs queues on the Redis write stream ([Gateway async writes](/gateway/async-writes)). External Redis must run with AOF and a `noeviction` / `volatile-*` policy, or gateway-rs writes synchronously |
| `autoscaling.api.enabled` | `false` | Enable HPA for API |
| `autoscaling.worker.enabled` | `false` | Enable HPA for workers |
| `secrets.existingSecret` | `""` | Pre-created Secret name |
| `secrets.kmsProvider` | `local` | `local` / `aws_kms` / `vault` |
| `secrets.secretsMasterKey` | `""` | `SECRETS_MASTER_KEY`: Fernet keys/passphrases for stored secrets (first encrypts). Required in production |
| `secrets.secretsKmsKeyId` | `""` | `SECRETS_KMS_KEY_ID`: AWS KMS key for envelope encryption of stored secrets |
| `secrets.gatewayInternalToken` | `""` | `GATEWAY_INTERNAL_TOKEN`: gateway-rs → API internal channel. Required in production |
| `secrets.mcpInternalToken` | `""` | `MCP_INTERNAL_TOKEN`: MCP gateway key resolution. Required in production |
| `secrets.requireProductionSecrets` | `true` | Fail rendering in production when the three above are missing |
| `logRedaction` | `on` | `LOG_REDACTION`: mask secrets and PII in API logs |
| `auth.sessionTtlDays` / `auth.sessionAccessTtlMinutes` | `7` / `15` | Dashboard session length / session key lifetime |
| `ingress.enabled` | `false` | Create Ingress resources |
| `migrations.enabled` | `true` | Run Alembic pre-upgrade Job |
| `backup.enabled` | `false` | Enable nightly multi-store backup CronJob |
| `backup.stores.*.enabled` | varies | Include memory-db / qdrant / kuzu / skills in the backup |
| `pricingConfig.enabled` | `false` | Mount custom pricing YAML |
| `optimization.enabled` | `true` | Deploy the optimization-layer services + stores |
| `optimization.imageRegistry` | `docker.io/abijith13` | Registry for the microservice images |
| `optimizationServices.<svc>.autoscaling.enabled` | `true` | HPA for a stateless optimization service |
| `optimizationServices.<svc>.env` | `{}` | Extra env for one service (map of name: value). `context-compiler` sets the Headroom offline flags here |
| `optimizationServices.context-compiler.resources` | 1 Gi request / 1536 Mi limit | Sized for Headroom's Kompress model (0.6–0.8 GB RSS while compressing); see [Headroom](/optimization/headroom) |
| `optimizationServices.context-compiler.replayStore` | `true` | Pass `REDIS_URL` and `SECRETS_MASTER_KEY` to the compiler for Headroom cache mode's encrypted per-session replay state |
| `stores.<store>.external` | `false` | Use a managed URL instead of an in-cluster StatefulSet |
| `postgres.inCluster` / `redis.inCluster` | `false` | Run control-plane Postgres / Redis in-cluster (self-host) |
| `redis.password` | `""` | Required when `redis.inCluster=true`; Redis runs with `--requirepass` |
