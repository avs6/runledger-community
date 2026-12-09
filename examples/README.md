# RunLedger examples

One runnable journey per feature area, numbered by area. Each example creates what it
needs, cleans up after itself, prints what happened and exits non-zero if anything didn't
work. They run against any RunLedger stack: the local Docker Compose stack, a staging
install, or the CI smoke stack.

| Range | Area |
|---|---|
| 10–18 | Workflows and instrumentation (SDKs, OTLP, ingest, MCP) |
| 20–23 | Gateway |
| 30–34 | Governance |
| 40–43 | FinOps |
| 50–53 | Observability |
| 60–64 | Build and improve |
| `ts/` | TypeScript SDK |

## Setup

```bash
docker compose up -d            # or point the URLs in .env at your stack
make samples-env                # examples/.env from .env.example
make samples-setup              # examples/.venv + requirements.txt, and ts/ deps
cd examples && .venv/bin/python 10_workflow_spine.py   # Windows: .venv\Scripts\python
make samples-run                # every Python example; make samples-run TS=1 adds ts/
```

Without make: `cd examples && python -m venv .venv && .venv/bin/pip install -r requirements.txt`
(run it from `examples/`: the SDK is installed from `../packages/sdk`). For TypeScript:
`cd examples/ts && npm install && npx tsx --env-file=../.env 01_openai.ts`.

## How the examples authenticate

Two credentials, two jobs (see [`_common.py`](_common.py), and [`ts/_common.ts`](ts/_common.ts)):

- **Management calls** (routes, budgets, keys, approvals, billing, …) sign in with
  `RUNLEDGER_EMAIL` / `RUNLEDGER_PASSWORD`. The session key lasts 15 minutes; the helper
  refreshes it with the refresh token before it expires and signs out at the end. On a
  development stack the bootstrap admin is `admin@runledger.local` / `runledger`.
- **Data-plane calls** (SDK, `/ingest`, `/v1/traces`, the gateway) use a workspace API key:
  `RUNLEDGER_API_KEY`, or, when it's empty, a temporary key the example creates with your
  session and revokes when it's done.

Model calls go through the gateway (`RUNLEDGER_GATEWAY_URL`) to a route each example
creates for the run. By default that route is `ollama`/`llama3`: a local Ollama, or the
mock OpenAI-compatible provider the CI job uses. Set `RUNLEDGER_EXAMPLE_PROVIDER` and
`RUNLEDGER_EXAMPLE_MODEL` to use a real provider configured on the gateway. No example
calls an internal service port or needs an internal token.

## Index

