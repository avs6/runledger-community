import type { ReactNode } from 'react'

/**
 * A horizontally scrollable box that keyboard users can reach and scroll (axe
 * scrollable-region-focusable) and that keeps wide tables from widening the page on phones.
 * Wrap raw <table>s in it; DataTable already does the same.
 */
export function ScrollRegion({ label, children, className = '' }: { label: string; children: ReactNode; className?: string }) {
  return (
    <div
      role="region"
      aria-label={`${label} (scrollable)`}
      tabIndex={0}
      className={`overflow-x-auto rounded focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-500 ${className}`}
    >
      {children}
    </div>
  )
}
