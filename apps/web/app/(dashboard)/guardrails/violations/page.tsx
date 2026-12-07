'use client'

import Link from 'next/link'
import { Time } from '@/components/ui/time'
import { useCallback, useState } from 'react'
import { usePathname, useRouter, useSearchParams } from 'next/navigation'
import { useSession } from 'next-auth/react'
import { ArrowLeft, ShieldAlert } from 'lucide-react'
import { apiFetch } from '@/lib/api'
import type { GuardrailEventList, GuardrailEventResponse } from '@/types/api'
import { num } from '@/lib/utils'
import { DataTable, type DataTableColumn, type DataTableQuery } from '@/components/ui/data-table'
import { EntityEmptyState } from '@/components/ui/empty-state'

const inputCls =
  'w-full rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-800 text-slate-900 dark:text-slate-100 px-2.5 py-1.5 text-xs placeholder:text-slate-400 dark:placeholder:text-slate-500 focus:outline-none focus:ring-2 focus:ring-rose-500'

const decisionColors: Record<string, string> = {
  allow: 'bg-emerald-100 text-emerald-800 dark:bg-emerald-900/40 dark:text-emerald-300',
  block: 'bg-rose-100 text-rose-800 dark:bg-rose-900/40 dark:text-rose-300',
  modify: 'bg-amber-100 text-amber-800 dark:bg-amber-900/40 dark:text-amber-300',
}

type FalsePositiveFilter = 'all' | 'only' | 'exclude'

const COLUMNS: DataTableColumn<GuardrailEventResponse>[] = [
  {
    key: 'guardrail_name',
    header: 'Guardrail',
    sortable: true,
    value: (e) => `${e.guardrail_name}${e.is_false_positive ? ' (false positive)' : ''}`,
    render: (e) => (
      <span>
        <span className="font-medium text-slate-900 dark:text-slate-100">{e.guardrail_name}</span>
        {e.is_false_positive && <span className="ml-1.5 rounded-full bg-violet-100 px-1.5 py-0.5 text-[9px] font-semibold text-violet-700 dark:bg-violet-900/30 dark:text-violet-300">FP</span>}
      </span>
    ),
  },
  {
    key: 'decision',
    header: 'Decision',
    sortable: true,
    render: (e) => <span className={`rounded-full px-2 py-0.5 text-[10px] font-semibold uppercase ${decisionColors[e.decision] || decisionColors.allow}`}>{e.decision}</span>,
  },
  { key: 'mode', header: 'Mode', sortable: true },
  { key: 'model', header: 'Model', sortable: true, value: (e) => e.model ?? '', render: (e) => <span className="font-mono text-slate-500">{e.model || '—'}</span> },
  { key: 'latency_ms', header: 'Latency', sortable: true, value: (e) => e.latency_ms, render: (e) => <span className="font-mono text-slate-500">{num(e.latency_ms).toFixed(1)}ms</span>, className: 'text-right' },
  {
    key: 'reason',
    header: 'Reason',
    value: (e) => [e.reason, e.error && `Error: ${e.error}`, e.feedback_reason && `Feedback: ${e.feedback_reason}`].filter(Boolean).join(' · '),
    className: 'max-w-xs',
    render: (e) => (
      <>
        <span className="line-clamp-2 text-slate-600 dark:text-slate-300">{e.reason || '—'}</span>
        {e.error && <div className="mt-1 truncate rounded bg-rose-50 px-1.5 py-0.5 text-[9px] text-rose-700 dark:bg-rose-900/20 dark:text-rose-300">Error: {e.error}</div>}
        {e.feedback_reason && <div className="mt-1 truncate rounded bg-violet-50 px-1.5 py-0.5 text-[9px] text-violet-700 dark:bg-violet-900/20 dark:text-violet-300">Feedback: {e.feedback_reason}</div>}
      </>
    ),
  },
  { key: 'created_at', header: 'Timestamp', sortable: true, value: (e) => e.created_at, render: (e) => <span className="whitespace-nowrap font-mono text-[10px] text-slate-500"><Time iso={e.created_at} /></span> },
]

