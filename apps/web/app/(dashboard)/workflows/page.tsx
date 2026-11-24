'use client'

import { Suspense, useCallback, useState } from 'react'
import Link from 'next/link'
import { usePathname, useRouter, useSearchParams } from 'next/navigation'
import { toast } from 'sonner'
import { Archive, Pencil, Plus, RotateCcw, Route, Sparkles } from 'lucide-react'
import { PageHeader } from '@/components/ui/page-header'
import { DataTable, type DataTableColumn, type DataTableQuery } from '@/components/ui/data-table'
import { EmptyState } from '@/components/ui/empty-state'
import { BulkActionBar, SelectBox, useSelection } from '@/components/ui/bulk-actions'
import { CopyId } from '@/components/ui/copy-id'
import { Time } from '@/components/ui/time'
import { withUndo } from '@/components/ui/undo-toast'
import { useRole } from '@/components/rbac/useRole'
import { archiveWorkflow, bulkWorkflows, getWorkflowsPage, updateWorkflow, type WorkflowBulkResult } from '@/lib/api'
import { routes } from '@/lib/routes'
import type { WorkflowDefinitionResponse } from '@/types/api'
import { StatusBadge, WorkflowSheet, apiErrorMessage, money, ms, pct, useApiKey } from './_components/shared'

const WINDOWS = [7, 30, 90]

