import { formatCurrency, formatNumber, formatPercent } from './format'

/**
 * Plain-language summaries for charts (the text alternative ChartFrame reads out).
 * Keep them short: what the chart shows, the range, and two or three key figures.
 */

export type Fmt = (v: number) => string

// The shared formatters (lib/format.ts), so a chart's text alternative reads like the page.
export const fmtUsd: Fmt = (v) => formatCurrency(v, { empty: '$0.00' })

export const fmtCount: Fmt = (v) => formatNumber(Number.isFinite(v) ? Math.round(v) : 0)

export const fmtPct: Fmt = (v) => formatPercent(Number.isFinite(v) ? v : 0)

export const fmtMs: Fmt = (v) => (v >= 1000 ? `${(v / 1000).toFixed(1)} s` : `${Math.round(v)} ms`)

/** A time or category series: "Daily spend from Nov 1 to Nov 24 (24 points). Total $3.20; peak $0.41 on Nov 12; latest $0.12." */
export function describeSeries(
  what: string,
  points: { x: string; y: number }[],
  fmt: Fmt = fmtUsd,
  opts: { total?: boolean } = { total: true },
): string {
  if (points.length === 0) return `${what}: no data for this period.`
  const first = points[0].x
  const last = points[points.length - 1].x
  let peak = points[0]
  let low = points[0]
  let sum = 0
  for (const p of points) {
    sum += p.y
    if (p.y > peak.y) peak = p
    if (p.y < low.y) low = p
  }
  const parts = [`${what} from ${first} to ${last} (${points.length} point${points.length === 1 ? '' : 's'}).`]
  if (opts.total !== false) parts.push(`Total ${fmt(sum)};`)
  parts.push(`peak ${fmt(peak.y)} at ${peak.x}; lowest ${fmt(low.y)} at ${low.x}; latest ${fmt(points[points.length - 1].y)}.`)
  return parts.join(' ')
}

/** Several series over the same x values: describes the range and each series' total/latest. */
export function describeMultiSeries<T>(
  what: string,
  rows: T[],
  x: (row: T) => string,
  series: { name: string; value: (row: T) => number | null | undefined }[],
  fmt: Fmt = fmtUsd,
  mode: 'total' | 'latest' | 'average' = 'total',
): string {
  if (rows.length === 0) return `${what}: no data for this period.`
  const head = `${what} from ${x(rows[0])} to ${x(rows[rows.length - 1])} (${rows.length} point${rows.length === 1 ? '' : 's'}).`
  const tails = series.map((s) => {
    const vals = rows.map(s.value).filter((v): v is number => typeof v === 'number' && Number.isFinite(v))
    if (vals.length === 0) return `${s.name}: no data`
    const total = vals.reduce((a, b) => a + b, 0)
    const v = mode === 'total' ? total : mode === 'average' ? total / vals.length : vals[vals.length - 1]
    return `${s.name} ${mode} ${fmt(v)}`
  })
  return `${head} ${tails.join('; ')}.`
}

/** Parts of a whole (bars, donuts): "8 models, total $4.10. Largest: gpt-4o $2.00 (49%), claude-x $1.10 (27%), …" */
export function describeParts(
  what: string,
  items: { name: string; value: number }[],
  fmt: Fmt = fmtUsd,
  top = 3,
): string {
  if (items.length === 0) return `${what}: no data for this period.`
  const total = items.reduce((s, i) => s + i.value, 0)
  const sorted = [...items].sort((a, b) => b.value - a.value).slice(0, top)
  const lead = sorted
    .map((i) => `${i.name} ${fmt(i.value)}${total > 0 ? ` (${((i.value / total) * 100).toFixed(0)}%)` : ''}`)
    .join(', ')
  return `${what}: ${items.length} item${items.length === 1 ? '' : 's'}, total ${fmt(total)}. Largest: ${lead}.`
}
