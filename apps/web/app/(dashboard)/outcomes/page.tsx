'use client'

import { useCallback, useEffect, useMemo, useState } from 'react'
import { usePathname, useRouter, useSearchParams } from 'next/navigation'
import { useSession } from 'next-auth/react'
import { toast } from 'sonner'
import {
  createOutcome,
  deleteOutcome,
  getOutcomeSummary,
  getOutcomeTrend,
  getQualityCorrelation,
  getWorkflowROI,
  getOutcomesPage,
  updateOutcome,
} from '@/lib/api'
import type {
  OutcomeResponse,
  OutcomeSummary,
  OutcomeTrend,
  QualityOutcomeCorrelation,
  WorkflowROIItem,
  WorkflowROIList,
} from '@/types/api'
import type { ValueType } from 'recharts/types/component/DefaultTooltipContent'
import {
  CartesianGrid,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts'
import Link from 'next/link'
import { Building2, ChevronDown, ChevronUp, Pencil, Plus, Save, Trash2, Wallet, X } from 'lucide-react'
import { num } from '@/lib/utils'
import { useRole } from '@/components/rbac/useRole'
import { PALETTE } from '@/lib/tokens'
import { ChartFrame } from '@/components/ui/chart-frame'
import { Time } from '@/components/ui/time'
import { describeSeries, fmtPct } from '@/lib/chart-summary'
import { useFormErrors, type FormErrors } from '@/lib/form-errors'
import { FieldError } from '@/components/ui/field-error'
import { formatCurrency } from '@/lib/format'
import { DataTable, type DataTableColumn, type DataTableQuery } from '@/components/ui/data-table'
import { EntityEmptyState } from '@/components/ui/empty-state'

const WINDOWS = [7, 14, 30, 90]

type DraftOutcome = {
  outcome_type: string
  success: boolean
  run_id: string
  session_id: string
  end_user_id: string
  value_usd: string
  labels: string
}

const emptyDraft: DraftOutcome = {
  outcome_type: '',
  success: true,
  run_id: '',
  session_id: '',
  end_user_id: '',
  value_usd: '',
  labels: '{}',
}

function valueToNumber(value: ValueType | undefined): number | null {
  if (typeof value === 'number') return value
  if (typeof value === 'string') {
    const parsed = Number(value)
    return Number.isFinite(parsed) ? parsed : null
  }
  if (Array.isArray(value) && value.length > 0) return valueToNumber(value[0])
  return null
}

function parseLabels(raw: string) {
  const trimmed = raw.trim()
  if (!trimmed) return {}
  const parsed = JSON.parse(trimmed)
  if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) return parsed as Record<string, unknown>
  throw new Error('Labels must be a JSON object')
}

function money(value: string | null | undefined, digits = 4) {
  return formatCurrency(value, { digits })
}

function formatDate(value: string) {
  return new Date(value).toLocaleString()
}

function outcomePill(success: boolean) {
  return success
    ? 'bg-green-100 text-green-700 dark:bg-green-900/30 dark:text-green-400'
    : 'bg-red-100 text-red-700 dark:bg-red-900/30 dark:text-red-400'
}

function draftFromOutcome(outcome: OutcomeResponse): DraftOutcome {
  return {
    outcome_type: outcome.outcome_type,
    success: outcome.success,
    run_id: outcome.run_id ?? '',
    session_id: outcome.session_id ?? '',
    end_user_id: outcome.end_user_id ?? '',
    value_usd: outcome.value_usd ?? '',
    labels: JSON.stringify(outcome.labels ?? {}, null, 2),
  }
}

const inputCls = 'w-full rounded-md border border-slate-200 bg-white px-2.5 py-1.5 text-xs text-slate-900 dark:border-slate-600 dark:bg-slate-800 dark:text-white'
const labelCls = 'text-[10px] font-semibold uppercase tracking-widest text-slate-400'