function WorkflowsInner() {
  const apiKey = useApiKey()
  const { canWrite } = useRole()
  const router = useRouter()
  const pathname = usePathname()
  const params = useSearchParams()
  const status = params.get('status') ?? 'active'
  const days = Number(params.get('days') ?? 30) || 30
  const selection = useSelection()
  const [pageIds, setPageIds] = useState<string[]>([])
  const [editing, setEditing] = useState<WorkflowDefinitionResponse | null>(null)
  const [sheetOpen, setSheetOpen] = useState(false)
  const [version, setVersion] = useState(0)
  const [empty, setEmpty] = useState(false)

  const setParam = (key: string, value: string) => {
    const next = new URLSearchParams(params.toString())
    next.set(key, value)
    next.delete('wf_page')
    router.replace(`${pathname}?${next}`, { scroll: false })
  }

  const fetchPage = useCallback(
    async (q: DataTableQuery) => {
      if (!apiKey) return { items: [], total: 0 }
      const page = await getWorkflowsPage(apiKey, {
        status: status === 'all' ? undefined : status,
        days,
        q: q.q,
        sort: q.sort,
        dir: q.dir,
        limit: q.limit,
        offset: q.offset,
      })
      setEmpty(page.total === 0 && !q.q && status === 'active')
      setPageIds(page.items.map((w) => w.id))
      return page
    },
    [apiKey, status, days],
  )

  // Archive is reversible (restore), so it runs at once and offers Undo (review W2-C).
  const onArchive = async (wf: WorkflowDefinitionResponse) => {
    if (!apiKey) return
    await withUndo({
      run: () => archiveWorkflow(apiKey, wf.id),
      undo: () => updateWorkflow(apiKey, wf.id, { status: 'active' }),
      message: `${wf.name} archived`,
      undoneMessage: `${wf.name} restored`,
      onChange: () => setVersion((v) => v + 1),
    })
  }

  const reportBulk = (r: WorkflowBulkResult) => {
    if (r.failed.length) toast.error(`${r.failed.length} could not be ${r.action === 'archive' ? 'archived' : 'restored'}`, { description: r.failed.map((f) => f.detail).join('; ') })
  }

  const onBulk = async (action: 'archive' | 'restore') => {
    if (!apiKey || selection.ids.length === 0) return
    const ids = selection.ids
    let done: string[] = []
    const ok = await withUndo({
      run: async () => {
        const r = await bulkWorkflows(apiKey, ids, action)
        done = r.updated
        reportBulk(r)
      },
      undo: async () => reportBulk(await bulkWorkflows(apiKey, done, action === 'archive' ? 'restore' : 'archive')),
      message: `${ids.length} workflow${ids.length === 1 ? '' : 's'} ${action === 'archive' ? 'archived' : 'restored'}`,
      onChange: () => setVersion((v) => v + 1),
    })
    if (ok) selection.clear()
  }

  const onRestore = async (wf: WorkflowDefinitionResponse) => {
    if (!apiKey) return
    try {
      const saved = await updateWorkflow(apiKey, wf.id, { status: 'active' })
      toast.success(`${wf.name} restored`, { description: saved.linked_runs ? `${saved.linked_runs} runs linked` : undefined })
      setVersion((v) => v + 1)
    } catch (e) {
      toast.error(apiErrorMessage(e))
    }
  }

  const allOnPage = pageIds.length > 0 && pageIds.every((id) => selection.selected.has(id))
  const columns: DataTableColumn<WorkflowDefinitionResponse>[] = [
    ...(canWrite
      ? [{
          key: 'select',
          header: 'Select',
          value: () => '',
          render: (wf: WorkflowDefinitionResponse) => (
            <SelectBox checked={selection.selected.has(wf.id)} onChange={() => selection.toggle(wf.id)} label={`Select ${wf.name}`} />
          ),
        }]
      : []),
    {
      key: 'name',
      header: 'Workflow',
      sortable: true,
      render: (wf) => (
        <div className="min-w-0">
          <Link href={routes.workflowsWorkflowId(wf.id)} className="font-medium text-indigo-600 hover:underline dark:text-indigo-400">{wf.name}</Link>
          {wf.description && <p className="truncate text-[11px] text-slate-500">{wf.description}</p>}
          <CopyId value={wf.id} className="-ml-1.5" />
        </div>
      ),
    },
    { key: 'feature_tag', header: 'Feature tag', render: (wf) => wf.feature_tag ? <code className="text-xs">{wf.feature_tag}</code> : <span className="text-xs text-status-warning">not linked</span> },
    { key: 'gateway_alias', header: 'Gateway alias', defaultHidden: true, render: (wf) => wf.gateway_alias ? <code className="text-xs">{wf.gateway_alias}</code> : '—' },
    { key: 'runs', header: `Runs (${days}d)`, value: (wf) => wf.stats?.runs ?? 0 },
    { key: 'success', header: 'Success', value: (wf) => wf.stats?.success_rate ?? null, render: (wf) => pct(wf.stats?.success_rate) },
    { key: 'cost_per_success', header: 'Cost / success', value: (wf) => Number(wf.stats?.cost_per_success ?? 0), render: (wf) => money(wf.stats?.cost_per_success) },
    { key: 'cost', header: 'Spend', value: (wf) => Number(wf.stats?.total_cost_usd ?? 0), render: (wf) => money(wf.stats?.total_cost_usd) },
    { key: 'p95', header: 'p95 latency', value: (wf) => wf.stats?.p95_latency_ms ?? null, render: (wf) => ms(wf.stats?.p95_latency_ms) },
    { key: 'last_run', header: 'Last run', value: (wf) => wf.stats?.last_run_at ?? '', render: (wf) => <Time iso={wf.stats?.last_run_at} /> },
    { key: 'owner', header: 'Owner', defaultHidden: true },
    { key: 'status', header: 'Status', render: (wf) => <StatusBadge status={wf.status} /> },
    { key: 'created_at', header: 'Created', sortable: true, defaultHidden: true, value: (wf) => wf.created_at, render: (wf) => <Time iso={wf.created_at} /> },
    {
      key: 'actions',
      header: 'Actions',
      value: () => '',
      render: (wf) =>
        canWrite ? (
          // Row clicks open the detail page; clicks on these buttons shouldn't. role=presentation: the wrapper only stops propagation.
          <div role="presentation" className="flex justify-end gap-1" onClick={(e) => e.stopPropagation()}>
            <button type="button" aria-label={`Edit ${wf.name}`} title="Edit" onClick={() => { setEditing(wf); setSheetOpen(true) }} className="rounded-md p-1 text-slate-500 hover:bg-slate-100 hover:text-slate-800 dark:hover:bg-slate-800">
              <Pencil className="h-3.5 w-3.5" />
            </button>
            {wf.status === 'archived' ? (
              <button type="button" aria-label={`Restore ${wf.name}`} title="Restore" onClick={() => void onRestore(wf)} className="rounded-md p-1 text-slate-500 hover:bg-slate-100 hover:text-slate-800 dark:hover:bg-slate-800">
                <RotateCcw className="h-3.5 w-3.5" />
              </button>
            ) : (
              <button type="button" aria-label={`Archive ${wf.name}`} title="Archive" onClick={() => void onArchive(wf)} className="rounded-md p-1 text-slate-500 hover:bg-rose-50 hover:text-rose-600 dark:hover:bg-rose-950/40">
                <Archive className="h-3.5 w-3.5" />
              </button>
            )}
          </div>
        ) : null,
    },
  ]

  return (
    <div className="space-y-4">
      <PageHeader
        icon={Route}
        title="Workflows"
        description="Every unit of AI work you run: its runs, cost, quality, budgets and policies in one place."
        actions={
          canWrite ? (
            <>
              <Link href={'/workflows/new'} className="inline-flex items-center gap-1 rounded-lg border border-slate-200 px-3 py-1.5 text-sm font-medium text-slate-700 hover:bg-slate-50 dark:border-slate-700 dark:text-slate-200 dark:hover:bg-slate-800">
                <Sparkles className="h-4 w-4" aria-hidden="true" /> Guided setup
              </Link>
              <button type="button" onClick={() => { setEditing(null); setSheetOpen(true) }} className="inline-flex items-center gap-1 rounded-lg bg-indigo-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-indigo-700">
                <Plus className="h-4 w-4" aria-hidden="true" /> New workflow
              </button>
            </>
          ) : undefined
        }
      />

      <div className="flex flex-wrap items-center gap-3">
        <div role="group" aria-label="Status filter" className="flex gap-1">
          {['active', 'archived', 'all'].map((s) => (
            <button key={s} type="button" aria-pressed={status === s} onClick={() => setParam('status', s)}
              className={`rounded-md px-2.5 py-1 text-xs font-medium capitalize ${status === s ? 'bg-indigo-600 text-white' : 'border border-slate-200 text-slate-600 dark:border-slate-700 dark:text-slate-300'}`}>
              {s}
            </button>
          ))}
        </div>
        <label className="flex items-center gap-1.5 text-xs text-slate-500">
          Window
          <select aria-label="Stats window" value={days} onChange={(e) => setParam('days', e.target.value)} className="rounded-md border border-slate-200 bg-white px-2 py-1 text-xs dark:border-slate-700 dark:bg-slate-800">
            {WINDOWS.map((d) => <option key={d} value={d}>{d} days</option>)}
          </select>
        </label>
      </div>

      {empty ? (
        <div className="rounded-xl border border-dashed border-slate-300 dark:border-slate-700">
          <EmptyState
            icon={Route}
            title="Create your first workflow"
            description="A workflow names a piece of AI work (a support bot, a code reviewer) and collects its runs, cost, quality and controls. Link it to a feature tag or a gateway alias and traffic is attributed automatically."
            action={canWrite ? <Link href={'/workflows/new'} className="inline-flex items-center gap-1 rounded-lg bg-indigo-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-indigo-700"><Sparkles className="h-4 w-4" aria-hidden="true" /> Start guided setup</Link> : undefined}
          />
        </div>
      ) : null}
      {canWrite && !empty && pageIds.length > 0 && (
        <div className="flex items-center gap-2 text-xs text-slate-500">
          <SelectBox checked={allOnPage} onChange={() => selection.setMany(pageIds, !allOnPage)} label="Select all workflows on this page" />
          <span>Select all on this page</span>
        </div>
      )}
      <BulkActionBar count={selection.ids.length} onClear={selection.clear}>
        <button type="button" onClick={() => void onBulk('archive')} className="inline-flex items-center gap-1 rounded-md border border-slate-200 bg-white px-2.5 py-1 text-xs font-medium hover:bg-slate-50 dark:border-slate-700 dark:bg-slate-900">
          <Archive className="h-3.5 w-3.5" aria-hidden /> Archive
        </button>
        <button type="button" onClick={() => void onBulk('restore')} className="inline-flex items-center gap-1 rounded-md border border-slate-200 bg-white px-2.5 py-1 text-xs font-medium hover:bg-slate-50 dark:border-slate-700 dark:bg-slate-900">
          <RotateCcw className="h-3.5 w-3.5" aria-hidden /> Restore
        </button>
      </BulkActionBar>
      <div className={empty ? 'hidden' : undefined}>
        <DataTable
          key={`${status}-${days}-${version}`}
          label="Workflows"
          urlPrefix="wf_"
          columns={columns}
          rowKey={(wf) => wf.id}
          fetchPage={fetchPage}
          searchPlaceholder="Search name or tag…"
          csvFileName="workflows.csv"
          emptyTitle="No workflows match"
          emptyDescription="Try another status or search."
          onRowClick={(wf) => router.push(routes.workflowsWorkflowId(wf.id))}
        />
      </div>

      <WorkflowSheet open={sheetOpen} onOpenChange={setSheetOpen} workflow={editing} onSaved={(wf) => {
        setVersion((v) => v + 1)
        if (!editing) router.push(routes.workflowsWorkflowId(wf.id))
      }} />
    </div>
  )
}

export default function WorkflowsPage() {
  return (
    <Suspense fallback={null}>
      <WorkflowsInner />
    </Suspense>
  )
}
