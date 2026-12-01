/**
* Every page route in the app, generated from the page.tsx files under app/ (review Wave 0.4).
* Link with these instead of string literals; scripts/check-routes.mjs fails CI on hrefs that
* match none of them. Regenerate with `node scripts/gen-routes.mjs` after adding a page.
*/

export const STATIC_ROUTES = [
  '/',
  '/access-groups',
  '/account',
  '/agents',
  '/alert-rules',
  '/analytics',
  '/analytics/economics',
  '/analytics/users',
  '/api-docs',
  '/api-keys',
  '/approvals',
  '/audit',
  '/auth/oauth2/callback',
  '/auth/oidc/callback',
  '/billing',
  '/budgets',
  '/chargeback',
  '/cost-savings',
  '/data-capture',
  '/design-system',
  '/evaluation',
  '/forgot-password',
  '/gateway',
  '/governance-pack',
  '/guardrails',
  '/guardrails/violations',
  '/help',
  '/ledger',
  '/login',
  '/mcp-registry',
  '/model-usage',
  '/monitoring',
  '/monitoring/telemetry',
  '/onboarding',
  '/optimization-opportunities',
  '/organization',
  '/organizations',
  '/outcomes',
  '/pipeline',
  '/playground',
  '/prompts',
  '/request-flow',
  '/request-flow/focus',
  '/request-flow/live',
  '/reset-password',
  '/runbooks',
  '/runs',
  '/runs/compare',
  '/security',
  '/settings',
  '/setup',
  '/system-status',
  '/tags',
  '/tool-registry',
  '/users',
  '/vector-stores',
  '/verify-email',
  '/workflows',
  '/workflows/new',
  '/workspace',
] as const

export type StaticRoute = (typeof STATIC_ROUTES)[number]

/** Dynamic route patterns (segments in brackets). */
export const DYNAMIC_ROUTES = [
  '/agents/[agent_id]',
  '/agents/[agent_id]/memory',
  '/analytics/users/[end_user_id]',
  '/api-keys/[key_id]',
  '/billing/[period_id]',
  '/budgets/[id]',
  '/experiments/[experiment_id]',
  '/prompts/[name]',
  '/runs/[run_id]',
  '/sessions/[session_id]',
  '/users/[user_id]',
  '/vector-stores/[collection_id]',
  '/workflows/[workflow_id]',
] as const

/** Typed builders for dynamic routes. */
export const routes = {
  agentsAgentId: (agent_id: string) => `/agents/${encodeURIComponent(agent_id)}`,
  agentsAgentIdMemory: (agent_id: string) => `/agents/${encodeURIComponent(agent_id)}/memory`,
  analyticsUsersEndUserId: (end_user_id: string) => `/analytics/users/${encodeURIComponent(end_user_id)}`,
  apiKeysKeyId: (key_id: string) => `/api-keys/${encodeURIComponent(key_id)}`,
  billingPeriodId: (period_id: string) => `/billing/${encodeURIComponent(period_id)}`,
  budgetsId: (id: string) => `/budgets/${encodeURIComponent(id)}`,
  experimentsExperimentId: (experiment_id: string) => `/experiments/${encodeURIComponent(experiment_id)}`,
  promptsName: (name: string) => `/prompts/${encodeURIComponent(name)}`,
  runsRunId: (run_id: string) => `/runs/${encodeURIComponent(run_id)}`,
  sessionsSessionId: (session_id: string) => `/sessions/${encodeURIComponent(session_id)}`,
  usersUserId: (user_id: string) => `/users/${encodeURIComponent(user_id)}`,
  vectorStoresCollectionId: (collection_id: string) => `/vector-stores/${encodeURIComponent(collection_id)}`,
  workflowsWorkflowId: (workflow_id: string) => `/workflows/${encodeURIComponent(workflow_id)}`,
} as const

const DYNAMIC_PATTERNS = DYNAMIC_ROUTES.map(
  (r) => new RegExp('^' + r.replace(/\[[^\]]+\]/g, '[^/]+') + '$'),
)

/** True when `href` (path only, query and hash ignored) matches a page in the app. */
export function isKnownRoute(href: string): boolean {
  const path = href.split(/[?#]/)[0].replace(/\/$/, '') || '/'
  return (STATIC_ROUTES as readonly string[]).includes(path) || DYNAMIC_PATTERNS.some((re) => re.test(path))
}
