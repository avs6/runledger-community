# Changelog

All notable changes to RunLedger Community are documented in this file.

The product (API, workers, web, gateway-rs, optimization services, Helm chart) has one SemVer version;
the Python and TypeScript SDKs are versioned on their own. See
[docs/versioning-policy.md](docs/versioning-policy.md).

## [1.0.0-beta.2] - Unreleased

The product review burn-down, Waves 0–3. Upgrade notes: [docs/upgrade.md](docs/upgrade.md).

### Breaking

- Plugins are webhook-only (Wave 3.5): `plugin_type` must be `webhook`, `config.url` is required and `hooks`
  accepts only `on_guardrail_violation` and `on_approval_required` (the hooks that fire). The transformer,
  enricher and validator types and `POST /plugins/seed-defaults` never ran and are removed; existing plugins of
  those types are deactivated by the `w35a_platform_governance` migration.
- Tool Governance › Dry Run no longer has the Report and Promote buttons (they called endpoints that never
  existed); use Preview impact and an `audit`-action policy as shadow mode.
- One product version: code, chart `version`/`appVersion` and the status page report `1.0.0-beta.2`
  (Python packages `1.0.0b2`). Published images keep their `v1beta1` tags; the Helm chart's default image
  tag is now `1.0.0-beta.2`, so pin `image.tag` until that release is tagged.
- Dashboard sessions are 15-minute keys renewed with a refresh token (`POST /auth/refresh`); logout,
  switch and revoke end the whole session. Existing sessions sign in again after their old expiry.
- Management endpoints (pricing, API keys, budget writes, billing, ledger, system status, alert rules,
  access groups, …) need a dashboard session; workspace API keys are for data-plane calls.
- Production deployments need `SECRETS_MASTER_KEY`, `GATEWAY_INTERNAL_TOKEN` and `MCP_INTERNAL_TOKEN`; the
  Helm chart refuses to render without them. gateway-rs no longer uses the shared admin secret.
- Removed: demo seeding (`/settings/demo-seed`, `/settings/demo-status`, `/settings/demo-reset` and the
  Onboarding "Demo Mode & Labs" step), the 68 per-page `*-posture` analytics endpoints (use
  `GET /context`), the unsigned `POST /ingest/v1/webhook` (use `/ingest/v1/signed`), the record-only
  `POST /workflows/{id}/runs` and step endpoints, model budgets as a separate entity (now
  `scope_type=model` budgets), projects, project keys and team models (tables dropped), and
  `GET /settings/ops/feature-flags`.
- List endpoints page with `limit`/`offset` and return the total in `X-Total-Count` instead of the body.
- Dashboard pages were regrouped into six areas (Workflows, Runs, Gateway, Governance, FinOps, Admin);
  every old URL redirects with a 308. Map: [docs/reference/navigation.mdx](docs/reference/navigation.mdx).
- The `runledger-compression` service (LLMLingua-2, port 8209) and the compiler's `tool_output` and
  `compress` stages are removed (Wave 4). Headroom replaces them inside the Context Compiler; old route keys
  are ignored with a deprecation note. Remove the container and the `COMPRESSION_*` variables from `.env`.

### Added

- Web fonts are self-hosted (npm `@fontsource-variable/*` through `next/font/local`): image builds no longer
  fetch Google Fonts, which failed CI builds and blocked offline builds.
