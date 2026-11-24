'use client'

import { useEffect, useId, useRef, type ReactNode } from 'react'

const FOCUSABLE = 'a[href], button:not([disabled]), input:not([disabled]):not([type="hidden"]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])'

/**
 * Accessible frame for the older hand-built overlays (`fixed inset-0 …` divs rendered while open).
 * It makes the overlay a modal dialog: labelled by its first heading (or `label`), focus moves in
 * on open (to `[data-autofocus]` or the first control) and is kept inside, Escape calls `onClose`,
 * and focus returns to the opener on close. Markup and styling stay the page's own.
 * New dialogs should use <Modal> (Radix) instead (review W2-B).
 */
export function ModalFrame({
  onClose,
  className,
  label,
  children,
}: {
  onClose: () => void
  className?: string
  /** Accessible name when the overlay has no heading. */
  label?: string
  children: ReactNode
}) {
  const ref = useRef<HTMLDivElement>(null)
  const closeRef = useRef(onClose)
  closeRef.current = onClose
  const fallbackId = useId()

  useEffect(() => {
    const root = ref.current
    if (!root) return
    const previous = document.activeElement as HTMLElement | null
    if (!label) {
      const heading = root.querySelector<HTMLElement>('h1, h2, h3, h4')
      if (heading) {
        if (!heading.id) heading.id = `${fallbackId}-title`
        root.setAttribute('aria-labelledby', heading.id)
      }
    }
    const focusables = () => Array.from(root.querySelectorAll<HTMLElement>(FOCUSABLE)).filter((el) => el.offsetParent !== null)
    const initial = root.querySelector<HTMLElement>('[data-autofocus]') ?? focusables()[0]
    ;(initial ?? root).focus()

    function onKey(e: KeyboardEvent) {
      if (e.key === 'Escape') {
        e.stopPropagation()
        closeRef.current()
        return
      }
      if (e.key !== 'Tab' || !root) return
      const items = focusables()
      if (items.length === 0) { e.preventDefault(); return }
      const first = items[0]
      const last = items[items.length - 1]
      if (e.shiftKey && (document.activeElement === first || !root.contains(document.activeElement))) { e.preventDefault(); last.focus() }
      else if (!e.shiftKey && (document.activeElement === last || !root.contains(document.activeElement))) { e.preventDefault(); first.focus() }
    }
    document.addEventListener('keydown', onKey)
    return () => {
      document.removeEventListener('keydown', onKey)
      if (previous && document.contains(previous)) previous.focus()
    }
  }, [label, fallbackId])

  return (
    <div ref={ref} role="dialog" aria-modal="true" aria-label={label} tabIndex={-1} className={className}>
      {children}
    </div>
  )
}
