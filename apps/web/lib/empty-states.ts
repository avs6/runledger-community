/**
 * Shared empty-state content for the core lists: what the thing is, the next action,
 * a copy-paste snippet that points at this deployment, and the docs page.
 * Rendered by `<EntityEmptyState kind="…" />` (components/ui/empty-state.tsx).
 */
import { GATEWAY_OPENAI_BASE_URL, OTLP_TRACES_URL, PUBLIC_API_URL, SDK_INSTALL } from './endpoints'

export interface EmptyStateContent {
  title: string
  description: string
  cta?: { label: string; href: string }
  secondary?: { label: string; href: string }
  snippet?: { label: string; code: string }
  /** Path under docs/. */
  docs?: string
}

const GATEWAY_CURL = `curl ${GATEWAY_OPENAI_BASE_URL}/chat/completions \\
  -H "Authorization: Bearer $RUNLEDGER_API_KEY" \\
  -H "Content-Type: application/json" \\
  -d '{"model": "support", "messages": [{"role": "user", "content": "Hello"}]}'`

export const EMPTY_STATES = {
  workflows: {
    title: 'Create your first workflow',
    description:
      'A workflow names a piece of AI work and collects its runs, cost, quality and controls. Link it to a feature tag or gateway alias and traffic is attributed automatically.',
    cta: { label: 'Start guided setup', href: '/workflows/new' },
    docs: 'concepts.mdx',
  },
  runs: {
    title: 'No runs recorded yet',
    description:
      'Runs appear when traffic reaches RunLedger: through the gateway, the SDK, OTLP or MCP. Send one request through the gateway to see the first run land.',
    cta: { label: 'Set up a workflow', href: '/workflows/new' },
    secondary: { label: 'Other ways to connect', href: '/onboarding' },
    snippet: { label: 'First request through the gateway (curl)', code: GATEWAY_CURL },
    docs: 'observability/runs.mdx',
  },
  gateway_routes: {
    title: 'No gateway routes yet',
    description:
      'A route maps an alias your code calls (for example "support") to a provider model. Add one to connect a provider; routing, fallbacks and limits apply per route.',
    cta: { label: 'Add a route', href: '/gateway?tab=routes' },
    snippet: { label: 'Then call the alias (curl)', code: GATEWAY_CURL },
    docs: 'gateway/routing.mdx',
  },
  budgets: {
    title: 'No budgets yet',
    description:
      'Budgets cap spend for the workspace, a workflow (its feature tag) or an API key. The gateway checks them before each request and alerts, downgrades or blocks.',
    cta: { label: 'Create a budget', href: '/budgets' },
    snippet: {
      label: 'Or create one with the API',
      code: `curl -X POST ${PUBLIC_API_URL}/budgets \\
  -H "Authorization: Bearer $RUNLEDGER_API_KEY" -H "Content-Type: application/json" \\
  -d '{"scope_type": "feature_tag", "scope_id": "support-bot", "period_type": "monthly", "limit_usd": 50, "action": "notify"}'`,
    },
    docs: 'finops/budgets.mdx',
  },
  api_keys: {
    title: 'No active API keys',
    description:
      'Keys authenticate gateway, SDK, OTLP and MCP traffic. Give each workload its own key with only the scopes it needs, so budgets and audit can target it.',
    cta: { label: 'Create a key', href: '/api-keys' },
    docs: 'administration/api-keys.mdx',
  },
  alert_rules: {
    title: 'No alert rules yet',
    description:
      'Alert rules watch error rate, latency, scores or spend velocity. Each firing is recorded and shows up in the notification bell.',
    cta: { label: 'Create an alert rule', href: '/alert-rules' },
    docs: 'governance/alerts.mdx',
  },
  approvals: {
    title: 'No pending approvals',
    description:
      'Sensitive changes (budget increases, prompt promotions, tool allows) wait here for a workspace admin. New requests also appear in the notification bell.',
    docs: 'governance/approvals.mdx',
  },
  tool_policies: {
    title: 'No tool policies yet',
    description:
      'Allow, deny or require approval for tool calls. The same evaluator runs in the gateway, MCP and the SDK (/tools/check).',
    cta: { label: 'Add a policy', href: '/tool-registry' },
    snippet: {
      label: 'Check a tool call before running it',
      code: `curl ${PUBLIC_API_URL}/tools/check/shell \\
  -H "Authorization: Bearer $RUNLEDGER_API_KEY"`,
    },
    docs: 'governance/tool-governance.mdx',
  },
  tools: {
    title: 'No tools registered yet',
    description:
      'Register the tools your agents call so policies, cost accounting and MCP governance can refer to them.',
    docs: 'governance/tool-governance.mdx',
  },
  guardrails: {
    title: 'No guardrails yet',
    description:
      'Guardrails check gateway traffic for PII, prompt injection or banned content before or after the model call.',
    cta: { label: 'Add a guardrail', href: '/guardrails' },
    docs: 'gateway/runtime-controls.mdx',
  },
  prompts: {
    title: 'No prompts yet',
    description:
      'Version prompts here and reference them from code; production versions need an approved promotion.',
    snippet: {
      label: 'Python SDK',
      code: `# ${SDK_INSTALL}
from runledger_sdk import RunLedger

rl = RunLedger(api_key="rl_YOUR_API_KEY", base_url="${PUBLIC_API_URL}")
prompt = rl.get_prompt("support-greeting", environment="production")`,
    },
    docs: 'governance/prompts.mdx',
  },
  traces: {
    title: 'No traces received yet',
    description: 'Send OpenTelemetry traces (OTLP/HTTP JSON) with an API key that has the ingest scope.',
    snippet: {
      label: 'OTLP exporter',
      code: `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT=${OTLP_TRACES_URL}
OTEL_EXPORTER_OTLP_TRACES_PROTOCOL=http/json
OTEL_EXPORTER_OTLP_HEADERS="Authorization=Bearer rl_YOUR_API_KEY"`,
    },
    docs: 'otlp.md',
  },
} satisfies Record<string, EmptyStateContent>

export type EmptyStateKind = keyof typeof EMPTY_STATES
