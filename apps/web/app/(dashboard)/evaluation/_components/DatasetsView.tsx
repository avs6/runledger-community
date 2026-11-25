'use client'

import { useCallback, useEffect, useState } from 'react'
import { useSession } from 'next-auth/react'
import { listEvalDatasets, createEvalDataset, deleteEvalDataset } from '@/lib/api'
import type { EvalDataset, DatasetItem } from '@/types/api'
import Link from 'next/link'
import { toast } from 'sonner'
import { Plus, Trash2, X, TableProperties } from 'lucide-react'
import { useRole } from '@/components/rbac/useRole'
import { useConfirm } from '@/components/ui/confirm-dialog'
import { DatasetEditor } from './DatasetEditor'
import { FromRunsDialog } from './FromRunsDialog'
import { num } from '@/lib/utils'
import { ModalFrame } from '@/components/ui/modal-frame'
import { useFormErrors } from '@/lib/form-errors'
import { FieldError } from '@/components/ui/field-error'

const inputCls =
  'w-full rounded border border-gray-300 dark:border-gray-600 bg-white dark:bg-gray-800 text-gray-900 dark:text-gray-100 px-3 py-1.5 text-sm focus:outline-none focus:ring-2 focus:ring-indigo-500'

/** Datasets, shown as the Datasets tab of Evaluation (W2-A). */
export default function DatasetsView() {
  const { data: session } = useSession()
  const { canWrite } = useRole()
  const [datasets, setDatasets] = useState<EvalDataset[]>([])
  const [loading, setLoading] = useState(true)
  const [selected, setSelected] = useState<EvalDataset | null>(null)
  const [showFromRuns, setShowFromRuns] = useState(false)
  const [showCreate, setShowCreate] = useState(false)

  // Form
  const [name, setName] = useState('')
  const fe = useFormErrors({ name: 'datasetsview-name', items: 'datasetsview-items-csv-input-expected-output-or-json-' })
  const [description, setDescription] = useState('')
  const [itemsText, setItemsText] = useState('')
  const [creating, setCreating] = useState(false)
  const [inputMode, setInputMode] = useState<'paste' | 'upload' | 'url'>('paste')
  const [urlInput, setUrlInput] = useState('')
  const [fetching, setFetching] = useState(false)

  const apiKey = (session as { apiKey?: string } | null)?.apiKey ?? ''
  const { confirm: confirmDialog, dialog: confirmEl } = useConfirm()

  const load = useCallback(async () => {
    if (!apiKey) return
    setLoading(true)
    try {
      const res = await listEvalDatasets(apiKey)
      setDatasets(res.items)
    } catch {
      toast.error('Failed to load datasets')
    } finally {
      setLoading(false)
    }
  }, [apiKey])

  useEffect(() => {
    void load()
  }, [load])

  function parseItems(text: string): DatasetItem[] {
    // Support CSV (input,expected_output) or JSON array
    const trimmed = text.trim()
    if (trimmed.startsWith('[')) {
      try {
        return JSON.parse(trimmed) as DatasetItem[]
      } catch {
        throw new Error('Invalid JSON array')
      }
    }
    // CSV: first row = headers or data
    const lines = trimmed.split('\n').filter(Boolean)
    return lines.map(line => {
      const parts = line.split(',')
      return {
        input: parts[0]?.trim() ?? '',
        expected_output: parts[1]?.trim() || null,
        metadata: {},
      }
    })
  }

  async function handleFileUpload(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0]
    if (!file) return
    const text = await file.text()
    setItemsText(text)
    setInputMode('paste')
  }

  async function handleFetchUrl() {
    if (!urlInput.trim()) return
    setFetching(true)
    try {
      const res = await fetch(urlInput.trim())
      if (!res.ok) throw new Error(`HTTP ${res.status}`)
      setItemsText(await res.text())
      setInputMode('paste')
    } catch (err: unknown) {
      toast.error(err instanceof Error ? err.message : 'Fetch failed')
    } finally { setFetching(false) }
  }

  async function handleCreate() {
    let items: ReturnType<typeof parseItems> = []
    let itemsError = ''
    try { items = itemsText.trim() ? parseItems(itemsText) : [] } catch (e) { itemsError = e instanceof Error ? e.message : 'Items could not be read' }
    if (!fe.check({ name: !name.trim() && 'Enter a name for the dataset', items: itemsError })) return
    setCreating(true)
    try {
      const ds = await createEvalDataset(apiKey, {
        name: name.trim(),
        description: description.trim() || undefined,
        items,
      })
      setDatasets(prev => [ds, ...prev])
      setShowCreate(false)
      setName(''); setDescription(''); setItemsText(''); setUrlInput(''); setInputMode('paste')
      toast.success('Dataset created')
    } catch (e: unknown) {
      fe.fail(e, 'Create failed')
    } finally {
      setCreating(false)
    }
  }

  async function handleDelete(id: string) {
    const ok = await confirmDialog({
      title: 'Delete this dataset?',
      description: 'Experiments that use it keep their results but can no longer be re-run.',
      confirmLabel: 'Delete',
      destructive: true,
    })
    if (!ok) return
    try {
      await deleteEvalDataset(apiKey, id)
      setDatasets(prev => prev.filter(d => d.id !== id))
      if (selected?.id === id) setSelected(null)
      toast.success('Deleted')
    } catch {
      toast.error('Delete failed')
    }
  }

  return (
    <div className="space-y-6">
      {confirmEl}
      <div className="flex items-center justify-between">
        <div>
          <h2 className="text-base font-semibold text-gray-900 dark:text-gray-100 flex items-center gap-2">
            <TableProperties className="h-5 w-5 text-indigo-500" aria-hidden="true" />
            Datasets
          </h2>
          <p className="mt-1 text-sm text-gray-500">Manage test case collections for evaluation experiments.</p>
        </div>
        {canWrite && (
          <div className="flex gap-2">
            <button
              type="button"
              onClick={() => setShowFromRuns(true)}
              className="flex items-center gap-2 rounded-lg border border-gray-300 px-4 py-2 text-sm font-medium hover:bg-gray-50 dark:border-gray-600 dark:hover:bg-gray-800"
            >
              From runs
            </button>
            <button
              onClick={() => setShowCreate(true)}
              className="flex items-center gap-2 rounded-lg bg-indigo-600 px-4 py-2 text-sm font-medium text-white hover:bg-indigo-700"
            >
              <Plus className="h-4 w-4" /> New Dataset
            </button>
          </div>
        )}
      </div>

      {showFromRuns && canWrite && (
        <FromRunsDialog
          apiKey={apiKey}
          onClose={() => setShowFromRuns(false)}
          onCreated={(ds) => { setDatasets((prev) => [ds, ...prev]); setSelected(ds); setShowFromRuns(false) }}
        />
      )}

      {/* Create modal */}
      {showCreate && canWrite && (
        <ModalFrame onClose={() => setShowCreate(false)} className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4">
          <div className="w-full max-w-lg rounded-xl bg-white dark:bg-gray-900 p-6 shadow-xl space-y-4">
            <div className="flex items-center justify-between">
              <h2 className="text-lg font-semibold text-gray-900 dark:text-gray-100">New Dataset</h2>
              <button aria-label="Close" onClick={() => setShowCreate(false)}><X aria-hidden="true" className="h-5 w-5 text-gray-400" /></button>
            </div>
            <div className="space-y-3">
              <div>
                <label htmlFor="datasetsview-name" className="block text-xs font-medium text-gray-500 dark:text-gray-400 mb-1">Name *</label>
                <input id="datasetsview-name" autoComplete="off" {...fe.field('name')} className={inputCls} value={name} onChange={e => setName(e.target.value)} placeholder="e.g. Customer Q&A" />
                <FieldError form={fe} name="name" />
              </div>
              <div>
                <label htmlFor="datasetsview-description" className="block text-xs font-medium text-gray-500 dark:text-gray-400 mb-1">Description</label>
                <input id="datasetsview-description" className={inputCls} value={description} onChange={e => setDescription(e.target.value)} placeholder="Optional" />
              </div>
              <div>
                <div className="flex gap-1 mb-2">
                  {(['paste', 'upload', 'url'] as const).map(mode => (
                    <button key={mode} type="button" onClick={() => setInputMode(mode)}
                      className={`rounded px-3 py-1 text-xs font-medium capitalize ${inputMode === mode ? 'bg-indigo-600 text-white' : 'bg-gray-100 dark:bg-gray-700 text-gray-600 dark:text-gray-300 hover:bg-gray-200 dark:hover:bg-gray-600'}`}>
                      {mode === 'paste' ? 'Paste' : mode === 'upload' ? 'Upload File' : 'From URL'}
                    </button>
                  ))}
                </div>
                {inputMode === 'paste' && (
                  <>
                    <label htmlFor="datasetsview-items-csv-input-expected-output-or-json-" className="block text-xs font-medium text-gray-500 dark:text-gray-400 mb-1">
                      Items (CSV: input,expected_output — or JSON array)
                    </label>
                    <textarea id="datasetsview-items-csv-input-expected-output-or-json-" {...fe.field('items')}
                      className={`${inputCls} h-32 resize-none font-mono`}
                      value={itemsText}
                      onChange={e => setItemsText(e.target.value)}
                      placeholder={'What is 2+2?,4\nCapital of France?,Paris'}
                    />
                    <FieldError form={fe} name="items" />
                  </>
                )}
                {inputMode === 'upload' && (
                  <>
                    <label htmlFor="datasetsview-upload-csv-or-json-file" className="block text-xs font-medium text-gray-500 dark:text-gray-400 mb-1">Upload CSV or JSON file</label>
                    <input id="datasetsview-upload-csv-or-json-file" type="file" accept=".csv,.json,.txt" onChange={handleFileUpload}
                      className="block w-full text-sm text-gray-500 file:mr-4 file:rounded file:border-0 file:bg-indigo-50 file:px-3 file:py-1.5 file:text-xs file:font-medium file:text-indigo-700 hover:file:bg-indigo-100 dark:file:bg-indigo-900/30 dark:file:text-indigo-400" />
                    {itemsText && <p className="mt-1 text-xs text-green-600 dark:text-green-400">✓ File loaded — switch to Paste to review</p>}
                  </>
                )}
                {inputMode === 'url' && (
                  <>
                    <label htmlFor="datasetsview-file-url-http-https-or-github-raw-url" className="block text-xs font-medium text-gray-500 dark:text-gray-400 mb-1">File URL (HTTP/HTTPS or GitHub raw URL)</label>
                    <div className="flex gap-2">
                      <input id="datasetsview-file-url-http-https-or-github-raw-url" value={urlInput} onChange={e => setUrlInput(e.target.value)}
                        className={inputCls} placeholder="https://raw.githubusercontent.com/..." />
                      <button type="button" onClick={handleFetchUrl} disabled={fetching}
                        className="shrink-0 rounded border border-gray-300 dark:border-gray-600 px-3 py-1.5 text-xs font-medium text-gray-700 dark:text-gray-300 hover:bg-gray-50 dark:hover:bg-gray-800 disabled:opacity-50">
                        {fetching ? 'Fetching…' : 'Fetch'}
                      </button>
                    </div>
                    {itemsText && <p className="mt-1 text-xs text-green-600 dark:text-green-400">✓ Content loaded — switch to Paste to review</p>}
                  </>
                )}
              </div>
            </div>
            <div className="flex gap-3 pt-2">
              <button onClick={() => setShowCreate(false)} className="flex-1 rounded-lg border border-gray-300 dark:border-gray-600 py-2 text-sm text-gray-600 dark:text-gray-300">Cancel</button>
              <button onClick={handleCreate} disabled={creating} className="flex-1 rounded-lg bg-indigo-600 py-2 text-sm font-medium text-white hover:bg-indigo-700 disabled:opacity-50">
                {creating ? 'Creating…' : 'Create'}
              </button>
            </div>
          </div>
        </ModalFrame>
      )}


      <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
        {/* List */}
        <div className="lg:col-span-1 space-y-2">
          {loading ? (
            Array.from({ length: 3 }).map((_, i) => (
              <div key={i} className="h-16 animate-pulse rounded-lg bg-gray-100 dark:bg-gray-800" />
            ))
          ) : datasets.length === 0 ? (
            <div className="rounded-xl border border-dashed border-gray-300 dark:border-gray-600 p-8 text-center">
              <TableProperties className="mx-auto h-8 w-8 text-gray-300 dark:text-gray-600" />
              <p className="mt-2 text-sm text-gray-500">No datasets yet</p>
            </div>
          ) : (
            datasets.map(ds => (
              <div
                key={ds.id}
                className={`rounded-xl border p-4 hover:border-indigo-500 transition-colors ${
                  selected?.id === ds.id
                    ? 'border-indigo-500 bg-indigo-50 dark:bg-indigo-950/30'
                    : 'border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-900'
                }`}
              >
                <div className="flex items-start justify-between gap-2">
                  <button
                    type="button"
                    onClick={() => setSelected(ds)}
                    aria-pressed={selected?.id === ds.id}
                    className="min-w-0 flex-1 text-left"
                  >
                    <span className="block font-medium text-sm text-gray-900 dark:text-gray-100 truncate">{ds.name}</span>
                    {ds.description && <span className="block text-xs text-gray-600 dark:text-gray-400 mt-0.5 truncate">{ds.description}</span>}
                    <span className="block text-xs text-indigo-700 dark:text-indigo-300 mt-1">{ds.item_count} items</span>
                  </button>
                  {canWrite && (
                    <button
                      type="button"
                      onClick={() => handleDelete(ds.id)}
                      aria-label={`Delete dataset ${ds.name}`}
                      className="text-red-600 hover:text-red-700 dark:text-red-400 dark:hover:text-red-300"
                    >
                      <Trash2 className="h-4 w-4" aria-hidden="true" />
                    </button>
                  )}
                </div>
              </div>
            ))
          )}
        </div>

        {/* Detail */}
        <div className="lg:col-span-2">
          {selected ? (
            <div className="rounded-xl border border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-900 p-6 space-y-4">
              <div>
                <h2 className="text-lg font-semibold text-gray-900 dark:text-gray-100">{selected.name}</h2>
                {selected.description && <p className="text-sm text-gray-500 mt-0.5">{selected.description}</p>}
                <div className="mt-2 flex gap-4 text-xs text-gray-400">
                  <span>{selected.item_count} items</span>
                  <span>Source: {selected.source}</span>
                  <span>Created {new Date(selected.created_at).toLocaleDateString()}</span>
                </div>
              </div>

              <DatasetEditor
                apiKey={apiKey}
                dataset={selected}
                canWrite={canWrite}
                onSaved={(ds) => {
                  setSelected(ds)
                  setDatasets((prev) => prev.map((d) => (d.id === ds.id ? ds : d)))
                }}
              />
            </div>
          ) : (
            <div className="rounded-xl border border-dashed border-gray-300 dark:border-gray-600 p-12 flex flex-col items-center justify-center text-center">
              <TableProperties className="h-10 w-10 text-gray-200 dark:text-gray-700" />
              <p className="mt-3 text-sm text-gray-400">Select a dataset to view items</p>
            </div>
          )}
        </div>
      </div>
    </div>
  )
}