- CI (Wave 5.5 #21, Wave 6): a `golden` job runs the golden decision tests on the Python preflight, on the Rust
  engine and with shadow parity (a missing database fails instead of skipping: `RUNLEDGER_GOLDEN_REQUIRE_DB=1`;
  locally `make verify-golden-rust`); a `gateway-e2e-bench` job (report-only) measures non-streamed, streamed
  and exact-cache-hit overhead on both decision engines and req/s per API core on a real stack
  (`scripts/ops/bench/gateway_e2e_bench.py`, `scripts/ops/bench/ci/compose.yml`), with thresholds, into the job
  summary. The examples-smoke and live e2e jobs now start the gateway writer (gateway calls were never recorded
  in CI), the semantic-cache services and the context compiler, and set `RUNLEDGER_BACKUP_SECRET_ACCESS_KEY` and
  the mock timestamp authority.
- SCIM 2.0 provisioning (Wave 5.5 #18): `/scim/v2` Users and Groups (create, get, list with `eq` filters,
  PUT, PATCH, DELETE) plus discovery, for Okta, Entra ID and other identity providers. Users are org members
  with a membership in the token's workspace (`active: false` suspends and signs out, DELETE deprovisions);
  groups are SCIM-managed access groups, and a token maps group names to workspace roles (the highest
  wins). Org admins manage tokens at `/scim-tokens` and in Settings → Organization → SCIM provisioning;
  members and access groups show a SCIM badge. Migration `w55_scim`. Docs: `governance/scim.mdx`; example
  66; e2e `test_scim.py`.
- Gateway rule snapshot (Wave 5): every workspace's preflight rules (keys, IP ACLs, budgets, routes,
  guardrails, agent and tool policies…) as one signed, versioned document in Redis, republished after every
  audited change (~65 ms) with a pub/sub invalidation, reconciled every 30 s, and marked where a reader must
  fall back to Python. Operator endpoints `GET /gateway/runtime/snapshot`, `…/snapshot/status`,
  `POST …/snapshot/rebuild`; version and age on System Status. Replaces the unused route-only
  `/gateway/runtime/snapshot` response. Golden decision tests in `tests/golden/`. See
  [docs/gateway/rule-snapshot.mdx](docs/gateway/rule-snapshot.mdx).
- Rust gateway decision engine (Wave 5): gateway-rs decides the preflight itself from the rule snapshot and the
  shared Redis counters, per workspace: `python` (default), `shadow` (Rust decides read-only, Python is served,
  answers compared) or `rust` (Rust served, anything it cannot decide falls back to Python). Switch and stats at
  `GET/PUT /gateway/engine` and Model Gateway → Advanced; switching to `rust` needs 7 days of mismatch-free
  shadow traffic (`force` overrides). System Status shows the mismatch rate, fallbacks per reason and decision
  overhead. gateway-rs settings `RUNLEDGER_GATEWAY_DECISION_ENGINE` and `RUNLEDGER_GATEWAY_API_KEY_PEPPER`. The
  golden tests pass on both engines (`--golden-engine cmd:…/golden-engine`, `--golden-parity`). For a request
  Rust decided, the pre-call guardrail events and the key's usage stamp ride on its finalize (or, without one,
  a `decision` entry on the gateway write stream), not an API call per request. Calls from gateway-rs with valid internal credentials no longer count against
  the `/gateway` ingest rate limit (they shared one per-IP bucket, about 167 calls/s for the whole gateway).
  The gateway writer runs one process per CPU its container may use (`GATEWAY_WRITER_PROCESSES`; recording a
  write is CPU-bound, so one process was one core), and a finalize costs 15 SQL statements instead of 22
  (response guardrails evaluated only when the workspace has one, one pricing and one workflow lookup, export
  configs read once per transaction, the run, span and provider call in one flush): about 28% less CPU.
- `scripts/ops/bench/run_benchmark.py --processes N` splits the in-flight requests across N client
  processes. One Python client saturates near 1,500 req/s, so load tests at 16 or more in flight were
  measuring the client: gateway-rs serves 3,500–4,900 req/s on two cores where one client saw 650–800.
  See [docs/gateway/decision-engine.mdx](docs/gateway/decision-engine.mdx).
- Headroom compression (Wave 4): a Context Compiler stage (headroom-ai 0.45.0, pinned) that compresses tool
  output, logs, search results and prose per route (`context_compiler_config.headroom`, cache / token /
  lossless agent modes, `X-RunLedger-Headroom` per request), fails open and records tokens and dollars saved
  on each gateway request and in `X-RunLedger-Decision`. The compiler image bakes the Kompress model and
  runs fully offline; it needs 1.5 GB of memory. See [docs/optimization/headroom.mdx](docs/optimization/headroom.mdx).

