'use client'

import { useEffect, useState, useCallback } from 'react'
import { useSession } from 'next-auth/react'
import { useRouter, useSearchParams } from 'next/navigation'
import Link from 'next/link'
import { toast } from 'sonner'
import {
  FlaskConical, Database, BookText, Plus, Trash2, Play, CheckCircle, Loader2, Star, Sparkles, Pencil,
} from 'lucide-react'
import { useRole } from '@/components/rbac/useRole'
import { useConfirm } from '@/components/ui/confirm-dialog'
import { listEvalDatasets, listEvalExperiments, listPrompts, createPrompt, deletePrompt, listEvaluators, createEvaluator, deleteEvaluator, runEvaluator, getCostQuality, getBestValueModels } from '@/lib/api'
import type { EvalDataset, EvalExperiment, PromptResponse, EvaluatorResponse, CostQualityPoint, BestValueModel } from '@/types/api'
import QualityScoresTab from '@/components/evaluation/QualityScoresTab'
import { EvaluatorEditDialog } from './_components/EvaluatorEditDialog'
import ExperimentsView from './_components/ExperimentsView'
import DatasetsView from './_components/DatasetsView'
import { useFormErrors } from '@/lib/form-errors'
import { FieldError } from '@/components/ui/field-error'

type Tab = 'scores' | 'experiments' | 'datasets' | 'prompts' | 'evaluators'

function SkeletonRows({ cols, rows = 3 }: { cols: number; rows?: number }) {
  return (
    <>
      {Array.from({ length: rows }).map((_, i) => (
        <tr key={i}>
          {Array.from({ length: cols }).map((_, j) => (
            <td key={j} className="px-3 py-1.5">
              <div className="h-3 animate-pulse rounded bg-slate-200 dark:bg-slate-700" />
            </td>
          ))}
        </tr>
      ))}
    </>
  )
}

const inputCls =
  'w-full rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-800 text-slate-900 dark:text-slate-100 px-2.5 py-1.5 text-xs placeholder:text-slate-400 dark:placeholder:text-slate-500 focus:outline-none focus:ring-2 focus:ring-violet-500'

const labelCls = 'block text-[10px] font-medium text-slate-500 dark:text-slate-400 mb-0.5'

const PAGE_SIZE = 20

function Pagination({ page, totalPages, total, onPageChange }: { page: number; totalPages: number; total: number; onPageChange: (p: number) => void }) {
  if (totalPages <= 1) return null
  const from = page * PAGE_SIZE + 1
  const to = Math.min((page + 1) * PAGE_SIZE, total)
  return (
    <div className="flex items-center justify-between border-t border-slate-100 dark:border-slate-800 pt-2 mt-2">
      <span className="text-[10px] text-slate-400">{from}–{to} of {total}</span>
      <div className="flex gap-1">
        <button onClick={() => onPageChange(page - 1)} disabled={page === 0} className="rounded px-2 py-0.5 text-[10px] font-medium text-slate-500 hover:bg-slate-100 dark:hover:bg-slate-800 disabled:opacity-30">Prev</button>
        <button onClick={() => onPageChange(page + 1)} disabled={page >= totalPages - 1} className="rounded px-2 py-0.5 text-[10px] font-medium text-slate-500 hover:bg-slate-100 dark:hover:bg-slate-800 disabled:opacity-30">Next</button>
      </div>
    </div>
  )
}

// ── Prompts tab ───────────────────────────────────────────────────────────────

