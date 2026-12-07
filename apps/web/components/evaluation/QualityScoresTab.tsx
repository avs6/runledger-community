'use client'

import { useCallback, useEffect, useState } from 'react'
import Link from 'next/link'
import { submitScore, getScoreSummary } from '@/lib/api'
import { getScoresPage } from '@/lib/api/lists'
import type { ScoreEvent, ScoreSummaryItem } from '@/types/api'
import { toast } from 'sonner'
import { useFormErrors } from '@/lib/form-errors'
import { FieldError } from '@/components/ui/field-error'
import { DataTable, type DataTableColumn, type DataTableQuery } from '@/components/ui/data-table'
import { EntityEmptyState } from '@/components/ui/empty-state'
import { Time } from '@/components/ui/time'

/** Recent scores on the shared DataTable (review W3.5 #30): server paging, sort and search. */
const SCORE_COLUMNS: DataTableColumn<ScoreEvent>[] = [
  { key: 'created_at', header: 'Time', sortable: true, value: (s) => s.created_at, render: (s) => <span className="whitespace-nowrap text-xs text-slate-500"><Time iso={s.created_at} /></span> },
  { key: 'name', header: 'Name', sortable: true, render: (s) => <span className="font-medium text-slate-800 dark:text-slate-200">{s.name}</span> },
  { key: 'value', header: 'Value', sortable: true, value: (s) => Number(s.value), render: (s) => Number(s.value).toFixed(2) },
  { key: 'label', header: 'Label', sortable: true, value: (s) => s.label ?? '', render: (s) => s.label ?? '—' },
  {
    key: 'source', header: 'Source', sortable: true,
    render: (s) => <span className="rounded-full bg-slate-100 px-2 py-0.5 text-xs font-medium text-slate-600 dark:bg-slate-800 dark:text-slate-300">{s.source}</span>,
  },
  {
    key: 'run_id', header: 'Run', value: (s) => s.run_id ?? '',
    render: (s) => (s.run_id ? <Link href={`/runs/${s.run_id}`} className="font-mono text-xs text-blue-600 hover:underline dark:text-blue-400">{s.run_id.slice(0, 8)}</Link> : '—'),
  },
]

function SkeletonRows({ cols, rows = 3 }: { cols: number; rows?: number }) {
  return (
    <>
      {Array.from({ length: rows }).map((_, i) => (
        <tr key={i}>
          {Array.from({ length: cols }).map((_, j) => (
            <td key={j} className="px-4 py-3">
              <div className="h-4 animate-pulse rounded bg-slate-200 dark:bg-slate-700" />
            </td>
          ))}
        </tr>
      ))}
    </>
  )
}

function ChangeBadge({ changePct }: { changePct: string | null }) {
  if (changePct === null) return <span className="text-slate-400 text-xs">-</span>
  const val = parseFloat(changePct)
  const positive = val >= 0
  return (
    <span
      className={`inline-flex items-center rounded px-1.5 py-0.5 text-xs font-medium ${
        positive
          ? 'bg-green-100 text-green-700 dark:bg-green-900 dark:text-green-300'
          : 'bg-red-100 text-red-700 dark:bg-red-900 dark:text-red-300'
      }`}
    >
      {positive ? '↑' : '↓'} {Math.abs(val).toFixed(1)}%
    </span>
  )
}

const inputCls =
  'w-full rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-800 text-slate-900 dark:text-slate-100 px-3 py-2 text-sm placeholder:text-slate-400 dark:placeholder:text-slate-500 focus:outline-none focus:ring-2 focus:ring-violet-500'

const labelCls = 'block text-xs font-medium text-slate-600 dark:text-slate-400 mb-1'