- Buffered streams (Wave 3.5): a streamed gateway request is buffered when post-call guardrails or an
  argument-only tool block apply; finalize enforces (451/202) before the answer is sent as SSE
  (`X-RunLedger-Stream: buffered`). Previously those rules were recorded but not enforced on streams.
- `X-RunLedger-Spend-Control` (`budget`, `key_tier`, `agent_envelope`, `route_cap`) on every spend refusal; the spend
  controls are documented as one model with a fixed precedence. Key-tier refusals now say
  `X-Cost-Cap-Reason: budget_tier_exceeded`.
- Contract tests: every `apps/web/lib/api` path exists in the OpenAPI spec; gateway-rs payloads match the
  API's runtime schemas (fixtures in `apps/gateway-rs/contract/`).
- Workflow spine: `workflow_id` on runs (from feature tag, header or OTLP attribute), full workflow CRUD,
  a workflow page with runs, cost, budgets, evaluations and policies, and a first-workflow wizard.
- Gateway: per-key tiers (allowed models, RPM, TPM on real tokens, spend cap), `X-RunLedger-Decision`
  header and a "why this route" panel, route test request and diff before save, prompt references
  (`"prompt": "name@prod"`), trigger-based fallbacks, Redis-backed route cost caps.
- Governance: one `ToolPolicy` system enforced by the gateway, MCP proxy and SDK check; approvals as
  gateway holds (202 + approval id, including streamed requests with call-time conditions); a policy
  simulator that replays recent traffic; hash-chained audit log with `GET /audit/verify`; separation of
  duties on approvals; write-only encrypted secrets with rotation (Fernet or KMS envelope); Postgres
  row-level security as defence in depth.
- FinOps: durable budget spend, scheduled overrides, budget burn-down with forecast-to-breach and
  simulation, sealed-snapshot ledger verification with an off-box anchor.
- Runs: saved views and pinned filters, run compare, trace waterfall, live view over SSE, charts served
  from hourly rollups with a parity test.
- Build: one experiment system (eval and replay) that runs through the gateway, gateway-backed LLM judge,
  score-gated prompt promotion through approvals, Flywheel route recommendations with audit and rollback.
- First run: an onboarding checklist computed from real data, a notification centre, helpful empty states
  and inline help, and an API Explorer (Redoc) with try-it in the dashboard.
- Power users: ⌘K search, per-user preferences, bulk archive with undo.
- Accessibility: skip link, keyboard-operable tabs, dialogs, charts ("View as table") and graphs, a
  drawer navigation on small screens, Pause on live views; WCAG 2.1 AA checklist and VPAT under
  `docs/accessibility/`.
- Platform: dashboard BFF with an httpOnly session cookie, one-time `/setup` bootstrap, production
  configuration checks, CI-built immutable images, system status with version-skew detection.
- Verification: `tests/e2e/` (pytest, `make verify` against a running stack, `make verify-inproc` for the
  gateway hot path) replaces the `scripts/run_demo.py verify-*` commands.
- Docs: generated endpoint index and OpenAPI spec (`docs/api-reference/openapi.json`,
  `docs/_tools/gen_api_reference.py`) and a docs checker (`docs/_tools/check_docs.py`).

### SDKs

- Python SDK `runledger-sdk` 0.8.0 (unreleased): `@rl.workflow` decorator and workflow/agent attribution,
  `runledger mcp-bridge` (stdio bridge for MCP clients), streamed OpenAI and Anthropic calls recorded at
  stream end. Details in `packages/sdk/CHANGELOG.md`.
- TypeScript SDK `@runledger/sdk` 0.7.0 (unreleased): `withWorkflow()` and workflow/agent options on
  `withTask()`, fixed OpenAI streaming (`stream is not async iterable`). Details in
  `packages/ts-sdk/CHANGELOG.md`.

### Changed

- Local HTTPS through `runledger-caddy` works again. `auto_https off` in `infra/Caddyfile` stopped Caddy from
  issuing its `tls internal` certificates, so every handshake on 3443 and 8443 failed; it is now
  `auto_https disable_redirects` with `skip_install_trust`. The docs say how to export and trust the local CA.
