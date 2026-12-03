'use client'

import { EntityEmptyState } from '@/components/ui/empty-state'
import { useSession } from 'next-auth/react'
import { Suspense, useState, useEffect, useCallback } from 'react'
import { usePathname, useRouter, useSearchParams } from 'next/navigation'
import { toast } from 'sonner'
import { useRole } from '@/components/rbac/useRole'
import { Pause, Play, Trash2 } from 'lucide-react'
import { createAlertRule, updateAlertRule, deleteAlertRule, listAlertHistory, emailAnalyticsReport, bulkAlertRules, getAlertRulesPage, type BulkResult } from '@/lib/api'
import { DataTable, type DataTableColumn, type DataTableQuery } from '@/components/ui/data-table'
import { BulkActionBar, SelectBox, useSelection } from '@/components/ui/bulk-actions'
import { Time } from '@/components/ui/time'
import { withUndo } from '@/components/ui/undo-toast'
import type { AlertRule, AlertFiring } from '@/types/api'
import { ModalFrame } from '@/components/ui/modal-frame'
import { useConfirm } from '@/components/ui/confirm-dialog'
import { useFormErrors } from '@/lib/form-errors'
import { FieldError } from '@/components/ui/field-error'

const inputCls =
  'rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm text-slate-900 placeholder:text-slate-500 focus:outline-none focus:ring-2 focus:ring-blue-500'

