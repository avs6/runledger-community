---
title: "Architecture"
description: "How the control plane, the Rust gateway, workers, stores and optimization services fit together."
---

RunLedger Community is a self-hosted AI operations control plane with an optional inline gateway.

## System personalities

RunLedger has two main operating modes:

- `control plane`: receive telemetry, normalize activity, meter cost, enforce policy, and expose dashboards plus operator workflows
- `inline data plane`: sit in front of model traffic to apply cache, routing, fallback, runtime controls, and optimization stages

Both modes feed the same shared product model:

`AgentRun -> Span -> ProviderCall / ToolCall -> Outcome`

## High-level topology

```mermaid
flowchart LR
  subgraph clients["Clients and agents"]
    sdk["Python / TypeScript SDK"]
    otlp["OTLP / OpenInference"]
    gatewayClients["OpenAI-compatible clients"]
    mcp["MCP-aware tools"]
    webhooks["Ingest API (signed or keyed)"]
  end

  subgraph gateway["Optional gateway data plane"]
    exact["Exact cache"]
    semantic["Semantic cache"]
    compiler["Context compiler"]
    router["Routing and fallback"]
    runtime["Runtime controls / budgets"]
    exact --> semantic --> compiler --> router --> runtime
  end

  subgraph api["Core API and control plane"]
    ingest["Ingest + normalization"]
    governance["Prompts / approvals / retention / policies"]
    finops["Metering / pricing / budgets / ledger"]
    observability["Analytics / dashboards / replay / runbooks"]
    ops["Agents / workflows / integrations / admin surfaces"]
  end

  subgraph workers["Async workers"]
    celery["Celery workers and beat"]
    exports["Email / backup / Kafka export jobs"]
  end

  subgraph stores["Primary stores"]
    postgres["Postgres"]
    redis["Redis"]
  end

  subgraph optionalStores["Optional stores and sidecars"]
    qdrant["Qdrant"]
    memorydb["Memory Postgres"]
    kuzu["Kuzu / graph state"]
    minio["S3-compatible object storage"]
    otelCollector["OTel Collector"]
  end

  subgraph modelProviders["Providers"]
    hosted["Hosted model APIs"]
    local["Self-hosted / local models"]
  end

  gatewayClients --> gateway
  gateway --> hosted
  gateway --> local
  sdk --> api
  otlp --> otelCollector --> api
  mcp --> api
  webhooks --> api
  runtime --> finops
  api --> workers
  api --> postgres
  api --> redis
  workers --> postgres
  workers --> redis
  api -. optional .-> qdrant
  api -. optional .-> memorydb
  api -. optional .-> kuzu
  workers -. backups / exports .-> minio
```

## Operational hierarchy

The practical operating hierarchy looks like this:

```mermaid
flowchart TD
  platform["Platform services and admins"]
  org["Organization admins and workspace setup"]
  ingest["Ingest and connectivity paths"]
  runtime["Gateway and runtime enforcement"]
  review["Observability, governance, and FinOps"]
  improve["Prompt, route, and workflow improvement"]

  platform --> org --> ingest --> runtime --> review --> improve
```

## Core components

## 1. Web application

- Next.js dashboard under `apps/web`
- six areas (Workflows, Runs, Gateway, Governance, FinOps, Admin), defined in `apps/web/lib/nav.ts`
- talks to the API through its own backend-for-frontend (`/api/rl/*`), with a 15-minute session key it refreshes
- the same role matrix drives the sidebar and page access: a page a role can't open shows an explicit 403 page
  (`components/rbac/PageAccessGate.tsx`), see [RBAC](/governance/rbac)

### Data fetching: no React Query (decision, review G-18, Wave 3.5)

The dashboard fetches with the BFF client (`apiFetch` / `apiFetchPage` in `lib/api/`) and the kit's own
states (`AsyncCard`, `SectionError`, `LoadStatus`, `DataTable` server paging). We considered adopting
React Query (TanStack Query) for the Gateway page and decided not to, for now:

- **The problems G-18 named are fixed without it.** The Gateway page loads only the open tab's data, once,
  keeps it while you switch tabs, shows each section's failure on that section with a Retry, and reloads
  everything on Refresh or after a change (`gateway/_components/useGatewayState.tsx`). 32 calls on mount
  became 4 core calls plus the tab's own.
- **One pattern beats two.** About 70 pages use the same fetch-and-state pattern. Adopting a query cache on
  one page would add a second, parallel way to load data (and a dependency) that every contributor has to
  know, which the cohesion rule in `AGENTS.md` asks us to avoid. Adopting it everywhere is a large migration
  with no user-visible gap to justify it today.
- **Server components do much of the loading.** Many pages (Overview, Budgets, Billing, Request Flow) load
  on the server, where a client query cache doesn't apply.

Revisit if pages start needing shared cached data across routes, background refetch on focus, or
optimistic updates in many places; then adopt it app-wide in one change, not page by page.