export default function QualityScoresTab({ apiKey }: { apiKey: string }) {
  const [summary, setSummary] = useState<ScoreSummaryItem[]>([])
  const [scoresVersion, setScoresVersion] = useState(0)
  const [summaryLoading, setSummaryLoading] = useState(true)
  const [submitting, setSubmitting] = useState(false)

  const [runId, setRunId] = useState('')
  const [scoreName, setScoreName] = useState('')
  const [scoreValue, setScoreValue] = useState('')
  const scoreErrors = useFormErrors({ run_id: 'qualityscorestab-run-id', name: 'qualityscorestab-score-name', value: 'qualityscorestab-value-0-100', confidence: 'qualityscorestab-confidence' })
  const [label, setLabel] = useState('')
  const [source, setSource] = useState('human')
  const [confidence, setConfidence] = useState('')

  const load = useCallback(async () => {
    if (!apiKey) return
    setSummaryLoading(true)
    setScoresVersion((v) => v + 1)
    try {
      const summaryRes = await getScoreSummary(apiKey)
      setSummary(summaryRes.items)
    } catch (err) {
      console.error(err)
      toast.error('Failed to load quality scores')
    } finally {
      setSummaryLoading(false)
    }
  }, [apiKey])

  const fetchScores = useCallback(
    (q: DataTableQuery) => (apiKey ? getScoresPage(apiKey, {}, q) : Promise.resolve({ items: [], total: 0 })),
    [apiKey],
  )

  useEffect(() => { void load() }, [load])

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault()
    if (!apiKey) return
    const val = parseFloat(scoreValue)
    const conf = confidence.trim() === '' ? null : Number(confidence)
    if (!scoreErrors.check({
      name: !scoreName.trim() && 'Enter a score name, like relevance',
      value: (Number.isNaN(val) || val < 0 || val > 100) && 'Enter a value between 0 and 100',
      confidence: conf !== null && !(conf >= 0 && conf <= 1) && 'Enter a confidence between 0 and 1',
    })) return

    setSubmitting(true)
    try {
      await submitScore(apiKey, {
        name: scoreName,
        value: val,
        run_id: runId.trim() || null,
        label: label || null,
        source,
        confidence: confidence ? parseFloat(confidence) : null,
      })
      toast.success('Score submitted')
      setRunId('')
      setScoreName('')
      setScoreValue('')
      setLabel('')
      setConfidence('')
      await load()
    } catch (err) {
      console.error(err)
      scoreErrors.fail(err, 'Failed to submit score')
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <div className="space-y-6">
      <div className="grid gap-6 xl:grid-cols-[0.95fr_1.05fr]">
        <div className="rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 p-5">
          <div className="mb-4">
            <h2 className="text-sm font-semibold text-slate-800 dark:text-slate-100">Submit quality score</h2>
            <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">
              Attach human, heuristic, or LLM-judge signals to runs so the evaluation suite can track quality over time.
            </p>
          </div>
          <form onSubmit={handleSubmit} noValidate className="space-y-4">
            <div>
              <label htmlFor="qualityscorestab-run-id" className={labelCls}>Run ID</label>
              <input autoComplete="off" {...scoreErrors.field('run_id')} id="qualityscorestab-run-id" value={runId} onChange={(e) => setRunId(e.target.value)} placeholder="Optional run UUID" className={inputCls} />
              <FieldError form={scoreErrors} name="run_id" />
            </div>
            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
              <div>
                <label htmlFor="qualityscorestab-score-name" className={labelCls}>Score name *</label>
                <input autoComplete="off" {...scoreErrors.field('name')} id="qualityscorestab-score-name" value={scoreName} onChange={(e) => setScoreName(e.target.value)} required placeholder="relevance, accuracy, helpfulness" className={inputCls} />
                <FieldError form={scoreErrors} name="name" />
              </div>
              <div>
                <label htmlFor="qualityscorestab-value-0-100" className={labelCls}>Value (0-100) *</label>
                <input {...scoreErrors.field('value')} id="qualityscorestab-value-0-100" value={scoreValue} onChange={(e) => setScoreValue(e.target.value)} type="number" min={0} max={100} step="0.01" required placeholder="92.5" className={inputCls} />
                <FieldError form={scoreErrors} name="value" />
              </div>
            </div>
            <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
              <div>
                <label htmlFor="qualityscorestab-label" className={labelCls}>Label</label>
                <select id="qualityscorestab-label" value={label} onChange={(e) => setLabel(e.target.value)} className={inputCls}>
                  <option value="">-</option>
                  <option value="good">good</option>
                  <option value="neutral">neutral</option>
                  <option value="bad">bad</option>
                  <option value="pass">pass</option>
                  <option value="fail">fail</option>
                </select>
              </div>
              <div>
                <label htmlFor="qualityscorestab-source" className={labelCls}>Source</label>
                <select id="qualityscorestab-source" value={source} onChange={(e) => setSource(e.target.value)} className={inputCls}>
                  <option value="human">human</option>
                  <option value="llm">llm</option>
                  <option value="rule">rule</option>
                  <option value="telemetry">telemetry</option>
                </select>
              </div>
              <div>
                <label htmlFor="qualityscorestab-confidence" className={labelCls}>Confidence</label>
                <input {...scoreErrors.field('confidence')} id="qualityscorestab-confidence" value={confidence} onChange={(e) => setConfidence(e.target.value)} type="number" min={0} max={1} step="0.01" placeholder="Optional 0-1" className={inputCls} />
                <FieldError form={scoreErrors} name="confidence" />
              </div>
            </div>
            <button
              type="submit"
              disabled={submitting}
              className="rounded-lg bg-violet-600 px-4 py-2 text-sm font-medium text-white hover:bg-violet-700 disabled:opacity-50"
            >
              {submitting ? 'Submitting...' : 'Submit score'}
            </button>
          </form>
        </div>

        <div className="rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 p-5">
          <div className="mb-4">
            <h2 className="text-sm font-semibold text-slate-800 dark:text-slate-100">Score summary</h2>
            <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">
              Average score values and recent movement across your workspace.
            </p>
          </div>
          <div className="overflow-hidden rounded-xl border border-slate-200 dark:border-slate-700">
            <table className="w-full text-sm">
              <thead>
                <tr className="border-b border-slate-100 dark:border-slate-800 bg-slate-50 dark:bg-slate-800/60">
                  <th className="px-4 py-3 text-left text-xs font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400">Metric</th>
                  <th className="px-4 py-3 text-left text-xs font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400">Average</th>
                  <th className="px-4 py-3 text-left text-xs font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400">Trend</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
                {summaryLoading ? <SkeletonRows cols={3} /> : summary.length === 0 ? (
                  <tr>
                    <td colSpan={3} className="px-4 py-10 text-center text-sm text-slate-500 dark:text-slate-400">
                      No score summary yet.
                    </td>
                  </tr>
                ) : summary.map((item) => (
                  <tr key={item.name}>
                    <td className="px-4 py-3 font-medium text-slate-800 dark:text-slate-200">{item.name}</td>
                    <td className="px-4 py-3 text-slate-700 dark:text-slate-300">{Number(item.avg_value).toFixed(2)}</td>
                    <td className="px-4 py-3"><ChangeBadge changePct={item.change_pct} /></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      </div>

      <div className="rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 p-5">
        <div className="mb-4">
          <h2 className="text-sm font-semibold text-slate-800 dark:text-slate-100">Recent scores</h2>
          <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">
            Latest score events from human review, rules, and evaluation jobs.
          </p>
        </div>
        <DataTable
          key={scoresVersion}
          label="Recent scores"
          columns={SCORE_COLUMNS}
          rowKey={(sc) => sc.id}
          fetchPage={fetchScores}
          urlPrefix="score_"
          pageSize={25}
          searchPlaceholder="Search name, label, source or end user…"
          csvFileName="quality-scores.csv"
          empty={<EntityEmptyState kind="scores" compact />}
        />
      </div>
    </div>
  )
}
