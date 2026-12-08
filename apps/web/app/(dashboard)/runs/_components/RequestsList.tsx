'use client'

import { useCallback } from 'react'
import { usePathname, useRouter, useSearchParams } from 'next/navigation'
import { useSession } from 'next-auth/react'
import { DataTable, type DataTableColumn, type DataTableQuery } from '@/components/ui/data-table'
import { Time } from '@/components/ui/time'
import { getRequestsPage } from '@/lib/api'
import RunStatusBadge from '@/components/runs/RunStatusBadge'
import { formatCost, formatTokens, num, truncateId } from '@/lib/utils'
import type { RequestRecord } from '@/types/api'
import { HeadroomBadge } from '@/components/gateway/headroom'

type BadgeStatus = 'running' | 'succeeded' | 'failed' | 'cancelled'
const badge = (status: string): BadgeStatus =>
  status === 'success' ? 'succeeded' : status === 'error' || status === 'blocked' ? 'failed' : (status as BadgeStatus)

/** URL filters the Requests tab shares with the API (`q` from the filter bar is the default search). */
const REQUEST_FILTERS = ['q', 'status', 'intent', 'feature_tag', 'end_user_id', 'model', 'provider', 'optimization', 'access_group_id', 'api_key_id', 'tag', 'tool_name', 'security_event_only', 'headroom'] as const

/**
 * The Requests tab's list on the shared DataTable in server mode (review Wave 3.5 #17): paging,
 * sort and search run on `/analytics/request-explorer`, over every matching request. Picking a row
 * sets `run_id` in the URL, which the server view reads to load the request detail below.
 */
export default function RequestsList({ selectedRunId }: { selectedRunId: string | null }) {
  const router = useRouter()
  const pathname = usePathname()
  const params = useSearchParams()
  const { data: session } = useSession()
  const apiKey = (session as { apiKey?: string } | null)?.apiKey ?? ''
  const filters = new URLSearchParams()
  for (const key of REQUEST_FILTERS) {
    const value = params.get(key)
    if (value) filters.set(key, value)
  }
  const filterKey = filters.toString()
  const fetchPage = useCallback(
    (q: DataTableQuery) => {
      const base = new URLSearchParams(filterKey)
      const search = q.q || base.get('q') || undefined
      base.delete('q')
      return getRequestsPage(apiKey, base, { ...q, q: search })
    },
    [apiKey, filterKey],
  )

  const columns: DataTableColumn<RequestRecord>[] = [
    {
      key: 'run_id',
      header: 'Run',
      render: (r) => (
        <span className={`font-mono text-[11px] font-semibold ${r.run_id === selectedRunId ? 'text-blue-700 dark:text-blue-300' : 'text-slate-900 dark:text-slate-100'}`}>
          {r.run_id === selectedRunId ? '▸ ' : ''}{truncateId(r.run_id, 10)}
        </span>
      ),
    },
    { key: 'status', header: 'Status', sortable: true, render: (r) => <RunStatusBadge status={badge(r.status)} /> },
    { key: 'model', header: 'Model', sortable: true, className: 'text-xs' },
    { key: 'provider', header: 'Provider', sortable: true, defaultHidden: true },
    { key: 'feature_tag', header: 'Workflow', sortable: true, value: (r) => r.feature_tag ?? '' },
    { key: 'intent', header: 'Intent', defaultHidden: true, value: (r) => r.intent ?? '' },
    { key: 'cost_usd', header: 'Cost', sortable: true, value: (r) => num(r.cost_usd), render: (r) => formatCost(r.cost_usd), className: 'font-mono text-xs' },
    {
      key: 'tokens',
      header: 'Tokens',
      sortable: true,
      value: (r) => (r.input_tokens ?? 0) + (r.output_tokens ?? 0),
      render: (r) => formatTokens((r.input_tokens ?? 0) + (r.output_tokens ?? 0)),
      className: 'font-mono text-xs',
    },
    {
      // Headroom tokens saved, recorded on the run's gateway request (Wave 4). Sorts on the server.
      key: 'headroom_tokens_saved',
      header: 'Headroom saved',
      sortable: true,
      value: (r) => r.headroom_tokens_saved ?? '',
      render: (r) =>
        r.headroom_status ? (
          <span className="inline-flex items-center gap-1 text-xs">
            <HeadroomBadge status={r.headroom_status} mode={r.headroom_mode} />
            {r.headroom_tokens_saved != null && r.headroom_status === 'applied' && (
              <span className="font-mono" title={r.headroom_cost_saved_usd != null ? `${formatCost(r.headroom_cost_saved_usd)} saved` : undefined}>
                {formatTokens(r.headroom_tokens_saved)}
              </span>
            )}
          </span>
        ) : (
          <span className="text-slate-400">—</span>
        ),
    },
    { key: 'latency_ms', header: 'Latency (ms)', sortable: true, value: (r) => r.latency_ms ?? '', defaultHidden: true },
    { key: 'created_at', header: 'Time', sortable: true, render: (r) => <Time iso={r.created_at} />, className: 'text-xs text-slate-500' },
  ]

  if (!apiKey) return null
  return (
    <DataTable
      key={filterKey}
      label="Requests"
      fetchPage={fetchPage}
      rowKey={(r) => r.id}
      columns={columns}
      urlPrefix="rq"
      pageSize={10}
      searchPlaceholder="Search run id, model, provider, user, workflow"
      csvFileName="requests.csv"
      emptyTitle="No requests found"
      emptyDescription="Try widening the filters or sending traffic through SDK, Gateway, or OTLP."
      onRowClick={(r) => {
        const next = new URLSearchParams(params.toString())
        next.set('run_id', r.run_id)
        router.replace(`${pathname}?${next.toString()}`, { scroll: false })
      }}
    />
  )
}
