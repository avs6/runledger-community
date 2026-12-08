'use client'

import { useCallback, useEffect, useState } from 'react'
import { AsyncCard } from '@/components/ui/async-card'
import { useConfirm } from '@/components/ui/confirm-dialog'
import { DataTable, type DataTableColumn } from '@/components/ui/data-table'
import { apiErrorMessage, discardGatewayWriteDeadLetter, listGatewayWriteDeadLetters, replayGatewayWriteDeadLetter } from '@/lib/api'
import type { GatewayWriteDeadLetter, GatewayWriteStreamStatus } from '@/types/api'

const STATE_CLASS: Record<string, string> = {
  ok: 'bg-status-success/10 text-status-success',
  idle: 'bg-status-neutral/10 text-status-neutral',
  unknown: 'bg-status-neutral/10 text-status-neutral',
  stale: 'bg-status-warning/10 text-status-warning',
  behind: 'bg-status-warning/10 text-status-warning',
  degraded: 'bg-status-error/10 text-status-error',
}

const num = (n: number | null | undefined) => (n == null ? '—' : n.toLocaleString())

/**
 * W5-D: gateway-rs queues finalize, route-result and mirror writes on a Redis stream and
 * the gateway writer records them. Shows how far behind the writer is, writes waiting
 * for a retry, dead letters (with replay / discard) and how often the gateway fell back
 * to calling the API synchronously. Dead letters are read and resolved only: they are
 * created by the writer, never by hand, so there is no create or edit.
 */
export function GatewayWritesCard({ apiKey, status, refreshKey }: { apiKey: string; status: GatewayWriteStreamStatus | undefined; refreshKey: string | undefined }) {
  const [items, setItems] = useState<GatewayWriteDeadLetter[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState<string | null>(null)
  const { confirm, dialog } = useConfirm()
  const deadLetters = status?.dead_letters ?? 0

  const load = useCallback(async () => {
    if (!apiKey) return
    try {
      setItems((await listGatewayWriteDeadLetters(apiKey)).items)
      setError(null)
    } catch (err) {
      setError(apiErrorMessage(err, 'Could not load dead letters'))
    }
  }, [apiKey])

  useEffect(() => {
    if (deadLetters > 0) void load()
    else setItems([])
  }, [load, deadLetters, refreshKey])

  const act = useCallback(
    async (row: GatewayWriteDeadLetter, action: 'replay' | 'discard') => {
      if (action === 'discard') {
        const ok = await confirm({
          title: 'Discard this write?',
          description: 'Its spend and run will never be recorded and its pending budget spend is released. This cannot be undone.',
          confirmLabel: 'Discard',
          destructive: true,
        })
        if (!ok) return
      }
      setBusy(row.id)
      try {
        if (action === 'replay') await replayGatewayWriteDeadLetter(apiKey, row.id)
        else await discardGatewayWriteDeadLetter(apiKey, row.id)
        setItems((prev) => prev?.filter((r) => r.id !== row.id) ?? null)
        setError(null)
      } catch (err) {
        setError(apiErrorMessage(err, `Could not ${action} the write`))
      } finally {
        setBusy(null)
      }
    },
    [apiKey, confirm],
  )

  const columns: DataTableColumn<GatewayWriteDeadLetter>[] = [
    { key: 'failed_at', header: 'Failed', sortable: true, render: (r) => (r.failed_at ? new Date(r.failed_at).toLocaleString() : '—') },
    { key: 'kind', header: 'Kind' },
    { key: 'attempts', header: 'Attempts' },
    { key: 'error', header: 'Error', render: (r) => <span title={r.error ?? undefined} className="line-clamp-2 max-w-md break-all text-status-error">{r.error ?? '—'}</span> },
    { key: 'request_id', header: 'Request', render: (r) => <code className="text-xs">{r.request_id ?? '—'}</code> },
    { key: 'event_id', header: 'Event', defaultHidden: true },
    {
      key: 'id',
      header: 'Actions',
      render: (r) => (
        <div className="flex gap-2">
          <button type="button" disabled={busy === r.id} onClick={() => void act(r, 'replay')}
            className="rounded border border-slate-200 px-2 py-0.5 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50 dark:border-slate-700 dark:text-slate-200 dark:hover:bg-slate-800">
            Replay
          </button>
          <button type="button" disabled={busy === r.id} onClick={() => void act(r, 'discard')}
            className="rounded border border-rose-200 px-2 py-0.5 text-xs font-medium text-rose-700 hover:bg-rose-50 disabled:opacity-50 dark:border-rose-900/50 dark:text-rose-300 dark:hover:bg-rose-950/30">
            Discard
          </button>
        </div>
      ),
    },
  ]

  const tiles: [string, string][] = status
    ? [
        ['Waiting (lag)', num(status.lag)],
        ['Delivered, not written', num(status.pending)],
        ['Oldest pending', status.oldest_pending_age_seconds == null ? '—' : `${Math.round(status.oldest_pending_age_seconds)} s`],
        ['Dead letters', num(status.dead_letters)],
        ['Writers', num(status.consumers.length)],
        ['Sync fallbacks (1 h)', `${num(status.sync_fallbacks_1h)} of ${num((status.sync_fallbacks_1h ?? 0) + (status.stream_writes_1h ?? 0))}`],
      ]
    : []

  return (
    <AsyncCard
      title="Gateway writes"
      description="Finalize, route-result and mirror writes gateway-rs queues on a Redis stream for runledger-gateway-writer. Sync fallbacks are requests the gateway wrote through the API directly because the stream was unavailable."
      loading={!status}
      error={null}
      actions={status && <span className={`inline-flex rounded-full px-2 py-0.5 text-[11px] font-semibold ${STATE_CLASS[status.status] ?? STATE_CLASS.unknown}`}>{status.status}</span>}
    >
      {dialog}
      {status && (
        <div className="space-y-3">
          <div className="grid grid-cols-2 gap-3 text-sm sm:grid-cols-3 lg:grid-cols-6">
            {tiles.map(([label, value]) => (
              <div key={label} className="rounded-lg border border-slate-200 px-3 py-2 dark:border-slate-700">
                <div className="text-xs text-slate-500 dark:text-slate-400">{label}</div>
                <div className="mt-1 font-semibold text-slate-900 dark:text-slate-100">{value}</div>
              </div>
            ))}
          </div>
          {error && <p role="alert" className="text-xs text-status-error">{error}</p>}
          {deadLetters > 0 && items && (
            <DataTable label="Dead-lettered gateway writes" rows={items} columns={columns} rowKey={(r) => r.id} urlPrefix="gw_" searchable={false} />
          )}
        </div>
      )}
    </AsyncCard>
  )
}
