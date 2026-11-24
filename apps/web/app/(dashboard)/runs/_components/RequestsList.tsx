'use client'

import { usePathname, useRouter, useSearchParams } from 'next/navigation'
import { DataTable, type DataTableColumn } from '@/components/ui/data-table'
import RunStatusBadge from '@/components/runs/RunStatusBadge'
import { formatCost, formatTokens, num, truncateId } from '@/lib/utils'
import type { RequestRecord } from '@/types/api'

type BadgeStatus = 'running' | 'succeeded' | 'failed' | 'cancelled'
const badge = (status: string): BadgeStatus =>
  status === 'success' ? 'succeeded' : status === 'error' || status === 'blocked' ? 'failed' : (status as BadgeStatus)

/**
 * The Requests tab's list on the shared DataTable (review Wave 1 carry-over, W2-A). Picking a row
 * sets `run_id` in the URL, which the server view reads to load the request detail below.
 */
export default function RequestsList({ items, selectedRunId }: { items: RequestRecord[]; selectedRunId: string | null }) {
  const router = useRouter()
  const pathname = usePathname()
  const params = useSearchParams()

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
    { key: 'latency_ms', header: 'Latency (ms)', sortable: true, value: (r) => r.latency_ms ?? '', defaultHidden: true },
    { key: 'created_at', header: 'Time', sortable: true, render: (r) => new Date(r.created_at).toLocaleString(), className: 'text-xs text-slate-500' },
  ]

  return (
    <DataTable
      label="Requests"
      rows={items}
      rowKey={(r) => r.id}
      columns={columns}
      urlPrefix="rq"
      pageSize={10}
      searchPlaceholder="Search loaded requests"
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
