'use client'

import { Suspense, useCallback, useEffect, useState } from 'react'
import Link from 'next/link'
import { usePathname, useRouter, useSearchParams } from 'next/navigation'
import { useSession } from 'next-auth/react'
import { toast } from 'sonner'
import { AlertTriangle, Landmark, ShieldCheck } from 'lucide-react'
import { PageHeader } from '@/components/ui/page-header'
import { DataTable, type DataTableColumn, type DataTableQuery } from '@/components/ui/data-table'
import { EmptyState } from '@/components/ui/empty-state'
import { SectionError } from '@/components/ui/async-card'
import { Time } from '@/components/ui/time'
import { LedgerVerifyBadge, ledgerVerifySummary } from '@/components/ledger/LedgerVerifyBadge'
import { useRole } from '@/components/rbac/useRole'
import {
  getLedgerAnchorStatus,
  getTenantLedgerPage,
  verifyTenantLedgerSnapshot,
  type LedgerAnchorStatus,
  type TenantLedgerSnapshot,
} from '@/lib/api'
import { formatCost } from '@/lib/utils'
import type { LedgerVerifyResult } from '@/types/api'

const selectCls = 'rounded-md border border-slate-200 bg-white px-2 py-1 text-xs text-slate-800 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100'

function anchorLabel(s: TenantLedgerSnapshot): { text: string; cls: string } {
  if (s.anchor_uri) {
    return s.anchor_locked
      ? { text: 'anchored · locked', cls: 'bg-green-100 text-green-700 dark:bg-green-900 dark:text-green-300' }
      : { text: 'anchored · no lock', cls: 'bg-amber-100 text-amber-700 dark:bg-amber-900/60 dark:text-amber-300' }
  }
  if (s.entry_count == null) return { text: 'legacy', cls: 'bg-slate-100 text-slate-600 dark:bg-slate-800 dark:text-slate-300' }
  return { text: 'not anchored', cls: 'bg-amber-100 text-amber-700 dark:bg-amber-900/60 dark:text-amber-300' }
}

/**
 * The org's cost ledger (review ui-fixes #11, Wave 3.5 #12): every workspace's sealed daily
 * snapshots, their off-box anchor state, and on-demand verification. Read-only: the daily worker
 * seals and anchors; platform admins can seal or anchor by hand under Platform Settings › Compliance.
 * Org admins, managers, billing admins and auditors see every workspace in the org; a workspace
 * admin sees the workspaces they administer (the API enforces the same scope).
 */
