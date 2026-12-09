'use client'

import { useCallback, useEffect, useState } from 'react'
import { useSession } from 'next-auth/react'
import Link from 'next/link'
import { Activity, RefreshCw } from 'lucide-react'
import { useRole } from '@/components/rbac/useRole'
import { AsyncCard, SectionError } from '@/components/ui/async-card'
import { DataTable, type DataTableColumn } from '@/components/ui/data-table'
import { EmptyState } from '@/components/ui/empty-state'
import { PageHeader } from '@/components/ui/page-header'
import { LiveToggle } from '@/components/ui/live'
import { apiErrorMessage, getSystemStatus } from '@/lib/api'
import { GatewayWritesCard } from './gateway-writes-card'
import type { OpsQueueStatusItem, SystemBackupRun, SystemCheckState, SystemStatus, SystemVersionComponent, SystemWorker } from '@/types/api'

const REFRESH_MS = 30_000

const STATE_CLASS: Record<string, string> = {
  ok: 'bg-status-success/10 text-status-success',
  success: 'bg-status-success/10 text-status-success',
  starting: 'bg-status-info/10 text-status-info',
  unknown: 'bg-status-neutral/10 text-status-neutral',
  behind: 'bg-status-warning/10 text-status-warning',
  stale: 'bg-status-warning/10 text-status-warning',
  degraded: 'bg-status-error/10 text-status-error',
  error: 'bg-status-error/10 text-status-error',
  failed: 'bg-status-error/10 text-status-error',
}

function StateBadge({ state, label }: { state: SystemCheckState | string | null | undefined; label?: string }) {
  const s = state ?? 'unknown'
  return (
    <span className={`inline-flex rounded-full px-2 py-0.5 text-[11px] font-semibold ${STATE_CLASS[s] ?? STATE_CLASS.unknown}`}>
      {label ?? s}
    </span>
  )
}

function age(seconds: number | null | undefined): string {
  if (seconds == null) return '—'
  if (seconds < 90) return `${Math.round(seconds)} s ago`
  if (seconds < 5400) return `${Math.round(seconds / 60)} min ago`
  return `${Math.round(seconds / 3600)} h ago`
}

function duration(seconds: number): string {
  const d = Math.floor(seconds / 86400)
  const h = Math.floor((seconds % 86400) / 3600)
  const m = Math.floor((seconds % 3600) / 60)
  return d ? `${d}d ${h}h` : h ? `${h}h ${m}m` : `${m}m`
}

function bytes(n: number | null): string {
  if (n == null) return '—'
  const units = ['B', 'KB', 'MB', 'GB', 'TB']
  let v = n
  let i = 0
  while (v >= 1024 && i < units.length - 1) {
    v /= 1024
    i++
  }
  return `${v.toFixed(i ? 1 : 0)} ${units[i]}`
}

const shortSha = (sha: string | null | undefined) => (sha ? sha.slice(0, 12) : '—')

const versionColumns: DataTableColumn<SystemVersionComponent>[] = [
  { key: 'component', header: 'Component', sortable: true },
  { key: 'version', header: 'Version', sortable: true },
  { key: 'build_sha', header: 'Build', render: (r) => <code className="text-xs">{shortSha(r.build_sha)}</code>, value: (r) => r.build_sha },
  { key: 'status', header: 'Status', render: (r) => <StateBadge state={r.status} /> },
]

const workerColumns: DataTableColumn<SystemWorker>[] = [
  { key: 'worker', header: 'Worker', sortable: true },
  { key: 'queues', header: 'Queues', render: (r) => r.queues.join(', '), value: (r) => r.queues.join(' ') },
  { key: 'version', header: 'Version', sortable: true },
  { key: 'build_sha', header: 'Build', render: (r) => <code className="text-xs">{shortSha(r.build_sha)}</code>, value: (r) => r.build_sha },
  { key: 'age_seconds', header: 'Last heartbeat', sortable: true, render: (r) => age(r.age_seconds), value: (r) => r.age_seconds },
  { key: 'status', header: 'Status', render: (r) => <StateBadge state={r.status} /> },
  { key: 'pid', header: 'PID', defaultHidden: true },
]

const queueColumns: DataTableColumn<OpsQueueStatusItem>[] = [
  { key: 'queue', header: 'Queue', sortable: true },
  { key: 'depth', header: 'Waiting tasks', sortable: true },
  { key: 'status', header: 'State', render: (r) => <StateBadge state={r.status === 'busy' ? 'stale' : 'ok'} label={r.status} /> },
  { key: 'description', header: 'Handles' },
]

