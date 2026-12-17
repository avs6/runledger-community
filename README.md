<div align="center">

<img src="apps/web/public/runledger-logo.svg" alt="RunLedger Intelligence, Accounted." width="360" />

# RunLedger Community

**Self-hosted AI operations control plane — observability, governance, optimization, and cost intelligence in one stack.**

[![License: Apache 2.0](https://img.shields.io/badge/License-Apache%202.0-blue.svg)](LICENSE)
[![Python 3.13+](https://img.shields.io/badge/python-3.13+-blue.svg)](https://www.python.org/)
[![uv](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/uv/main/assets/badge/v0.json)](https://github.com/astral-sh/uv)
[![Open in GitHub Codespaces](https://github.com/codespaces/badge.svg)](https://codespaces.new/avs6/runledger-community)

[Documentation](docs/introduction.mdx) · [Quickstart](#quickstart) · [Architecture](#architecture) · [Features](#features) · [Deployment](#deployment)

<img src="docs/images/request-flow.webp" width="100%" alt="RunLedger's request-flow graph moving through three views: requests to models to results, models to tools to results, and routes to providers to outcomes" />

<sub>The same 500 requests in three Request Flow views: which model answered, which tools it called, and which route and provider it took.</sub>

</div>

---

RunLedger is the operations layer between your AI agents and every model provider — OpenAI, Anthropic, Google, Mistral, Cohere, and any OpenAI-compatible endpoint including self-hosted models. It unifies cost accounting, budget enforcement, governance, and token optimization into a single control plane that runs entirely on your infrastructure.

<table>
<tr>
<td width="50%">

**As an inline gateway** — route, cache, enforce budgets, and optimize tokens across providers through an OpenAI-compatible API.

</td>
<td width="50%">

**As an out-of-band control plane** — ingest telemetry via SDK, OTLP, MCP, or the ingest API for observability and governance without touching the request path.

</td>
</tr>
</table>

RunLedger is fully self-hosted, multi-tenant, and designed for local models, hosted providers, and hybrid deployments. For infrastructure monitoring, it integrates with Prometheus, Grafana, and the OpenTelemetry Collector rather than rebuilding a parallel stack.

> Tracing tools tell you what happened.
> RunLedger tells you what it cost, who owns it, whether it was allowed, whether it worked, and what to optimize next.

---

## See it in action

<table>
<tr>
<td colspan="2">
<a href="docs/images/request-flow-lifecycle.png"><img src="docs/images/request-flow-lifecycle.png" alt="Request flow from agent through model and tool to result, with line thickness showing request count" /></a>
<p><b>Prompt lifecycle.</b> Follow a request from agent to model to tool to result. Line thickness can show requests, cost, tokens or savings.</p>
</td>
</tr>
<tr>
<td width="50%" valign="top">
<a href="docs/images/request-flow-routes.png"><img src="docs/images/request-flow-routes.png" alt="Request flow from route through provider to outcome" /></a>
<p><b>Route to outcome.</b> See which route and provider each request took, and how it ended.</p>
</td>
<td width="50%" valign="top">
<a href="docs/images/overview.png"><img src="docs/images/overview.png" alt="Overview dashboard with spend, runs, tokens, cost per run and live model activity" /></a>
<p><b>Overview.</b> Spend, runs, tokens and cost per run, with recent activity by model.</p>
</td>
</tr>
<tr>
<td colspan="2">
<a href="docs/images/pipeline-designer.png"><img src="docs/images/pipeline-designer.png" alt="Pipeline Designer showing the ingest, routing, enforce, execute and report stages" /></a>
<p><b>Pipeline Designer.</b> The five stages every gateway request passes through, with live route, cache and latency figures.</p>
</td>
</tr>
</table>

<sub>Captured from a self-hosted RunLedger running real agent and local-model traffic.</sub>

---

## Features

<table>
<tr>
<td width="33%" valign="top">

### Instrumentation
- [Python SDK](docs/instrumentation/python-sdk.mdx)
- [TypeScript SDK](docs/instrumentation/typescript-sdk.mdx)
- [OTLP / OpenTelemetry](docs/otlp.md)
- [OpenInference](docs/openinference.md)
- [MCP: connect Claude, Codex, Cursor, Windsurf](docs/integrations/mcp.mdx)
- Publishable [skills](skills/) for Claude, Codex, Cursor, Devin

</td>
<td width="33%" valign="top">

### Gateway
- [Overview](docs/gateway/overview.mdx) — OpenAI-compatible
- [Routing and fallback](docs/gateway/routing.mdx) — cost, latency, quality, canary, budget-aware
- [Caching](docs/gateway/caching.mdx) — exact + semantic
- [Runtime controls](docs/gateway/runtime-controls.mdx)
- [Providers](docs/gateway/providers.mdx)
- [Performance and scale](docs/gateway/performance-and-scale.mdx)

</td>
<td width="33%" valign="top">

### Cost and FinOps
- [Metering](docs/finops/metering.mdx)
- [Pricing engine](docs/finops/pricing.mdx)
- [Cost attribution](docs/finops/attribution.mdx)
- [Budgets](docs/finops/budgets.mdx)
- [Outcomes and ROI](docs/finops/outcomes.mdx)
- [Tamper-evident ledger](docs/finops/ledger.mdx)
- [Cost and savings](docs/finops/cost-savings.mdx)
- [Chargeback](docs/finops/chargeback.mdx)

</td>
</tr>
<tr>
<td width="33%" valign="top">

### Token Optimization
- [Optimization overview](docs/optimization/overview.mdx)
- [Semantic cache](docs/optimization/semantic-cache.mdx)
- [Context compiler](docs/optimization/context-compiler.mdx)
- [Headroom compression](docs/optimization/headroom.mdx)
- [Intelligent routing](docs/optimization/intelligent-routing.mdx)
- [Tool filtering](docs/optimization/tool-filtering.mdx)
- [Optimization flywheel](docs/optimization/flywheel.mdx)

</td>
<td width="33%" valign="top">

### Governance
- [Evaluations](docs/governance/evaluations.mdx)
- [Prompt registry](docs/governance/prompts.mdx)
- [Approvals](docs/governance/approvals.mdx)
- [RBAC and multi-tenancy](docs/governance/rbac.mdx)
- [Alerts](docs/governance/alerts.mdx)
- [Data retention](docs/governance/retention.mdx)
- [Tool governance](docs/governance/tool-governance.mdx), with dry run and policy simulator
- [Governance audit pack](docs/governance/governance-audit-pack.mdx)
- [Data capture studio](docs/governance/data-capture-studio.mdx)

</td>
<td width="33%" valign="top">

### Observability
- [Overview dashboard](docs/observability/analytics.mdx) (workspace, org, platform)
- [Runs](docs/observability/runs.mdx): runs, sessions and requests / [Sessions](docs/observability/sessions.mdx)
- [Request flow](docs/observability/request-flow.mdx)
- [Model usage](docs/observability/model-usage.mdx): usage, scorecards and engineering
- [Optimization › Simulator](docs/observability/optimization-simulator.mdx)
- [Runbooks](docs/observability/runbooks.mdx)
- [Onboarding](docs/observability/onboarding.mdx) / [Product tour](docs/observability/product-tour.mdx)
- [Dashboard navigation](docs/reference/navigation.mdx): the six areas and where old URLs go

</td>
</tr>
<tr>
<td width="33%" valign="top">

### Agentic
- [Agents](docs/agentic/agents.mdx)
- [Workflows](docs/agentic/workflows.mdx)
- [Evaluations and replay experiments](docs/governance/evaluations.mdx)
- [Vector stores](docs/agentic/vector-stores.mdx)
- [API playground](docs/agentic/playground.mdx)

</td>
<td width="33%" valign="top">

### Administration
- [MCP registry](docs/administration/mcp-registry.mdx)
- [Model catalog](docs/gateway/model-catalog.mdx) (Gateway › Model Gateway tab)
- [Platform settings](docs/administration/platform-settings.mdx)
- [Backup and restore](docs/backup-restore.md)
- [Email delivery](docs/administration/email-delivery.md)
- Tags, search tools, tool policies, access groups, security settings

</td>
<td width="33%" valign="top">

### Resources
- [Full documentation](docs/introduction.mdx)
- [API reference](docs/reference/api.mdx) / [Endpoint index](docs/reference/endpoints.mdx)
- [Upgrade guide](docs/upgrade.md) / [Changelog](CHANGELOG.md)
- Sample traffic: the separate [`runledger-demo`](https://github.com/avs6/runledger-demo) repository

</td>
</tr>
</table>

## Architecture

RunLedger operates as two complementary layers:

- **Control plane** — metering, budgets, analytics, outcomes, prompts, policies, approvals, and auditability
- **Inline data plane** (optional) — gateway routing, exact and semantic caching, context compilation, runtime controls, fallback chains, and optimization stages

All telemetry normalizes into a single model:

`AgentRun → Span → ProviderCall / ToolCall → Outcome`

```mermaid
flowchart TB
  subgraph clients["Agents and clients"]
    sdk["Python / TypeScript SDK"]
    otel["OTLP / OpenInference"]
    oai["OpenAI-compatible clients"]
    mcp["MCP-aware tools"]
  end

  subgraph gateway["Gateway data plane"]
    exact["Exact cache"] --> semantic["Semantic cache"] --> compile["Context compiler"] --> route["Routing and fallback"] --> controls["Budgets and runtime controls"]
  end

  subgraph plane["Control plane"]
    ingest["Runs, spans, tool/model calls"]
    finops["Metering, pricing, budgets, ledger"]
    govern["Prompts, approvals, retention, policies"]
    observe["Dashboards, replay, runbooks, scorecards"]
    ops["Agents, workflows, vector stores, integrations"]
  end

  subgraph providers["Providers"]
    hosted["Hosted APIs"]
    local["Self-hosted / local models"]
  end

  sdk --> gateway
  oai --> gateway
  gateway --> hosted
  gateway --> local
  sdk --> ingest
  otel --> ingest
  mcp --> plane
  controls --> finops
  ingest --> finops
  finops --> govern
  govern --> observe
  observe --> ops
```

See [Core concepts](docs/concepts.mdx) for the data model and ingestion trade-offs, or [Architecture](docs/architecture.md) for the full system view.

### Optimization pipeline

Every request through the gateway passes through a staged optimization pipeline. Each stage is independently configurable per workspace, and the flywheel continuously tunes the configuration based on observed traffic.

```mermaid
flowchart LR
  req["Incoming request"] --> cache{"Exact cache?"}
  cache -- hit --> respond["Return cached response"]
  cache -- miss --> sem{"Semantic cache?"}
  sem -- hit --> respond
  sem -- miss --> compress["Context compiler\n+ Headroom compression"]
  compress --> ir["Intelligent router\nselects model + route"]
  ir --> provider["Provider call\nwith fallback chain"]
  provider --> guard["Post-call guardrails"]
  guard --> record["Record to ledger\n+ update flywheel"]
  record --> respond
```

### How data flows in

RunLedger accepts telemetry through multiple ingestion paths. All paths normalize into the same data model, so dashboards, budgets, and governance apply uniformly regardless of how the data arrived.

```mermaid
flowchart LR
  subgraph ingestion["Ingestion paths"]
    gw["Gateway\n(inline)"]
    sdk["Python / TS SDK\n(out-of-band)"]
    otlp["OTLP / OpenInference\n(passive)"]
    mcp["MCP tools\n(control plane)"]
    wh["Ingest API\n(keyed or signed)"]
  end

  subgraph normalize["Normalization"]
    model["AgentRun → Span →\nProviderCall / ToolCall\n→ Outcome"]
  end

  subgraph surfaces["Surfaces"]
    dash["Dashboards"]
    finops["FinOps + Budgets"]
    gov["Governance"]
    opt["Optimization"]
  end

  gw --> model
  sdk --> model
  otlp --> model
  mcp --> model
  wh --> model
  model --> dash
  model --> finops
  model --> gov
  model --> opt
```

## Quickstart

```bash
git clone https://github.com/avs6/runledger-community
cd runledger-community
cp .env.example .env   # fill in SECRET_KEY, ADMIN_SECRET, REDIS_PASSWORD, POSTGRES_PASSWORD and
                       # RUNLEDGER_BACKUP_SECRET_ACCESS_KEY: python -c "import secrets;print(secrets.token_urlsafe(32))"
docker compose up -d
```

Create the first platform admin at `http://localhost:3201/setup` (it asks for `ADMIN_SECRET`), or:

```bash
curl -s -X POST http://localhost:8201/admin/bootstrap \
  -H "X-Admin-Secret: $ADMIN_SECRET" \
  -H "Content-Type: application/json" \
  -d '{"email":"admin@example.com","password":"<12+ chars with a letter and a digit>","full_name":"Admin","org_name":"My Org"}'
```

Bootstrap works once. Production has no default account; `ENVIRONMENT=development` seeds the
development bootstrap admin (`admin@runledger.local` / `runledger`, refused outside development) instead
(see [Docker Compose](docs/deployment/docker-compose.mdx)).

| URL | Purpose |
|---|---|
| `http://localhost:3201` | Dashboard |
| `http://localhost:8201/reference` | Interactive API reference |
| `http://localhost:8210/gateway` | Rust gateway (OpenAI-compatible) |
| `http://localhost:4318` | OTLP/HTTP receiver |
| `http://localhost:8201/mcp` | RunLedger MCP endpoint |
| `http://localhost:8206/mcp` | Optimization MCP gateway |

See [Service ports](docs/deployment/configuration.mdx) for the full map.

### Instrument your first application

```python
from runledger_sdk import RunLedger
import openai

rl = RunLedger(api_key="rl_...")
rl.instrument()

with rl.context(end_user_id="u_123", feature_tag="support-chat"):
    openai.OpenAI().chat.completions.create(model="gpt-4o-mini", messages=[...])
```

Alternatively, point any OpenAI-compatible client at the gateway directly:

```python
import openai

client = openai.OpenAI(
    base_url="http://localhost:8210/gateway",
    api_key="rl_...",
)
client.chat.completions.create(model="gpt-4o-mini", messages=[...])
```

For a populated demo, finish `/setup`, then run the separate `runledger-demo` repository's
simulator against your stack. It drives RunLedger only through its public APIs (gateway,
SDK, ingest, OTLP, MCP). Operator tools (backup, restore, gateway bench, MCP checks) are
in [scripts/ops/](scripts/ops/README.md).

## Deployment

RunLedger supports four integration models, each suited to different operational requirements:

| Model | In request path | Enforcement | Typical use |
|---|:---:|---|---|
| **Inline gateway** | Yes | Full routing, cache, budget, runtime controls | OpenAI-compatible apps and agents |
| **Out-of-band SDK** | No | Advisory pre-checks + rich telemetry | App code you can instrument |
| **Passive OTLP** | No | Observe-only | Existing telemetry estates |
| **MCP control plane** | Sometimes | Budget, policy, run logging, optimization guidance | Desktop agents and external tools |

### Deployment topology

A typical production deployment separates the control plane from the data plane. The Rust gateway handles latency-sensitive traffic, while the Python API serves dashboards, configuration, and background processing.

```mermaid
flowchart TB
  subgraph edge["Client-facing"]
    caddy["Reverse proxy\n(Caddy / Nginx)"]
  end

  subgraph data["Data plane"]
    gw["Rust gateway\nport 8210"]
  end

  subgraph control["Control plane"]
    api["FastAPI\nport 8201"]
    web["Next.js dashboard\nport 3201"]
    worker["Celery workers"]
    beat["Celery beat"]
  end

  subgraph storage["Storage"]
    pg[("PostgreSQL")]
    redis[("Redis")]
    qdrant[("Qdrant")]
  end

  subgraph optimization["Optimization services"]
    embed["Embedding"]
    semcache["Semantic cache"]
    compiler["Context compiler\n+ Headroom"]
    router["Intelligent router"]
    rerank["Reranker"]
    flywheel["Flywheel"]
  end

  caddy --> gw
  caddy --> web
  caddy --> api
  gw --> api
  api --> pg
  api --> redis
  api --> qdrant
  worker --> pg
  worker --> redis
  api --> optimization
  gw --> optimization
```

### Compose profiles

`docker compose up -d` starts the full stack: API, dashboard, gateway, workers, Postgres, Redis,
Qdrant, MinIO, Letta, the optimization and agentic services, the OpenTelemetry Collector and the
local TLS proxy. One profile is optional:

| Profile | What it adds | Use case |
|---|---|---|
| `streaming` | Redpanda broker + console | Kafka export to the bundled broker |

```bash
docker compose up -d                       # full stack
docker compose --profile streaming up -d   # plus the bundled Kafka broker
```

Set `COMPOSE_PROFILES=streaming` in `.env` to include it in every compose command.

| | |
|---|---|
| [Docker Compose](docs/deployment/docker-compose.mdx) | [Configuration](docs/deployment/configuration.mdx) |
| [Helm / Kubernetes](docs/helm.md) | [High availability](docs/ha.md) |
| [Backup and restore](docs/backup-restore.md) | [Architecture](docs/architecture.md) |
| [Versioning policy](docs/versioning-policy.md) | [Changelog](CHANGELOG.md) |

## Contributing

Contributions are welcome. See [CONTRIBUTING.md](CONTRIBUTING.md) for setup and workflow.

Every pull request runs these checks (`.github/workflows/ci.yml`); run them locally before pushing:

| Check | Command |
|---|---|
| API lint, types, tests | `uv run ruff check apps/api && uv run mypy apps/api/runledger_api && uv run pytest apps/api/tests` |
| SDK tests | `uv run pytest packages/sdk/tests` |
| Gateway runtime checks and p50/p99 preflight overhead (throwaway Postgres + Redis) | `make verify-inproc` (`DATABASE_URL`, `REDIS_URL` set) |
| Migrations: one Alembic head, upgrade and downgrade on Postgres | `cd apps/api && uv run alembic heads && uv run alembic upgrade head` |
| Web types, lint and build | `cd apps/web && npm run typecheck && npm run lint && npm run build` |
| Dead links and orphans: every internal link matches a page, every page is in the nav (`lib/nav.ts`) | `cd apps/web && npm run check:routes` (`npm run gen:routes` after adding a page) |
| Accessibility lint (report only for now) | `cd apps/web && npm run lint:a11y` |
| Gateway (Rust) | `cd apps/gateway-rs && cargo fmt --check && cargo clippy --all-targets && cargo test` |
| Helm chart | `helm lint infra/helm/runledger` |
| E2E smoke: sign in, open every page in the six sidebar areas, check old-URL redirects | `docker compose up -d`, then `cd apps/web && npm run e2e` |
| End-to-end verification of every product area against a running stack ([tests/e2e](tests/e2e/README.md), report only for now) | `make verify` |

New UI should use the shared kit in `apps/web/components/ui` (see its README).

## License

[Apache License 2.0](LICENSE)