function LedgerInner() {
  const { data: session } = useSession()
  const apiKey = (session as { apiKey?: string } | null)?.apiKey ?? ''
  const { isPlatformAdmin } = useRole()
  const router = useRouter()
  const pathname = usePathname()
  const params = useSearchParams()
  const workspaceId = params.get('workspace_id') ?? ''
  const anchored = (params.get('anchored') ?? '') as '' | 'true' | 'false'

  const [status, setStatus] = useState<LedgerAnchorStatus | null>(null)
  const [statusError, setStatusError] = useState<string | null>(null)
  const [verify, setVerify] = useState<Record<string, LedgerVerifyResult>>({})
  const [verifying, setVerifying] = useState<string | null>(null)

  useEffect(() => {
    if (!apiKey) return
    getLedgerAnchorStatus(apiKey)
      .then((s) => { setStatus(s); setStatusError(null) })
      .catch((e: unknown) => setStatusError(e instanceof Error ? e.message : 'Failed to load the ledger'))
  }, [apiKey])

  const setParam = (key: string, value: string) => {
    const next = new URLSearchParams(params.toString())
    if (value) next.set(key, value)
    else next.delete(key)
    next.delete('lg_page')
    router.replace(`${pathname}${next.toString() ? `?${next}` : ''}`, { scroll: false })
  }

  const fetchPage = useCallback(
    (q: DataTableQuery) =>
      getTenantLedgerPage(apiKey, { workspace_id: workspaceId || undefined, anchored: anchored || undefined }, q),
    [apiKey, workspaceId, anchored],
  )

  async function onVerify(s: TenantLedgerSnapshot) {
    const id = `${s.workspace_id}:${s.snapshot_date}`
    setVerifying(id)
    try {
      const r = await verifyTenantLedgerSnapshot(apiKey, s.workspace_id, s.snapshot_date)
      setVerify((prev) => ({ ...prev, [id]: r }))
      const msg = `${s.workspace_name ?? 'Workspace'} ${s.snapshot_date}: ${ledgerVerifySummary(r)}`
      if (r.status === 'ok' || r.status === 'late_data') toast.success(msg)
      else if (r.status === 'tampered') toast.error(msg)
      else toast.warning(msg)
    } catch (e) {
      toast.error(e instanceof Error ? e.message : 'Verification failed')
    } finally {
      setVerifying(null)
    }
  }

  const columns: DataTableColumn<TenantLedgerSnapshot>[] = [
    { key: 'snapshot_date', header: 'Day', value: (s) => s.snapshot_date, render: (s) => <span className="font-medium">{s.snapshot_date}</span> },
    { key: 'workspace_name', header: 'Workspace', value: (s) => s.workspace_name ?? s.workspace_id },
    { key: 'total_cost_usd', header: 'Cost', value: (s) => Number(s.total_cost_usd), render: (s) => formatCost(s.total_cost_usd), className: 'font-mono' },
    { key: 'call_count', header: 'Calls', value: (s) => s.call_count },
    { key: 'entry_count', header: 'Sealed rows', defaultHidden: true, value: (s) => s.entry_count ?? '' },
    { key: 'hash', header: 'Hash', value: (s) => s.hash, render: (s) => <code title={s.hash} className="text-[11px]">{s.hash.slice(0, 12)}…</code> },
    { key: 'sealed_at', header: 'Sealed', value: (s) => s.sealed_at ?? '', render: (s) => <Time iso={s.sealed_at} /> },
    {
      key: 'anchor',
      header: 'Off-box anchor',
      value: (s) => anchorLabel(s).text,
      render: (s) => {
        const a = anchorLabel(s)
        return <span title={s.anchor_uri ?? undefined} className={`rounded px-2 py-0.5 text-xs ${a.cls}`}>{a.text}</span>
      },
    },
    {
      key: 'tsa_time',
      header: 'Trusted timestamp',
      value: (s) => s.tsa_time ?? '',
      render: (s) =>
        s.tsa_time ? (
          <span title={s.tsa_signer ?? undefined}>
            <Time iso={s.tsa_time} />
          </span>
        ) : (
          <span className="text-xs text-gray-400">—</span>
        ),
    },
    { key: 'anchored_at', header: 'Anchored', defaultHidden: true, value: (s) => s.anchored_at ?? '', render: (s) => <Time iso={s.anchored_at} /> },
    {
      key: 'verify',
      header: 'Verify',
      value: (s) => verify[`${s.workspace_id}:${s.snapshot_date}`]?.status ?? '',
      render: (s) => {
        const id = `${s.workspace_id}:${s.snapshot_date}`
        const result = verify[id]
        return (
          <div className="flex items-center gap-2">
            {result && <LedgerVerifyBadge result={result} />}
            <button
              type="button"
              onClick={() => void onVerify(s)}
              disabled={verifying === id}
              aria-label={`Verify the ${s.snapshot_date} snapshot of ${s.workspace_name ?? 'this workspace'}`}
              className="rounded border border-slate-300 px-2 py-0.5 text-xs hover:bg-slate-50 disabled:opacity-50 dark:border-slate-600 dark:hover:bg-slate-800"
            >
              {verifying === id ? 'Verifying…' : result ? 'Again' : 'Verify'}
            </button>
          </div>
        )
      },
    },
  ]

  const totals = status?.workspaces.reduce(
    (acc, w) => ({ sealed: acc.sealed + w.sealed_count, anchored: acc.anchored + w.anchored_count, unanchored: acc.unanchored + w.unanchored_count }),
    { sealed: 0, anchored: 0, unanchored: 0 },
  )
  const noTarget = status?.workspaces.filter((w) => !w.backup_target_configured && w.sealed_count > 0) ?? []

  return (
    <div className="space-y-5">
      <PageHeader
        icon={Landmark}
        title="Ledger"
        description="Tamper-evident daily cost snapshots for your workspaces: sealed, anchored off-box, and verifiable on demand."
        actions={
          isPlatformAdmin ? (
            <Link href="/settings?tab=compliance" className="rounded-lg border border-slate-200 px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50 dark:border-slate-700 dark:text-slate-200 dark:hover:bg-slate-800">
              Seal or anchor (Platform Settings)
            </Link>
          ) : undefined
        }
      />

      {statusError ? (
        <SectionError message={statusError.includes('API 403') ? 'Your role has no ledger access. Ask an org admin, auditor or billing admin.' : statusError} />
      ) : (
        <>
          <section aria-label="Ledger coverage" className="grid grid-cols-2 gap-2 sm:grid-cols-4">
            {[
              { label: 'Workspaces', value: status ? status.workspaces.length : '—' },
              { label: 'Sealed days', value: totals ? totals.sealed : '—' },
              { label: 'Anchored off-box', value: totals ? totals.anchored : '—' },
              { label: 'Waiting for anchor', value: totals ? totals.unanchored : '—' },
            ].map((t) => (
              <div key={t.label} className="rounded-xl border border-slate-200 bg-white px-3 py-2.5 dark:border-slate-700 dark:bg-slate-900">
                <p className="text-[11px] font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400">{t.label}</p>
                <p className="mt-0.5 text-lg font-semibold text-slate-950 dark:text-slate-50">{t.value.toLocaleString()}</p>
              </div>
            ))}
          </section>

          {noTarget.length > 0 && (
            <div role="note" className="flex items-start gap-2 rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-900 dark:border-amber-900/60 dark:bg-amber-950/30 dark:text-amber-200">
              <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
              <span>
                {noTarget.map((w) => w.workspace_name ?? w.workspace_id).join(', ')} {noTarget.length === 1 ? 'has' : 'have'} no backup target, so sealed days can&apos;t be anchored off-box. A platform admin sets it under Platform Settings › Backups.
              </span>
            </div>
          )}

          {status && status.workspaces.length > 0 && (
            <DataTable
              label="Anchor status by workspace"
              urlPrefix="ws_"
              pageSize={10}
              rows={status.workspaces}
              rowKey={(w) => w.workspace_id}
              csvFileName="ledger-anchor-status.csv"
              columns={[
                { key: 'workspace_name', header: 'Workspace', sortable: true, value: (w) => w.workspace_name ?? w.workspace_id },
                { key: 'sealed_count', header: 'Sealed days', sortable: true, value: (w) => w.sealed_count },
                { key: 'anchored_count', header: 'Anchored', sortable: true, value: (w) => w.anchored_count },
                { key: 'unanchored_count', header: 'Waiting', sortable: true, value: (w) => w.unanchored_count },
                { key: 'locked_count', header: 'Object Lock', sortable: true, value: (w) => w.locked_count, defaultHidden: true },
                { key: 'latest_snapshot_date', header: 'Latest day', sortable: true, value: (w) => w.latest_snapshot_date ?? '' },
                { key: 'latest_anchored_at', header: 'Last anchor', sortable: true, value: (w) => w.latest_anchored_at ?? '', render: (w) => <Time iso={w.latest_anchored_at} /> },
                {
                  key: 'backup_target_configured',
                  header: 'Backup target',
                  value: (w) => (w.backup_target_configured ? 'yes' : 'no'),
                  render: (w) => (w.backup_target_configured ? <span className="text-xs text-green-700 dark:text-green-300">configured</span> : <span className="text-xs text-amber-700 dark:text-amber-300">none</span>),
                },
              ]}
            />
          )}

          <div className="flex flex-wrap items-center gap-3">
            <label className="flex items-center gap-1.5 text-xs text-slate-600 dark:text-slate-300">
              Workspace
              <select aria-label="Workspace" value={workspaceId} onChange={(e) => setParam('workspace_id', e.target.value)} className={selectCls}>
                <option value="">All in scope</option>
                {status?.workspaces.map((w) => <option key={w.workspace_id} value={w.workspace_id}>{w.workspace_name ?? w.workspace_id}</option>)}
              </select>
            </label>
            <label className="flex items-center gap-1.5 text-xs text-slate-600 dark:text-slate-300">
              Anchor
              <select aria-label="Anchor state" value={anchored} onChange={(e) => setParam('anchored', e.target.value)} className={selectCls}>
                <option value="">Any</option>
                <option value="true">Anchored</option>
                <option value="false">Not anchored</option>
              </select>
            </label>
          </div>

          {apiKey && (
            <DataTable
              key={`${workspaceId}|${anchored}`}
              label="Ledger snapshots"
              urlPrefix="lg_"
              searchable={false}
              columns={columns}
              rowKey={(s) => s.id}
              fetchPage={fetchPage}
              csvFileName="ledger-snapshots.csv"
              emptyTitle="No sealed days match"
              empty={
                <EmptyState
                  icon={ShieldCheck}
                  title="No sealed days yet"
                  description="The daily worker seals each workspace's previous day of model spend and anchors it off-box. Snapshots appear here the day after traffic starts."
                  compact
                />
              }
            />
          )}
        </>
      )}
    </div>
  )
}

export default function LedgerPage() {
  return (
    <Suspense fallback={null}>
      <LedgerInner />
    </Suspense>
  )
}
