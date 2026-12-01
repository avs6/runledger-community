/* eslint-disable no-console */
// Realistic data for the accessibility run (review W2-B3).
//
// The empty development seed hides problems that only show with data: unnamed row buttons,
// unfocusable scroll areas, tables that overflow on a phone. This global setup fills a stack
// through the same public APIs an integrator uses (no seed scripts, no demo seeding):
//
//   1. signs in as the dev platform admin and mints a short-lived API key,
//   2. creates three workflows, a gateway route (to a mock OpenAI-compatible provider),
//      a price for it, budgets, an alert rule, tags, an agent and a prompt,
//   3. sends chat completions through gateway-rs (so Requests, routing and cost are real),
//   4. ingests ~40 runs over the last week with spans, model calls, tool calls, outcomes,
//      end users and sessions (/ingest/v1/batch, like the SDK),
//   5. waits until the worker has written the runs.
//
// Run it only against a throwaway stack you own. It refuses non-local hosts and needs the
// API and gateway URLs spelled out:
//
//   E2E_SEED_TRAFFIC=1 E2E_API_URL=http://127.0.0.1:8295 E2E_GATEWAY_URL=http://127.0.0.1:8296 \
//   E2E_BASE_URL=http://127.0.0.1:3295 npx playwright test
//
// The gateway's OLLAMA_BASE_URL must point at tests/e2e/helpers/mock_openai_provider.py.
// Re-running is safe: existing names (409) are reused and new runs get new ids.

const EMAIL = process.env.E2E_EMAIL ?? 'admin@runledger.local'
const PASSWORD = process.env.E2E_PASSWORD ?? 'runledger'

const WORKFLOWS = [
  { name: 'Support triage', feature_tag: 'support-triage', alias: 'support-bot' },
  { name: 'Nightly summarizer', feature_tag: 'nightly-summary' },
  { name: 'Invoice extractor', feature_tag: 'invoice-extract' },
]
const MODELS: [string, string][] = [
  ['openai', 'gpt-4o-mini'],
  ['openai', 'gpt-4o'],
  ['anthropic', 'claude-3-5-haiku'],
]
const TOOLS = ['search_kb', 'crm_lookup', 'send_email', 'create_ticket']
const OUTCOMES = ['ticket_resolved', 'escalated', 'summary_sent', 'invoice_parsed']

function assertLocal(name: string, raw: string | undefined): string {
  if (!raw) throw new Error(`${name} is required when E2E_SEED_TRAFFIC=1 (point it at your throwaway stack)`)
  const url = new URL(raw)
  if (!['127.0.0.1', 'localhost', '[::1]'].includes(url.hostname)) {
    throw new Error(`${name}=${raw} is not a local address; the traffic fixture only runs against throwaway local stacks`)
  }
  return raw.replace(/\/$/, '')
}