## 2. API service

- FastAPI service under `apps/api`
- acts as the main control-plane entrypoint
- handles ingest, gateway management, analytics, settings, approvals, prompts, budgets, and admin operations

## 3. Workers and schedulers

- Celery worker and beat process async jobs
- the gateway writer (`python -m runledger_api.workers.gateway_writer`) drains the gateway's write stream
  in a Redis consumer group (ack after commit, claim stale entries, dead-letter after repeated failures)
- background work includes rollups, alert evaluation, email/report jobs, backup operations, and export workflows

## 4. Gateway (gateway-rs)

- Rust service under `apps/gateway-rs`, the data plane for `/gateway/chat/completions` (port 8210)
- asks the API for a **preflight** decision (route, budgets, tier limits, tool policy, guardrails, cache
  profile) over `/gateway/runtime/internal/*`, authenticated with `GATEWAY_INTERNAL_TOKEN`
- after the provider answers it does not wait for the API: it queues the **finalize** (run, spend, cache),
  route-health success and mirror writes on the Redis stream `rl:gateway:writes`, updating the budget and
  cost-cap counters in the same Lua script, and the **gateway writer** records them in Postgres
  idempotently. Without durable Redis it calls the API synchronously as before; response guardrails and
  tool policies on the answer keep the finalize synchronous. See [Gateway async writes](/gateway/async-writes)
- also does complexity × risk routing (the former `router` sidecar is retired)
- scales independently; the API stays the single source of truth for routes, policy, pricing and scope

## 5. Optimization and agentic services

Optional services the gateway and API call, all fail-open and internal (`X-Internal-Token`):
embedding, semantic cache, context compiler (with the in-process Headroom compression stage), reranker,
memory (Letta), knowledge graph (Kùzu),
skill registry and flywheel, plus the MCP gateway (8206). See the
[optimization overview](/optimization/overview).

```mermaid
flowchart LR
  subgraph inputs["Ingress"]
    sdk["SDK"]
    otlp["OTLP"]
    mcp["MCP"]
    gw["OpenAI-compatible clients"]
  end
  subgraph control["Control plane"]
    web["Next.js dashboard"]
    api["FastAPI API"]
    workers["Celery workers + beat"]
  end
  subgraph dataplane["Data plane"]
    rust["gateway-rs"]
    side["Optimization services"]
  end
  gw --> rust
  sdk --> api
  otlp --> api
  mcp --> api
  web --> api
  rust -- preflight / sync writes --> api
  rust -- write stream --> writer["Gateway writer"]
  rust --> side
  api --> workers
```

## Storage model

## Required stores

- `Postgres`: source of truth for tenants, workspaces, runs, prompts, policies, outcomes, approvals, and operator configuration
- `Redis`: queues, transient coordination, rate-limiting/runtime state, and the gateway write stream
  (AOF and a `noeviction` / `volatile-*` policy, or the gateway writes synchronously)

## Optional stores

- `Qdrant`: vector-backed semantic cache and related retrieval features
- `Memory Postgres`: memory/cognitive-layer persistence when enabled
- `Kuzu`: graph-oriented cognitive/knowledge state
- `S3-compatible object storage`: backup artifacts, export artifacts, and related operator workflows

## Ingestion paths

RunLedger intentionally supports multiple adoption paths:

- `SDK`: best when you control application code and want rich model/tool/outcome telemetry
- `OTLP/OpenInference`: best when you already have telemetry infrastructure and want low-friction ingest
- `Gateway`: best when you want inline routing, cache, and enforcement without changing every app
- `MCP`: best for desktop agents, coding tools, and tool-governed workflows
- `Ingest API`: plain (`/ingest/v1/batch` with a workspace key) or HMAC-signed (`/ingest/v1/signed`) for systems that cannot adopt an SDK, OTLP or MCP

## Deployment profiles

`docker compose up -d` starts every service: API, web, workers (default and ingest queues),
database, Redis, optimization and agentic sidecars, MinIO, the OpenTelemetry Collector and the
local HTTPS proxy. Compose profiles:

- `streaming`: Redpanda and console, the bundled broker for Kafka export (optional)
- `deprecated`: retired services, never needed

## Operational principles

- Postgres is the source of truth for product state.
- Kafka/export streaming is fanout, not authoritative storage.
- Optional services can be disabled without removing the core control plane.
- The product seeds no sample data. Demo traffic comes from the separate [`runledger-demo`](https://github.com/avs6/runledger-demo) repository,
  which uses only public surfaces (gateway, SDKs, ingest, OTLP, MCP) and never writes to the database.
- Behaviour is verified end to end by `tests/e2e/` (`make verify` against a running stack).

## Related documents

- [Core concepts](/concepts)
- [Docker Compose deployment](/deployment/docker-compose)
- [High availability](/ha)
- [Backup and restore](/backup-restore)
- [Infra hardening](/infra-hardening)