function PromptsTab({
  prompts, loading, onRefresh, canWrite,
}: {
  prompts: PromptResponse[]
  loading: boolean
  onRefresh: () => void
  canWrite: boolean
}) {
  const router = useRouter()
  const { data: session } = useSession()
  const apiKey = (session as { apiKey?: string } | null)?.apiKey ?? ''
  const { confirm: confirmDialog, dialog: confirmEl } = useConfirm()
  const [name, setName] = useState('')
  const promptForm = useFormErrors({ name: 'evaluation-name' })
  const [description, setDescription] = useState('')
  const [defaultEnv, setDefaultEnv] = useState('dev')
  const [creating, setCreating] = useState(false)
  const [showForm, setShowForm] = useState(false)
  const [page, setPage] = useState(0)

  const totalPages = Math.ceil(prompts.length / PAGE_SIZE)
  const paged = prompts.slice(page * PAGE_SIZE, (page + 1) * PAGE_SIZE)

  async function handleCreate(e: React.FormEvent) {
    e.preventDefault()
    if (!promptForm.check({ name: !name.trim() && 'Enter a prompt name' })) return
    setCreating(true)
    try {
      await createPrompt(apiKey, { name: name.trim(), description: description.trim() || null, default_environment: defaultEnv })
      toast.success(`Prompt "${name}" created`)
      setName(''); setDescription(''); setDefaultEnv('dev'); setShowForm(false)
      onRefresh()
    } catch (err: unknown) {
      const msg = err instanceof Error ? err.message : String(err)
      if (msg.includes('409')) promptForm.check({ name: 'A prompt with that name already exists' })
      else promptForm.fail(err, 'Could not create the prompt')
    } finally { setCreating(false) }
  }

  async function handleDelete(promptName: string) {
    if (!(await confirmDialog({ title: `Delete prompt "${promptName}"?`, description: 'All its versions are deleted. This cannot be undone.', confirmLabel: 'Delete', destructive: true }))) return
    try {
      await deletePrompt(apiKey, promptName)
      toast.success('Prompt deleted')
      onRefresh()
    } catch { toast.error('Failed to delete prompt') }
  }

  return (
    <div className="space-y-3">
      {confirmEl}
      <div className="flex items-center justify-between">
        <p className="text-xs text-slate-500 dark:text-slate-400">Version-controlled prompt templates with variable substitution.</p>
        {canWrite && (
          <button onClick={() => setShowForm(!showForm)} className="flex items-center gap-1 rounded-lg bg-violet-600 px-2.5 py-1.5 text-xs font-medium text-white hover:bg-violet-700">
            <Plus className="h-3.5 w-3.5" /> New Prompt
          </button>
        )}
      </div>

      {showForm && canWrite && (
        <div className="rounded-xl border border-violet-300 dark:border-violet-800/40 bg-violet-50 dark:bg-violet-950/20 p-4">
          <form onSubmit={handleCreate} noValidate className="grid grid-cols-3 gap-3">
            <div><label htmlFor="evaluation-name" className={labelCls}>Name *</label><input autoComplete="off" {...promptForm.field('name')} id="evaluation-name" value={name} onChange={(e) => setName(e.target.value)} required placeholder="support-agent" className={inputCls} /><FieldError form={promptForm} name="name" /></div>
            <div><label htmlFor="evaluation-description" className={labelCls}>Description</label><input id="evaluation-description" value={description} onChange={(e) => setDescription(e.target.value)} placeholder="Optional" className={inputCls} /></div>
            <div>
              <label htmlFor="evaluation-default-env" className={labelCls}>Default Env</label>
              <select id="evaluation-default-env" value={defaultEnv} onChange={(e) => setDefaultEnv(e.target.value)} className={inputCls}>
                <option value="production">production</option><option value="staging">staging</option><option value="dev">dev</option>
              </select>
            </div>
            <div className="col-span-3 flex gap-2">
              <button type="submit" disabled={creating} className="rounded-lg bg-violet-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-violet-700 disabled:opacity-50">{creating ? 'Creating…' : 'Create'}</button>
              <button type="button" onClick={() => setShowForm(false)} className="rounded-lg border border-slate-200 dark:border-slate-700 px-3 py-1.5 text-xs text-slate-600 dark:text-slate-300 hover:bg-slate-50 dark:hover:bg-slate-700">Cancel</button>
            </div>
          </form>
        </div>
      )}

      <div role="region" aria-label="Prompts (scrollable)" tabIndex={0} className="overflow-x-auto rounded-xl border border-slate-200 dark:border-slate-700 bg-white/80 dark:bg-slate-900/80">
        <table aria-label="Prompts" className="w-full text-xs">
          <thead>
            <tr className="border-b border-slate-100 dark:border-slate-800 bg-slate-50/80 dark:bg-slate-800/60">
              <th className="px-3 py-1.5 text-left text-[10px] font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400">Name</th>
              <th className="px-3 py-1.5 text-left text-[10px] font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400">Description</th>
              <th className="px-3 py-1.5 text-left text-[10px] font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400">Env</th>
              <th className="px-3 py-1.5 text-left text-[10px] font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400">Created</th>
              <th className="px-3 py-1.5" />
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
            {loading ? <SkeletonRows cols={5} /> :
             paged.length === 0 ? (
              <tr><td colSpan={5} className="px-3 py-8 text-center text-xs text-slate-400">No prompts yet.</td></tr>
            ) : paged.map((p) => (
              <tr key={p.id} className="hover:bg-slate-50/60 dark:hover:bg-slate-800/40 cursor-pointer"
                onClick={() => router.push(`/prompts/${encodeURIComponent(p.name)}`)}>
                <td className="px-3 py-1.5 font-mono font-medium text-violet-700 dark:text-violet-400">{p.name}</td>
                <td className="px-3 py-1.5 max-w-xs truncate text-slate-500 dark:text-slate-400">{p.description ?? '—'}</td>
                <td className="px-3 py-1.5"><span className="rounded-full bg-slate-100 dark:bg-slate-800 px-1.5 py-0.5 text-[10px] text-slate-600 dark:text-slate-300">{p.default_environment}</span></td>
                <td className="px-3 py-1.5 text-slate-500 dark:text-slate-400">{new Date(p.created_at).toLocaleDateString()}</td>
                {canWrite && (
                  <td className="px-3 py-1.5 text-right">
                    <button aria-label={`Delete prompt ${p.name}`} onClick={(e) => { e.stopPropagation(); handleDelete(p.name) }} className="rounded p-0.5 text-slate-400 hover:text-red-500"><Trash2 aria-hidden="true" className="h-3.5 w-3.5" /></button>
                  </td>
                )}
              </tr>
            ))}
          </tbody>
        </table>
        <Pagination page={page} totalPages={totalPages} total={prompts.length} onPageChange={setPage} />
      </div>
    </div>
  )
}

