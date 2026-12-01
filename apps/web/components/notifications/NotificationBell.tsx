'use client'

import { useCallback, useEffect, useRef, useState } from 'react'
import { useRouter } from 'next/navigation'
import { useSession } from 'next-auth/react'
import { AlertTriangle, Bell, CheckCheck, CheckCircle2, ClipboardCheck, Loader2, ShieldAlert, Wallet } from 'lucide-react'
import {
  getUnreadNotificationCount,
  listNotifications,
  markNotificationsRead,
  type NotificationItem,
} from '@/lib/api'
import { Time } from '@/components/ui/time'

const POLL_MS = 60_000

const SOURCE_LABELS: Record<string, string> = {
  alert: 'alert firings',
  approval: 'pending approvals',
  guardrail: 'guardrail alerts',
  budget: 'budget breaches',
}

function describeSources(sources: string[]): string {
  const names = sources.map((s) => SOURCE_LABELS[s] ?? s)
  if (names.length === 0) return ''
  const list = names.length === 1 ? names[0] : `${names.slice(0, -1).join(', ')} and ${names[names.length - 1]}`
  const windowed = sources.some((s) => s !== 'approval')
  return `${list.charAt(0).toUpperCase()}${list.slice(1)}${windowed ? ' from the last 30 days' : ''} show up here.`
}

function ItemIcon({ item }: { item: NotificationItem }) {
  if (item.kind === 'approval') return <ClipboardCheck className="h-4 w-4 text-indigo-500" aria-hidden="true" />
  if (item.severity === 'resolved') return <CheckCircle2 className="h-4 w-4 text-status-success" aria-hidden="true" />
  const tone = item.severity === 'critical' ? 'text-status-error' : 'text-status-warning'
  if (item.kind === 'guardrail') return <ShieldAlert className={`h-4 w-4 ${tone}`} aria-hidden="true" />
  if (item.kind === 'budget') return <Wallet className={`h-4 w-4 ${tone}`} aria-hidden="true" />
  return <AlertTriangle className={`h-4 w-4 ${tone}`} aria-hidden="true" />
}

/**
 * Notification centre in the top bar: alert firings, guardrail alerts, budget breaches and
 * pending approvals (GET /notifications), each filtered by role on the API. Read state is
 * per user. Hidden only when the API reports no source for this user.
 */
