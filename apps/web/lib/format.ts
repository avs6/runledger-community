/**
 * One way to show money, numbers, percentages and counts (review tr-gui "Formatters",
 * W3.5 #33). Use these instead of `$${n.toFixed(4)}` and local `money()` helpers, so the same
 * value reads the same on every page.
 *
 *   formatCurrency(0.0123)                 → "$0.0123"   (more digits for small amounts)
 *   formatCurrency(1234.5)                 → "$1,234.50"
 *   formatCurrency('12.3', { digits: 4 })  → "$12.3000"  (fixed digits, e.g. billing)
 *   formatNumber(12345)                    → "12,345"
 *   formatNumber(12345, { compact: true }) → "12.3K"
 *   formatPercent(12.34)                   → "12.3%"
 *   formatPercent(0.1234, { fraction: true }) → "12.3%"
 *   formatPercent(5, { signed: true })     → "+5.0%"
 *   formatCount(3, UNITS.runs)             → "3 runs"
 *
 * API values arrive as numbers or decimal strings; `null`, `undefined`, '' and anything that
 * isn't a finite number render as `empty` (default "—").
 *
 * Currency is USD everywhere today (the API stores USD); internationalisation is an open
 * owner decision (W3.5 #36). Keep the currency code in this file so that change is one place.
 */

export type Numeric = number | string | null | undefined

const CURRENCY = 'USD'
const LOCALE = 'en-US'

export function toNumber(v: Numeric): number | null {
  if (v === null || v === undefined || v === '') return null
  const n = typeof v === 'number' ? v : Number(v)
  return Number.isFinite(n) ? n : null
}

const cache = new Map<string, Intl.NumberFormat>()
function nf(key: string, opts: Intl.NumberFormatOptions): Intl.NumberFormat {
  let f = cache.get(key)
  if (!f) {
    f = new Intl.NumberFormat(LOCALE, opts)
    cache.set(key, f)
  }
  return f
}

/** Digits for an amount: cents for $1 and up, more for fractions of a cent. */
function adaptiveDigits(n: number): number {
  const a = Math.abs(n)
  if (a === 0 || a >= 1) return 2
  if (a >= 0.001) return 4
  return 6
}

export function formatCurrency(v: Numeric, opts: { digits?: number; empty?: string } = {}): string {
  const n = toNumber(v)
  if (n === null) return opts.empty ?? '—'
  const digits = opts.digits ?? adaptiveDigits(n)
  return nf(`c${digits}`, {
    style: 'currency',
    currency: CURRENCY,
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  }).format(n)
}

export function formatNumber(v: Numeric, opts: { digits?: number; compact?: boolean; empty?: string } = {}): string {
  const n = toNumber(v)
  if (n === null) return opts.empty ?? '—'
  if (opts.compact) {
    return nf('compact', { notation: 'compact', maximumFractionDigits: 1 }).format(n)
  }
  const digits = opts.digits ?? 0
  return nf(`n${digits}`, { minimumFractionDigits: digits, maximumFractionDigits: digits }).format(n)
}

/**
 * A percentage. By default `v` is already in percent (12.3 → "12.3%"); pass `fraction: true`
 * for ratios (0.123 → "12.3%"). `signed` adds "+" to positive changes.
 */
export function formatPercent(
  v: Numeric,
  opts: { fraction?: boolean; digits?: number; signed?: boolean; empty?: string } = {},
): string {
  const raw = toNumber(v)
  if (raw === null) return opts.empty ?? '—'
  const n = opts.fraction ? raw * 100 : raw
  const digits = opts.digits ?? 1
  const body = `${nf(`p${digits}`, { minimumFractionDigits: digits, maximumFractionDigits: digits }).format(n)}%`
  return opts.signed && n > 0 ? `+${body}` : body
}

/**
 * The units RunLedger counts (review ui-fixes #12, W3.5 #32). They are different things:
 * a run is one execution of a workflow or agent; a model call is one provider call inside a
 * run; a request is one call that reached the gateway (it may be served from cache or
 * blocked, so it isn't always a model call). Label every count with its unit.
 */
export const UNITS = {
  runs: ['run', 'runs'],
  modelCalls: ['model call', 'model calls'],
  requests: ['request', 'requests'],
  sessions: ['session', 'sessions'],
  tokens: ['token', 'tokens'],
  toolCalls: ['tool call', 'tool calls'],
} as const satisfies Record<string, readonly [string, string]>

export type Unit = (typeof UNITS)[keyof typeof UNITS]

/** "1 run", "12,345 model calls", "1.2K requests" (compact). */
export function formatCount(v: Numeric, unit: readonly [string, string], opts: { compact?: boolean; empty?: string } = {}): string {
  const n = toNumber(v)
  if (n === null) return opts.empty ?? '—'
  return `${formatNumber(n, { compact: opts.compact })} ${n === 1 ? unit[0] : unit[1]}`
}
