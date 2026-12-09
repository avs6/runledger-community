/**
 * Server-paged lists, bulk actions and the tenant ledger (review Wave 3.5 W3.5-B, items 12, 17,
 * 18 and 30). Every `get*Page` returns a DataTable `Page` (rows plus X-Total-Count), so sort,
 * search and paging cover every matching row, not just a loaded page.
 */
import type { AlertRule, ApiKeyResponse, ChargebackBreakdownItem, ChargebackReportList, GatewayRoute, GuardrailRuleResponse, LedgerSnapshotResponse, LedgerVerifyResult, OutcomeResponse, RequestRecord, RunListItem, ScoreEvent, SessionItem, ToolPolicyResponse } from '@/types/api'
import { apiFetch, apiFetchPage, type OrgUser, type Page } from './client'
import { runFilterQs, type RunFilterParams } from './observe'

/** Paging, sort and search as the DataTable sends them. */
export interface ListQuery {
  limit: number
  offset: number
  sort?: string
  dir?: 'asc' | 'desc'
  q?: string
}

function listQs(base: URLSearchParams, q: ListQuery, paging: 'offset' | 'page' = 'offset'): string {
  const qs = new URLSearchParams(base)
  if (paging === 'offset') {
    qs.set('limit', String(q.limit))
    qs.set('offset', String(q.offset))
  } else {
    qs.set('page', String(Math.floor(q.offset / q.limit) + 1))
    qs.set('page_size', String(q.limit))
  }
  if (q.sort) {
    qs.set('sort', q.sort)
    qs.set('dir', q.dir ?? 'asc')
  }
  if (q.q) qs.set('q', q.q)
  return qs.toString()
}

// ── Runs, Sessions, Requests (item 17) ───────────────────────────────────────

/** `/runs` with offset paging and server-side sort/search (the cursor API is unchanged). */
export async function getRunsPage(apiKey: string, filters: RunFilterParams, q: ListQuery): Promise<Page<RunListItem>> {
  return apiFetchPage<RunListItem>(`/runs?${listQs(runFilterQs(filters), q)}`, apiKey)
}

/** `/sessions` (page/page_size paging) with server-side sort; `filters` carries the URL filters. */
export async function getSessionsPage(apiKey: string, filters: URLSearchParams, q: ListQuery): Promise<Page<SessionItem>> {
  // The Sessions filter form owns `q`; the table doesn't search, so keep the form's value.
  return apiFetchPage<SessionItem>(`/sessions?${listQs(filters, { ...q, q: q.q ?? filters.get('q') ?? undefined }, 'page')}`, apiKey)
}

/** `/analytics/request-explorer` (page/page_size paging) with server-side sort and search. */
export async function getRequestsPage(apiKey: string, filters: URLSearchParams, q: ListQuery): Promise<Page<RequestRecord>> {
  return apiFetchPage<RequestRecord>(`/analytics/request-explorer?${listQs(filters, q, 'page')}`, apiKey)
}

// ── Bulk actions (item 18) ───────────────────────────────────────────────────

export interface BulkResult {
  action: string
  updated: string[]
  failed: { id: string; detail: string }[]
}

/** Revoke several API keys. Permanent: confirm first, no undo. */
export async function bulkRevokeApiKeys(apiKey: string, ids: string[]): Promise<BulkResult> {
  return apiFetch<BulkResult>('/settings/api-keys/bulk', apiKey, { method: 'POST', body: JSON.stringify({ ids, action: 'revoke' }) })
}

/** Enable or disable (each other's undo) or delete (permanent) several alert rules. */
export async function bulkAlertRules(apiKey: string, ids: string[], action: 'enable' | 'disable' | 'delete'): Promise<BulkResult> {
  return apiFetch<BulkResult>('/alerts/rules/bulk', apiKey, { method: 'POST', body: JSON.stringify({ ids, action }) })
}

// ── API Keys and Alert Rules tables (item 30) ────────────────────────────────

export async function getApiKeysPage(apiKey: string, q: ListQuery): Promise<Page<ApiKeyResponse>> {
  return apiFetchPage<ApiKeyResponse>(`/settings/api-keys?${listQs(new URLSearchParams(), q)}`, apiKey)
}

export async function getAlertRulesPage(apiKey: string, status: 'active' | 'inactive' | 'all', q: ListQuery): Promise<Page<AlertRule>> {
  return apiFetchPage<AlertRule>(`/alerts/rules?${listQs(new URLSearchParams({ status }), q)}`, apiKey)
}

// ── Tenant ledger (item 12) ──────────────────────────────────────────────────

export interface TenantLedgerSnapshot extends LedgerSnapshotResponse {
  workspace_name: string | null
}

export interface LedgerWorkspaceAnchorStatus {
  workspace_id: string
  workspace_name: string | null
  snapshot_count: number
  sealed_count: number
  anchored_count: number
  unanchored_count: number
  locked_count: number
  latest_snapshot_date: string | null
  latest_anchored_at: string | null
  backup_target_configured: boolean
}

export interface LedgerAnchorStatus {
  scope: 'tenant' | 'workspaces'
  workspaces: LedgerWorkspaceAnchorStatus[]
}

export async function getTenantLedgerPage(
  apiKey: string,
  filters: { workspace_id?: string; anchored?: 'true' | 'false'; from?: string; to?: string },
  q: ListQuery,
): Promise<Page<TenantLedgerSnapshot>> {
  const base = new URLSearchParams()
  for (const [k, v] of Object.entries(filters)) if (v) base.set(k, v)
  base.set('limit', String(q.limit))
  base.set('offset', String(q.offset))
  return apiFetchPage<TenantLedgerSnapshot>(`/ledger/tenant/snapshots?${base}`, apiKey)
}