/**
 * Guardrail decisions on the shared DataTable (review W3.5 #30): server paging, sort and search
 * (guardrail name), CSV of the visible page, and every filter in the URL. The table owns
 * `q`, `page`, `sort` and `dir`, so links from before this change (`?q=&page=`) still work.
 */
export default function GuardrailViolationsPage() {
  const { data: session } = useSession()
  const apiKey = (session as Record<string, unknown> | null)?.apiKey as string | undefined
  const workspaceName =
    (session as Record<string, unknown> | null)?.workspaceName as string | undefined

  const [total, setTotal] = useState(0)
  const [decisionCounts, setDecisionCounts] = useState<Record<string, number>>({})

  const params = useSearchParams()
  const pathname = usePathname()
  const router = useRouter()
  const pick = <T extends string>(key: string, allowed: readonly T[], fallback: T): T => {
    const v = params.get(key)
    return (allowed as readonly string[]).includes(v ?? '') ? (v as T) : fallback
  }
  const decision = pick('decision', ['all', 'block', 'modify', 'allow'] as const, 'all')
  const mode = pick('mode', ['all', 'pre_call', 'post_call', 'during_call', 'both'] as const, 'all')
  const falsePositiveFilter = pick<FalsePositiveFilter>('fp', ['all', 'only', 'exclude'] as const, 'all')
  const violationsOnly = params.get('violations') !== '0'
  const pageSize = [25, 50, 100].includes(Number(params.get('size'))) ? Number(params.get('size')) : 25

  /** Change filters in the URL; any filter change returns the table to page 1. */
  const setFilters = (patch: Record<string, string | null>) => {
    const next = new URLSearchParams(params.toString())
    for (const [k, v] of Object.entries(patch)) {
      if (v == null) next.delete(k)
      else next.set(k, v)
    }
    next.delete('page')
    const qs = next.toString()
    router.replace(qs ? `${pathname}?${qs}` : pathname, { scroll: false })
  }

  const fetchPage = useCallback(
    async (q: DataTableQuery) => {
      if (!apiKey) return { items: [], total: 0 }
      const qs = new URLSearchParams({ limit: String(q.limit), offset: String(q.offset), violations_only: String(violationsOnly) })
      if (q.q) qs.set('guardrail_name', q.q)
      if (decision !== 'all') qs.set('decision', decision)
      if (mode !== 'all') qs.set('mode', mode)
      if (falsePositiveFilter !== 'all') qs.set('false_positive', String(falsePositiveFilter === 'only'))
      if (q.sort) { qs.set('sort', q.sort); qs.set('dir', q.dir ?? 'asc') }
      const body = await apiFetch<GuardrailEventList>(`/guardrails/events?${qs}`, apiKey)
      setTotal(body.total)
      setDecisionCounts(body.decision_counts ?? {})
      return { items: body.items, total: body.total }
    },
    [apiKey, decision, mode, falsePositiveFilter, violationsOnly],
  )

  if (!apiKey) {
    return <div className="p-8 text-xs text-slate-500">Sign in to view guardrail violations.</div>
  }

  const filtered = decision !== 'all' || mode !== 'all' || falsePositiveFilter !== 'all'

  return (
    <div className="space-y-3">
      {/* ── Header ───────────────────────────────── */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-3">
          <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-gradient-to-br from-rose-500 to-red-600 shadow-lg shadow-rose-500/25">
            <ShieldAlert className="h-5 w-5 text-white" />
          </div>
          <div>
            <div className="flex items-center gap-2">
              <Link href="/guardrails" className="text-[10px] text-slate-400 hover:text-slate-600 dark:hover:text-slate-200 flex items-center gap-1">
                <ArrowLeft className="h-3 w-3" /> Guardrails
              </Link>
            </div>
            <h1 className="text-lg font-bold text-slate-900 dark:text-white">Violations Log</h1>
            <p className="text-xs text-slate-500 dark:text-slate-400">
              Enforcement history for {workspaceName ?? 'the current workspace'} — blocks, modifications, and outcomes.
            </p>
          </div>
        </div>
      </div>

      {/* ── KPI strip (counts cover every matching event, not just this page) ── */}
      <div className="grid grid-cols-3 gap-2">
        {[
          { label: 'Matching events', value: total.toLocaleString() },
          { label: 'Blocks', value: (decisionCounts.block ?? 0).toLocaleString() },
          { label: 'Modifications', value: (decisionCounts.modify ?? 0).toLocaleString() },
        ].map(({ label, value }) => (
          <div key={label} className="rounded-lg border border-slate-200/80 dark:border-slate-700/60 bg-white/60 dark:bg-slate-900/40 px-2.5 py-2 text-center">
            <p className="text-[10px] text-slate-500 dark:text-slate-400 truncate">{label}</p>
            <p className="text-sm font-bold text-slate-900 dark:text-white">{value}</p>
          </div>
        ))}
      </div>

      {/* ── Filters (search, sort and paging live on the table) ── */}
      <div className="rounded-lg border border-slate-200/80 dark:border-slate-700/60 bg-white/60 dark:bg-slate-900/40 p-3">
        <div className="grid gap-2 sm:grid-cols-2 xl:grid-cols-5">
          <select aria-label="Filter by decision" value={decision} onChange={(e) => setFilters({ decision: e.target.value === 'all' ? null : e.target.value })} className={inputCls}>
            <option value="all">All decisions</option>
            <option value="block">Block</option>
            <option value="modify">Modify</option>
            <option value="allow">Allow</option>
          </select>
          <select aria-label="Filter by mode" value={mode} onChange={(e) => setFilters({ mode: e.target.value === 'all' ? null : e.target.value })} className={inputCls}>
            <option value="all">All modes</option>
            <option value="pre_call">pre_call</option>
            <option value="post_call">post_call</option>
            <option value="during_call">during_call</option>
            <option value="both">both</option>
          </select>
          <select aria-label="Filter by false-positive status" value={falsePositiveFilter} onChange={(e) => setFilters({ fp: e.target.value === 'all' ? null : e.target.value })} className={inputCls}>
            <option value="all">All FP status</option>
            <option value="only">Only false positives</option>
            <option value="exclude">Exclude false positives</option>
          </select>
          <select aria-label="Rows per page" value={String(pageSize)} onChange={(e) => setFilters({ size: e.target.value === '25' ? null : e.target.value })} className={inputCls}>
            <option value="25">25/page</option>
            <option value="50">50/page</option>
            <option value="100">100/page</option>
          </select>
          <button
            type="button"
            aria-pressed={violationsOnly}
            onClick={() => setFilters({ violations: violationsOnly ? '0' : null })}
            className={`rounded-lg px-2.5 py-1.5 text-xs font-semibold transition ${violationsOnly ? 'bg-rose-600 text-white hover:bg-rose-700' : 'border border-slate-200 dark:border-slate-700 text-slate-600 dark:text-slate-300 hover:bg-slate-100 dark:hover:bg-slate-800'}`}
          >
            {violationsOnly ? 'Violations only' : 'All evaluations'}
          </button>
        </div>
      </div>

      <DataTable
        key={`${decision}|${mode}|${falsePositiveFilter}|${violationsOnly}`}
        label="Guardrail violations"
        columns={COLUMNS}
        rowKey={(e) => e.id}
        fetchPage={fetchPage}
        pageSize={pageSize}
        searchPlaceholder="Search guardrail name…"
        csvFileName="guardrail-violations.csv"
        emptyTitle={filtered ? 'No events match these filters' : undefined}
        empty={filtered ? undefined : <EntityEmptyState kind="guardrail_events" compact />}
      />

      {/* ── Quick nav ─────────────────────────────── */}
      <div className="flex flex-wrap gap-1.5">
        {[
          { label: 'Guardrails', href: '/guardrails' },
          { label: 'Gateway', href: '/gateway' },
          { label: 'Security', href: '/security' },
          { label: 'Audit Log', href: '/audit' },
          { label: 'Monitoring', href: '/monitoring' },
        ].map(({ label, href }) => (
          <Link key={label} href={href} className="rounded-full bg-rose-100 dark:bg-rose-900/30 px-2.5 py-1 text-[10px] font-semibold text-rose-700 dark:text-rose-300 hover:bg-rose-200 dark:hover:bg-rose-800/40 transition-colors">{label}</Link>
        ))}
      </div>
    </div>
  )
}
