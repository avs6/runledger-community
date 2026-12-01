'use client'

import { useEffect, useRef, useState } from 'react'
import { Pause, Play } from 'lucide-react'

/**
 * Pausing live views (WCAG 2.2.2) and announcing their updates politely (4.1.3).
 *
 * - `LiveToggle`: the visible Pause/Resume button. Callers stop polling while `paused`.
 * - `LiveAnnouncer`: a visually hidden `role="status"` region; it never moves focus.
 * - `useNewItemsMessage`: compares item ids between polls and returns "3 new requests"
 *   when new ones arrive (nothing on the first load, nothing while paused).
 */
export function LiveToggle({
  paused,
  onToggle,
  what = 'updates',
  className = '',
}: {
  paused: boolean
  onToggle: () => void
  /** What is updating, for the accessible name: "live updates", "auto-refresh"… */
  what?: string
  className?: string
}) {
  return (
    <button
      type="button"
      onClick={onToggle}
      aria-pressed={paused}
      data-live-toggle=""
      className={`inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1 text-xs font-medium transition ${
        paused
          ? 'border-amber-300 bg-amber-50 text-amber-800 hover:bg-amber-100 dark:border-amber-700 dark:bg-amber-950/40 dark:text-amber-200'
          : 'border-slate-300 bg-white text-slate-700 hover:bg-slate-50 dark:border-slate-600 dark:bg-slate-800 dark:text-slate-200 dark:hover:bg-slate-700'
      } ${className}`}
    >
      {paused ? <Play className="h-3.5 w-3.5" aria-hidden /> : <Pause className="h-3.5 w-3.5" aria-hidden />}
      {paused ? 'Resume' : 'Pause'}
      <span className="sr-only"> {what}</span>
    </button>
  )
}

export function LiveAnnouncer({ message }: { message: string }) {
  return (
    <p role="status" aria-live="polite" aria-atomic="true" className="sr-only" data-live-announcer="">
      {message}
    </p>
  )
}

/**
 * Returns a polite message when ids not seen before appear. A zero-width toggle makes
 * screen readers re-read a repeated message ("1 new request" twice in a row).
 *
 * `ready` must stay false until the first load has finished: the ids present at that point
 * are the baseline and are never announced. Without it, the empty list a page renders before
 * its first fetch would be the baseline, and every item already in the feed would be read out
 * as new on page load (found with real gateway traffic, review W3.5 #25).
 */
export function useNewItemsMessage(
  ids: readonly string[],
  noun: [singular: string, plural: string],
  paused = false,
  ready = true,
): string {
  const seen = useRef<Set<string> | null>(null)
  const flip = useRef(false)
  const [message, setMessage] = useState('')
  const key = ids.join('|')
  useEffect(() => {
    if (paused || !ready) return
    if (seen.current === null) {
      seen.current = new Set(ids)
      return
    }
    const fresh = ids.filter((id) => !seen.current!.has(id))
    ids.forEach((id) => seen.current!.add(id))
    if (fresh.length > 0) {
      flip.current = !flip.current
      setMessage(`${fresh.length} new ${fresh.length === 1 ? noun[0] : noun[1]}${flip.current ? '​' : ''}`)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key, paused, ready])
  return message
}
