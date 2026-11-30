'use client'

import { useEffect, useId, useRef, type ReactNode } from 'react'
import { useRouter } from 'next/navigation'

/**
 * Scrollable, keyboard-operable viewport for the Request Flow Sankey (WCAG 2.1.1).
 * Focus it (or any flow link or node inside it) and:
 * - Arrow keys pan (Shift = bigger steps);
 * - + / = zoom in, - zoom out, 0 resets, via the same URLs as the visible Zoom buttons.
 * Tab walks the nodes and flow lines; Enter opens the Request Explorer for the focused one.
 */
export default function RequestFlowViewport({
  label,
  zoomInHref,
  zoomOutHref,
  resetHref,
  className = '',
  children,
}: {
  label: string
  zoomInHref: string
  zoomOutHref: string
  resetHref: string
  className?: string
  children: ReactNode
}) {
  const router = useRouter()
  const ref = useRef<HTMLDivElement>(null)
  const helpId = `${useId()}-help`
  const hrefs = useRef({ zoomInHref, zoomOutHref, resetHref })
  hrefs.current = { zoomInHref, zoomOutHref, resetHref }

  useEffect(() => {
    const el = ref.current
    if (!el) return
    const onKey = (e: KeyboardEvent) => {
      if (e.altKey || e.ctrlKey || e.metaKey) return
      const step = e.shiftKey ? 320 : 80
      let handled = true
      switch (e.key) {
        case 'ArrowLeft': el.scrollBy({ left: -step }); break
        case 'ArrowRight': el.scrollBy({ left: step }); break
        case 'ArrowUp': el.scrollBy({ top: -step }); break
        case 'ArrowDown': el.scrollBy({ top: step }); break
        case '+': case '=': router.push(hrefs.current.zoomInHref, { scroll: false }); break
        case '-': case '_': router.push(hrefs.current.zoomOutHref, { scroll: false }); break
        case '0': router.push(hrefs.current.resetHref, { scroll: false }); break
        default: handled = false
      }
      if (handled) {
        e.preventDefault()
        e.stopPropagation()
      }
    }
    el.addEventListener('keydown', onKey)
    return () => el.removeEventListener('keydown', onKey)
  }, [router])

  return (
    <div
      ref={ref}
      role="region"
      aria-label={`${label} (scrollable)`}
      aria-describedby={helpId}
      tabIndex={0}
      className={`overflow-auto focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-blue-500 ${className}`}
    >
      <span id={helpId} className="sr-only">
        Arrow keys pan, plus and minus zoom, 0 resets the zoom. Tab moves between nodes and flow lines; Enter opens the matching requests.
      </span>
      {children}
    </div>
  )
}
