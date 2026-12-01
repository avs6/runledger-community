'use client'

import { EntityEmptyState } from '@/components/ui/empty-state'
import { API_URL, getRunsPage, RUN_FILTER_KEYS, type RunFilterParams } from '@/lib/api'
import { useCallback, useState } from 'react'
import Link from 'next/link'
import { useSession } from 'next-auth/react'
import { useSearchParams } from 'next/navigation'
import { XCircle } from 'lucide-react'
import type { RunListItem } from '@/types/api'
import { DataTable, type DataTableColumn, type DataTableQuery } from '@/components/ui/data-table'
import { Time } from '@/components/ui/time'
import RunStatusBadge from './RunStatusBadge'
import { formatCost, formatTokens, formatDuration, num } from '@/lib/utils'
import { modelColor } from '@/lib/modelColors'

const apiBase = API_URL // BFF proxy in the browser (review P-06)

/** The URL's run filters (RunFilters writes them); `from` defaults to the last 7 days like the Overview tab. */
function filtersFrom(params: URLSearchParams): RunFilterParams {
  const f: Record<string, string | boolean> = {}
  for (const key of RUN_FILTER_KEYS) {
    const v = params.get(key)
    if (v) f[key] = key === 'security_event_only' ? v === 'true' : v
  }
  if (!f.from) f.from = new Date(Date.now() - 7 * 24 * 3_600_000).toISOString()
  return f as RunFilterParams
}

/**
 * Runs list on the shared DataTable in server mode (review Wave 3.5 #17). Sort, search and paging
 * run on the API (`/runs?offset&sort&dir&q`), so they cover every run matching the URL filters
 * (RunFilters), not one loaded page. Table state lives in the URL with the `r` prefix.
 */