function AlertRulesInner() {
  const { confirm, dialog: confirmDialog } = useConfirm()
  const { data: session } = useSession()
  const apiKey = (session as { apiKey?: string })?.apiKey
  const { canManageOrgSettings } = useRole()

  // The table pages, sorts and searches on the server (review Wave 3.5 #30) and re-mounts on
  // `version` after a change; `statusFilter` is active / paused / all.
  const [version, setVersion] = useState(0)
  const refresh = useCallback(() => setVersion((v) => v + 1), [])
  const router = useRouter()
  const pathname = usePathname()
  const params = useSearchParams()
  const statusParam = params.get('status')
  const statusFilter = statusParam === 'active' || statusParam === 'inactive' ? statusParam : 'all'
  const setStatusFilter = (value: 'active' | 'inactive' | 'all') => {
    const next = new URLSearchParams(params.toString())
    if (value === 'all') next.delete('status')
    else next.set('status', value)
    next.delete('ar_page')
    router.replace(`${pathname}${next.toString() ? `?${next}` : ''}`, { scroll: false })
  }
  const [pageIds, setPageIds] = useState<string[]>([])
  const [ruleCount, setRuleCount] = useState<number | null>(null)
  const selection = useSelection()
  const [alertHistory, setAlertHistory] = useState<AlertFiring[]>([])
  const alertForm = useFormErrors({ name: 'alert-new-name', threshold: 'alert-new-threshold', window_minutes: 'alert-new-window' })
  const editForm = useFormErrors({ name: 'alert-edit-name', threshold: 'alert-edit-threshold', window_minutes: 'alert-edit-window' })
  const [newAlertName, setNewAlertName] = useState('')
  const [newAlertMetric, setNewAlertMetric] = useState('error_rate')
  const [newAlertOperator, setNewAlertOperator] = useState('gt')
  const [newAlertThreshold, setNewAlertThreshold] = useState('')
  const [newAlertWindow, setNewAlertWindow] = useState('60')
  const [newAlertEmailEnabled, setNewAlertEmailEnabled] = useState(false)
  const [creatingAlert, setCreatingAlert] = useState(false)
  const [sendingReport, setSendingReport] = useState(false)
  const [editingRuleId, setEditingRuleId] = useState<string | null>(null)
  const [editAlertName, setEditAlertName] = useState('')
  const [editAlertMetric, setEditAlertMetric] = useState('error_rate')
  const [editAlertOperator, setEditAlertOperator] = useState('gt')
  const [editAlertThreshold, setEditAlertThreshold] = useState('')
  const [editAlertWindow, setEditAlertWindow] = useState('60')
  const [editAlertEmailEnabled, setEditAlertEmailEnabled] = useState(false)
  const [savingEdit, setSavingEdit] = useState(false)

  const load = useCallback(async () => {
    if (!apiKey || !canManageOrgSettings) return
    try {
      const historyData = await listAlertHistory(apiKey, 10)
      setAlertHistory(historyData.items)
    } catch (err) {
      console.error(err)
      toast.error('Failed to load alert rules')
    }
  }, [apiKey, canManageOrgSettings])

  useEffect(() => { load() }, [load])

  async function handleCreateAlert(e: React.FormEvent) {
    e.preventDefault()
    if (!apiKey) return
    const windowMin = parseInt(newAlertWindow, 10)
    if (!alertForm.check({
      name: !newAlertName.trim() && 'Enter a rule name',
      threshold: (newAlertThreshold === '' || Number.isNaN(Number(newAlertThreshold))) && 'Enter a threshold number',
      window_minutes: (Number.isNaN(windowMin) || windowMin < 5 || windowMin > 1440) && 'Enter a window between 5 and 1440 minutes',
    })) return
    setCreatingAlert(true)
    try {
      await createAlertRule(apiKey, {
        name: newAlertName.trim(),
        metric: newAlertMetric,
        operator: newAlertOperator,
        threshold: parseFloat(newAlertThreshold),
        window_minutes: parseInt(newAlertWindow, 10),
        email_enabled: newAlertEmailEnabled,
      })
      refresh()
      setNewAlertName('')
      setNewAlertThreshold('')
      setNewAlertEmailEnabled(false)
      toast.success('Alert rule created')
    } catch (err) {
      alertForm.fail(err, 'Failed to create alert rule')
    } finally {
      setCreatingAlert(false)
    }
  }

  async function handleToggleAlert(rule: AlertRule) {
    if (!apiKey) return
    try {
      const updated = await updateAlertRule(apiKey, rule.id, { is_active: !rule.is_active })
      refresh()
      toast.success(updated.is_active ? 'Rule enabled' : 'Rule disabled')
    } catch (err) {
      console.error(err)
      toast.error('Failed to update rule')
    }
  }

  async function handleDeleteAlert(ruleId: string) {
    if (!apiKey || !(await confirm({ title: 'Delete this alert rule?', description: 'It stops firing at once. This cannot be undone.', confirmLabel: 'Delete', destructive: true }))) return
    try {
      await deleteAlertRule(apiKey, ruleId)
      refresh()
      toast.success('Alert rule deleted')
    } catch (err) {
      console.error(err)
      toast.error('Failed to delete rule')
    }
  }

  function startEditing(rule: AlertRule) {
    setEditingRuleId(rule.id)
    setEditAlertName(rule.name)
    setEditAlertMetric(rule.metric)
    setEditAlertOperator(rule.operator)
    setEditAlertThreshold(String(rule.threshold))
    setEditAlertWindow(String(rule.window_minutes))
    setEditAlertEmailEnabled(rule.email_enabled)
  }

  function resetEditing() {
    setEditingRuleId(null)
    setEditAlertName('')
    setEditAlertMetric('error_rate')
    setEditAlertOperator('gt')
    setEditAlertThreshold('')
    setEditAlertWindow('60')
    setEditAlertEmailEnabled(false)
  }

  async function handleSaveEdit() {
    if (!apiKey || !editingRuleId) return
    const windowMin = parseInt(editAlertWindow, 10)
    if (!editForm.check({
      name: !editAlertName.trim() && 'Enter a rule name',
      threshold: (editAlertThreshold === '' || Number.isNaN(Number(editAlertThreshold))) && 'Enter a threshold number',
      window_minutes: (Number.isNaN(windowMin) || windowMin < 5 || windowMin > 1440) && 'Enter a window between 5 and 1440 minutes',
    })) return
    setSavingEdit(true)
    try {
      await updateAlertRule(apiKey, editingRuleId, {
        name: editAlertName.trim(),
        metric: editAlertMetric,
        operator: editAlertOperator,
        threshold: parseFloat(editAlertThreshold),
        window_minutes: parseInt(editAlertWindow, 10),
        email_enabled: editAlertEmailEnabled,
      })
      refresh()
      toast.success('Alert rule updated')
      resetEditing()
    } catch (err) {
      editForm.fail(err, 'Failed to update rule')
    } finally {
      setSavingEdit(false)
    }
  }

  const fetchRulesPage = useCallback(
    async (q: DataTableQuery) => {
      if (!apiKey) return { items: [], total: 0 }
      const page = await getAlertRulesPage(apiKey, statusFilter, q)
      setPageIds(page.items.map((r) => r.id))
      if (!q.q && statusFilter === 'all') setRuleCount(page.total)
      return page
    },
    [apiKey, statusFilter],
  )

  const reportBulk = (r: BulkResult, verb: string) => {
    if (r.failed.length) toast.error(`${r.failed.length} rule${r.failed.length === 1 ? '' : 's'} could not be ${verb}`, { description: r.failed.map((f) => f.detail).join('; ') })
  }

  // Enable and disable undo each other, so they run at once with Undo (review W2-C).
  async function handleBulkToggle(action: 'enable' | 'disable') {
    if (!apiKey || selection.ids.length === 0) return
    const ids = selection.ids
    let done: string[] = []
    const verb = action === 'enable' ? 'enabled' : 'paused'
    const ok = await withUndo({
      run: async () => {
        const r = await bulkAlertRules(apiKey, ids, action)
        done = r.updated
        reportBulk(r, verb)
      },
      undo: async () => reportBulk(await bulkAlertRules(apiKey, done, action === 'enable' ? 'disable' : 'enable'), 'restored'),
      message: `${ids.length} rule${ids.length === 1 ? '' : 's'} ${verb}`,
      onChange: refresh,
    })
    if (ok) selection.clear()
  }

  // Delete is permanent: confirm first, no undo.
  async function handleBulkDelete() {
    if (!apiKey || selection.ids.length === 0) return
    const n = selection.ids.length
    if (!(await confirm({ title: `Delete ${n} alert rule${n === 1 ? '' : 's'}?`, description: 'They stop firing at once. This cannot be undone.', confirmLabel: 'Delete', destructive: true }))) return
    try {
      const r = await bulkAlertRules(apiKey, selection.ids, 'delete')
      reportBulk(r, 'deleted')
      if (r.updated.length) toast.success(`${r.updated.length} rule${r.updated.length === 1 ? '' : 's'} deleted`)
      selection.clear()
      refresh()
    } catch (err) {
      toast.error(err instanceof Error ? err.message : 'Failed to delete rules')
    }
  }

  const allOnPage = pageIds.length > 0 && pageIds.every((id) => selection.selected.has(id))
  const columns: DataTableColumn<AlertRule>[] = [
    {
      key: 'select',
      header: 'Select',
      value: () => '',
      render: (rule) => <SelectBox checked={selection.selected.has(rule.id)} onChange={() => selection.toggle(rule.id)} label={`Select alert rule ${rule.name}`} />,
    },
    { key: 'name', header: 'Name', sortable: true, render: (rule) => <span className="font-medium text-slate-950 dark:text-slate-100">{rule.name}</span> },
    { key: 'metric', header: 'Metric', sortable: true, render: (rule) => <span className="font-mono text-xs">{rule.metric}</span> },
    { key: 'threshold', header: 'Condition', sortable: true, value: (rule) => `${rule.operator === 'gt' ? '>' : '<'} ${rule.threshold}` },
    { key: 'window_minutes', header: 'Window', sortable: true, value: (rule) => rule.window_minutes, render: (rule) => `${rule.window_minutes}m` },
    { key: 'email_enabled', header: 'Email', value: (rule) => (rule.email_enabled ? 'On' : 'Off') },
    {
      key: 'is_active',
      header: 'Status',
      sortable: true,
      value: (rule) => (rule.is_active ? 'Active' : 'Paused'),
      render: (rule) => (
        <button onClick={() => handleToggleAlert(rule)} aria-label={`${rule.is_active ? 'Active' : 'Paused'}: ${rule.name}, select to ${rule.is_active ? 'pause' : 'resume'}`} className={`rounded px-2 py-0.5 text-xs font-medium ${rule.is_active ? 'bg-green-100 text-green-700 dark:bg-green-950 dark:text-green-300' : 'bg-slate-100 text-slate-600 dark:bg-slate-800 dark:text-slate-300'}`}>
          {rule.is_active ? 'Active' : 'Paused'}
        </button>
      ),
    },
    { key: 'created_at', header: 'Created', sortable: true, defaultHidden: true, value: (rule) => rule.created_at, render: (rule) => <Time iso={rule.created_at} /> },
    {
      key: 'actions',
      header: 'Actions',
      value: () => '',
      render: (rule) => (
        <div className="flex items-center gap-3">
          <button onClick={() => startEditing(rule)} aria-label={`Edit alert rule ${rule.name}`} className="text-xs text-blue-600 hover:underline">Edit</button>
          <button onClick={() => handleDeleteAlert(rule.id)} aria-label={`Delete alert rule ${rule.name}`} className="text-xs text-red-500 hover:underline">Delete</button>
        </div>
      ),
    },
  ]

  async function handleSendReport() {
    if (!apiKey) return
    setSendingReport(true)
    try {
      const result = await emailAnalyticsReport(apiKey, 7)
      toast.success(`Report sent to ${result.recipients} recipient${result.recipients !== 1 ? 's' : ''}`)
    } catch (err) {
      console.error(err)
      toast.error('Failed to send report')
    } finally {
      setSendingReport(false)
    }
  }

  if (!canManageOrgSettings) {
    return (
      <div className="p-8">
        <h1 className="text-2xl font-bold text-slate-950">Alert Rules</h1>
        <p className="mt-4 text-sm text-slate-500">Alert rule management is an organization-admin function.</p>
      </div>
    )
  }

  return (
    <div className="mx-auto max-w-6xl space-y-6 p-8">
      <div>
        <h1 className="text-2xl font-bold text-slate-950">Alert Rules</h1>
        <p className="mt-1 text-sm text-slate-600">Fire Slack notifications when a metric crosses a threshold. Evaluated every 5 minutes.</p>
      </div>






      <form onSubmit={handleCreateAlert} noValidate className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
        <div className="grid min-w-0 gap-1">
          <label htmlFor="alert-new-name" className="text-[11px] font-medium text-slate-600 dark:text-slate-300">Rule name</label>
          <input id="alert-new-name" autoComplete="off" {...alertForm.field('name')} className={inputCls} placeholder="e.g. High error rate" value={newAlertName} onChange={(e) => setNewAlertName(e.target.value)} required />
          <FieldError form={alertForm} name="name" />
        </div>
        <label className="grid min-w-0 gap-1">
          <span className="text-[11px] font-medium text-slate-600 dark:text-slate-300">New alert metric</span>
          <select className={inputCls} value={newAlertMetric} onChange={(e) => setNewAlertMetric(e.target.value)}>
            <option value="error_rate">Error Rate</option>
            <option value="p95_latency">P95 Latency (ms)</option>
            <option value="avg_score">Avg Score</option>
            <option value="spend_velocity">Spend Velocity ($)</option>
            <option value="model_availability">Model Availability (%)</option>
            <option value="gateway_overhead_p95">Gateway Overhead P95 (ms)</option>
            <option value="budget_utilization">Budget Utilization (%)</option>
            <option value="budget_breach_count">Budget Breach Count</option>
          </select>
        </label>
        <div className="flex gap-2">
          <label className="grid min-w-0 gap-1 w-24">
            <span className="text-[11px] font-medium text-slate-600 dark:text-slate-300">New alert operator</span>
            <select className={`${inputCls} w-24`} value={newAlertOperator} onChange={(e) => setNewAlertOperator(e.target.value)}>
              <option value="gt">&gt; (above)</option>
              <option value="lt">&lt; (below)</option>
            </select>
          </label>
          <div className="grid min-w-0 gap-1 flex-1">
            <label htmlFor="alert-new-threshold" className="text-[11px] font-medium text-slate-600 dark:text-slate-300">Threshold</label>
            <input className={`${inputCls} flex-1`} type="number" step="any" min="0" placeholder="Threshold" id="alert-new-threshold" {...alertForm.field('threshold')} value={newAlertThreshold} onChange={(e) => setNewAlertThreshold(e.target.value)} required />
            <FieldError form={alertForm} name="threshold" />
          </div>
        </div>
        <div className="flex items-center gap-2">
          <div className="grid min-w-0 gap-1 w-24">
            <label htmlFor="alert-new-window" className="text-[11px] font-medium text-slate-600 dark:text-slate-300">Window (minutes)</label>
            <input id="alert-new-window" {...alertForm.field('window_minutes')} className={`${inputCls} w-24`} type="number" min="5" max="1440" placeholder="60" value={newAlertWindow} onChange={(e) => setNewAlertWindow(e.target.value)} />
            <FieldError form={alertForm} name="window_minutes" />
          </div>
        </div>
        <label className="flex cursor-pointer items-center gap-2 text-sm text-slate-700">
          <input
            type="checkbox"
            checked={newAlertEmailEnabled}
            onChange={(e) => setNewAlertEmailEnabled(e.target.checked)}
            className="rounded border-slate-300"
          />
          Email workspace admins
        </label>
        <button type="submit" disabled={creatingAlert} className="rounded-lg bg-blue-600 px-4 py-1.5 text-sm font-semibold text-white hover:bg-blue-700 disabled:opacity-50">
          {creatingAlert ? 'Creating…' : 'Add Rule'}
        </button>
      </form>

      <div className="flex flex-wrap items-center gap-3">
        <div role="group" aria-label="Status filter" className="flex gap-1">
          {([['all', 'All'], ['active', 'Active'], ['inactive', 'Paused']] as const).map(([value, label]) => (
            <button key={value} type="button" aria-pressed={statusFilter === value} onClick={() => { setStatusFilter(value); selection.clear() }}
              className={`rounded-md px-2.5 py-1 text-xs font-medium ${statusFilter === value ? 'bg-blue-600 text-white' : 'border border-slate-200 text-slate-600 dark:border-slate-700 dark:text-slate-300'}`}>
              {label}
            </button>
          ))}
        </div>
        {pageIds.length > 0 && (
          <div className="flex items-center gap-2 text-xs text-slate-500">
            <SelectBox checked={allOnPage} onChange={() => selection.setMany(pageIds, !allOnPage)} label="Select all alert rules on this page" />
            <span>Select all on this page</span>
          </div>
        )}
      </div>
      <BulkActionBar count={selection.ids.length} onClear={selection.clear}>
        <button type="button" onClick={() => void handleBulkToggle('enable')} className="inline-flex items-center gap-1 rounded-md border border-slate-200 bg-white px-2.5 py-1 text-xs font-medium hover:bg-slate-50 dark:border-slate-700 dark:bg-slate-900">
          <Play className="h-3.5 w-3.5" aria-hidden /> Enable
        </button>
        <button type="button" onClick={() => void handleBulkToggle('disable')} className="inline-flex items-center gap-1 rounded-md border border-slate-200 bg-white px-2.5 py-1 text-xs font-medium hover:bg-slate-50 dark:border-slate-700 dark:bg-slate-900">
          <Pause className="h-3.5 w-3.5" aria-hidden /> Pause
        </button>
        <button type="button" onClick={() => void handleBulkDelete()} className="inline-flex items-center gap-1 rounded-md border border-red-200 bg-white px-2.5 py-1 text-xs font-medium text-red-600 hover:bg-red-50 dark:border-red-900 dark:bg-slate-900 dark:text-red-300">
          <Trash2 className="h-3.5 w-3.5" aria-hidden /> Delete
        </button>
      </BulkActionBar>
      {apiKey && (
        <DataTable
          key={`${statusFilter}-${version}`}
          label="Alert rules"
          urlPrefix="ar_"
          columns={columns}
          rowKey={(rule) => rule.id}
          fetchPage={fetchRulesPage}
          searchPlaceholder="Search name or metric…"
          csvFileName="alert-rules.csv"
          emptyTitle="No rules match"
          empty={ruleCount === 0 ? <div className="rounded-xl border border-dashed border-slate-300 dark:border-slate-700"><EntityEmptyState kind="alert_rules" canCreate={false} compact /></div> : undefined}
        />
      )}

      {alertHistory.length > 0 && (
        <div>
          <h3 className="mb-2 text-sm font-medium text-slate-800">Recent Firings</h3>
          <div role="region" aria-label="Recent Firings (scrollable)" tabIndex={0} className="overflow-x-auto rounded-xl border border-slate-300 bg-white/90 shadow-sm dark:border-slate-700 dark:bg-slate-900">
            <table className="w-full text-xs">
              <thead className="bg-slate-50 uppercase text-slate-600 dark:bg-slate-800 dark:text-slate-300">
                <tr>
                  <th className="px-3 py-2 text-left">Rule</th>
                  <th className="px-3 py-2 text-left">Value</th>
                  <th className="px-3 py-2 text-left">Fired At</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-200">
                {alertHistory.map((f) => (
                  <tr key={f.id} className="text-slate-800 hover:bg-blue-50/45 dark:text-slate-200 dark:hover:bg-slate-800">
                    <td className="px-3 py-2 font-medium text-slate-950">{f.rule_name}</td>
                    <td className="px-3 py-2 font-mono text-slate-700">{parseFloat(f.metric_value).toFixed(4)}</td>
                    <td className="px-3 py-2 text-slate-600"><Time iso={f.fired_at} /></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* Email Reports card */}
      <div className="rounded-xl border border-slate-300 bg-white/90 p-5 shadow-sm dark:border-slate-700 dark:bg-slate-900">
        <h3 className="mb-1 text-sm font-semibold text-slate-950">Email Reports</h3>
        <p className="mb-4 text-xs text-slate-600">
          Scheduled analytics reports are managed by Platform Admins in Settings {'->'} Email. Org admins can still send an on-demand
          workspace report from here.
        </p>
        <button
          onClick={handleSendReport}
          disabled={sendingReport}
          className="rounded-lg bg-blue-600 px-4 py-1.5 text-sm font-semibold text-white hover:bg-blue-700 disabled:opacity-50"
        >
          {sendingReport ? 'Sending…' : 'Send Report Now'}
        </button>
      </div>
      {editingRuleId && (
        <ModalFrame onClose={resetEditing} className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4">
          <div className="w-full max-w-xl space-y-4 rounded-2xl bg-white p-6 shadow-xl dark:bg-slate-900">
            <div>
              <h2 className="text-lg font-semibold text-slate-950 dark:text-white">Edit alert rule</h2>
              <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">
                Update thresholds and delivery settings without leaving the governance workflow.
              </p>
            </div>
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <div className="grid min-w-0 gap-1">
                <label htmlFor="alert-edit-name" className="text-[11px] font-medium text-slate-600 dark:text-slate-300">Rule name</label>
                <input id="alert-edit-name" autoComplete="off" {...editForm.field('name')} className={inputCls} value={editAlertName} onChange={(e) => setEditAlertName(e.target.value)} />
                <FieldError form={editForm} name="name" />
              </div>
              <label className="grid min-w-0 gap-1">
                <span className="text-[11px] font-medium text-slate-600 dark:text-slate-300">Metric</span>
              <select className={inputCls} value={editAlertMetric} onChange={(e) => setEditAlertMetric(e.target.value)}>
                <option value="error_rate">Error Rate</option>
                <option value="p95_latency">P95 Latency (ms)</option>
                <option value="avg_score">Avg Score</option>
                <option value="spend_velocity">Spend Velocity ($)</option>
                <option value="model_availability">Model Availability (%)</option>
                <option value="gateway_overhead_p95">Gateway Overhead P95 (ms)</option>
                <option value="budget_utilization">Budget Utilization (%)</option>
                <option value="budget_breach_count">Budget Breach Count</option>
              </select>
              </label>
              <div className="flex items-start gap-2">
                <label className="grid gap-1">
                  <span className="text-[11px] font-medium text-slate-600 dark:text-slate-300">Condition</span>
                <select className={`${inputCls} w-24`} value={editAlertOperator} onChange={(e) => setEditAlertOperator(e.target.value)}>
                  <option value="gt">&gt; (above)</option>
                  <option value="lt">&lt; (below)</option>
                </select>
                </label>
                <div className="grid min-w-0 flex-1 gap-1">
                  <label htmlFor="alert-edit-threshold" className="text-[11px] font-medium text-slate-600 dark:text-slate-300">Threshold</label>
                  <input id="alert-edit-threshold" {...editForm.field('threshold')} className={inputCls} type="number" step="any" min="0" value={editAlertThreshold} onChange={(e) => setEditAlertThreshold(e.target.value)} />
                  <FieldError form={editForm} name="threshold" />
                </div>
              </div>
              <div className="grid min-w-0 gap-1">
                <label htmlFor="alert-edit-window" className="text-[11px] font-medium text-slate-600 dark:text-slate-300">Window (minutes)</label>
                <input id="alert-edit-window" {...editForm.field('window_minutes')} className={`${inputCls} w-24`} type="number" min="5" max="1440" value={editAlertWindow} onChange={(e) => setEditAlertWindow(e.target.value)} />
                <FieldError form={editForm} name="window_minutes" />
              </div>
              <label className="flex cursor-pointer items-center gap-2 text-sm text-slate-700">
                <input type="checkbox" checked={editAlertEmailEnabled} onChange={(e) => setEditAlertEmailEnabled(e.target.checked)} className="rounded border-slate-300" />
                Email workspace admins
              </label>
            </div>
            <div className="flex justify-end gap-2">
              <button onClick={resetEditing} className="rounded-lg border border-slate-300 px-4 py-2 text-sm text-slate-700 hover:bg-slate-50 dark:border-slate-600 dark:text-slate-300 dark:hover:bg-slate-800">
                Cancel
              </button>
              <button onClick={handleSaveEdit} disabled={savingEdit} className="rounded-lg bg-blue-600 px-4 py-2 text-sm font-semibold text-white hover:bg-blue-700 disabled:opacity-50">
                {savingEdit ? 'Saving...' : 'Save changes'}
              </button>
            </div>
          </div>
        </ModalFrame>
      )}
      {confirmDialog}
    </div>
  )
}

/** Suspense: the status filter reads useSearchParams. */
export default function AlertRulesPage() {
  return (
    <Suspense fallback={null}>
      <AlertRulesInner />
    </Suspense>
  )
}
