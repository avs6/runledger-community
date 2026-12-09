'use client'

import { useState } from 'react'
import Link from 'next/link'
import { useRouter } from 'next/navigation'
import { useSession } from 'next-auth/react'
import { toast } from 'sonner'
import { Database, Loader2, Play } from 'lucide-react'
import { addRunsToDataset, createDatasetFromRuns, listEvalDatasets, replayRun } from '@/lib/api'
import { useRole } from '@/components/rbac/useRole'
import type { EvalDataset } from '@/types/api'

/** Run detail › Replay and Add to dataset (Wave 5.5 #13), on the experiments and
 *  datasets system: Replay starts a replay experiment of this run (its recorded answer
 *  is the expected output); Add to dataset appends the run's captured conversation to
 *  an evaluation dataset, or starts a new one. Both need a captured input. */
export default function RunDatasetActions({ runId, captured }: { runId: string; captured: boolean }) {
  const router = useRouter()
  const { data: session } = useSession()
  const apiKey = (session as { apiKey?: string } | null)?.apiKey
  const { canWrite } = useRole()
  const [busy, setBusy] = useState<'replay' | 'add' | null>(null)
  const [picking, setPicking] = useState(false)
  const [datasets, setDatasets] = useState<EvalDataset[] | null>(null)
  const [target, setTarget] = useState('')
  const [newName, setNewName] = useState(`Runs ${new Date().toISOString().slice(0, 10)}`)
  const [asExpected, setAsExpected] = useState(true)

  if (!canWrite) return null
  if (!captured) {
    return <p className="text-xs text-slate-500 dark:text-slate-400">Replay and datasets need the run&apos;s captured input; this run has none (see Data Capture).</p>
  }

  async function onReplay() {
    if (!apiKey) return
    setBusy('replay')
    try {
      const exp = await replayRun(apiKey, runId)
      toast.success('Replay started')
      router.push(`/experiments/${exp.id}`)
    } catch (err) {
      toast.error(err instanceof Error ? err.message : 'Replay failed')
    } finally {
      setBusy(null)
    }
  }

  async function openPicker() {
    setPicking(true)
    if (!apiKey || datasets) return
    try {
      setDatasets((await listEvalDatasets(apiKey, 100)).items)
    } catch {
      setDatasets([])
    }
  }

  async function onAdd() {
    if (!apiKey) return
    setBusy('add')
    try {
      const ds = target
        ? await addRunsToDataset(apiKey, target, { run_ids: [runId], use_output_as_expected: asExpected })
        : await createDatasetFromRuns(apiKey, { name: newName.trim() || 'Runs', run_ids: [runId], use_output_as_expected: asExpected })
      toast.success(<span>Added to <Link className="underline" href="/evaluation?tab=datasets">{ds.name}</Link> ({ds.item_count} items)</span>)
      setPicking(false)
    } catch (err) {
      toast.error(err instanceof Error ? err.message : 'Could not add the run')
    } finally {
      setBusy(null)
    }
  }

  const btn = 'inline-flex items-center gap-1 rounded-lg border border-slate-200 px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50 disabled:opacity-60 dark:border-slate-700 dark:text-slate-200 dark:hover:bg-slate-800'
  return (
    <div className="flex flex-wrap items-center gap-2">
      <button type="button" data-testid="run-replay" onClick={onReplay} disabled={busy !== null} className={btn}>
        {busy === 'replay' ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Play className="h-3.5 w-3.5" />} Replay
      </button>
      {!picking ? (
        <button type="button" data-testid="run-add-to-dataset" onClick={openPicker} className={btn}>
          <Database className="h-3.5 w-3.5" /> Add to dataset
        </button>
      ) : (
        <div className="flex flex-wrap items-center gap-2" role="group" aria-label="Add to dataset">
          <select aria-label="Dataset" value={target} onChange={e => setTarget(e.target.value)} className="h-8 rounded-md border border-slate-200 bg-white px-2 text-xs dark:border-slate-700 dark:bg-slate-900">
            <option value="">New dataset…</option>
            {(datasets ?? []).map(d => <option key={d.id} value={d.id}>{d.name} ({d.item_count})</option>)}
          </select>
          {!target && (
            <input aria-label="New dataset name" value={newName} onChange={e => setNewName(e.target.value)} className="h-8 w-40 rounded-md border border-slate-200 bg-white px-2 text-xs dark:border-slate-700 dark:bg-slate-900" />
          )}
          <label className="flex items-center gap-1 text-xs text-slate-600 dark:text-slate-300">
            <input type="checkbox" checked={asExpected} onChange={e => setAsExpected(e.target.checked)} /> answer as expected output
          </label>
          <button type="button" onClick={onAdd} disabled={busy !== null} className={btn}>
            {busy === 'add' ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : null} Add
          </button>
          <button type="button" onClick={() => setPicking(false)} className="text-xs text-slate-500 hover:underline">Cancel</button>
        </div>
      )}
    </div>
  )
}
