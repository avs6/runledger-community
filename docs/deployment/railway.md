---
title: "Railway"
description: "Run the RunLedger API, workers and dashboard on Railway with managed Postgres and Redis."
---

This guide deploys RunLedger to [Railway](https://railway.app) with Railway's managed Postgres and
Redis. For a single host, [Docker Compose](/deployment/docker-compose) is simpler; for Kubernetes,
use the [Helm chart](/helm). The full list of settings is in [Configuration](/deployment/configuration).

## Prerequisites

- A Railway account and the CLI (`npm install -g @railway/cli`).
- A clone of this repository.

## 1. Provision Postgres and Redis

```bash
railway login
railway init
```

In the Railway dashboard add **New → Database → PostgreSQL** and **New → Database → Redis**, and
note their connection URLs. RunLedger needs the asyncpg driver in the database URL
(`postgresql+asyncpg://…`), and Redis with a password (`redis://:password@host:port/0` or `rediss://`).

## 2. Set the API variables

The API starts with `ENVIRONMENT=production` by default and refuses to start with insecure settings
(a short or default `SECRET_KEY`, the default database password, Redis without a password,
`CORS_ORIGINS=*`). Generate secrets with `python -c "import secrets; print(secrets.token_hex(32))"`.

```bash
railway variables set DATABASE_URL="postgresql+asyncpg://..."
railway variables set REDIS_URL="redis://:<password>@..."
railway variables set SECRET_KEY="<64 hex chars>"
railway variables set ADMIN_SECRET="<32+ chars>"
railway variables set SECRETS_MASTER_KEY="<random>"
railway variables set GATEWAY_INTERNAL_TOKEN="<random>"
railway variables set MCP_INTERNAL_TOKEN="<random>"
railway variables set CORS_ORIGINS="https://your-dashboard.up.railway.app"
railway variables set APP_BASE_URL="https://your-dashboard.up.railway.app"
```

## 3. Deploy the API

```bash
cd apps/api
railway up
```

`apps/api/railway.json` builds the API `Dockerfile`, runs `alembic upgrade head` and then
`uvicorn runledger_api.main:app` on `$PORT`, with `/health/live` as the health check.

| Probe | Path | Answer |
|---|---|---|
| Liveness | `GET /health/live` | Always `200` while the process runs |
| Readiness | `GET /health/ready` | `200` when Postgres and Redis answer, `503` otherwise |
| Overall | `GET /health` | `503` (`degraded`) when a dependency or Celery beat is down |

## 4. Add the workers and beat

Metering, rollups, alerts, retention and experiments run in Celery. Add three more services from the
same image, each with its own start command:

```bash
celery -A runledger_api.core.celery_app worker --loglevel=info -Q celery,maintenance -n default@%h
celery -A runledger_api.core.celery_app worker --loglevel=info -Q ingest -n ingest@%h
celery -A runledger_api.core.celery_app beat --loglevel=info
```

Give them the same variables as the API. Without beat, `/health` reports `degraded` unless you set
`HEALTH_REQUIRE_BEAT=false`.

## 5. Deploy the dashboard

```bash
cd apps/web
railway up
```

Set, before the build (they are read at build time):

```bash
NEXTAUTH_URL="https://your-dashboard.up.railway.app"
NEXTAUTH_SECRET="<same value as the API's SECRET_KEY>"
NEXT_PUBLIC_API_URL="https://your-api.up.railway.app"
NEXT_PUBLIC_DOCS_URL="https://docs.example.com"   # optional: where the app's "Docs" links point
```

## 6. Create the first admin

Open the dashboard at `/setup` once to create the first organization and platform admin. It works
only while the database has no users.

## Not covered here

The Rust gateway (`gateway-rs`, the data plane for `/gateway/chat/completions`) and the optional
optimization services are separate images; deploy them as further Railway services from
`docker.io/abijith13/runledger-<name>` images, giving gateway-rs the API URL and the same
`GATEWAY_INTERNAL_TOKEN` (as `RUNLEDGER_GATEWAY_INTERNAL_TOKEN`). See [Architecture](/architecture).
