import { getServerSession } from 'next-auth'
import { Suspense } from 'react'
import Link from 'next/link'
import { authOptions } from '@/lib/auth'
import { getAccessGroupDashboard, getRuns, getRunStats } from '@/lib/api'
import type { RunFilterParams } from '@/lib/api/observe'
import SavedViewsMenu from '@/components/observe/SavedViewsMenu'
import RunFilters from '@/components/runs/RunFilters'
import RunsExportButton from '@/components/runs/RunsExportButton'
import RunsTable from '@/components/runs/RunsTable'
import SessionsView from './_components/SessionsView'
import RequestsView from './_components/RequestsView'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import { modelColor } from '@/lib/modelColors'
import type { RunListItem, RunStatsResponse } from '@/types/api'
import { num } from '@/lib/utils'

/**
 * Runs, Sessions and Request Explorer were three lists over the same runs (review ui-fixes #7,
 * W2-A). They are tabs of this page now; only the open tab's data is fetched. /sessions and
 * /request-explorer redirect here with the tab and their query string.
 */
const TABS = [
  { id: 'overview', label: 'Overview' },
  { id: 'runs', label: 'Runs' },
  { id: 'sessions', label: 'Sessions' },
  { id: 'requests', label: 'Requests' },
] as const
type Tab = (typeof TABS)[number]['id']

/** Filters each tab understands; switching tabs keeps the ones the target shares. */
const RUN_FILTER_KEYS = ['status', 'feature_tag', 'end_user_id', 'search', 'from', 'to', 'preset', 'model', 'min_cost', 'max_cost', 'access_group_id', 'tag', 'tool_name', 'security_event_only', 'api_key_id']
const TAB_KEYS: Record<Tab, string[]> = {
  overview: RUN_FILTER_KEYS,
  runs: RUN_FILTER_KEYS,
  sessions: ['q', 'end_user_id', 'api_key_id', 'time', 'min_turns', 'min_cost', 'max_cost'],
  requests: ['q', 'status', 'intent', 'feature_tag', 'end_user_id', 'model', 'provider', 'optimization', 'access_group_id', 'api_key_id', 'tag', 'tool_name', 'security_event_only'],
}

interface PageProps {
  searchParams: {
    tab?: string
    status?: string
    feature_tag?: string
    end_user_id?: string
    search?: string
    from?: string
    to?: string
    cursor?: string
    preset?: string
    model?: string
    min_cost?: string
    max_cost?: string
    access_group_id?: string
    tag?: string
    tool_name?: string
    security_event_only?: string
    api_key_id?: string
    // Sessions and Requests tabs.
    q?: string
    time?: string
    min_turns?: string
    intent?: string
    provider?: string
    optimization?: string
    run_id?: string
    page?: string
  }
}

function parseCost(value: string | null | undefined) {
  const parsed = Number.parseFloat(value ?? '0')
  return Number.isFinite(parsed) ? parsed : 0
}

function money(value: number) {
  if (num(value) >= 1) return `$${num(value).toFixed(2)}`
  if (num(value) >= 0.001) return `$${num(value).toFixed(4)}`
  return `$${num(value).toFixed(6)}`
}

function compact(value: number) {
  return new Intl.NumberFormat('en', { notation: 'compact', maximumFractionDigits: 1 }).format(value)
}

/** Hero tiles come from /runs/stats: every run matching the filters, never a page
 * sample (review O-20). The activity bars still show the newest page. */