export async function getLedgerAnchorStatus(apiKey: string): Promise<LedgerAnchorStatus> {
  return apiFetch<LedgerAnchorStatus>('/ledger/tenant/anchor-status', apiKey)
}

export async function verifyTenantLedgerSnapshot(apiKey: string, workspaceId: string, snapshotDate: string): Promise<LedgerVerifyResult> {
  return apiFetch<LedgerVerifyResult>(`/ledger/tenant/verify/${encodeURIComponent(workspaceId)}/${encodeURIComponent(snapshotDate)}`, apiKey)
}

// ── Capability-matrix lists (review Wave 3.5 #30, W3.5-D) ────────────────────
// Each list below pages, sorts and searches on the server; extra filters ride in `base`.

function withBase(base: Record<string, string | number | boolean | undefined | null>): URLSearchParams {
  const qs = new URLSearchParams()
  for (const [k, v] of Object.entries(base)) if (v !== undefined && v !== null && v !== '') qs.set(k, String(v))
  return qs
}

/** Outcome ledger (`/outcomes`): `q` matches type, end user or session. */
export async function getOutcomesPage(apiKey: string, filters: { outcome_type?: string; success?: boolean; source?: 'explicit' | 'inferred'; from?: string; to?: string }, q: ListQuery): Promise<Page<OutcomeResponse>> {
  return apiFetchPage<OutcomeResponse>(`/outcomes?${listQs(withBase(filters), q)}`, apiKey)
}

/** Quality scores (`/evaluations/scores`): `q` matches name, label, source or end user. */
export async function getScoresPage(apiKey: string, filters: { name?: string; source?: string; from?: string; to?: string; access_group_id?: string; api_key_id?: string }, q: ListQuery): Promise<Page<ScoreEvent>> {
  return apiFetchPage<ScoreEvent>(`/evaluations/scores?${listQs(withBase(filters), q)}`, apiKey)
}

/** Gateway routes, priority order by default; inactive routes included. */
export async function getGatewayRoutesPage(apiKey: string, q: ListQuery): Promise<Page<GatewayRoute>> {
  return apiFetchPage<GatewayRoute>(`/gateway/routes?${listQs(withBase({ include_inactive: true }), q)}`, apiKey)
}

/** Guardrail rules (`/guardrails`): `status` filter, `q` matches name or description. */
export async function getGuardrailRulesPage(apiKey: string, filters: { status?: string }, q: ListQuery): Promise<Page<GuardrailRuleResponse>> {
  return apiFetchPage<GuardrailRuleResponse>(`/guardrails?${listQs(withBase(filters), q)}`, apiKey)
}

/** Tool policies (`/tool-policies`), inactive included: `q` matches name, tool or description. */
export async function getToolPoliciesPage(apiKey: string, filters: { tool_name?: string }, q: ListQuery): Promise<Page<ToolPolicyResponse>> {
  return apiFetchPage<ToolPolicyResponse>(`/tool-policies?${listQs(withBase({ ...filters, include_inactive: true }), q)}`, apiKey)
}

/** Org users (`/users/all`): `q` matches email, name or username. */
export async function getOrgUsersPage(apiKey: string, q: ListQuery): Promise<Page<OrgUser>> {
  return apiFetchPage<OrgUser>(`/users/all?${listQs(new URLSearchParams(), q)}`, apiKey)
}

/** One month's chargeback breakdown rows (the report's totals are not paged). */
export async function getChargebackBreakdownPage(
  apiKey: string,
  filters: { period?: string; dimension?: string; access_group_id?: string; api_key_id?: string; exceptions_only?: boolean },
  q: ListQuery,
): Promise<Page<ChargebackBreakdownItem>> {
  return apiFetchPage<ChargebackBreakdownItem>(
    `/billing/chargeback-report?${listQs(withBase(filters), q)}`,
    apiKey,
    (body: ChargebackReportList) => body?.items?.[0]?.breakdown ?? [],
  )
}

/**
 * Chargeback month summary: the report totals, the top rows by cost (for the overview) and
 * accurate row and exception counts across the whole breakdown (from X-Total-Count).
 */
export async function getChargebackSummary(
  apiKey: string,
  filters: { period?: string; dimension?: string; access_group_id?: string; api_key_id?: string },
  top = 6,
): Promise<{ report: import('@/types/api').ChargebackReport | null; rows: number; exceptions: number }> {
  let report: import('@/types/api').ChargebackReport | null = null
  const [all, exceptions] = await Promise.all([
    apiFetchPage<import('@/types/api').ChargebackReport>(
      `/billing/chargeback-report?${listQs(withBase(filters), { limit: top, offset: 0, sort: 'cost_usd', dir: 'desc' })}`,
      apiKey,
      (body: ChargebackReportList) => {
        report = body?.items?.[0] ?? null
        return body?.items ?? []
      },
    ),
    apiFetchPage<ChargebackBreakdownItem>(
      `/billing/chargeback-report?${listQs(withBase({ ...filters, exceptions_only: true }), { limit: 1, offset: 0 })}`,
      apiKey,
      (body: ChargebackReportList) => body?.items?.[0]?.breakdown ?? [],
    ),
  ])
  return { report, rows: all.total, exceptions: exceptions.total }
}