export function NotificationBell() {
  const { data: session } = useSession()
  const apiKey = (session as { apiKey?: string } | null)?.apiKey ?? ''
  const router = useRouter()
  const [unread, setUnread] = useState(0)
  const [sources, setSources] = useState<string[] | null>(null)
  const [open, setOpen] = useState(false)
  const [items, setItems] = useState<NotificationItem[]>([])
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [unreadOnly, setUnreadOnly] = useState(false)
  const ref = useRef<HTMLDivElement>(null)

  const refreshCount = useCallback(async () => {
    if (!apiKey) return
    try {
      const c = await getUnreadNotificationCount(apiKey)
      setUnread(c.unread)
      setSources(c.sources)
    } catch {
      /* the bell stays as it was; the panel shows errors when opened */
    }
  }, [apiKey])

  const loadItems = useCallback(async () => {
    if (!apiKey) return
    setLoading(true)
    setError(null)
    try {
      const list = await listNotifications(apiKey, { unreadOnly, limit: 30 })
      setItems(list.items)
      setUnread(list.unread)
      setSources(list.sources)
    } catch {
      setError('Couldn’t load notifications.')
    } finally {
      setLoading(false)
    }
  }, [apiKey, unreadOnly])

  useEffect(() => {
    refreshCount()
    const id = window.setInterval(() => { if (document.visibilityState === 'visible') refreshCount() }, POLL_MS)
    return () => window.clearInterval(id)
  }, [refreshCount])

  useEffect(() => { if (open) loadItems() }, [open, loadItems])

  useEffect(() => {
    if (!open) return
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') setOpen(false) }
    const onClick = (e: MouseEvent) => { if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false) }
    document.addEventListener('keydown', onKey)
    document.addEventListener('mousedown', onClick)
    return () => {
      document.removeEventListener('keydown', onKey)
      document.removeEventListener('mousedown', onClick)
    }
  }, [open])

  const openItem = async (item: NotificationItem) => {
    setOpen(false)
    if (!item.read) {
      setItems((prev) => prev.map((i) => (i.id === item.id ? { ...i, read: true } : i)))
      setUnread((u) => Math.max(0, u - 1))
      markNotificationsRead(apiKey, { ids: [item.id] }).then((r) => setUnread(r.unread)).catch(() => {})
    }
    router.push(item.href)
  }

  const markAll = async () => {
    try {
      const r = await markNotificationsRead(apiKey, { all: true })
      setUnread(r.unread)
      setItems((prev) => (unreadOnly ? [] : prev.map((i) => ({ ...i, read: true }))))
    } catch {
      setError('Couldn’t mark notifications read.')
    }
  }

  if (!apiKey || !sources || sources.length === 0) return null

  return (
    <div ref={ref} className="relative">
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        aria-expanded={open}
        aria-haspopup="dialog"
        aria-label={unread ? `Notifications, ${unread} unread` : 'Notifications'}
        className="relative rounded-lg p-2 text-slate-500 transition-colors hover:bg-blue-50 hover:text-slate-700 dark:text-slate-400 dark:hover:bg-slate-800/50 dark:hover:text-slate-200"
      >
        <Bell className="h-4 w-4" aria-hidden="true" />
        {unread > 0 && (
          <span className="absolute -right-0.5 -top-0.5 flex h-4 min-w-[1rem] items-center justify-center rounded-full bg-status-error px-1 text-[10px] font-semibold leading-none text-white">
            {unread > 99 ? '99+' : unread}
          </span>
        )}
      </button>

      {open && (
        <div role="dialog" aria-label="Notifications" className="absolute right-0 top-full z-50 mt-1 w-96 max-w-[calc(100vw-2rem)] overflow-hidden rounded-xl border border-slate-200 bg-white shadow-lg dark:border-slate-700 dark:bg-slate-900">
          <div className="flex items-center justify-between border-b border-slate-100 px-3 py-2 dark:border-slate-800">
            <p className="text-sm font-semibold text-slate-900 dark:text-white">Notifications</p>
            <div className="flex items-center gap-2 text-xs">
              <label className="flex items-center gap-1 text-slate-500 dark:text-slate-400">
                <input type="checkbox" checked={unreadOnly} onChange={(e) => setUnreadOnly(e.target.checked)} className="h-3 w-3" />
                Unread only
              </label>
              <button type="button" onClick={markAll} disabled={unread === 0} className="inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-indigo-600 hover:bg-indigo-50 disabled:opacity-40 dark:text-indigo-400 dark:hover:bg-slate-800">
                <CheckCheck className="h-3.5 w-3.5" aria-hidden="true" /> Mark all read
              </button>
            </div>
          </div>

          <div className="max-h-96 overflow-y-auto">
            {loading && items.length === 0 ? (
              <div className="flex justify-center py-8"><Loader2 className="h-5 w-5 animate-spin text-slate-400" aria-label="Loading" /></div>
            ) : error ? (
              <div role="alert" className="flex items-center justify-between gap-2 px-3 py-4 text-xs text-status-error">
                {error}
                <button type="button" onClick={loadItems} className="rounded border border-current px-2 py-0.5">Retry</button>
              </div>
            ) : items.length === 0 ? (
              <div className="px-4 py-8 text-center text-xs text-slate-500 dark:text-slate-400">
                <p className="font-medium text-slate-700 dark:text-slate-200">You&apos;re all caught up</p>
                <p className="mt-1">{describeSources(sources)}</p>
              </div>
            ) : (
              <ul className="divide-y divide-slate-100 dark:divide-slate-800">
                {items.map((item) => (
                  <li key={item.id}>
                    <button type="button" onClick={() => openItem(item)} className={`flex w-full items-start gap-2.5 px-3 py-2.5 text-left hover:bg-slate-50 dark:hover:bg-slate-800/60 ${item.read ? 'opacity-70' : ''}`}>
                      <span className="mt-0.5"><ItemIcon item={item} /></span>
                      <span className="min-w-0 flex-1">
                        <span className="flex items-center gap-1.5">
                          {!item.read && <span className="h-1.5 w-1.5 shrink-0 rounded-full bg-indigo-500" aria-label="Unread" />}
                          <span className="truncate text-sm font-medium text-slate-900 dark:text-white">{item.title}</span>
                        </span>
                        <span className="mt-0.5 block text-xs text-slate-500 dark:text-slate-400">{item.body}</span>
                        <Time iso={item.created_at} className="mt-0.5 block text-[11px] text-slate-500 dark:text-slate-400" />
                      </span>
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </div>
      )}
    </div>
  )
}