type OutcomeField = 'outcome_type' | 'value_usd' | 'run_id' | 'session_id' | 'end_user_id' | 'labels'
const outcomeIds = (p: string): Record<OutcomeField, string> => ({
  outcome_type: `${p}-outcome-type`, value_usd: `${p}-value-usd`, run_id: `${p}-run-id`,
  session_id: `${p}-session-id`, end_user_id: `${p}-end-user`, labels: `${p}-labels-json`,
})
function checkOutcome(errors: FormErrors<OutcomeField>, d: DraftOutcome): boolean {
  let labelsError = ''
  try { parseLabels(d.labels) } catch (e) { labelsError = e instanceof SyntaxError ? 'Labels must be valid JSON' : e instanceof Error ? e.message : 'Invalid labels' }
  return errors.check({
    outcome_type: !d.outcome_type.trim() && 'Enter an outcome type, like refund_resolved',
    value_usd: d.value_usd.trim() !== '' && Number.isNaN(Number(d.value_usd)) && 'Enter a dollar amount, like 12.00',
    labels: labelsError,
  })
}

function OutcomeForm({
  title,
  submitLabel,
  draft,
  setDraft,
  onSubmit,
  onCancel,
  busy,
  idPrefix,
  errors,
}: {
  title: string
  submitLabel: string
  draft: DraftOutcome
  setDraft: React.Dispatch<React.SetStateAction<DraftOutcome>>
  onSubmit: () => void
  onCancel?: () => void
  busy: boolean
  /** Prefix for field ids, so the create and edit forms can be open together. */
  idPrefix: string
  errors: FormErrors<OutcomeField>
}) {
  return (
    <div className="rounded-xl border border-slate-200 bg-white/90 p-3 shadow-sm dark:border-slate-700 dark:bg-slate-900">
      <div className="flex items-center justify-between gap-2">
        <h2 className="text-xs font-semibold text-slate-800 dark:text-white">{title}</h2>
        {onCancel && (
          <button aria-label="Cancel editing outcome" type="button" onClick={onCancel} className="rounded-md p-1 text-slate-400 hover:bg-slate-100 dark:hover:bg-slate-800">
            <X aria-hidden="true" className="h-3.5 w-3.5" />
          </button>
        )}
      </div>
      <div className="mt-2 grid gap-2 md:grid-cols-3">
        <div>
          <label htmlFor={`${idPrefix}-outcome-type`} className={labelCls}>Outcome type</label>
          <input id={`${idPrefix}-outcome-type`} autoComplete="off" {...errors.field('outcome_type')} value={draft.outcome_type} onChange={(e) => setDraft(p => ({ ...p, outcome_type: e.target.value }))} placeholder="refund_resolved" className={inputCls} />
          <FieldError form={errors} name="outcome_type" />
        </div>
        <div>
          <label htmlFor={`${idPrefix}-value-usd`} className={labelCls}>Value (USD)</label>
          <input id={`${idPrefix}-value-usd`} autoComplete="off" {...errors.field('value_usd')} value={draft.value_usd} onChange={(e) => setDraft(p => ({ ...p, value_usd: e.target.value }))} placeholder="12.00" className={inputCls} />
          <FieldError form={errors} name="value_usd" />
        </div>
        <div>
          <label htmlFor={`${idPrefix}-run-id`} className={labelCls}>Run ID</label>
          <input id={`${idPrefix}-run-id`} autoComplete="off" {...errors.field('run_id')} value={draft.run_id} onChange={(e) => setDraft(p => ({ ...p, run_id: e.target.value }))} placeholder="Optional" className={inputCls} />
          <FieldError form={errors} name="run_id" />
        </div>
        <div>
          <label htmlFor={`${idPrefix}-session-id`} className={labelCls}>Session ID</label>
          <input id={`${idPrefix}-session-id`} autoComplete="off" {...errors.field('session_id')} value={draft.session_id} onChange={(e) => setDraft(p => ({ ...p, session_id: e.target.value }))} placeholder="Optional" className={inputCls} />
          <FieldError form={errors} name="session_id" />
        </div>
        <div>
          <label htmlFor={`${idPrefix}-end-user`} className={labelCls}>End user</label>
          <input id={`${idPrefix}-end-user`} autoComplete="off" {...errors.field('end_user_id')} value={draft.end_user_id} onChange={(e) => setDraft(p => ({ ...p, end_user_id: e.target.value }))} placeholder="Optional" className={inputCls} />
          <FieldError form={errors} name="end_user_id" />
        </div>
        <div className="flex items-end gap-2">
          <label className="inline-flex items-center gap-1.5 rounded-md border border-slate-200 px-2.5 py-1.5 text-xs text-slate-600 dark:border-slate-600 dark:text-slate-300">
            <input type="checkbox" checked={draft.success} onChange={(e) => setDraft(p => ({ ...p, success: e.target.checked }))} className="h-3 w-3" />
            Success
          </label>
          <button
            type="button"
            disabled={busy || !draft.outcome_type.trim()}
            onClick={onSubmit}
            className="inline-flex items-center gap-1 rounded-md bg-blue-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-blue-700 disabled:opacity-50"
          >
            <Save className="h-3 w-3" />
            {busy ? 'Saving…' : submitLabel}
          </button>
        </div>
      </div>
      <div className="mt-2">
        <label htmlFor={`${idPrefix}-labels-json`} className={labelCls}>Labels JSON</label>
        <textarea id={`${idPrefix}-labels-json`} {...errors.field('labels')}
          value={draft.labels}
          onChange={(e) => setDraft(p => ({ ...p, labels: e.target.value }))}
          rows={2}
          className={`${inputCls} font-mono`}
        />
        <FieldError form={errors} name="labels" />
      </div>
    </div>
  )
}