async function call<T = unknown>(base: string, method: string, path: string, token: string | null, body?: unknown, extraHeaders: Record<string, string> = {}): Promise<{ status: number; data: T }> {
  const res = await fetch(`${base}${path}`, {
    method,
    headers: { 'Content-Type': 'application/json', ...(token ? { Authorization: `Bearer ${token}` } : {}), ...extraHeaders },
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  const text = await res.text()
  let data: unknown = text
  try { data = text ? JSON.parse(text) : null } catch { /* keep text */ }
  return { status: res.status, data: data as T }
}

/** Create, treating "already exists" (409) as success so the fixture can be re-run. */
async function ensure(base: string, path: string, token: string, body: unknown, what: string) {
  const r = await call(base, 'POST', path, token, body)
  if (r.status >= 300 && r.status !== 409) console.warn(`[seed-traffic] ${what}: ${r.status} ${JSON.stringify(r.data).slice(0, 200)}`)
  return r
}

const iso = (d: Date) => d.toISOString()
const uuid = () => crypto.randomUUID()
const pick = <T,>(xs: T[], i: number) => xs[i % xs.length]

function runEvents(i: number): unknown[] {
  const wf = pick(WORKFLOWS, i)
  const [provider, model] = pick(MODELS, i * 7 + 1)
  const runId = uuid()
  const spanId = uuid()
  // Spread over the last 7 days so trends, heatmaps and day buckets have shape.
  const start = new Date(Date.now() - ((i * 97) % (7 * 24 * 60)) * 60_000 - 60_000)
  const end = new Date(start.getTime() + 800 + (i % 9) * 450)
  const failed = i % 11 === 5
  const inTok = 300 + (i * 131) % 2400
  const outTok = 40 + (i * 17) % 600
  const events: unknown[] = [
    {
      event_type: 'run_start', run_id: runId, started_at: iso(start), feature_tag: wf.feature_tag,
      end_user_id: `customer-${String(1 + (i % 9)).padStart(3, '0')}`, session_id: `sess-${Math.floor(i / 3)}`,
      deployment_version: i % 2 ? 'v1.4.0' : 'v1.5.0', metadata: { channel: pick(['web', 'email', 'slack'], i) },
      ...(i % 4 === 0 ? { agent_name: 'triage-bot' } : {}),
    },
    { event_type: 'span_start', run_id: runId, span_id: spanId, span_type: 'llm', name: 'answer', started_at: iso(start) },
    {
      event_type: 'provider_call', run_id: runId, span_id: spanId, provider, model,
      input_tokens: inTok, output_tokens: outTok, cached_input_tokens: i % 3 === 0 ? Math.floor(inTok / 3) : 0,
      latency_ms: 400 + (i * 53) % 2600, status: failed ? 'error' : 'success', ...(failed ? { error_type: 'rate_limit' } : {}),
    },
    { event_type: 'span_end', run_id: runId, span_id: spanId, status: failed ? 'failed' : 'succeeded', ended_at: iso(end) },
  ]
  for (let t = 0; t < 1 + (i % 3); t++) {
    events.push({ event_type: 'tool_call', run_id: runId, tool_call_id: uuid(), tool_name: pick(TOOLS, i + t), tool_type: t === 2 ? 'write' : 'read', duration_ms: 50 + t * 120, status: 'success' })
  }
  if (!failed) events.push({ event_type: 'outcome', run_id: runId, event_id: uuid(), outcome_type: pick(OUTCOMES, i), success: i % 6 !== 0, labels: { csat: 3 + (i % 3) } })
  events.push({ event_type: 'run_end', run_id: runId, status: failed ? 'failed' : 'succeeded', ended_at: iso(end), total_input_tokens: inTok, total_output_tokens: outTok })
  return events
}

export default async function seedTraffic() {
  if (!process.env.E2E_SEED_TRAFFIC) return
  const api = assertLocal('E2E_API_URL', process.env.E2E_API_URL)
  const gateway = process.env.E2E_GATEWAY_URL ? assertLocal('E2E_GATEWAY_URL', process.env.E2E_GATEWAY_URL) : null
  const started = Date.now()

  const login = await call<{ api_key: string }>(api, 'POST', '/auth/login', null, { email: EMAIL, password: PASSWORD })
  if (login.status !== 200) throw new Error(`[seed-traffic] sign-in failed: ${login.status}`)
  const session = login.data.api_key
  const key = await call<{ id: string; key: string }>(api, 'POST', '/settings/api-keys', session, { name: 'e2e-a11y-traffic', scopes: ['read', 'write', 'ingest', 'gateway'] })
  if (key.status >= 300) throw new Error(`[seed-traffic] could not mint an API key: ${key.status} ${JSON.stringify(key.data).slice(0, 200)}`)
  const raw = key.data.key

  // Managed entities, so list pages have rows and row actions.
  await ensure(api, '/providers/pricing', session, { provider: 'ollama', model: 'llama3', input_cost_per_1m: 0.5, output_cost_per_1m: 1.5 }, 'pricing')
  await ensure(api, '/gateway/routes', session, { alias: 'support-bot', provider: 'ollama', target_model: 'llama3', priority: 10 }, 'route')
  await ensure(api, '/gateway/routes', session, { alias: 'summarizer', provider: 'ollama', target_model: 'llama3', priority: 20 }, 'route 2')
  for (const wf of WORKFLOWS) {
    await ensure(api, '/workflows', session, { name: wf.name, feature_tag: wf.feature_tag, ...(wf.alias ? { gateway_alias: wf.alias } : {}) }, `workflow ${wf.name}`)
  }
  await ensure(api, '/budgets', session, { scope_type: 'workspace', period_type: 'monthly', limit_usd: 250, action: 'notify' }, 'workspace budget')
  await ensure(api, '/budgets', session, { scope_type: 'feature_tag', scope_id: 'support-triage', period_type: 'daily', limit_usd: 15, action: 'block' }, 'workflow budget')
  await ensure(api, '/alerts/rules', session, { name: 'Support error rate', metric: 'error_rate', operator: 'gt', threshold: 0.1, window_minutes: 60, email_enabled: false }, 'alert rule')
  await ensure(api, '/tags', session, { category: 'workflow', key: 'environment', value: 'production', is_active: true }, 'tag')
  // Agents allow duplicate names, so look before creating.
  const agents = await call<{ items?: { name: string }[] }>(api, 'GET', '/agents?limit=200', session)
  if (!agents.data?.items?.some((a) => a.name === 'triage-bot')) {
    await ensure(api, '/agents', session, { name: 'triage-bot', agent_type: 'chat', status: 'active', allowed_aliases: ['support-bot'] }, 'agent')
  }
  await ensure(api, '/prompts', session, { name: 'support-reply', description: 'First reply to a support ticket', default_environment: 'dev' }, 'prompt')

  // Real gateway traffic through the mock provider.
  let gw = 0
  if (gateway) {
    for (let i = 0; i < 12; i++) {
      const r = await call(gateway, 'POST', '/gateway/chat/completions', raw, {
        model: i % 4 === 3 ? 'summarizer' : 'support-bot',
        messages: [{ role: 'user', content: `Customer ${i}: my invoice total looks wrong, can you check?` }],
        metadata: { session_id: `gw-sess-${Math.floor(i / 4)}`, end_user_id: `customer-${String(1 + (i % 5)).padStart(3, '0')}` },
        cache: false,
      })
      if (r.status === 200) gw++
      else if (i === 0) console.warn(`[seed-traffic] gateway call: ${r.status} ${JSON.stringify(r.data).slice(0, 200)}`)
    }
  }

  // SDK-style ingest, in batches.
  const RUNS = 40
  const all: unknown[] = []
  for (let i = 0; i < RUNS; i++) all.push(...runEvents(i))
  for (let i = 0; i < all.length; i += 80) {
    const r = await call(api, 'POST', '/ingest/v1/batch', raw, { events: all.slice(i, i + 80) })
    if (r.status !== 202) throw new Error(`[seed-traffic] ingest batch: ${r.status} ${JSON.stringify(r.data).slice(0, 300)}`)
  }

  // Wait for the worker to apply the events.
  let total = 0
  for (let tries = 0; tries < 60; tries++) {
    const r = await call<{ total?: number; items?: unknown[] }>(api, 'GET', '/runs?limit=1', session)
    total = Number(r.data?.total ?? 0)
    if (total >= RUNS) break
    await new Promise((res) => setTimeout(res, 1000))
  }
  if (total < RUNS) console.warn(`[seed-traffic] only ${total} runs visible after waiting; is a Celery worker consuming the ingest queue?`)
  await call(api, 'DELETE', `/settings/api-keys/${key.data.id}`, session)
  console.log(`[seed-traffic] ${total} runs, ${gw} gateway calls, ${((Date.now() - started) / 1000).toFixed(1)} s`)
}
