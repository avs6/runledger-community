'use client'

import { useCallback, useMemo, useState, type ReactNode } from 'react'
import { X } from 'lucide-react'

/**
 * Row selection for lists with a real bulk endpoint (review W2-C). Pair with a
 * DataTable column that renders `<SelectBox>` and a `<BulkActionBar>` above the table.
 * Only add bulk actions where the API has a bulk endpoint (e.g. `POST /workflows/bulk`).
 */
export function useSelection() {
  const [selected, setSelected] = useState<Set<string>>(new Set())
  const toggle = useCallback((id: string) => {
    setSelected((prev) => {
      const next = new Set(prev)
      if (next.has(id)) next.delete(id)
      else next.add(id)
      return next
    })
  }, [])
  const setMany = useCallback((ids: string[], on: boolean) => {
    setSelected((prev) => {
      const next = new Set(prev)
      ids.forEach((id) => (on ? next.add(id) : next.delete(id)))
      return next
    })
  }, [])
  const clear = useCallback(() => setSelected(new Set()), [])
  return useMemo(() => ({ selected, ids: Array.from(selected), toggle, setMany, clear }), [selected, toggle, setMany, clear])
}

export function SelectBox({ checked, onChange, label }: { checked: boolean; onChange: () => void; label: string }) {
  return (
    <input
      type="checkbox"
      checked={checked}
      onChange={onChange}
      onClick={(e) => e.stopPropagation()}
      aria-label={label}
      className="h-4 w-4 rounded border-slate-300 accent-indigo-600"
    />
  )
}

/** Sticky bar shown while rows are selected: count, actions and Clear. */
export function BulkActionBar({ count, onClear, children }: { count: number; onClear: () => void; children: ReactNode }) {
  if (count === 0) return null
  return (
    <div role="region" aria-label="Bulk actions" className="sticky top-0 z-20 flex flex-wrap items-center gap-2 rounded-lg border border-indigo-200 bg-indigo-50 px-3 py-2 text-sm dark:border-indigo-900 dark:bg-indigo-950/40">
      <span className="font-medium text-indigo-900 dark:text-indigo-200">{count} selected</span>
      <div className="flex flex-wrap gap-1.5">{children}</div>
      <button type="button" onClick={onClear} className="ml-auto inline-flex items-center gap-1 rounded-md px-2 py-1 text-xs text-slate-600 hover:bg-white dark:text-slate-300 dark:hover:bg-slate-800">
        <X className="h-3.5 w-3.5" aria-hidden /> Clear
      </button>
    </div>
  )
}