function HeroChart({ items, stats }: { items: RunListItem[]; stats: RunStatsResponse | null }) {
  const models = Array.from(new Set(items.map((run) => run.primary_model).filter(Boolean) as string[]))
  const successRate = stats?.success_rate != null ? `${Math.round(parseCost(stats.success_rate) * 1000) / 10}%` : '--'
  const sample = [...items]
    .sort((a, b) => new Date(a.started_at).getTime() - new Date(b.started_at).getTime())
    .slice(-60)

  return (
    <div className="space-y-4">
      {/* Compact stats row */}
      <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
        {[
          { label: 'Runs', value: stats ? stats.total.toLocaleString() : '--' },
          { label: 'Success', value: successRate },
          { label: 'Cost', value: stats ? money(parseCost(stats.total_cost_usd)) : '--' },
          { label: 'Tokens', value: stats ? compact(stats.total_input_tokens + stats.total_output_tokens) : '--' },
        ].map((item) => (
          <div key={item.label} className="flex items-center gap-3 rounded-xl border border-slate-200 bg-white/90 px-3 py-2.5 dark:border-slate-700 dark:bg-slate-900/80">
            <p className="text-[10px] font-bold uppercase tracking-[0.14em] text-slate-400">{item.label}</p>
            <p className="ml-auto text-lg font-semibold tracking-tight text-slate-950 dark:text-slate-50">{item.value}</p>
          </div>
        ))}
      </div>

      {/* Hero chart */}
      <div className="rounded-2xl border border-slate-200 bg-white/90 p-5 shadow-sm dark:border-slate-700 dark:bg-slate-900/80">
        <div className="flex items-start justify-between gap-3">
          <div>
            <p className="text-[11px] font-bold uppercase tracking-[0.16em] text-blue-600 dark:text-blue-400">Model Activity</p>
            <h2 className="mt-1 text-lg font-semibold tracking-[-0.03em] text-slate-950 dark:text-slate-50">
              Live Workspace Model Activity
            </h2>
          </div>
          <Link
            href="/request-flow?mode=request-intent-model-result&metric=requests"
            className="rounded-full border border-blue-200 bg-blue-50 px-3 py-1.5 text-xs font-semibold text-blue-700 transition hover:bg-blue-100 dark:border-blue-800 dark:bg-blue-950/50 dark:text-blue-300 dark:hover:bg-blue-900/60"
          >
            Open flow
          </Link>
        </div>
        <div className="mt-4 flex h-44 items-end gap-px sm:gap-[3px] rounded-xl border border-slate-200 bg-slate-50/80 p-4 dark:border-slate-700 dark:bg-slate-950/50">
          {sample.length === 0 ? (
            <div className="flex h-full w-full items-center justify-center text-sm text-slate-500">No activity in this window.</div>
          ) : (
            sample.map((run) => {
              const tokenCount = (run.total_input_tokens ?? 0) + (run.total_output_tokens ?? 0)
              const height = Math.max(16, Math.min(140, 16 + tokenCount / 50))
              return (
                <Link
                  key={run.id}
                  href={`/runs/${run.id}`}
                  title={`${run.primary_model ?? 'Unknown model'} / ${run.feature_tag ?? 'untagged'} / ${run.status}`}
                  className="min-w-[2px] flex-1 rounded-t-md transition hover:opacity-75 sm:min-w-[6px]"
                  style={{
                    height,
                    background: `linear-gradient(180deg, ${modelColor(run.primary_model)}, ${modelColor(run.primary_model)}99)`,
                  }}
                />
              )
            })
          )}
        </div>
        <div className="mt-3 flex flex-wrap gap-2">
          {models.slice(0, 12).map((model) => (
            <span key={model} className="inline-flex items-center gap-1.5 rounded-full bg-slate-100 px-2 py-1 text-[11px] font-semibold text-slate-600 dark:bg-slate-800 dark:text-slate-300">
              <span className="h-2 w-2 rounded-full" style={{ backgroundColor: modelColor(model) }} />
              {model}
            </span>
          ))}
        </div>
      </div>
    </div>
  )
}

