/** User preferences (saved views, pins, recent items, UI settings), global search and
 * workflow bulk actions (review W2-C). Preferences are private to the signed-in user. */
import { apiFetch } from './client'
import type { SavedView, SavedViewPage } from '@/types/api'

export type PreferenceKind = 'saved_view' | 'pinned_filter' | 'recent_item' | 'setting'
export type Density = 'comfortable' | 'compact'
export type TimeFormat = 'relative' | 'absolute'

export interface Preference {
  id: string
  kind: PreferenceKind
  scope: string
  name: string
  value: Record<string, unknown>
  position: number
  created_at: string
  updated_at: string
}

export interface PreferenceSettings {
  density: Density
  time_format: TimeFormat
}

export type RecentType = 'run' | 'workflow' | 'api_key' | 'route' | 'page'

export async function listPreferences(
  apiKey: string,
  params: { kind?: PreferenceKind; scope?: string; limit?: number } = {},
): Promise<Preference[]> {
  const qs = new URLSearchParams()
  if (params.kind) qs.set('kind', params.kind)
  if (params.scope) qs.set('scope', params.scope)
  qs.set('limit', String(params.limit ?? 200))
  const res = await apiFetch<{ items: Preference[] }>(`/preferences?${qs}`, apiKey)
  return res.items
}

export async function createPreference(
  apiKey: string,
  body: { kind: PreferenceKind; scope: string; name: string; value?: Record<string, unknown>; position?: number },
): Promise<Preference> {
  return apiFetch<Preference>('/preferences', apiKey, { method: 'POST', body: JSON.stringify(body) })
}

export async function updatePreference(
  apiKey: string,
  id: string,
  body: { name?: string; value?: Record<string, unknown>; position?: number },
): Promise<Preference> {
  return apiFetch<Preference>(`/preferences/${id}`, apiKey, { method: 'PATCH', body: JSON.stringify(body) })
}

export async function deletePreference(apiKey: string, id: string): Promise<void> {
  return apiFetch<void>(`/preferences/${id}`, apiKey, { method: 'DELETE' })
}

export async function clearPreferences(apiKey: string, kind: PreferenceKind): Promise<void> {
  return apiFetch<void>(`/preferences?kind=${kind}`, apiKey, { method: 'DELETE' })
}

export async function getPreferenceSettings(apiKey: string): Promise<PreferenceSettings> {
  return apiFetch<PreferenceSettings>('/preferences/settings', apiKey)
}

export async function updatePreferenceSettings(
  apiKey: string,
  body: Partial<PreferenceSettings>,
): Promise<PreferenceSettings> {
  return apiFetch<PreferenceSettings>('/preferences/settings', apiKey, { method: 'PUT', body: JSON.stringify(body) })
}

export async function recordRecentItem(
  apiKey: string,
  item: { type: RecentType; id: string; label: string; href: string },
): Promise<Preference> {
  return createPreference(apiKey, {
    kind: 'recent_item',
    scope: item.type,
    name: item.id,
    value: { label: item.label, href: item.href },
  })
}

// ── Saved views (kind saved_view, scope = page); same shape W1-E's menu used ──

function toSavedView(p: Preference): SavedView {
  return {
    id: p.id,
    page: p.scope as SavedViewPage,
    name: p.name,
    query: typeof p.value.query === 'string' ? p.value.query : '',
    created_at: p.created_at,
    updated_at: p.updated_at,
  }
}

export async function listSavedViews(apiKey: string, page: SavedViewPage, kind: 'saved_view' | 'pinned_filter' = 'saved_view'): Promise<SavedView[]> {
  return (await listPreferences(apiKey, { kind, scope: page })).map(toSavedView)
}

/** Create, or replace the query of, the caller's view with this name. */
export async function saveView(
  apiKey: string,
  body: { page: SavedViewPage; name: string; query: string },
  kind: 'saved_view' | 'pinned_filter' = 'saved_view',
): Promise<SavedView> {
  const p = await createPreference(apiKey, { kind, scope: body.page, name: body.name, value: { query: body.query } })
  return toSavedView(p)
}

export async function updateSavedView(apiKey: string, id: string, body: { name: string; query: string }): Promise<SavedView> {
  return toSavedView(await updatePreference(apiKey, id, { name: body.name, value: { query: body.query } }))
}

export async function deleteSavedView(apiKey: string, id: string): Promise<void> {
  return deletePreference(apiKey, id)
}

// ── Global search ────────────────────────────────────────────────────────────

export type SearchType = 'run' | 'workflow' | 'api_key' | 'route'

export interface SearchHit {
  type: SearchType
  id: string
  title: string
  subtitle: string | null
  href: string
  updated_at: string | null
}

export interface SearchResponse {
  query: string
  items: SearchHit[]
  total: number
  counts: Partial<Record<SearchType, number>>
  skipped_types: string[]
}

export async function globalSearch(
  apiKey: string,
  q: string,
  params: { types?: SearchType[]; limit?: number; offset?: number; signal?: AbortSignal } = {},
): Promise<SearchResponse> {
  const qs = new URLSearchParams({ q, limit: String(params.limit ?? 20), offset: String(params.offset ?? 0) })
  if (params.types?.length) qs.set('types', params.types.join(','))
  return apiFetch<SearchResponse>(`/search?${qs}`, apiKey, { signal: params.signal })
}

// ── Workflow bulk actions ────────────────────────────────────────────────────

export interface WorkflowBulkResult {
  action: 'archive' | 'restore'
  updated: string[]
  failed: { id: string; detail: string }[]
}

export async function bulkWorkflows(apiKey: string, ids: string[], action: 'archive' | 'restore'): Promise<WorkflowBulkResult> {
  return apiFetch<WorkflowBulkResult>('/workflows/bulk', apiKey, { method: 'POST', body: JSON.stringify({ ids, action }) })
}