// ── Evaluators tab ────────────────────────────────────────────────────────────

function EvaluatorsTab({
  evaluators, costQuality, bestValue, loading,
  onCreate, onDelete, onRun, onEdited, canWrite,
}: {
  onEdited: () => void
  evaluators: EvaluatorResponse[]
  costQuality: CostQualityPoint[]
  bestValue: BestValueModel[]
  loading: boolean
  onCreate: (data: { name: string; description: string; type: string; config: Record<string, unknown> }) => Promise<void>
  onDelete: (id: string) => Promise<void>
  onRun: (id: string) => Promise<void>
  canWrite: boolean
}) {
  const [showForm, setShowForm] = useState(false)
  const [creating, setCreating] = useState(false)
  const [running, setRunning] = useState<string | null>(null)
  const [name, setName] = useState('')
  const evForm = useFormErrors({ name: 'evaluation-name-2', config: 'evaluation-config-json' })
  const [description, setDescription] = useState('')
  const [type, setType] = useState<'rule' | 'llm_judge'>('rule')
  const [configText, setConfigText] = useState('{\n  "rules": []\n}')
  const [editing, setEditing] = useState<EvaluatorResponse | null>(null)
  const { data: evSession } = useSession()
  const evApiKey = (evSession as { apiKey?: string } | null)?.apiKey ?? ''
  const { confirm: confirmEv, dialog: confirmEvEl } = useConfirm()

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault()
    let config: Record<string, unknown> = {}
    let jsonError = ''
    try { config = JSON.parse(configText) } catch { jsonError = 'Config must be valid JSON' }
    if (!evForm.check({ name: !name.trim() && 'Enter an evaluator name', config: jsonError })) return
    setCreating(true)
    try {
      await onCreate({ name, description, type, config })
      setName(''); setDescription(''); setConfigText('{\n  "rules": []\n}'); setShowForm(false)
    } finally { setCreating(false) }
  }

  return (
    <div className="space-y-3">
      {confirmEvEl}
      {editing && (
        <EvaluatorEditDialog apiKey={evApiKey} evaluator={editing} onClose={() => setEditing(null)}
          onSaved={() => { setEditing(null); onEdited() }} />
      )}
      <div className="flex items-center justify-between">
        <p className="text-xs text-slate-500 dark:text-slate-400">Rule-based and LLM-judge evaluator pipelines.</p>
        {canWrite && (
          <button onClick={() => setShowForm(!showForm)} className="flex items-center gap-1 rounded-lg bg-violet-600 px-2.5 py-1.5 text-xs font-medium text-white hover:bg-violet-700">
            {showForm ? 'Cancel' : <><Plus className="h-3.5 w-3.5" /> New Evaluator</>}
          </button>
        )}
      </div>

      {showForm && canWrite && (
        <div className="rounded-xl border border-violet-300 dark:border-violet-800/40 bg-violet-50 dark:bg-violet-950/20 p-4">
          <form onSubmit={handleSubmit} noValidate className="space-y-3">
            <div className="grid grid-cols-2 gap-3">
              <div><label htmlFor="evaluation-name-2" className={labelCls}>Name</label><input autoComplete="off" {...evForm.field('name')} id="evaluation-name-2" value={name} onChange={(e) => setName(e.target.value)} required className={inputCls} placeholder="e.g. Quality Judge" /><FieldError form={evForm} name="name" /></div>
              <div>
                <label htmlFor="evaluation-type" className={labelCls}>Type</label>
                <select id="evaluation-type" value={type} onChange={(e) => { setType(e.target.value as 'rule' | 'llm_judge'); setConfigText(e.target.value === 'llm_judge' ? '{\n  "model": "<gateway route alias>",\n  "criteria": "Rate quality 0-1.",\n  "gateway_api_key": "<RunLedger API key, stored encrypted>"\n}' : '{\n  "rules": []\n}') }} className={inputCls}>
                  <option value="rule">Rule-based</option><option value="llm_judge">LLM Judge</option>
                </select>
              </div>
            </div>
            <div><label htmlFor="evaluation-description-2" className={labelCls}>Description</label><input id="evaluation-description-2" value={description} onChange={(e) => setDescription(e.target.value)} className={inputCls} placeholder="What does this evaluator check?" /></div>
            <div>
              <label htmlFor="evaluation-config-json" className={labelCls}>Config (JSON)</label>
              <textarea {...evForm.field('config')} id="evaluation-config-json" value={configText} onChange={(e) => { setConfigText(e.target.value); evForm.clear('config') }} rows={4} className={`${inputCls} font-mono`} />
              <FieldError form={evForm} name="config" />
              {type === 'llm_judge' && (
                <p className="mt-1 text-[10px] text-slate-500">
                  Judges run through the gateway: <code>model</code> is a route alias, and <code>gateway_api_key</code> is
                  write-only (stored encrypted, never shown again). Provider keys and base URLs are rejected. Creating a judge
                  needs a workspace admin.
                </p>
              )}
            </div>
            <button type="submit" disabled={creating || !name} className="rounded-lg bg-violet-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-violet-700 disabled:opacity-50">{creating ? 'Creating…' : 'Create'}</button>
          </form>
        </div>
      )}

      <div role="region" aria-label="Evaluators (scrollable)" tabIndex={0} className="overflow-x-auto rounded-xl border border-slate-200 dark:border-slate-700 bg-white/80 dark:bg-slate-900/80">
        <table aria-label="Evaluators" className="w-full text-xs">
          <thead>
            <tr className="border-b border-slate-100 dark:border-slate-800 bg-slate-50/80 dark:bg-slate-800/60">
              <th className="px-3 py-1.5 text-left text-[10px] font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400">Name</th>
              <th className="px-3 py-1.5 text-left text-[10px] font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400">Type</th>
              <th className="px-3 py-1.5 text-left text-[10px] font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400">Status</th>
              <th className="px-3 py-1.5 text-right text-[10px] font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400">Runs</th>
              <th className="px-3 py-1.5 text-left text-[10px] font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400">Last Run</th>
              <th className="px-3 py-1.5" />
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
            {loading ? <SkeletonRows cols={6} /> :
             evaluators.length === 0 ? (
              <tr><td colSpan={6} className="px-3 py-8 text-center text-xs text-slate-400">No evaluators yet.</td></tr>
            ) : evaluators.map((ev) => (
              <tr key={ev.id} className="hover:bg-slate-50/60 dark:hover:bg-slate-800/40">
                <td className="px-3 py-1.5 font-medium text-slate-800 dark:text-slate-100">{ev.name}</td>
                <td className="px-3 py-1.5">
                  <span className={`rounded-full px-1.5 py-0.5 text-[10px] font-medium ${ev.type === 'llm_judge' ? 'bg-violet-100 text-violet-700 dark:bg-violet-900/50 dark:text-violet-300' : 'bg-blue-100 text-blue-700 dark:bg-blue-900/50 dark:text-blue-300'}`}>
                    {ev.type === 'llm_judge' ? 'LLM Judge' : 'Rule'}
                  </span>
                </td>
                <td className="px-3 py-1.5">
                  <span className={`rounded-full px-1.5 py-0.5 text-[10px] font-medium ${ev.status === 'active' ? 'bg-emerald-100 text-emerald-700 dark:bg-emerald-900/50 dark:text-emerald-300' : 'bg-slate-100 text-slate-500 dark:bg-slate-800 dark:text-slate-400'}`}>{ev.status}</span>
                </td>
                <td className="px-3 py-1.5 text-right tabular-nums text-slate-600 dark:text-slate-300">{ev.last_run_count.toLocaleString()}</td>
                <td className="px-3 py-1.5 text-slate-500 dark:text-slate-400">{ev.last_run_at ? new Date(ev.last_run_at).toLocaleDateString() : '—'}</td>
                <td className="px-3 py-1.5">
                  <div className="flex items-center justify-end gap-1.5">
                    {canWrite && (
                      <button onClick={async () => { setRunning(ev.id); try { await onRun(ev.id) } finally { setRunning(null) } }} disabled={running === ev.id}
                        className="flex items-center gap-1 rounded px-1.5 py-0.5 text-[10px] font-medium text-violet-600 hover:bg-violet-50 dark:hover:bg-violet-900/30 disabled:opacity-50">
                        {running === ev.id ? <Loader2 className="h-3 w-3 animate-spin" /> : <Play className="h-3 w-3" />}Run
                      </button>
                    )}
                    {canWrite && <button aria-label={`Edit evaluator ${ev.name}`} onClick={() => setEditing(ev)} className="rounded p-0.5 text-slate-400 hover:text-violet-600"><Pencil className="h-3 w-3" /></button>}
                    {canWrite && <button aria-label={`Delete evaluator ${ev.name}`} onClick={async () => { if (await confirmEv({ title: `Delete evaluator "${ev.name}"?`, description: 'Scores it already created are kept.', confirmLabel: 'Delete', destructive: true })) await onDelete(ev.id) }} className="rounded p-0.5 text-slate-400 hover:text-red-500"><Trash2 className="h-3 w-3" /></button>}
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {costQuality.length > 0 && (
        <div className="rounded-xl border border-slate-200 dark:border-slate-700 bg-white/80 dark:bg-slate-900/80 p-4">
          <h3 className="text-xs font-bold text-slate-800 dark:text-slate-100 mb-2">Cost vs Quality by Model</h3>
          <div role="region" aria-label="Cost vs Quality by Model (scrollable)" tabIndex={0} className="overflow-x-auto">
            <table className="w-full text-xs">
              <thead>
                <tr className="border-b border-slate-100 dark:border-slate-800 text-[10px] text-slate-500 dark:text-slate-400">
                  <th className="pb-1.5 text-left font-medium">Model</th>
                  <th className="pb-1.5 text-right font-medium">Avg Cost</th>
                  <th className="pb-1.5 text-right font-medium">Avg Score</th>
                  <th className="pb-1.5 text-right font-medium">Runs</th>
                </tr>
              </thead>
              <tbody>
                {costQuality.map((pt) => (
                  <tr key={pt.model} className="border-b border-slate-50 dark:border-slate-800/50">
                    <td className="py-1.5 font-mono text-slate-700 dark:text-slate-200">{pt.model}</td>
                    <td className="py-1.5 text-right tabular-nums text-slate-600 dark:text-slate-300">${Number(pt.avg_cost_usd).toFixed(6)}</td>
                    <td className="py-1.5 text-right tabular-nums text-slate-600 dark:text-slate-300">{pt.avg_score != null ? Number(pt.avg_score).toFixed(3) : '—'}</td>
                    <td className="py-1.5 text-right tabular-nums text-slate-600 dark:text-slate-300">{pt.run_count}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {bestValue.length > 0 && (
        <div className="rounded-xl border border-slate-200 dark:border-slate-700 bg-white/80 dark:bg-slate-900/80 p-4">
          <h3 className="text-xs font-bold text-slate-800 dark:text-slate-100 mb-0.5">Best Value Models</h3>
          <p className="text-[10px] text-slate-500 dark:text-slate-400 mb-2">Ranked by quality / cost (higher = better)</p>
          <div role="region" aria-label="Best Value Models (scrollable)" tabIndex={0} className="overflow-x-auto">
            <table className="w-full text-xs">
              <thead>
                <tr className="border-b border-slate-100 dark:border-slate-800 text-[10px] text-slate-500 dark:text-slate-400">
                  <th className="pb-1.5 text-left font-medium">#</th>
                  <th className="pb-1.5 text-left font-medium">Model</th>
                  <th className="pb-1.5 text-right font-medium">Score</th>
                  <th className="pb-1.5 text-right font-medium">Cost</th>
                  <th className="pb-1.5 text-right font-medium">Value</th>
                  <th className="pb-1.5 text-right font-medium">Runs</th>
                </tr>
              </thead>
              <tbody>
                {bestValue.map((bv, i) => (
                  <tr key={bv.model} className="border-b border-slate-50 dark:border-slate-800/50">
                    <td className="py-1.5 text-slate-400">#{i + 1}</td>
                    <td className="py-1.5 font-mono text-slate-700 dark:text-slate-200">{bv.model}</td>
                    <td className="py-1.5 text-right tabular-nums text-emerald-600 dark:text-emerald-400 font-medium">{Number(bv.avg_score).toFixed(3)}</td>
                    <td className="py-1.5 text-right tabular-nums text-slate-600 dark:text-slate-300">${Number(bv.avg_cost_usd).toFixed(6)}</td>
                    <td className="py-1.5 text-right tabular-nums text-violet-600 dark:text-violet-400 font-semibold">{Number(bv.value_score).toFixed(2)}</td>
                    <td className="py-1.5 text-right tabular-nums text-slate-600 dark:text-slate-300">{bv.run_count}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  )
}

// ── Main page ─────────────────────────────────────────────────────────────────

export default function EvaluationPage() {
  const { data: session } = useSession()
  const { canWrite } = useRole()
  const router = useRouter()
  const searchParams = useSearchParams()
  const apiKey = (session as { apiKey?: string } | null)?.apiKey ?? ''

  const parseTab = useCallback((value: string | null): Tab => {
    // Replay Lab was merged into experiments (mode = replay, review B-07).
    if (value === 'replay') return 'experiments'
    if (value === 'scores' || value === 'experiments' || value === 'datasets' || value === 'prompts' || value === 'evaluators') return value
    return 'experiments'
  }, [])

  const [tab, setTab] = useState<Tab>(parseTab(searchParams.get('tab')))
  const [loading, setLoading] = useState(true)

  const [experiments, setExperiments] = useState<EvalExperiment[]>([])
  const [datasets, setDatasets] = useState<EvalDataset[]>([])
  const [prompts, setPrompts] = useState<PromptResponse[]>([])
  const [evaluators, setEvaluators] = useState<EvaluatorResponse[]>([])
  const [costQuality, setCostQuality] = useState<CostQualityPoint[]>([])
  const [bestValue, setBestValue] = useState<BestValueModel[]>([])

  const refresh = useCallback(async () => {
    if (!apiKey) {
      setLoading(false)
      return
    }
    setLoading(true)
    try {
      const [exp, ds, pr, evs, cq, bv] = await Promise.all([
        listEvalExperiments(apiKey),
        listEvalDatasets(apiKey),
        listPrompts(apiKey),
        listEvaluators(apiKey),
        getCostQuality(apiKey).catch(() => ({ items: [] })),
        getBestValueModels(apiKey).catch(() => ({ items: [] })),
      ])
      setExperiments(exp.items)
      setDatasets(ds.items)
      setPrompts(pr.items)
      setEvaluators(evs.items)
      setCostQuality(cq.items)
      setBestValue(bv.items)
    } catch (err) {
      console.error(err)
      toast.error('Failed to load evaluation data')
    } finally { setLoading(false) }
  }, [apiKey])

  useEffect(() => {
    void refresh()
  }, [refresh])

  useEffect(() => {
    const next = parseTab(searchParams.get('tab'))
    setTab((current) => (current === next ? current : next))
  }, [parseTab, searchParams])

  function handleTabChange(next: Tab) {
    setTab(next)
    router.replace(`/evaluation?tab=${next}`)
  }

  async function handleCreateEvaluator(data: { name: string; description: string; type: string; config: Record<string, unknown> }) {
    try { await createEvaluator(apiKey, data); toast.success('Evaluator created'); await refresh() } catch (err) { toast.error(err instanceof Error ? err.message : 'Failed to create evaluator') }
  }

  async function handleDeleteEvaluator(id: string) {
    try { await deleteEvaluator(apiKey, id); toast.success('Evaluator deleted'); setEvaluators((prev) => prev.filter((e) => e.id !== id)) } catch { toast.error('Failed to delete evaluator') }
  }

  async function handleRunEvaluator(id: string) {
    try { await runEvaluator(apiKey, id); toast.success('Evaluation queued (LLM judges call the gateway with their stored key)'); await refresh() } catch (err) { toast.error(err instanceof Error ? err.message : 'Failed to queue evaluation') }
  }

  const tabs: { id: Tab; label: string; icon: React.ReactNode; count?: number }[] = [
    { id: 'scores', label: 'Scores', icon: <Star className="h-3.5 w-3.5" /> },
    { id: 'experiments', label: 'Experiments', icon: <FlaskConical className="h-3.5 w-3.5" />, count: experiments.length },
    { id: 'datasets', label: 'Datasets', icon: <Database className="h-3.5 w-3.5" />, count: datasets.length },
    { id: 'prompts', label: 'Prompts', icon: <BookText className="h-3.5 w-3.5" />, count: prompts.length },
    { id: 'evaluators', label: 'Evaluators', icon: <CheckCircle className="h-3.5 w-3.5" />, count: evaluators.length },
  ]

  return (
    <div className="space-y-3">
      {/* ── Gradient header ────────────────────────────────── */}
      <div className="flex items-center justify-between">
        <div className="flex items-center gap-3">
          <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-gradient-to-br from-violet-500 to-purple-600 shadow-lg shadow-violet-500/25">
            <Sparkles className="h-5 w-5 text-white" />
          </div>
          <div>
            <h1 className="text-2xl font-semibold tracking-tight text-slate-900 dark:text-white">Evaluation Studio</h1>
            <p className="mt-0.5 text-sm text-slate-500 dark:text-slate-400">Compare models, manage datasets & prompts, run evaluator pipelines.</p>
          </div>
        </div>
        <div className="flex flex-wrap gap-1.5">
          {[
            { label: 'Playground', href: '/playground' },
            { label: 'Agents', href: '/agents' },
            { label: 'Workflows', href: '/workflows' },
            { label: 'Scorecards', href: '/model-usage?tab=scorecards' },
          ].map(({ label, href }) => (
            <Link key={label} href={href} className="rounded-full bg-violet-100 dark:bg-violet-900/30 px-2.5 py-1 text-[10px] font-semibold text-violet-700 dark:text-violet-300 hover:bg-violet-200 dark:hover:bg-violet-800/40 transition-colors">{label}</Link>
          ))}
        </div>
      </div>

      {/* ── KPI strip ──────────────────────────────────────── */}
      <div className="grid grid-cols-8 gap-2">
        {[
          { label: 'Experiments', value: experiments.length },
          { label: 'Datasets', value: datasets.length },
          { label: 'Prompts', value: prompts.length },
          { label: 'Evaluators', value: evaluators.length },
          { label: 'Scores', value: bestValue.length > 0 ? bestValue.reduce((a, b) => a + b.run_count, 0) : '—' },
        ].map(({ label, value }) => (
          <div key={label} className="rounded-lg border border-slate-200/80 dark:border-slate-700/60 bg-white/60 dark:bg-slate-900/40 px-2.5 py-2 text-center">
            <p className="text-[10px] text-slate-500 dark:text-slate-400 truncate">{label}</p>
            <p className={`text-sm font-bold text-slate-900 dark:text-white`}>{value}</p>
          </div>
        ))}
      </div>

      <div className="grid grid-cols-3 gap-2">
      </div>

      {/* ── Tab bar ────────────────────────────────────────── */}
      <div className="flex gap-0.5 overflow-x-auto rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800/50 p-0.5">
        {tabs.map((t) => (
          <button
            key={t.id}
            onClick={() => handleTabChange(t.id)}
            className={`flex flex-1 shrink-0 items-center justify-center gap-1.5 whitespace-nowrap rounded-lg px-3 py-1.5 text-xs font-medium transition-all ${
              tab === t.id
                ? 'bg-white dark:bg-slate-900 text-violet-700 dark:text-violet-300 shadow-sm'
                : 'text-slate-500 dark:text-slate-400 hover:text-slate-800 dark:hover:text-white'
            }`}
          >
            {t.icon}
            {t.label}
            {t.count !== undefined && t.count > 0 && (
              <span className={`rounded-full px-1.5 py-0.5 text-[9px] font-semibold ${
                tab === t.id ? 'bg-violet-100 dark:bg-violet-900/60 text-violet-700 dark:text-violet-300' : 'bg-slate-200 dark:bg-slate-700 text-slate-500 dark:text-slate-400'
              }`}>{t.count}</span>
            )}
          </button>
        ))}
      </div>

      {/* ── Tab content ────────────────────────────────────── */}
      {tab === 'scores' && <QualityScoresTab apiKey={apiKey} />}
      {tab === 'experiments' && <ExperimentsView />}
      {tab === 'datasets' && <DatasetsView />}
      {tab === 'prompts' && (
        <PromptsTab prompts={prompts} loading={loading} onRefresh={refresh} canWrite={canWrite} />
      )}
      {tab === 'evaluators' && (
        <EvaluatorsTab evaluators={evaluators} costQuality={costQuality} bestValue={bestValue} loading={loading} onCreate={handleCreateEvaluator} onDelete={handleDeleteEvaluator} onRun={handleRunEvaluator} onEdited={() => void refresh()} canWrite={canWrite} />
      )}
    </div>
  )
}