const backupColumns: DataTableColumn<SystemBackupRun>[] = [
  { key: 'created_at', header: 'Started', sortable: true, render: (r) => (r.created_at ? new Date(r.created_at).toLocaleString() : '—') },
  { key: 'scope', header: 'Kind' },
  { key: 'trigger_mode', header: 'Trigger' },
  { key: 'status', header: 'Status', render: (r) => <StateBadge state={r.status} /> },
  { key: 'size_bytes', header: 'Size', render: (r) => bytes(r.size_bytes), value: (r) => r.size_bytes },
  { key: 'target', header: 'Target', defaultHidden: true },
  { key: 'error', header: 'Error', render: (r) => (r.error ? <span className="text-status-error">{r.error}</span> : '—') },
]

/**
 * System status (platform admins): is every moving part of this deployment alive, on
 * the same build, and keeping up? Workers and beat report through heartbeats, queues by
 * depth, migrations against this build's head, backups by their latest runs, and the
 * gateway rule snapshots by version and age.
 */
export default function SystemStatusPage() {
  const { data: session } = useSession()
  const { isPlatformAdmin } = useRole()
  const apiKey = session?.apiKey ?? ''
  const [data, setData] = useState<SystemStatus | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [loading, setLoading] = useState(true)
  const [paused, setPaused] = useState(false)

  const load = useCallback(async () => {
    if (!apiKey) return
    try {
      setData(await getSystemStatus(apiKey))
      setError(null)
    } catch (err) {
      setError(apiErrorMessage(err, 'Could not load system status'))
    } finally {
      setLoading(false)
    }
  }, [apiKey])

  useEffect(() => {
    if (!isPlatformAdmin) return
    void load()
    if (paused) return
    const timer = setInterval(() => {
      if (document.visibilityState === 'visible') void load()
    }, REFRESH_MS)
    return () => clearInterval(timer)
  }, [load, isPlatformAdmin, paused])

  if (!isPlatformAdmin) {
    return (
      <div className="space-y-4">
        <PageHeader title="System status" icon={Activity} />
        <EmptyState title="Platform admins only" description="System status shows the whole deployment, so only platform admins can open it." />
      </div>
    )
  }

  const health = data?.health

  return (
    <div className="space-y-4">
      <PageHeader
        title="System status"
        icon={Activity}
        description={`Workers, queues, beat, gateway writes, migrations, backups, gateway rule snapshots and the build each component runs. ${paused ? 'Auto-refresh is paused.' : 'Refreshes every 30 seconds.'}`}
        actions={
          <div className="flex items-center gap-2">
          <LiveToggle paused={paused} onToggle={() => setPaused((p) => !p)} what="auto-refresh" />
          <button
            type="button"
            onClick={() => void load()}
            aria-label="Refresh system status"
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50 dark:border-slate-700 dark:text-slate-200 dark:hover:bg-slate-800"
          >
            <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" /> Refresh
          </button>
          </div>
        }
      />

      {error && !data && <SectionError message={error} onRetry={() => void load()} />}

      <AsyncCard title="Health" description="What GET /health reports to load balancers (503 when degraded)." loading={loading && !data} error={data ? null : error} onRetry={() => void load()}>
        {health && data && (
          <div className="grid grid-cols-2 gap-3 text-sm sm:grid-cols-3 lg:grid-cols-6">
            {(
              [
                ['Overall', health.status],
                ['Database', health.db],
                ['Redis', health.redis],
                ['Migrations', health.migrations],
                ['Celery beat', health.beat],
              ] as const
            ).map(([label, state]) => (
              <div key={label} className="rounded-lg border border-slate-200 px-3 py-2 dark:border-slate-700">
                <div className="text-xs text-slate-500 dark:text-slate-400">{label}</div>
                <div className="mt-1"><StateBadge state={state} /></div>
              </div>
            ))}
            <div className="rounded-lg border border-slate-200 px-3 py-2 dark:border-slate-700">
              <div className="text-xs text-slate-500 dark:text-slate-400">API uptime</div>
              <div className="mt-1 font-semibold text-slate-900 dark:text-slate-100">{duration(data.uptime_seconds)}</div>
            </div>
          </div>
        )}
      </AsyncCard>

      {data && data.config_warnings.length > 0 && (
        <section role="alert" className="rounded-xl border border-amber-200 bg-amber-50 p-4 text-sm text-amber-900 dark:border-amber-900/50 dark:bg-amber-950/30 dark:text-amber-200">
          <h2 className="font-semibold">Production configuration warnings</h2>
          <ul className="mt-2 list-disc space-y-1 pl-5">
            {data.config_warnings.map((w) => <li key={w}>{w}</li>)}
          </ul>
          <p className="mt-2 text-xs">See docs/deployment/configuration.mdx. The API refuses to start with these unless ALLOW_INSECURE_DEFAULTS is set.</p>
        </section>
      )}

      <AsyncCard
        title="Versions"
        description={
          data?.versions.skew
            ? 'Version skew: components run different builds. Redeploy api, workers and beat from one image tag.'
            : 'Every running component reports the same build.'
        }
        loading={loading && !data}
        error={data ? null : error}
        actions={data && <StateBadge state={data.versions.skew ? 'stale' : 'ok'} label={data.versions.skew ? 'skew' : 'in sync'} />}
      >
        {data && (
          <>
            <DataTable label="Component versions" rows={data.versions.components} columns={versionColumns} rowKey={(r) => r.component} urlPrefix="v_" searchable={false} pageSize={20} />
            <p className="mt-2 text-xs text-slate-500 dark:text-slate-400">
              Database schema: <StateBadge state={data.migrations.status} /> current {data.migrations.current?.join(', ') || '—'} · this build&apos;s head {data.migrations.head?.join(', ') || '—'}
            </p>
          </>
        )}
      </AsyncCard>

      <AsyncCard
        title="Workers"
        description={`Celery workers seen in the last 5 minutes. Beat: last heartbeat ${age(data?.beat.age_seconds)}.`}
        loading={loading && !data}
        error={data ? null : error}
        empty={!!data && data.workers.length === 0}
        emptyTitle="No worker heartbeats"
        emptyDescription="No worker has run a heartbeat yet. Check that runledger-worker, runledger-worker-ingest and runledger-beat are running."
      >
        {data && <DataTable label="Celery workers" rows={data.workers} columns={workerColumns} rowKey={(r) => r.worker} urlPrefix="w_" csvFileName="workers.csv" />}
      </AsyncCard>

      <AsyncCard title="Queues" description="Tasks waiting in each Celery queue." loading={loading && !data} error={data ? null : error} empty={!!data && data.queues.length === 0}>
        {data && <DataTable label="Celery queues" rows={data.queues} columns={queueColumns} rowKey={(r) => r.queue} urlPrefix="q_" searchable={false} />}
      </AsyncCard>

      {data?.gateway_writes && <GatewayWritesCard apiKey={apiKey} status={data.gateway_writes} refreshKey={data.generated_at} />}

      <AsyncCard
        title="Gateway rule snapshot"
        description="The signed, versioned copy of each workspace's gateway rules, published to Redis for the gateway's decision path. It is republished within a second of an audited rule change; age is the time since the rules last changed."
        loading={loading && !data}
        error={data ? null : error}
        empty={!!data && !data.gateway_snapshots}
        emptyTitle="No snapshot status"
        emptyDescription="The database or Redis is unavailable, so snapshot status could not be read."
        actions={data?.gateway_snapshots && <StateBadge state={data.gateway_snapshots.status} />}
      >
        {data?.gateway_snapshots && (
          <dl className="grid grid-cols-2 gap-3 text-sm sm:grid-cols-3 lg:grid-cols-6">
            {(
              [
                ['Published', `${data.gateway_snapshots.published} / ${data.gateway_snapshots.workspaces} workspaces`],
                ['Missing in Redis', String(data.gateway_snapshots.not_in_redis)],
                ['Highest version', data.gateway_snapshots.max_version == null ? '—' : `v${data.gateway_snapshots.max_version}`],
                ['Oldest rules', age(data.gateway_snapshots.max_age_seconds)],
                [
                  'Last publish',
                  data.gateway_snapshots.last_published_at ? new Date(data.gateway_snapshots.last_published_at).toLocaleString() : '—',
                ],
                [
                  'Publish latency',
                  data.gateway_snapshots.last_publish_latency_ms == null ? '—' : `${Math.round(data.gateway_snapshots.last_publish_latency_ms)} ms (max ${Math.round(data.gateway_snapshots.max_publish_latency_ms ?? 0)} ms)`,
                ],
                ['Total size', bytes(data.gateway_snapshots.total_size_bytes)],
                ['Python fallback markers', String(data.gateway_snapshots.fallback_markers)],
                ['Reconcile every', data.gateway_snapshots.reconcile_seconds ? `${data.gateway_snapshots.reconcile_seconds} s` : 'off'],
              ] as const
            ).map(([label, value]) => (
              <div key={label} className="rounded-lg border border-slate-200 px-3 py-2 dark:border-slate-700">
                <dt className="text-xs text-slate-500 dark:text-slate-400">{label}</dt>
                <dd className="mt-1 font-semibold text-slate-900 dark:text-slate-100">{value}</dd>
              </div>
            ))}
          </dl>
        )}
      </AsyncCard>

      <AsyncCard
        title="Gateway decision engine"
        description={`Rust decides the gateway preflight from the rule snapshot in workspaces set to rust; shadow workspaces are decided by Python and compared. Numbers cover the last ${data?.gateway_engine?.window_days ?? 7} days. A workspace may switch to rust only with no shadow mismatch; rollback is the per-workspace switch under Gateway → Decision engine.`}
        loading={loading && !data}
        error={data ? null : error}
        empty={!!data && !data.gateway_engine}
        emptyTitle="No engine status"
        emptyDescription="The database or Redis is unavailable, so decision engine status could not be read."
        actions={data?.gateway_engine && <StateBadge state={data.gateway_engine.status} />}
      >
        {data?.gateway_engine && (
          <div className="space-y-3">
            <dl className="grid grid-cols-2 gap-3 text-sm sm:grid-cols-3 lg:grid-cols-6">
              {(
                [
                  [
                    'Workspaces',
                    `${data.gateway_engine.workspaces_by_engine.rust} rust · ${data.gateway_engine.workspaces_by_engine.shadow} shadow · ${data.gateway_engine.workspaces_by_engine.python} python`,
                  ],
                  ['Shadow compared', String(data.gateway_engine.window.shadow_compared)],
                  [
                    'Shadow mismatch rate',
                    data.gateway_engine.window.shadow_mismatch_rate == null
                      ? '—'
                      : `${(data.gateway_engine.window.shadow_mismatch_rate * 100).toFixed(3)}% (${data.gateway_engine.window.shadow_mismatches})`,
                  ],
                  ['Served by Rust', String(data.gateway_engine.window.rust_served)],
                  [
                    'Fallback rate',
                    data.gateway_engine.window.fallback_rate == null ? '—' : `${(data.gateway_engine.window.fallback_rate * 100).toFixed(1)}%`,
                  ],
                  [
                    'Overhead p99',
                    data.gateway_engine.window.overhead_p99_ms == null
                      ? '—'
                      : `${data.gateway_engine.window.overhead_p99_ms.toFixed(2)} ms (target ≤ ${data.gateway_engine.overhead_target_ms} ms)`,
                  ],
                ] as const
              ).map(([label, value]) => (
                <div key={label} className="rounded-lg border border-slate-200 px-3 py-2 dark:border-slate-700">
                  <dt className="text-xs text-slate-500 dark:text-slate-400">{label}</dt>
                  <dd className="mt-1 font-semibold text-slate-900 dark:text-slate-100">{value}</dd>
                </div>
              ))}
            </dl>
            {Object.keys(data.gateway_engine.window.fallback_reasons).length > 0 && (
              <div className="text-sm">
                <div className="mb-1 text-xs text-slate-500 dark:text-slate-400">Fallbacks to the Python preflight, by reason</div>
                <ul className="flex flex-wrap gap-2">
                  {Object.entries(data.gateway_engine.window.fallback_reasons).map(([reason, count]) => (
                    <li key={reason} className="rounded border border-slate-200 px-2 py-0.5 font-mono text-xs dark:border-slate-700">
                      {reason}: {count}
                    </li>
                  ))}
                </ul>
              </div>
            )}
            {data.gateway_engine.mismatching_workspaces.length > 0 && (
              <p className="text-sm text-amber-700 dark:text-amber-400">
                Workspaces with shadow mismatches: {data.gateway_engine.mismatching_workspaces.join(', ')}
              </p>
            )}
          </div>
        )}
      </AsyncCard>

      <AsyncCard
        title="Backups"
        description={
          data?.backups?.enabled
            ? `Last successful backup: ${data.backups.last_success?.completed_at ? new Date(data.backups.last_success.completed_at).toLocaleString() : 'none yet'}.`
            : 'Backups are disabled for this deployment (BACKUP_ENABLED=false).'
        }
        loading={loading && !data}
        error={data ? null : error}
        empty={!!data && (data.backups?.recent.length ?? 0) === 0}
        emptyTitle="No backup runs yet"
        emptyDescription="Configure a target and run a backup from Settings → Backups."
        actions={
          <Link href="/settings" className="text-xs font-medium text-blue-700 hover:underline dark:text-blue-400">
            Backup settings
          </Link>
        }
      >
        {data?.backups && <DataTable label="Recent backup runs" rows={data.backups.recent} columns={backupColumns} rowKey={(r) => r.id} urlPrefix="b_" searchable={false} csvFileName="backups.csv" />}
      </AsyncCard>
    </div>
  )
}