- Compose defaults to the `v1beta100` image tag (`RUNLEDGER_TAG`); set `RUNLEDGER_TAG=v1beta1` to stay on the
  published beta images.
- Capture policy on gateway runs is read fresh for every run. A per-process cached copy (5 s) let the gateway
  writer keep capturing prompts for a few seconds after a scope was switched to `METADATA_ONLY`, and miss the
  first run after one was switched to `FULL` (found by CI: example 61 could not replay its run).
- Semantic-cache hits are 4× faster (Wave 5.5 #19): embedding-svc sizes ONNX Runtime's thread pool from the
  container's CPUs instead of the host's (`EMBEDDING_THREADS` overrides; one sentence 100 → 5.5 ms on two
  cores), and semantic-cache-svc uses the async Qdrant client, one pooled connection to embedding-svc, payload
  indexes on the scope filter and a memo of recent embeddings (`SEMANTIC_CACHE_EMBED_MEMO`). Spike harness:
  semantic hit 129.0 / 170.0 → 31.4 / 46.6 ms overhead p50 / p99.
- gateway-rs answers exact-cache hits itself (Wave 5.5): the API mirrors live cache entries to Redis
  (`rl:gateway:xcache:<workspace>:<key>`, expiring with the entry, removed on eviction) and the `rust` decision
  engine reads the mirror; the gateway writer records the hit (hit count, hit/miss counters with savings, the
  `cache_hit` request) from the decision record. Exact-hit overhead on the spike harness: 14.4 / 25.3 → 0.3 / 0.0 ms p50 / p99 (target ≤ 5 ms p99). The
  `exact_cache_lookup` fallback reason is no longer used.
- The ledger has an external anchor (Wave 5.5 #17): with `LEDGER_TSA_URL` set, every sealed day gets an
  RFC 3161 trusted timestamp from that Time-Stamping Authority (optionally pinned with
  `LEDGER_TSA_CERT_SHA256`), checked on every verify (a mismatch is `tampered`) and exportable for
  `openssl ts -verify` (`POST`/`GET /ledger/snapshots/{date}/timestamp`). Compliance tab: **Timestamp** and
  **Export**; FinOps › Ledger: a **Trusted timestamp** column. Migration `w55_ledger_timestamp`.
- Inferred outcomes (Wave 5.5 #16): a finished run with no explicit outcome gets one (`source: "inferred"`,
  `outcome_type: "run"`, `labels.inferred_from`: guardrail block, run status, tool errors or success) from the
  `outcomes.infer` beat task; an explicit outcome replaces it, editing confirms it, `?source=` filters, and
  `OUTCOME_INFERENCE_ENABLED=false` turns it off. Migration `w55_outcome_source`.
- Run detail has **Replay** and **Add to dataset** (Wave 5.5 #13): `POST /experiments/from-run` and
  `POST /datasets/{id}/runs`. Gateway runs now honour the capture policy (they kept no conversation before),
  so a captured gateway run can be replayed, judged and added to datasets.
- Partner guardrails are called in the request path (Wave 5.5 #15): OpenAI moderation, Lakera, Presidio
  (block or redact) and Guardrails AI partners run in the guardrail stage with the rules, in priority order,
  follow their `fallback_action` when unavailable and write guardrail events. Health calls the partner
  (`healthy` / `unhealthy` with `health_detail`); endpoints pass the egress check (`EGRESS_PRIVATE_ALLOWLIST`
  is now passed through by docker-compose). Bedrock, Model Armor, Prompt Security and Lasso report
  `enforced: false`.
- Round-robin routing groups rotate (Wave 5.5 #14): a Redis counter per group walks the routes in priority
  order across every API replica, instead of a random pick. One turn per request (fallback steps reuse it),
  the test-request dry run peeks without advancing, and the decision reason carries the turn
  (`round_robin:2/3`).
- The API-key filter on Runs and Request Explorer is a picker of the workspace's keys (Wave 5.5 #12), fed by
  `GET /runs/facets`, which now returns `api_keys` (id, name, prefix, revoked; no secrets).
- The savings simulator's compression lever is now Headroom (`enable_headroom`; `enable_compression` is
  still accepted), projected from the savings Headroom actually recorded. The policy simulator no longer
  assumes a fixed 20 % cache and 15 % compression saving; it uses the same observed rates.
- Headroom labels estimated token counts (`tokens_estimated` in `headroom_reason`) for models with no
  baked tokenizer, such as Llama, whose tokenizer is gated on Hugging Face.
- The context-compiler image drops LiteLLM's proxy server and boto (1.5 → 1.38 GB), and a lite image
  without Kompress is available (`--build-arg HEADROOM_KOMPRESS=0`, about 820 MB, `-lite` tags); routes
  that ask for Kompress there report `kompress_unavailable`.
- The end-to-end suite defaults to `127.0.0.1` for the API (Windows tried IPv6 first and waited about
  2 s per connection; the API health sweep drops from 8 minutes to 10 seconds), and Playwright waits
  for the API and web app to answer before running (fixes the sign-in flake after an API restart).
- Workflow attribution by reference or feature tag no longer lets a workflow without a feature tag win over a
  tag match (a NULL comparison sorted first in Postgres), and tag/alias ties resolve to the oldest workflow
  every time.
- Pre-call guardrail events are now kept: the gateway preflight committed them only when something later in the
  request committed, so many allow and every block event were lost. Gateway queries that pick "the first" row
  (routes, routing groups, budgets, overrides, guardrail rules, default tier, IP ACL rules, agents) now break
  ties by id, so equal priorities resolve the same way in Python and Rust.
- Gateway › Policies › Analyze shows the alias's pending Flywheel recommendations next to the traffic analysis,
  and Model Usage › Scorecards has its daily trend again (`GET /analytics/model-score-trends`); both called
  removed endpoints. `GET /gateway/flywheel/recommendations` takes `alias`. Scorecard error rates now count
  error, timeout and blocked calls and are no longer shown multiplied by 100.
- Route cost-cap counters count a request recorded during seeding exactly once; `prompt_versions.variables`
  is JSONB; `argument_contains` tool rules with a `key` now match OpenAI-style (JSON-string) tool-call arguments.
- Operator tools moved to `scripts/ops/` (backup, restore, bench, Kafka consumer, MCP bridge and validator).
- The development bootstrap admin (`admin@runledger.local`, `ENVIRONMENT=development` only) is no longer
  called the demo admin.
- Sample traffic lives in the separate [`runledger-demo`](https://github.com/avs6/runledger-demo) repository, which uses only public surfaces.
- Docs: duplicate pages merged, demo-only pages removed, every page in the Mintlify navigation, which
  moved from the deprecated `mint.json` to `docs.json` (passes `mint validate` and `mint broken-links`).

## [v1alpha1] - 2026-08-07

Initial alpha release of RunLedger Community as a self-hosted AI operations control plane.

### Added

- one-click demo mode with replay-safe `Full Simulator` and `Quick Seed` flows
- guided demo scenarios, sales engineering walkthrough, and visual regression fixture manifest
- backup operations surfaces including configuration, history, restore drills, and operator docs
- Kafka/Redpanda export foundations, streaming helpers, and demo-oriented event fanout flows
- OTLP collector guidance, metrics/log support groundwork, and local observability profile docs
- advanced routing, gateway health, MCP governance, and tool policy surfaces across the product
- local deployment profiles for core, aux, backup, observability, streaming, TLS demo, and full-demo paths

### Changed

- expanded simulator coverage across apps, teams, team models, tools, approvals, email, backups, traces, intents, outcomes, and savings categories
- refreshed README and docs to reflect current product surfaces, deployment profiles, and demo workflows
- improved local operator guidance for backup/restore, desktop agent setup, hardening, and gateway scale topics

### Notes

- `v1alpha1` is an alpha cut intended for self-hosters, evaluators, and internal demos.
- Enterprise-only roadmap items remain tracked separately and are not part of this alpha commitment.