const ROI_COLUMNS: DataTableColumn<WorkflowROIItem>[] = [
  { key: 'feature_tag', header: 'Feature tag', sortable: true, render: (r) => <span className="font-mono font-medium text-slate-800 dark:text-slate-200">{r.feature_tag}</span> },
  { key: 'outcome_type', header: 'Outcome', sortable: true },
  { key: 'run_count', header: 'Runs', sortable: true, value: (r) => r.run_count },
  { key: 'success_rate', header: 'Success', sortable: true, value: (r) => parseFloat(r.success_rate), render: (r) => `${(parseFloat(r.success_rate) * 100).toFixed(1)}%` },
  { key: 'total_cost_usd', header: 'Cost', sortable: true, value: (r) => parseFloat(r.total_cost_usd), render: (r) => money(r.total_cost_usd, 4) },
  { key: 'total_value_usd', header: 'Value', sortable: true, value: (r) => (r.total_value_usd == null ? null : parseFloat(r.total_value_usd)), render: (r) => money(r.total_value_usd, 2) },
  {
    key: 'roi', header: 'ROI', sortable: true,
    value: (r) => (r.roi == null ? null : parseFloat(r.roi)),
    render: (r) => (
      <span className={`font-medium ${r.roi === null ? 'text-slate-400' : parseFloat(r.roi) >= 0 ? 'text-green-600 dark:text-green-400' : 'text-red-600 dark:text-red-400'}`}>
        {r.roi !== null ? `${parseFloat(r.roi).toFixed(1)}%` : '—'}
      </span>
    ),
  },
]

const QUALITY_COLUMNS: DataTableColumn<QualityOutcomeCorrelation>[] = [
  { key: 'outcome_type', header: 'Outcome type', sortable: true },
  { key: 'avg_score', header: 'Avg score', sortable: true, value: (r) => (r.avg_score ? parseFloat(r.avg_score) : null), render: (r) => (r.avg_score ? parseFloat(r.avg_score).toFixed(1) : '—') },
  { key: 'success_rate', header: 'Success rate', sortable: true, value: (r) => parseFloat(r.success_rate), render: (r) => `${(parseFloat(r.success_rate) * 100).toFixed(1)}%` },
  { key: 'sample_count', header: 'Samples', sortable: true, value: (r) => r.sample_count },
]

