import { Suspense } from 'react'
import Link from 'next/link'
import { KeyRound, Search } from 'lucide-react'
import SavedViewsMenu from '@/components/observe/SavedViewsMenu'
import SessionsExportButton from '@/components/sessions/SessionsExportButton'
import CollapsibleFilters from './CollapsibleFilters'
import SessionsTable from './SessionsTable'

type TimePreset = 'all' | '1d' | '7d' | '30d'

function cutoff(preset: TimePreset): string | undefined {
  if (preset === 'all') return undefined
  const d = new Date()
  if (preset === '1d') d.setDate(d.getDate() - 1)
  if (preset === '7d') d.setDate(d.getDate() - 7)
  if (preset === '30d') d.setDate(d.getDate() - 30)
  return d.toISOString()
}

function queryStringFrom(params: Record<string, string | undefined>) {
  const qs = new URLSearchParams()
  for (const [key, value] of Object.entries(params)) {
    if (value) qs.set(key, value)
  }
  return qs.toString()
}

/** The Sessions tab of Runs (was the /sessions page, W2-A): filters in the URL, list on DataTable. */
export default function SessionsView({
  searchParams,
}: {
  searchParams?: {
    q?: string
    end_user_id?: string
    api_key_id?: string
    time?: string
    min_turns?: string
    min_cost?: string
    max_cost?: string
    page?: string
  }
}) {
  const timePreset: TimePreset =
    searchParams?.time === '1d' || searchParams?.time === '7d' || searchParams?.time === '30d'
      ? searchParams.time
      : 'all'
  const from = cutoff(timePreset)

  const hasFilters = Boolean(
    searchParams?.q ||
    searchParams?.end_user_id ||
    searchParams?.api_key_id ||
    (timePreset !== 'all') ||
    searchParams?.min_turns ||
    searchParams?.min_cost ||
    searchParams?.max_cost,
  )

  const exportQuery = queryStringFrom({
    q: searchParams?.q,
    end_user_id: searchParams?.end_user_id,
    from,
    min_turns: searchParams?.min_turns,
    min_cost: searchParams?.min_cost,
    max_cost: searchParams?.max_cost,
  })

  return (
    <div className="flex flex-col gap-4">
      <div className="flex items-start justify-between gap-3">
        <div>
          <h2 className="text-base font-semibold text-slate-900 dark:text-white">Sessions</h2>
          <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">
            Multi-turn conversations grouped by session ID with server-side filtering, paging, and export.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Suspense fallback={null}>
            <SavedViewsMenu page="sessions" />
          </Suspense>
          <SessionsExportButton queryString={exportQuery} />
        </div>
      </div>

      <CollapsibleFilters hasFilters={hasFilters}>
        <form action="/runs" className="space-y-4">
          <input type="hidden" name="tab" value="sessions" />
          <div className="grid gap-3 lg:grid-cols-6">
            <div className="lg:col-span-2">
              <label htmlFor="sessionsview-search" className="text-xs font-semibold uppercase tracking-[0.16em] text-slate-500 dark:text-slate-400">Search</label>
              <div className="relative mt-1">
                <Search className="absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-slate-400" />
                <input id="sessionsview-search"
                  name="q"
                  defaultValue={searchParams?.q ?? ''}
                  placeholder="Session ID or user..."
                  className="w-full rounded-lg border border-slate-300 bg-white py-2 pl-8 pr-3 text-sm text-slate-900 dark:border-slate-600 dark:bg-slate-900 dark:text-slate-100 dark:placeholder:text-slate-500"
                />
              </div>
            </div>

            <div>
              <label htmlFor="sessionsview-end-user" className="text-xs font-semibold uppercase tracking-[0.16em] text-slate-500 dark:text-slate-400">End user</label>
              <input id="sessionsview-end-user"
                name="end_user_id"
                defaultValue={searchParams?.end_user_id ?? ''}
                placeholder="user ID"
                className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 dark:border-slate-600 dark:bg-slate-900 dark:text-slate-100 dark:placeholder:text-slate-500"
              />
            </div>

            <div>
              <label htmlFor="sessionsview-api-key" className="text-xs font-semibold uppercase tracking-[0.16em] text-slate-500 dark:text-slate-400">API Key</label>
              <div className="relative mt-1">
                <KeyRound className="absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-slate-400" />
                <input id="sessionsview-api-key"
                  name="api_key_id"
                  defaultValue={searchParams?.api_key_id ?? ''}
                  placeholder="key_abc..."
                  className="w-full rounded-lg border border-slate-300 bg-white py-2 pl-8 pr-3 text-sm text-slate-900 dark:border-slate-600 dark:bg-slate-900 dark:text-slate-100 dark:placeholder:text-slate-500"
                />
              </div>
            </div>

            <div>
              <label htmlFor="sessionsview-time" className="text-xs font-semibold uppercase tracking-[0.16em] text-slate-500 dark:text-slate-400">Time</label>
              <select id="sessionsview-time"
                name="time"
                defaultValue={timePreset}
                className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 dark:border-slate-600 dark:bg-slate-900 dark:text-slate-100"
              >
                <option value="all">All time</option>
                <option value="1d">Today</option>
                <option value="7d">7 days</option>
                <option value="30d">30 days</option>
              </select>
            </div>

            <div>
              <label htmlFor="sessionsview-min-turns" className="text-xs font-semibold uppercase tracking-[0.16em] text-slate-500 dark:text-slate-400">Min turns</label>
              <input id="sessionsview-min-turns"
                type="number"
                min={1}
                name="min_turns"
                defaultValue={searchParams?.min_turns ?? ''}
                placeholder="3"
                className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 dark:border-slate-600 dark:bg-slate-900 dark:text-slate-100 dark:placeholder:text-slate-500"
              />
            </div>

            <div>
              <label htmlFor="sessionsview-min-cost" className="text-xs font-semibold uppercase tracking-[0.16em] text-slate-500 dark:text-slate-400">Min cost</label>
              <input id="sessionsview-min-cost"
                type="number"
                step="0.0001"
                min={0}
                name="min_cost"
                defaultValue={searchParams?.min_cost ?? ''}
                placeholder="0.0100"
                className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 dark:border-slate-600 dark:bg-slate-900 dark:text-slate-100 dark:placeholder:text-slate-500"
              />
            </div>
          </div>

          <div className="grid gap-3 lg:grid-cols-6">
            <div>
              <label htmlFor="sessionsview-max-cost" className="text-xs font-semibold uppercase tracking-[0.16em] text-slate-500 dark:text-slate-400">Max cost</label>
              <input id="sessionsview-max-cost"
                type="number"
                step="0.0001"
                min={0}
                name="max_cost"
                defaultValue={searchParams?.max_cost ?? ''}
                placeholder="0.5000"
                className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 dark:border-slate-600 dark:bg-slate-900 dark:text-slate-100 dark:placeholder:text-slate-500"
              />
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-3">
            <button
              type="submit"
              className="rounded-lg bg-violet-600 px-4 py-2 text-sm font-semibold text-white shadow-sm hover:bg-violet-700"
            >
              Apply filters
            </button>
            {hasFilters && (
              <Link
                href="/runs?tab=sessions"
                className="text-sm font-medium text-slate-500 hover:text-slate-800 dark:hover:text-slate-200"
              >
                Reset all
              </Link>
            )}
          </div>
        </form>
      </CollapsibleFilters>

      <Suspense fallback={null}>
        <SessionsTable />
      </Suspense>

      <div className="flex flex-wrap items-center gap-2 rounded-xl border border-blue-200 bg-blue-50/80 px-4 py-3 text-xs font-semibold dark:border-blue-900/40 dark:bg-blue-950/20">
        <span className="text-blue-700 dark:text-blue-200">Org Identity:</span>
        <Link href="/organization" className="text-blue-800 hover:underline dark:text-blue-100">Organization</Link>
        <Link href="/users" className="text-blue-800 hover:underline dark:text-blue-100">Users</Link>
        <Link href="/api-keys" className="text-blue-800 hover:underline dark:text-blue-100">API Keys</Link>
        <Link href="/monitoring/telemetry" className="text-blue-800 hover:underline dark:text-blue-100">Telemetry</Link>
        <Link href="/mcp-registry" className="text-blue-800 hover:underline dark:text-blue-100">MCP Registry</Link>
        <span className="mx-1 text-slate-300 dark:text-slate-600">|</span>
        <span className="text-emerald-700 dark:text-emerald-200">FinOps:</span>
        <Link href="/budgets" className="text-emerald-800 hover:underline dark:text-emerald-100">Budgets</Link>
        <Link href="/budgets?view=detail" className="text-emerald-800 hover:underline dark:text-emerald-100">Budget Detail</Link>
        <Link href="/chargeback" className="text-emerald-800 hover:underline dark:text-emerald-100">Chargeback</Link>
      </div>

    </div>
  )
}