| Example | Feature | Docs |
|---|---|---|
| [10_workflow_spine](10_workflow_spine.py) | Define a workflow, run traffic as it with the SDK, read its health and cost by step | [agentic/workflows](../docs/agentic/workflows.mdx) |
| [11_openai_sdk](11_openai_sdk.py) | OpenAI SDK through the gateway; `rl.instrument()` with sessions and end users | [instrumentation/python-sdk](../docs/instrumentation/python-sdk.mdx), [gateway/overview](../docs/gateway/overview.mdx) |
| [12_langchain_langgraph](12_langchain_langgraph.py) | LangChain callback and LangGraph nodes as spans, LLM via the gateway | [instrumentation/python-sdk](../docs/instrumentation/python-sdk.mdx) |
| [13_litellm](13_litellm.py) | LiteLLM instrumentation (provider detection, LiteLLM's own cost) | [litellm](../docs/litellm.md) |
| [14_otlp_openinference](14_otlp_openinference.py) | OTLP traces (OpenInference, GenAI conventions), token metrics, unpriced models | [otlp](../docs/otlp.md), [openinference](../docs/openinference.md), [collector](../docs/collector.md) |
| [15_ingest_reliability](15_ingest_reliability.py) | Idempotent batch ingest, dead letters, signed webhooks with single-use nonces | [ingest-api](../docs/ingest-api.mdx) |
| [16_agents_mcp_tools](16_agents_mcp_tools.py) | Tool registry and runtime check, MCP registry with per-server policies, MCP tool-call tracking, MCP gateway | [governance/tool-governance](../docs/governance/tool-governance.mdx), [administration/mcp-registry](../docs/administration/mcp-registry.mdx), [agentic/agents](../docs/agentic/agents.mdx) |
| [17_fastapi_service](17_fastapi_service.py) | One run per request in a service; context propagation across services | [instrumentation/python-sdk](../docs/instrumentation/python-sdk.mdx) |
| [18_anthropic_sdk](18_anthropic_sdk.py) | Anthropic SDK instrumentation | [instrumentation/python-sdk](../docs/instrumentation/python-sdk.mdx) |
| [20_gateway_routes](20_gateway_routes.py) | Routes, prompt refs, exact cache, request log, decision trace, stats | [gateway/overview](../docs/gateway/overview.mdx), [gateway/routing](../docs/gateway/routing.mdx) |
| [21_gateway_policies](21_gateway_policies.py) | Role matrix, test request, previewed route changes, fallbacks, per-key budget tiers, audit | [gateway/administration](../docs/gateway/administration.mdx), [gateway/runtime-controls](../docs/gateway/runtime-controls.mdx) |
| [22_cache_rate_limits](22_cache_rate_limits.py) | Exact and semantic cache, the workspace cache profile, per-user rate limits | [gateway/caching](../docs/gateway/caching.mdx), [optimization/semantic-cache](../docs/optimization/semantic-cache.mdx) |
| [23_providers_pricing](23_providers_pricing.py) | Price table, workspace prices, costed gateway calls, model catalog | [finops/pricing](../docs/finops/pricing.mdx), [gateway/providers](../docs/gateway/providers.mdx), [administration/ai-hub](../docs/administration/ai-hub.mdx) |
| [24_gateway_rule_snapshot](24_gateway_rule_snapshot.py) | The signed per-workspace rule snapshot: status, version bump on a rule change, sections and Python-fallback markers, rebuild | [gateway/rule-snapshot](../docs/gateway/rule-snapshot.mdx), [administration/system-status](../docs/administration/system-status.mdx) |
| [30_tool_policy_approvals](30_tool_policy_approvals.py) | Tool policies with impact preview, policy check, gateway holds, approve and resume | [governance/tool-governance](../docs/governance/tool-governance.mdx), [governance/approvals](../docs/governance/approvals.mdx), [governance/policy-dry-run](../docs/governance/policy-dry-run.mdx) |
| [31_guardrails_capture](31_guardrails_capture.py) | Guardrails CRUD, testing and gateway enforcement; data capture modes and scopes; PII redaction | [governance/security-controls](../docs/governance/security-controls.mdx), [governance/data-capture-studio](../docs/governance/data-capture-studio.mdx) |
| [32_secrets_audit](32_secrets_audit.py) | Write-only secrets, rotation, audit hash chain, governance audit pack | [governance/audit-log](../docs/governance/audit-log.mdx), [governance/governance-audit-pack](../docs/governance/governance-audit-pack.mdx) |
| [33_access_org_keys](33_access_org_keys.py) | Organization, invites, session refresh, access groups, scoped API keys, search and bulk revoke, suspension | [administration/authentication](../docs/administration/authentication.mdx), [administration/users](../docs/administration/users.mdx), [administration/access-groups](../docs/administration/access-groups.mdx), [administration/api-keys](../docs/administration/api-keys.mdx) |
| [34_alerts_integrations](34_alerts_integrations.py) | Alert rules (search, sort, bulk pause/enable), Slack test, Kafka export, plugins, retention policies and dry-run purge | [governance/alerts](../docs/governance/alerts.mdx), [administration/plugins](../docs/observability/onboarding.mdx), [governance/retention](../docs/governance/retention.mdx), [integrations/kafka-export](../docs/integrations/kafka-export.mdx) |
| [40_budgets](40_budgets.py) | Simulate, enforce at the gateway (429), burn-down, scoped budgets, runaway holds, tags | [finops/budgets](../docs/finops/budgets.mdx), [governance/tags-taxonomy](../docs/governance/tags-taxonomy.mdx) |
| [41_billing_close](41_billing_close.py) | Billing periods, reconciliation, signed close, signature verification, cost ledger and the org's tenant ledger view | [finops/billing](../docs/finops/billing.mdx), [finops/ledger](../docs/finops/ledger.mdx) |
| [42_chargeback_economics](42_chargeback_economics.py) | Chargeback reports, cost centers and split rules, unit economics, roll-ups | [finops/chargeback](../docs/finops/chargeback.mdx), [observability/economics](../docs/observability/economics.mdx) |
| [43_outcomes_roi](43_outcomes_roi.py) | Business outcomes and quality scores per run, ROI per workflow | [finops/outcomes](../docs/finops/outcomes.mdx) |
| [50_runs_investigation](50_runs_investigation.py) | Runs (server-side search and sort), requests, compare, sessions, request flow, per-key investigation, runbooks | [observability/runs](../docs/observability/runs.mdx), [observability/sessions](../docs/observability/sessions.mdx), [observability/request-flow](../docs/observability/request-flow.mdx), [observability/runbooks](../docs/observability/runbooks.mdx) |
| [51_analytics_model_usage](51_analytics_model_usage.py) | Spend over time, by model, feature and end user; model scorecards | [observability/analytics](../docs/observability/analytics.mdx), [observability/model-usage](../docs/observability/model-usage.mdx), [observability/users](../docs/observability/users.mdx) |
| [52_search_prefs_notifications](52_search_prefs_notifications.py) | First-run checklist, search, saved views, settings, notifications, bulk undo | [observability/power-user](../docs/observability/power-user.mdx), [governance/notification-centre](../docs/governance/notification-centre.mdx), [observability/onboarding](../docs/observability/onboarding.mdx) |
| [53_platform_health](53_platform_health.py) | Health probes, system status, backups, email delivery | [administration/system-status](../docs/administration/system-status.mdx), [backup-restore](../docs/backup-restore.md) |
| [60_prompts](60_prompts.py) | Prompt versions, diff, SDK fetch, promotion with approval, prompt refs in the gateway | [governance/prompts](../docs/governance/prompts.mdx) |
| [61_evaluations](61_evaluations.py) | Scores, rule evaluators, datasets, eval experiments through the gateway | [governance/evaluations](../docs/governance/evaluations.mdx), [observability/replay-lab](../docs/observability/replay-lab.mdx) |
| [62_vector_stores_playground](62_vector_stores_playground.py) | Playground sessions and model comparison; vector store registry | [agentic/playground](../docs/agentic/playground.mdx), [agentic/vector-stores](../docs/agentic/vector-stores.mdx) |
| [63_optimization](63_optimization.py) | Intelligent routing and context compiler through the gateway, agent memory, opportunities, simulator, flywheel | [optimization/intelligent-routing](../docs/optimization/intelligent-routing.mdx), [optimization/context-compiler](../docs/optimization/context-compiler.mdx), [optimization/cognitive-layer](../docs/optimization/cognitive-layer.mdx), [optimization/flywheel](../docs/optimization/flywheel.mdx) |
| [64_headroom](64_headroom.py) | Headroom on a route: compress a tool-heavy request through the gateway (token, cache and off), then read the savings from `X-RunLedger-Decision`, the decision trace and the request record | [optimization/headroom](../docs/optimization/headroom.mdx), [optimization/context-compiler](../docs/optimization/context-compiler.mdx) |
| [65_gateway_decision_engine](65_gateway_decision_engine.py) | The Rust decision engine: shadow a workspace, read the evidence (compared, mismatches, fallbacks per reason, decision time), switch to rust and roll back | [gateway/decision-engine](../docs/gateway/decision-engine.mdx) |
| [66_scim_provisioning](66_scim_provisioning.py) | SCIM 2.0 as an identity provider sees it: a token, provision a user, push a group that raises their role, deactivate, deprovision, revoke | [governance/scim](../docs/governance/scim.mdx) |
| [ts/01_openai](ts/01_openai.ts) | TypeScript: OpenAI through the gateway; `rl.instrument()` with sessions | [instrumentation/typescript-sdk](../docs/instrumentation/typescript-sdk.mdx) |
| [ts/02_streaming](ts/02_streaming.ts) | TypeScript: streaming through the gateway and with SDK instrumentation | [instrumentation/typescript-sdk](../docs/instrumentation/typescript-sdk.mdx) |
| [ts/03_workflow](ts/03_workflow.ts) | TypeScript: runs attributed to a workflow with `rl.withWorkflow()` | [instrumentation/typescript-sdk](../docs/instrumentation/typescript-sdk.mdx) |

## What needs more than the core stack

Every example passes against the API, a worker, beat and the gateway. A few steps use
optional services and say so instead of failing when they're absent:

- **Semantic cache, context compiler, flywheel, vector-store sync**: the optimization
  services and Qdrant from the full `docker compose` stack. Without them the gateway
  fails open, and the examples print what was skipped.
- **MCP gateway** (16): set `RUNLEDGER_MCP_URL`.
- **Slack, Kafka** (34): set `SLACK_WEBHOOK_URL`, `RUNLEDGER_KAFKA_BOOTSTRAP`.
- **Direct-to-provider parts** (11, ts/01, ts/02): set `OPENAI_API_KEY` (and
  `OPENAI_BASE_URL` for any OpenAI-compatible server).

## CI

The `examples-smoke` job in `.github/workflows/ci.yml` starts Postgres, Redis, the API,
a worker, beat, gateway-rs and the mock provider
(`tests/e2e/helpers/mock_openai_provider.py`), then runs `run_examples.py --ts` with a
timeout per example. It is report-only (`continue-on-error`) while it beds in.