async function RunsContent({ searchParams, tab }: PageProps & { tab: 'overview' | 'runs' }) {
  const session = await getServerSession(authOptions)
  if (!session) return null

  const sevenDaysAgo = new Date(Date.now() - 7 * 24 * 3_600_000).toISOString()
  const accessGroupId = searchParams.access_group_id
  const accessGroupDashboard = accessGroupId
    ? await getAccessGroupDashboard(session.apiKey, accessGroupId).catch(() => null)
    : null
  const accessGroup = accessGroupDashboard?.groups[0] ?? null

  const filters: RunFilterParams = {
    status: searchParams.status,
    feature_tag: searchParams.feature_tag,
    end_user_id: searchParams.end_user_id,
    search: searchParams.search,
    from: searchParams.from ?? sevenDaysAgo,
    to: searchParams.to,
    model: searchParams.model,
    min_cost: searchParams.min_cost,
    max_cost: searchParams.max_cost,
    access_group_id: accessGroupId,
    tag: searchParams.tag,
    tool_name: searchParams.tool_name,
    security_event_only: searchParams.security_event_only === 'true',
    api_key_id: searchParams.api_key_id,
  }
  const [data, stats] = await Promise.all([
    getRuns(session.apiKey, { ...filters, limit: tab === 'runs' ? 100 : 50, cursor: searchParams.cursor }),
    getRunStats(session.apiKey, filters).catch(() => null),
  ])


  const nextHref = data.next_cursor
    ? `/runs?${new URLSearchParams({
        ...Object.fromEntries(
          Object.entries(searchParams).filter(([, v]) => v !== undefined) as [string, string][],
        ),
        tab: 'runs',
        cursor: data.next_cursor,
      }).toString()}`
    : null

  return (
    <>
      {accessGroup && (
        <div className="rounded-2xl border border-blue-200 bg-blue-50/80 px-4 py-3 text-sm text-blue-900 dark:border-blue-900/50 dark:bg-blue-950/30 dark:text-blue-100">
          Runs are filtered to the <span className="font-semibold">{accessGroup.name}</span> access group.
        </div>
      )}
      {tab === 'overview' ? (
        <HeroChart items={data.items} stats={stats} />
      ) : (
        <div className="space-y-3">
          <p className="text-xs text-slate-500 dark:text-slate-400">
            {data.items.length.toLocaleString()} loaded{data.total != null ? ` of ${data.total.toLocaleString()} matching` : ''}. Sort, search and export work on the loaded runs; load more for older ones.
          </p>
          <RunsTable items={data.items} />
          {nextHref && (
            <div className="flex justify-center pt-1">
              <Link
                href={nextHref}
                className="rounded-xl border border-slate-200 bg-white px-4 py-2 text-sm font-semibold text-slate-600 transition hover:bg-slate-50 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-300 dark:hover:bg-slate-700"
              >
                Load more from server
              </Link>
            </div>
          )}
        </div>
      )}
    </>
  )
}

function tabHref(tab: Tab, searchParams: PageProps['searchParams']) {
  const params = new URLSearchParams()
  if (tab !== 'overview') params.set('tab', tab)
  for (const key of TAB_KEYS[tab]) {
    const value = (searchParams as Record<string, string | undefined>)[key]
    if (value) params.set(key, value)
  }
  const qs = params.toString()
  return `/runs${qs ? `?${qs}` : ''}`
}

export default function RunsPage({ searchParams }: PageProps) {
  const tab: Tab = TABS.some((t) => t.id === searchParams.tab) ? (searchParams.tab as Tab) : 'overview'
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="font-display text-3xl font-semibold tracking-[-0.05em] text-slate-950 dark:text-slate-50">Runs</h1>
          <p className="mt-1 text-sm text-slate-500">Every run, session and model request, with cost, token and latency telemetry.</p>
        </div>
        {(tab === 'overview' || tab === 'runs') && (
          <div className="flex items-center gap-2">
            <Button variant="outline" size="sm" asChild>
              <Link href="/runs/compare">Compare runs</Link>
            </Button>
            <Suspense fallback={null}>
              <SavedViewsMenu page="runs" />
            </Suspense>
            <Suspense fallback={null}>
              <RunsExportButton />
            </Suspense>
          </div>
        )}
      </div>
      <nav aria-label="Runs views" className="flex flex-wrap gap-2">
        {TABS.map((t) => (
          <Link
            key={t.id}
            href={tabHref(t.id, searchParams)}
            aria-current={tab === t.id ? 'page' : undefined}
            className={`rounded-xl px-4 py-2 text-sm font-semibold transition ${
              tab === t.id
                ? 'bg-blue-600 text-white shadow-lg shadow-blue-600/20'
                : 'border border-slate-200 bg-white text-slate-600 hover:bg-slate-50 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-300 dark:hover:bg-slate-700'
            }`}
          >
            {t.label}
          </Link>
        ))}
      </nav>
      {tab === 'sessions' && <SessionsView searchParams={searchParams} />}
      {tab === 'requests' && <RequestsView searchParams={searchParams} />}
      {(tab === 'overview' || tab === 'runs') && (
        <>
          <Suspense fallback={null}>
            <RunFilters />
          </Suspense>
          <Suspense
            fallback={
              <div className="space-y-2">
                {Array.from({ length: 8 }).map((_, i) => (
                  <Skeleton key={i} className="h-10 w-full" />
                ))}
              </div>
            }
          >
            <RunsContent searchParams={searchParams} tab={tab} />
          </Suspense>
        </>
      )}
    </div>
  )
}
