'use client'

import { useEffect, useId, useState, type ReactNode } from 'react'
import { BarChart3, Table2 } from 'lucide-react'
import { ScrollRegion } from './scroll-region'

/**
 * Accessible wrapper for every chart, graph and heatmap (WCAG 1.1.1, 1.4.1, 1.4.13).
 *
 * - `label` names the figure; `summary` is a one- or two-sentence text alternative (what it
 *   shows, the range, the key figures) read by screen readers.
 * - "View as table" swaps the graphic for a real <table> holding the same data, so nothing
 *   is reachable only through colour, hover tooltips or a pointer.
 *
 * Build the summary with the helpers in `lib/chart-summary.ts` so wording stays consistent.
 */
export interface ChartColumn<T> {
  key: string
  header: string
  /** Display value for the cell. Numbers are right-aligned. */
  value: (row: T) => ReactNode
  numeric?: boolean
}

interface ChartFrameProps<T> {
  label: string
  summary: string
  columns: ChartColumn<T>[]
  rows: T[]
  rowKey?: (row: T, index: number) => string
  children: ReactNode
  /** Extra controls rendered next to the toggle (export buttons and the like). */
  actions?: ReactNode
  className?: string
  /** Show the summary as visible text under the chart too (default: screen readers only). */
  showSummary?: boolean
}

export function ChartFrame<T>({
  label,
  summary,
  columns,
  rows,
  rowKey,
  children,
  actions,
  className = '',
  showSummary = false,
}: ChartFrameProps<T>) {
  const [asTable, setAsTable] = useState(false)
  const id = useId()
  const summaryId = `${id}-summary`
  const bodyId = `${id}-body`

  return (
    <figure className={`m-0 ${className}`} aria-label={label} aria-describedby={summaryId} data-chart-frame="">
      <div className="mb-1 flex flex-wrap items-center justify-end gap-2">
        {actions}
        <button
          type="button"
          onClick={() => setAsTable((v) => !v)}
          aria-pressed={asTable}
          aria-controls={bodyId}
          className="inline-flex items-center gap-1 rounded-md px-2 py-1 text-[11px] font-medium text-muted-foreground hover:bg-muted hover:text-foreground"
        >
          {asTable ? <BarChart3 className="h-3.5 w-3.5" aria-hidden /> : <Table2 className="h-3.5 w-3.5" aria-hidden />}
          {asTable ? 'View as chart' : 'View as table'}
          <span className="sr-only">: {label}</span>
        </button>
      </div>
      <div id={bodyId}>
        {asTable ? (
          <ScrollRegion label={`${label} data`} className="max-h-96 overflow-y-auto">
            <table className="w-full text-left text-xs">
              <caption className="sr-only">{label}</caption>
              <thead className="sticky top-0 bg-card">
                <tr className="border-b border-border">
                  {columns.map((c) => (
                    <th key={c.key} scope="col" className={`px-2 py-1.5 font-semibold text-muted-foreground ${c.numeric ? 'text-right' : ''}`}>
                      {c.header}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {rows.length === 0 ? (
                  <tr>
                    <td colSpan={columns.length} className="px-2 py-3 text-muted-foreground">No data</td>
                  </tr>
                ) : (
                  rows.map((r, i) => (
                    <tr key={rowKey ? rowKey(r, i) : i} className="border-b border-border/60 last:border-0">
                      {columns.map((c, ci) =>
                        ci === 0 ? (
                          <th key={c.key} scope="row" className="px-2 py-1.5 font-medium">
                            {c.value(r)}
                          </th>
                        ) : (
                          <td key={c.key} className={`px-2 py-1.5 ${c.numeric ? 'text-right tabular-nums' : ''}`}>
                            {c.value(r)}
                          </td>
                        ),
                      )}
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </ScrollRegion>
        ) : (
          children
        )}
      </div>
      <figcaption id={summaryId} className={showSummary ? 'mt-2 text-xs text-muted-foreground' : 'sr-only'}>
        {summary}
      </figcaption>
    </figure>
  )
}

/** True below Tailwind's `sm` breakpoint. Charts use it to thin ticks and shorten labels on phones. */
export function useCompactChart(): boolean {
  const [compact, setCompact] = useState(false)
  useEffect(() => {
    const mq = window.matchMedia('(max-width: 639px)')
    const update = () => setCompact(mq.matches)
    update()
    mq.addEventListener('change', update)
    return () => mq.removeEventListener('change', update)
  }, [])
  return compact
}

/** Shorten a long axis label (model ids, feature tags) for narrow screens. */
export function shortLabel(value: unknown, max = 14): string {
  const s = String(value ?? '')
  return s.length > max ? `${s.slice(0, max - 1)}…` : s
}