export default function OutcomesPage() {
  const { data: session } = useSession()
  const apiKey = (session as { apiKey?: string } | null)?.apiKey ?? ''
  const { canWrite } = useRole()

  // Window and ledger filters live in the URL (review W3.5 #30); the ledger table owns
  // led_page / led_sort / led_dir / led_q, the two analytics tables roi_* and qual_*.
  const params = useSearchParams()
  const pathname = usePathname()
  const router = useRouter()
  const windowDays = WINDOWS.includes(Number(params.get('days'))) ? Number(params.get('days')) : 30
  const filterOutcomeType = params.get('otype') ?? ''
  const filterSuccess: 'all' | 'true' | 'false' = params.get('success') === 'true' ? 'true' : params.get('success') === 'false' ? 'false' : 'all'
  const filterSource: '' | 'explicit' | 'inferred' = params.get('source') === 'explicit' ? 'explicit' : params.get('source') === 'inferred' ? 'inferred' : ''
  const setUrl = (patch: Record<string, string | null>) => {
    const next = new URLSearchParams(params.toString())
    for (const [k, v] of Object.entries(patch)) {
      if (v == null || v === '') next.delete(k)
      else next.set(k, v)
    }
    next.delete('led_page')
    const qs = next.toString()
    router.replace(qs ? `${pathname}?${qs}` : pathname, { scroll: false })
  }
  const setWindowDays = (d: number) => setUrl({ days: d === 30 ? null : String(d) })
  const [typeDraft, setTypeDraft] = useState(filterOutcomeType)
  useEffect(() => { setTypeDraft(filterOutcomeType) }, [filterOutcomeType])
  useEffect(() => {
    if (typeDraft === filterOutcomeType) return
    const t = setTimeout(() => setUrl({ otype: typeDraft.trim() || null }), 300)
    return () => clearTimeout(t)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [typeDraft])
  const [summary, setSummary] = useState<OutcomeSummary | null>(null)
  const [trend, setTrend] = useState<OutcomeTrend | null>(null)
  const [workflows, setWorkflows] = useState<WorkflowROIList | null>(null)
  const [quality, setQuality] = useState<QualityOutcomeCorrelation[] | null>(null)
  const [loading, setLoading] = useState(true)
  const [ledgerVersion, setLedgerVersion] = useState(0)
  const [creating, setCreating] = useState(false)
  const [draft, setDraft] = useState<DraftOutcome>(emptyDraft)
  const [editingId, setEditingId] = useState<string | null>(null)
  const [editDraft, setEditDraft] = useState<DraftOutcome>(emptyDraft)
  const createErrors = useFormErrors(outcomeIds('outcome-new'))
  const editErrors = useFormErrors(outcomeIds('outcome-edit'))
  const [savingId, setSavingId] = useState<string | null>(null)
  const [deletingId, setDeletingId] = useState<string | null>(null)
  const [showForm, setShowForm] = useState(false)

  const loadAnalytics = useCallback(async () => {
    if (!apiKey) {
      setLoading(false)
      return
    }
    setLoading(true)
    try {
      const [s, t, w, q] = await Promise.allSettled([
        getOutcomeSummary(apiKey, windowDays),
        getOutcomeTrend(apiKey, windowDays),
        getWorkflowROI(apiKey, windowDays),
        getQualityCorrelation(apiKey, windowDays),
      ])
      if (s.status === 'fulfilled') setSummary(s.value)
      if (t.status === 'fulfilled') setTrend(t.value)
      if (w.status === 'fulfilled') setWorkflows(w.value)
      if (q.status === 'fulfilled') setQuality(q.value)
      if ([s, t, w, q].every(result => result.status === 'rejected')) {
        toast.error('Failed to load outcome analytics')
      }
    } catch {
      toast.error('Failed to load outcome analytics')
    } finally {
      setLoading(false)
    }
  }, [apiKey, windowDays])

  const fetchLedger = useCallback(
    (q: DataTableQuery) => {
      if (!apiKey) return Promise.resolve({ items: [], total: 0 })
      return getOutcomesPage(apiKey, {
        outcome_type: filterOutcomeType || undefined,
        success: filterSuccess === 'all' ? undefined : filterSuccess === 'true',
        source: filterSource || undefined,
      }, q)
    },
    [apiKey, filterOutcomeType, filterSuccess, filterSource],
  )
  const loadLedger = useCallback(async () => setLedgerVersion((v) => v + 1), [])

  useEffect(() => { void loadAnalytics() }, [loadAnalytics])

  const trendByType = useMemo(
    () =>
      trend
        ? trend.items.reduce<Record<string, { day: string; success_rate: number; cost_per_success: number | null }[]>>(
            (acc, pt) => {
              if (!acc[pt.outcome_type]) acc[pt.outcome_type] = []
              acc[pt.outcome_type].push({
                day: pt.day,
                success_rate: parseFloat(pt.success_rate) * 100,
                cost_per_success: pt.cost_per_success_usd ? parseFloat(pt.cost_per_success_usd) : null,
              })
              return acc
            },
            {}
          )
        : {},
    [trend]
  )

  const trendTypes = Object.keys(trendByType)
  const selectedTrendType = trendTypes[0] ?? null
  const trendChartData = selectedTrendType ? trendByType[selectedTrendType] : []

  async function handleCreate() {
    if (!apiKey || !checkOutcome(createErrors, draft)) return
    try {
      setCreating(true)
      await createOutcome(apiKey, {
        outcome_type: draft.outcome_type.trim(),
        success: draft.success,
        run_id: draft.run_id.trim() || null,
        session_id: draft.session_id.trim() || null,
        end_user_id: draft.end_user_id.trim() || null,
        value_usd: draft.value_usd.trim() || null,
        labels: parseLabels(draft.labels),
      })
      setDraft(emptyDraft)
      setShowForm(false)
      await Promise.all([loadLedger(), loadAnalytics()])
      toast.success('Outcome recorded')
    } catch (error) {
      createErrors.fail(error, 'Failed to create outcome')
    } finally {
      setCreating(false)
    }
  }

  async function handleUpdate(id: string) {
    if (!apiKey || !checkOutcome(editErrors, editDraft)) return
    try {
      setSavingId(id)
      await updateOutcome(apiKey, id, {
        outcome_type: editDraft.outcome_type.trim(),
        success: editDraft.success,
        run_id: editDraft.run_id.trim() || null,
        session_id: editDraft.session_id.trim() || null,
        end_user_id: editDraft.end_user_id.trim() || null,
        value_usd: editDraft.value_usd.trim() || null,
        labels: parseLabels(editDraft.labels),
      })
      setEditingId(null)
      await Promise.all([loadLedger(), loadAnalytics()])
      toast.success('Outcome updated')
    } catch (error) {
      editErrors.fail(error, 'Failed to update outcome')
    } finally {
      setSavingId(null)
    }
  }

  async function handleDelete(id: string) {
    if (!apiKey) return
    try {
      setDeletingId(id)
      await deleteOutcome(apiKey, id)
      await Promise.all([loadLedger(), loadAnalytics()])
      toast.success('Outcome deleted')
    } catch {
      toast.error('Failed to delete outcome')
    } finally {
      setDeletingId(null)
    }
  }

  const ledgerColumns: DataTableColumn<OutcomeResponse>[] = [
    { key: 'created_at', header: 'Recorded', sortable: true, value: (o) => o.created_at, render: (o) => <span className="whitespace-nowrap text-slate-500"><Time iso={o.created_at} /></span> },
    { key: 'outcome_type', header: 'Outcome', sortable: true, render: (o) => (
      <span className="inline-flex items-center gap-1.5">
        <span className="font-semibold text-slate-800 dark:text-slate-200">{o.outcome_type}</span>
        {o.source === 'inferred' && (
          <span data-testid="outcome-inferred" title={`Inferred from the run: ${String(o.labels?.inferred_from ?? '')}`} className="rounded-full bg-violet-100 px-1.5 py-0.5 text-[9px] font-semibold text-violet-700 dark:bg-violet-900/30 dark:text-violet-300">
            inferred · {String(o.labels?.inferred_from ?? '').replace(/_/g, ' ')}
          </span>
        )}
      </span>
    ) },
    { key: 'success', header: 'Result', sortable: true, value: (o) => (o.success ? 'success' : 'failed'), render: (o) => <span className={`rounded-full px-1.5 py-0.5 text-[10px] font-medium ${outcomePill(o.success)}`}>{o.success ? 'OK' : 'Fail'}</span> },
    { key: 'value_usd', header: 'Value', sortable: true, value: (o) => o.value_usd ?? '', render: (o) => (o.value_usd ? money(o.value_usd, 2) : '—') },
    { key: 'end_user_id', header: 'End user', sortable: true, value: (o) => o.end_user_id ?? '', render: (o) => (o.end_user_id ? <span className="font-mono">{o.end_user_id}</span> : '—') },
    { key: 'run_id', header: 'Run', value: (o) => o.run_id ?? '', render: (o) => (o.run_id ? <Link href={`/runs/${o.run_id}`} className="font-mono text-blue-600 hover:underline dark:text-blue-400">{o.run_id.slice(0, 8)}</Link> : '—') },
    { key: 'session_id', header: 'Session', defaultHidden: true, value: (o) => o.session_id ?? '' },
    ...(canWrite
      ? [{
          key: 'actions', header: '', value: () => '',
          render: (o: OutcomeResponse) => (
            <div className="flex items-center justify-end gap-1">
              <button aria-label={`Edit outcome ${o.outcome_type} from ${formatDate(o.created_at)}`}
                onClick={() => { setEditingId(o.id); setEditDraft(draftFromOutcome(o)) }}
                className="rounded p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-600 dark:hover:bg-slate-800"
              >
                <Pencil aria-hidden="true" className="h-3 w-3" />
              </button>
              <button aria-label={`Delete outcome ${o.outcome_type} from ${formatDate(o.created_at)}`}
                disabled={deletingId === o.id}
                onClick={() => handleDelete(o.id)}
                className="rounded p-1 text-red-400 hover:bg-red-50 hover:text-red-600 dark:hover:bg-red-950/30 disabled:opacity-50"
              >
                <Trash2 aria-hidden="true" className="h-3 w-3" />
              </button>
            </div>
          ),
        } satisfies DataTableColumn<OutcomeResponse>]
      : []),
  ]

  return (
    <div className="space-y-3">
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight text-slate-950 dark:text-white">Outcomes & ROI</h1>
          <p className="mt-0.5 text-sm text-slate-500 dark:text-slate-400">Business outcomes, ROI attribution, and workflow cost analysis.</p>
        </div>
        <div className="flex items-center gap-2">
          <div className="flex overflow-hidden rounded-lg border border-slate-200 bg-white text-xs shadow-sm dark:border-slate-700 dark:bg-slate-900">
            {WINDOWS.map(w => (
              <button
                key={w}
                onClick={() => setWindowDays(w)}
                className={`px-2.5 py-1 transition-colors ${windowDays === w ? 'bg-blue-600 font-medium text-white' : 'text-slate-500 hover:bg-slate-50 dark:hover:bg-slate-800'}`}
              >
                {w}d
              </button>
            ))}
          </div>
          {canWrite && (
            <button
              onClick={() => setShowForm(!showForm)}
              className="inline-flex items-center gap-1 rounded-lg bg-blue-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-blue-700"
            >
              <Plus className="h-3 w-3" />
              Record
            </button>
          )}
        </div>
      </div>

      {/* Collapsible create form */}
      {showForm && canWrite && (
        <OutcomeForm
          title="Record Outcome"
          submitLabel="Create"
          draft={draft}
          setDraft={setDraft}
          onSubmit={handleCreate}
          onCancel={() => setShowForm(false)}
          busy={creating}
          idPrefix="outcome-new"
          errors={createErrors}
        />
      )}

      {/* Analytics */}
      {loading ? (
        <div className="grid grid-cols-2 gap-2 lg:grid-cols-4">
          {[0, 1, 2, 3].map(i => <div key={i} className="h-16 animate-pulse rounded-xl bg-slate-100 dark:bg-slate-800" />)}
        </div>
      ) : (
        <>
          {/* Summary cards */}
          {summary && summary.items.length > 0 && (
            <div className="grid grid-cols-2 gap-2 xl:grid-cols-4">
              {summary.items.map(item => (
                <div key={item.outcome_type} className="rounded-xl border border-slate-200 bg-white/90 p-3 shadow-sm dark:border-slate-700 dark:bg-slate-900">
                  <div className="flex items-center justify-between gap-2">
                    <span className="truncate text-xs font-semibold text-slate-800 dark:text-slate-200">{item.outcome_type}</span>
                    <span className={`rounded-full px-1.5 py-0.5 text-[10px] font-medium ${
                      parseFloat(item.success_rate) >= 0.8
                        ? 'bg-green-100 text-green-700 dark:bg-green-900/30 dark:text-green-400'
                        : parseFloat(item.success_rate) >= 0.5
                          ? 'bg-yellow-100 text-yellow-700 dark:bg-yellow-900/30 dark:text-yellow-400'
                          : 'bg-red-100 text-red-700 dark:bg-red-900/30 dark:text-red-400'
                    }`}>
                      {(parseFloat(item.success_rate) * 100).toFixed(0)}%
                    </span>
                  </div>
                  <div className="mt-1.5 flex flex-wrap items-baseline gap-x-3 gap-y-1">
                    <div>
                      <span className="text-lg font-bold text-slate-950 dark:text-white">{item.count}</span>
                      <span className="ml-1 text-[10px] text-slate-400">outcomes</span>
                    </div>
                    <div>
                      <span className="text-sm font-semibold text-slate-700 dark:text-slate-300">{money(item.cost_per_success_usd, 4)}</span>
                      <span className="ml-0.5 text-[10px] text-slate-400">/success</span>
                    </div>
                  </div>
                  {item.roi !== null && (
                    <p className={`mt-1 text-[11px] font-semibold ${parseFloat(item.roi) >= 0 ? 'text-green-600 dark:text-green-400' : 'text-red-600 dark:text-red-400'}`}>
                      ROI: {parseFloat(item.roi).toFixed(1)}%
                    </p>
                  )}
                </div>
              ))}
            </div>
          )}

          {summary && summary.items.length === 0 && (
            <div className="rounded-xl border border-dashed border-slate-300 bg-slate-50/50 p-6 text-center text-xs text-slate-500 dark:border-slate-700 dark:bg-slate-900/40">
              No outcomes in the last {windowDays} days. Use <code className="rounded bg-slate-100 px-1 text-slate-800 dark:bg-slate-800 dark:text-slate-100">rl.outcome()</code> or the form above.
            </div>
          )}

          {/* Trend chart + context side by side */}
          <div className="grid gap-3 xl:grid-cols-2">
            {trendChartData.length > 0 && (
              <div className="rounded-xl border border-slate-200 bg-white/90 p-3 shadow-sm dark:border-slate-700 dark:bg-slate-900">
                <p className="mb-2 text-xs font-semibold text-slate-700 dark:text-slate-300">Success Rate Trend — {selectedTrendType}</p>
                <ChartFrame
                  label={`Success rate trend for ${selectedTrendType}`}
                  summary={describeSeries(`Daily success rate for ${selectedTrendType}`, trendChartData.map((p) => ({ x: p.day, y: p.success_rate })), fmtPct, { total: false })}
                  columns={[
                    { key: 'day', header: 'Day', value: (r: (typeof trendChartData)[number]) => r.day },
                    { key: 'success_rate', header: 'Success rate', numeric: true, value: (r: (typeof trendChartData)[number]) => fmtPct(r.success_rate) },
                    { key: 'cost_per_success', header: 'Cost per success', numeric: true, value: (r: (typeof trendChartData)[number]) => (r.cost_per_success != null ? money(String(r.cost_per_success), 4) : '—') },
                  ]}
                  rows={trendChartData}
                >
                <ResponsiveContainer width="100%" height={180}>
                  <LineChart data={trendChartData}>
                    <CartesianGrid strokeDasharray="3 3" className="stroke-gray-200 dark:stroke-gray-700" />
                    <XAxis dataKey="day" tick={{ fontSize: 10 }} minTickGap={24} interval="preserveStartEnd" />
                    <YAxis tickFormatter={v => `${v.toFixed(0)}%`} domain={[0, 100]} tick={{ fontSize: 10 }} />
                    <Tooltip formatter={(value) => { const n = valueToNumber(value); return n !== null ? `${num(n).toFixed(1)}%` : '' }} />
                    <Line type="monotone" dataKey="success_rate" stroke={PALETTE.indigo500} strokeWidth={2} dot={false} />
                  </LineChart>
                </ResponsiveContainer>
                </ChartFrame>
              </div>
            )}

            <div className="space-y-2">

            </div>
          </div>

          {/* Workflow ROI table */}
          {workflows && workflows.items.length > 0 && (
            <div className="overflow-hidden rounded-xl border border-slate-200 bg-white/90 shadow-sm dark:border-slate-700 dark:bg-slate-900">
              <div className="border-b border-slate-100 px-3 py-2 dark:border-slate-800">
                <p className="text-xs font-semibold text-slate-700 dark:text-slate-300">Workflow ROI by Feature Tag</p>
              </div>
              <div className="p-2">
                <DataTable
                  label="Outcomes by feature tag"
                  columns={ROI_COLUMNS}
                  rows={workflows.items}
                  rowKey={(r) => `${r.feature_tag}|${r.outcome_type}`}
                  urlPrefix="roi_"
                  pageSize={10}
                  searchPlaceholder="Search feature tag or outcome…"
                  csvFileName="workflow-roi.csv"
                />
              </div>
            </div>
          )}

          {/* Quality correlation table */}
          {quality && quality.length > 0 && (
            <div className="overflow-hidden rounded-xl border border-slate-200 bg-white/90 shadow-sm dark:border-slate-700 dark:bg-slate-900">
              <div className="border-b border-slate-100 px-3 py-2 dark:border-slate-800">
                <p className="text-xs font-semibold text-slate-700 dark:text-slate-300">Quality Score vs Success Rate</p>
              </div>
              <div className="p-2">
                <DataTable
                  label="Outcome types"
                  columns={QUALITY_COLUMNS}
                  rows={quality}
                  rowKey={(r) => r.outcome_type}
                  urlPrefix="qual_"
                  pageSize={10}
                  searchPlaceholder="Search outcome type…"
                  csvFileName="quality-vs-success.csv"
                />
              </div>
            </div>
          )}
        </>
      )}

      {/* Outcome Ledger */}
      <div className="rounded-xl border border-slate-200 bg-white/90 p-3 shadow-sm dark:border-slate-700 dark:bg-slate-900">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <p className="text-xs font-semibold text-slate-700 dark:text-slate-300">Outcome Ledger</p>
          <div className="flex min-w-0 flex-wrap items-center gap-2">
            <input aria-label="Filter type"
              value={typeDraft}
              onChange={(e) => setTypeDraft(e.target.value)}
              placeholder="Filter type"
              className="w-32 min-w-0 rounded-md border border-slate-200 bg-white px-2 py-1 text-xs text-slate-800 dark:border-slate-600 dark:bg-slate-800 dark:text-white"
            />
            <select aria-label="Filter success"
              value={filterSuccess}
              onChange={(e) => setUrl({ success: e.target.value === 'all' ? null : e.target.value })}
              className="rounded-md border border-slate-200 bg-white px-2 py-1 text-xs text-slate-800 dark:border-slate-600 dark:bg-slate-800 dark:text-white"
            >
              <option value="all">All</option>
              <option value="true">Success</option>
              <option value="false">Failed</option>
            </select>
            <select aria-label="Filter source"
              value={filterSource}
              onChange={(e) => setUrl({ source: e.target.value || null })}
              className="rounded-md border border-slate-200 bg-white px-2 py-1 text-xs text-slate-800 dark:border-slate-600 dark:bg-slate-800 dark:text-white"
            >
              <option value="">Sent and inferred</option>
              <option value="explicit">Sent</option>
              <option value="inferred">Inferred</option>
            </select>
          </div>
        </div>

        <div className="mt-2 space-y-1.5">
          {editingId && (
            <OutcomeForm
              title="Edit Outcome"
              submitLabel="Save"
              draft={editDraft}
              setDraft={setEditDraft}
              onSubmit={() => handleUpdate(editingId)}
              onCancel={() => setEditingId(null)}
              busy={savingId === editingId}
              idPrefix="outcome-edit"
              errors={editErrors}
            />
          )}

          <DataTable
            key={`${filterOutcomeType}|${filterSuccess}|${filterSource}|${ledgerVersion}`}
            label="Outcome ledger"
            columns={ledgerColumns}
            rowKey={(o) => o.id}
            fetchPage={fetchLedger}
            urlPrefix="led_"
            pageSize={25}
            searchPlaceholder="Search type, end user or session…"
            csvFileName="outcomes.csv"
            emptyTitle={filterOutcomeType || filterSuccess !== 'all' ? 'No outcomes match these filters' : undefined}
            empty={filterOutcomeType || filterSuccess !== 'all' ? undefined : <EntityEmptyState kind="outcomes" compact />}
          />
        </div>
      </div>
    </div>
  )
}
