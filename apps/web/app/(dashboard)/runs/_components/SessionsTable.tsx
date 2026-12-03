'use client'

import Link from 'next/link'
import { useSearchParams } from 'next/navigation'
import { useSession } from 'next-auth/react'
import { getSessionsPage } from '@/lib/api'
import { Time } from '@/components/ui/time'
import { DataTable, type DataTableColumn } from '@/components/ui/data-table'
import { formatCost, formatDuration, num } from '@/lib/utils'
import type { SessionItem } from '@/types/api'

/** Filter params the Sessions tab keeps in the URL; the API takes the same names (plus `from`). */
export const SESSION_FILTERS = ['q', 'end_user_id', 'min_turns', 'min_cost', 'max_cost'] as const

export function sessionsFrom(time: string | null): string | undefined {
  const days = time === '1d' ? 1 : time === '7d' ? 7 : time === '30d' ? 30 : 0
  return days ? new Date(Date.now() - days * 86_400_000).toISOString() : undefined
}

const columns: DataTableColumn<SessionItem>[] = [
  {
    key: 'session_id',
    header: 'Session ID',
    sortable: true,
    value: (s) => s.session_id,
    render: (s) => (
      <Link href={`/sessions/${encodeURIComponent(s.session_id)}`} title={s.session_id} className="font-mono text-xs text-slate-700 hover:text-violet-700 hover:underline dark:text-slate-300 dark:hover:text-violet-400">
        {s.session_id.length > 16 ? `${s.session_id.slice(0, 16)}…` : s.session_id}
      </Link>
    ),
  },
  {
    key: 'end_user_id',
    header: 'User',
    sortable: true,
    value: (s) => s.end_user_id ?? '',
    render: (s) =>
      s.end_user_id ? (
        <span className="rounded-full bg-indigo-50 px-2 py-0.5 font-mono text-xs text-indigo-700 dark:bg-indigo-950 dark:text-indigo-300">{s.end_user_id}</span>
      ) : (
        <span className="text-xs text-slate-400">—</span>
      ),
  },
  { key: 'run_count', header: 'Turns', sortable: true, value: (s) => s.run_count },
  { key: 'total_cost_usd', header: 'Total cost', sortable: true, value: (s) => num(s.total_cost_usd), render: (s) => formatCost(s.total_cost_usd), className: 'font-mono' },
  {
    key: 'duration',
    header: 'Duration',
    sortable: true,
    value: (s) => (s.ended_at ? new Date(s.ended_at).getTime() - new Date(s.started_at).getTime() : ''),
    render: (s) => (s.ended_at ? formatDuration(new Date(s.ended_at).getTime() - new Date(s.started_at).getTime()) : '—'),
  },
  { key: 'avg_score', header: 'Avg score', value: (s) => s.avg_score ?? '' },
  { key: 'started_at', header: 'Started', sortable: true, value: (s) => s.started_at, render: (s) => <Time iso={s.started_at} /> },
  { key: 'ended_at', header: 'Last activity', sortable: true, value: (s) => s.ended_at ?? '', render: (s) => <Time iso={s.ended_at} /> },
]

/**
 * Sessions list on the shared DataTable in server mode (review Wave 1 carry-over, W2-A; sort in
 * Wave 3.5 #17): the API pages (`page`/`page_size`, total from X-Total-Count) and sorts
 * (`sort`/`dir`); the filter form above writes the URL and the table re-mounts on a change.
 */
export default function SessionsTable() {
  const { data: session } = useSession()
  const apiKey = (session as { apiKey?: string } | null)?.apiKey ?? ''
  const params = useSearchParams()
  const filters = new URLSearchParams()
  for (const key of SESSION_FILTERS) {
    const value = params.get(key)
    if (value) filters.set(key, value)
  }
  // Key on the filters as written in the URL; `from` is derived from `time` at fetch time.
  const filterKey = `${filters.toString()}|${params.get('time') ?? ''}`
  const time = params.get('time')
  if (!apiKey) return null

  return (
    <DataTable
      key={filterKey}
      label="Sessions"
      columns={columns}
      rowKey={(s) => s.session_id}
      urlPrefix="s"
      pageSize={50}
      searchable={false}
      csvFileName="sessions.csv"
      emptyTitle="No sessions match these filters"
      emptyDescription="Sessions group runs that share a session_id. Send one with the SDK, gateway header or OTLP attribute."
      fetchPage={(q) => {
        // Sorting runs on the server over every matching session (review Wave 3.5 #17).
        const qs = new URLSearchParams(filters)
        const from = sessionsFrom(time)
        if (from) qs.set('from', from)
        return getSessionsPage(apiKey, qs, q)
      }}
    />
  )
}
