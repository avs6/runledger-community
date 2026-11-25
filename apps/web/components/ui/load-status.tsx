'use client'

import { useEffect, useRef, useState } from 'react'

/**
 * Screen-reader announcement for a section that loads on its own (WCAG 4.1.3, review W2-B3).
 *
 * Renders a visually hidden polite live region that stays in the DOM, so assistive technology
 * is already listening when the text changes. It speaks only when a load *finishes*
 * (loading goes true → false), never on first render with data already there and never while
 * typing or polling quietly, so it isn't noisy:
 *
 *   "API keys loaded, 12 items" · "API keys: no items yet"
 *
 * Errors are not announced here: render <SectionError> (role="alert") for those, which
 * interrupts as an error should. Pair with `aria-busy={loading}` on the section itself.
 */
export function LoadStatus({
  label,
  loading,
  error,
  empty,
  count,
  emptyText,
}: {
  /** What loaded, e.g. "API keys". */
  label: string
  loading: boolean | undefined
  error?: string | null
  empty?: boolean
  /** Optional item count, added to the "loaded" message. */
  count?: number
  /** Override the empty message, e.g. "No breaches in this period". */
  emptyText?: string
}) {
  const message = useLoadAnnouncement({ label, loading, error, empty, count, emptyText })
  return (
    <p role="status" aria-live="polite" aria-atomic="true" className="sr-only">
      {message}
    </p>
  )
}

/** The message LoadStatus would speak; exported for components that render their own region. */
export function useLoadAnnouncement({
  label,
  loading,
  error,
  empty,
  count,
  emptyText,
}: {
  label: string
  loading: boolean | undefined
  error?: string | null
  empty?: boolean
  count?: number
  emptyText?: string
}): string {
  const wasLoading = useRef(Boolean(loading))
  const [message, setMessage] = useState('')
  useEffect(() => {
    if (loading) {
      wasLoading.current = true
      setMessage('')
      return
    }
    if (!wasLoading.current) return
    wasLoading.current = false
    if (error) { setMessage(''); return }
    if (empty) { setMessage(emptyText ?? `${label}: no items yet`); return }
    setMessage(count == null ? `${label} loaded` : `${label} loaded, ${count.toLocaleString()} ${count === 1 ? 'item' : 'items'}`)
  }, [loading, error, empty, count, label, emptyText])
  return message
}