export default function RunsTable() {
  const { data: session } = useSession()
  const searchParams = useSearchParams()
  const filterKey = RUN_FILTER_KEYS.map((k) => searchParams.get(k) ?? '').join('|')
  // With no filters, an empty list means no traffic yet: show the first-run guide (W2-D).
  // The table's own keys (urlPrefix "r": rpage, rsort, rdir, rq) and paging aren't filters.
  const filtered = Array.from(searchParams.keys()).some((k) => !['tab', 'cursor', 'page', 'rpage', 'rsort', 'rdir', 'rq'].includes(k))
  const apiKey = (session as Record<string, unknown> | null)?.apiKey as string | undefined
  const [cancelledIds, setCancelledIds] = useState<Set<string>>(new Set())
  const [cancelling, setCancelling] = useState<Set<string>>(new Set())
  const fetchPage = useCallback(
    (q: DataTableQuery) => (apiKey ? getRunsPage(apiKey, filtersFrom(searchParams), q) : Promise.resolve({ items: [], total: 0 })),
    // Re-created when the filters change; the table re-mounts on filterKey.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [apiKey, filterKey],
  )

  async function handleCancel(runId: string) {
    if (!apiKey || cancelling.has(runId)) return
    setCancelling((prev) => new Set(prev).add(runId))
    try {
      const resp = await fetch(`${apiBase}/runs/${runId}/cancel`, {
        method: 'PATCH',
        headers: { Authorization: `Bearer ${apiKey}` },
      })
      if (resp.ok) setCancelledIds((prev) => new Set(prev).add(runId))
    } finally {
      setCancelling((prev) => {
        const s = new Set(prev)
        s.delete(runId)
        return s
      })
    }
  }

  const columns: DataTableColumn<RunListItem>[] = [
    {
      key: 'id',
      header: 'Run ID',
      value: (run) => run.id,
      render: (run) => (
        <Link href={`/runs/${run.id}`} title={run.id} className="block max-w-[220px] truncate font-mono text-[11px] font-semibold text-blue-700 underline-offset-2 hover:underline dark:text-blue-300">
          {run.id}
        </Link>
      ),
    },
    {
      key: 'status',
      header: 'Status',
      sortable: true,
      value: (run) => (cancelledIds.has(run.id) ? 'cancelled' : run.status),
      render: (run) => {
        const status = cancelledIds.has(run.id) ? 'cancelled' : run.status
        return (
          <div className="flex items-center gap-1.5">
            <RunStatusBadge status={status} />
            {status === 'running' && (
              <button
                type="button"
                onClick={() => void handleCancel(run.id)}
                disabled={cancelling.has(run.id)}
                aria-label={`Cancel run ${run.id}`}
                className="flex items-center gap-0.5 rounded px-1 py-0.5 text-[10px] font-medium text-red-500 transition-colors hover:bg-red-50 hover:text-red-700 disabled:opacity-50 dark:text-red-400 dark:hover:bg-red-900/20"
              >
                <XCircle className="h-3 w-3" aria-hidden="true" />
                {cancelling.has(run.id) ? '...' : 'Cancel'}
              </button>
            )}
          </div>
        )
      },
    },
    { key: 'end_user_id', header: 'End User', sortable: true, value: (run) => run.end_user_id ?? '', className: 'text-xs text-slate-600 dark:text-slate-300' },
    {
      key: 'feature_tag',
      header: 'Workflow',
      sortable: true,
      value: (run) => run.feature_tag ?? '',
      render: (run) => (
        <span className="inline-flex max-w-[160px] items-center rounded-full bg-slate-100 px-2 py-0.5 text-[11px] font-semibold text-slate-600 dark:bg-slate-800 dark:text-slate-300">
          <span className="truncate">{run.feature_tag ?? '-'}</span>
        </span>
      ),
    },
    {
      key: 'primary_model',
      header: 'Model',
      value: (run) => run.primary_model ?? '',
      render: (run) => {
        const color = modelColor(run.primary_model)
        return (
          <span
            className="inline-flex max-w-[200px] items-center gap-1.5 rounded-full border bg-white px-2 py-0.5 font-mono text-[11px] font-semibold text-slate-700 shadow-sm dark:bg-slate-950 dark:text-slate-200"
            style={{ borderColor: `${color}55`, boxShadow: `inset 3px 0 0 ${color}` }}
            title={run.primary_model ?? undefined}
          >
            <span className="h-1.5 w-1.5 shrink-0 rounded-full" style={{ backgroundColor: color }} />
            <span className="truncate">{run.primary_model ?? '-'}</span>
          </span>
        )
      },
    },
    { key: 'total_cost_usd', header: 'Cost', sortable: true, value: (run) => num(run.total_cost_usd), render: (run) => formatCost(run.total_cost_usd), className: 'text-right font-mono text-[11px]' },
    {
      key: 'tokens',
      header: 'Tokens',
      sortable: true,
      value: (run) => (run.total_input_tokens ?? 0) + (run.total_output_tokens ?? 0),
      render: (run) => formatTokens((run.total_input_tokens ?? 0) + (run.total_output_tokens ?? 0)),
      className: 'text-right font-mono text-[11px]',
    },
    { key: 'duration_ms', header: 'Duration', sortable: true, value: (run) => run.duration_ms ?? 0, render: (run) => formatDuration(run.duration_ms), className: 'text-right font-mono text-[11px] text-slate-500' },
    {
      key: 'started_at',
      header: 'Started',
      sortable: true,
      value: (run) => run.started_at,
      render: (run) => <Time iso={run.started_at} />,
      className: 'text-right text-[11px] text-slate-500',
    },
    { key: 'session_id', header: 'Session', defaultHidden: true, value: (run) => run.session_id ?? '' },
    { key: 'api_key_id', header: 'API key', defaultHidden: true, value: (run) => run.api_key_id ?? '' },
  ]

  if (!apiKey) return null
  return (
    <DataTable
      key={filterKey}
      label="Runs"
      fetchPage={fetchPage}
      rowKey={(run) => run.id}
      columns={columns}
      urlPrefix="r"
      pageSize={25}
      searchPlaceholder="Search run id, workflow, session or user"
      csvFileName="runs.csv"
      emptyTitle="No runs found"
      emptyDescription="Widen the filters or send traffic through the gateway, SDK or OTLP."
      empty={filtered ? undefined : <EntityEmptyState kind="runs" />}
    />
  )
}
