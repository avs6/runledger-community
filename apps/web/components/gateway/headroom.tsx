/**
 * Headroom (Wave 4): shared labels and the recorded-savings display used on the route
 * panel preview, run detail, the request explorer and the FinOps savings page.
 *
 * Everything shown here is recorded by the gateway per request (token counts the
 * compiler measured before and after compression), never a model of what might be saved.
 */
import type { HeadroomConfig, HeadroomMode, HeadroomRecordedSavings, HeadroomStatus } from '@/types/api'
import { formatCurrency, formatNumber } from '@/lib/format'

export const HEADROOM_MODES: { value: HeadroomMode; label: string; help: string }[] = [
  {
    value: 'cache',
    label: 'Cache (default)',
    help: 'Compresses only the newest turn, so the provider prompt cache keeps hitting on earlier turns.',
  },
  {
    value: 'token',
    label: 'Token',
    help: 'Compresses every eligible message for the most tokens saved; deterministic, so prefixes stay stable.',
  },
  {
    value: 'agent',
    label: 'Agent (lossless)',
    help: 'Lossless transforms only, for agent loops that must see tool output verbatim. Saves the least.',
  },
]

export const HEADROOM_DEFAULTS: HeadroomConfig = {
  enabled: false,
  mode: 'cache',
  kompress: true,
  compressors: null,
  protect_recent_turns: 2,
  min_tokens: 500,
  lossless_only: false,
  verbosity_steering: false,
}

/** Merge a stored `context_compiler_config.headroom` with the contract defaults. */
export function headroomFromConfig(raw: unknown): HeadroomConfig {
  const cfg = raw && typeof raw === 'object' ? (raw as Partial<HeadroomConfig>) : {}
  const mode = HEADROOM_MODES.some((m) => m.value === cfg.mode) ? (cfg.mode as HeadroomMode) : 'cache'
  return { ...HEADROOM_DEFAULTS, ...cfg, mode }
}

export type HeadroomField = 'protect_recent_turns' | 'min_tokens'

/** Validation rules for the Headroom fields, for `form.check(...)`. */
export function headroomRules(cfg: HeadroomConfig): Record<HeadroomField, string | false> {
  const intIn = (v: number, max: number) => Number.isInteger(v) && v >= 0 && v <= max
  return {
    protect_recent_turns: cfg.enabled && !intIn(cfg.protect_recent_turns, 100) && 'Enter a whole number of turns between 0 and 100',
    min_tokens: cfg.enabled && !intIn(cfg.min_tokens, 1_000_000) && 'Enter a whole number of tokens between 0 and 1,000,000',
  }
}

export const HEADROOM_STATUS_LABEL: Record<HeadroomStatus, string> = {
  applied: 'Applied',
  skipped: 'Skipped',
  failed_open: 'Failed open',
}

const STATUS_TONE: Record<HeadroomStatus, string> = {
  applied: 'bg-emerald-100 text-emerald-800 dark:bg-emerald-900/30 dark:text-emerald-300',
  skipped: 'bg-slate-100 text-slate-600 dark:bg-slate-800 dark:text-slate-300',
  failed_open: 'bg-amber-100 text-amber-800 dark:bg-amber-900/30 dark:text-amber-300',
}

export function HeadroomBadge({ status, mode }: { status?: HeadroomStatus | null; mode?: string | null }) {
  if (!status) return <span className="text-slate-400">—</span>
  return (
    <span className={`inline-flex items-center gap-1 rounded-full px-1.5 py-0.5 text-[10px] font-semibold ${STATUS_TONE[status] ?? STATUS_TONE.skipped}`}>
      {HEADROOM_STATUS_LABEL[status] ?? status}
      {mode && status === 'applied' && <span className="font-normal">· {mode}</span>}
    </span>
  )
}

export interface HeadroomFigures {
  status?: HeadroomStatus | null
  mode?: string | null
  reason?: string | null
  tokens_before?: number | null
  tokens_after?: number | null
  tokens_saved?: number | null
  cost_saved_usd?: string | number | null
}

/** One line of recorded Headroom figures: status, mode, tokens before → after, saved, reason. */
export function HeadroomFiguresLine({ data, label = 'Headroom' }: { data: HeadroomFigures; label?: string }) {
  const saved = data.tokens_saved ?? null
  const pct = data.tokens_before && saved != null && data.tokens_before > 0 ? saved / data.tokens_before : null
  return (
    <dl className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs" aria-label={`${label} recorded savings`}>
      <div className="flex items-center gap-1">
        <dt className="text-slate-500">{label}</dt>
        <dd><HeadroomBadge status={data.status} mode={data.mode} /></dd>
      </div>
      {data.tokens_before != null && (
        <div className="flex items-center gap-1">
          <dt className="text-slate-500">Tokens</dt>
          <dd className="font-mono">{formatNumber(data.tokens_before)} → {formatNumber(data.tokens_after ?? data.tokens_before)}</dd>
        </div>
      )}
      {saved != null && (
        <div className="flex items-center gap-1">
          <dt className="text-slate-500">Saved</dt>
          <dd className="font-semibold">
            {formatNumber(saved)} tokens{pct != null ? ` (${Math.round(pct * 100)}%)` : ''}
          </dd>
        </div>
      )}
      {data.cost_saved_usd != null && (
        <div className="flex items-center gap-1">
          <dt className="text-slate-500">Dollars saved</dt>
          <dd className="font-semibold">{formatCurrency(data.cost_saved_usd, { digits: 6 })}</dd>
        </div>
      )}
      {data.reason && (
        <div className="flex items-center gap-1">
          <dt className="text-slate-500">Reason</dt>
          <dd className="font-mono text-[11px]">{data.reason}</dd>
        </div>
      )}
    </dl>
  )
}

/**
 * FinOps savings page: Headroom savings recorded per gateway request over the window.
 * Labelled "recorded" because every figure is a measured token count, not a model.
 */
export function HeadroomRecordedSavingsCard({ data }: { data: HeadroomRecordedSavings | null | undefined }) {
  const total = data ? data.requests_applied + data.requests_skipped + data.requests_failed_open : 0
  const pct = data && data.tokens_before > 0 ? data.tokens_saved / data.tokens_before : null
  return (
    <section aria-labelledby="headroom-recorded-title" className="rounded-xl border border-emerald-200 bg-white p-5 shadow-sm dark:border-emerald-900 dark:bg-slate-900" data-testid="headroom-recorded-savings">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 id="headroom-recorded-title" className="text-sm font-bold text-slate-900 dark:text-white">Headroom token saving</h2>
        <span className="rounded-full bg-emerald-100 px-2 py-0.5 text-[10px] font-semibold text-emerald-800 dark:bg-emerald-900/40 dark:text-emerald-300">Recorded savings, not modelled</span>
      </div>
      <p className="mt-1 text-[11px] text-slate-500">
        Tokens the context compiler measured before and after Headroom compression on each request, priced at the
        route&apos;s input rate. Reported separately from the categories above so nothing is counted twice.
      </p>
      {!data || total === 0 ? (
        <p role="status" className="mt-3 rounded-lg border border-dashed border-slate-300 px-4 py-4 text-center text-xs text-slate-500 dark:border-slate-700 dark:text-slate-400">
          No request in this range ran Headroom. Turn it on for a route under Gateway › Routes › Context Compiler.
        </p>
      ) : (
        <>
          <dl className="mt-3 grid grid-cols-2 gap-3 md:grid-cols-4">
            <div>
              <dt className="text-[10px] font-semibold uppercase tracking-wider text-slate-500">Tokens saved</dt>
              <dd className="text-lg font-bold text-slate-900 dark:text-white">{formatNumber(data.tokens_saved)}{pct != null && <span className="ml-1 text-xs font-medium text-slate-500">({Math.round(pct * 100)}%)</span>}</dd>
            </div>
            <div>
              <dt className="text-[10px] font-semibold uppercase tracking-wider text-slate-500">Dollars saved</dt>
              <dd className="text-lg font-bold text-slate-900 dark:text-white">{formatCurrency(data.cost_saved_usd, { digits: 4 })}</dd>
            </div>
            <div>
              <dt className="text-[10px] font-semibold uppercase tracking-wider text-slate-500">Tokens before → after</dt>
              <dd className="font-mono text-sm text-slate-900 dark:text-white">{formatNumber(data.tokens_before)} → {formatNumber(data.tokens_after)}</dd>
            </div>
            <div>
              <dt className="text-[10px] font-semibold uppercase tracking-wider text-slate-500">Requests</dt>
              <dd className="text-xs text-slate-700 dark:text-slate-300">
                {formatNumber(data.requests_applied)} applied · {formatNumber(data.requests_skipped)} skipped ·{' '}
                <span className={data.requests_failed_open > 0 ? 'font-semibold text-amber-700 dark:text-amber-300' : ''}>{formatNumber(data.requests_failed_open)} failed open</span>
              </dd>
            </div>
          </dl>
          {data.by_mode.length > 0 && (
            <table className="mt-3 w-full text-left text-xs" aria-label="Headroom savings by mode">
              <thead>
                <tr className="border-b border-slate-200 text-slate-500 dark:border-slate-700">
                  <th scope="col" className="py-1 font-medium">Mode</th>
                  <th scope="col" className="py-1 font-medium">Requests</th>
                  <th scope="col" className="py-1 font-medium">Tokens saved</th>
                  <th scope="col" className="py-1 font-medium">Dollars saved</th>
                </tr>
              </thead>
              <tbody>
                {data.by_mode.map((m) => (
                  <tr key={m.mode} className="border-b border-slate-100 dark:border-slate-800">
                    <td className="py-1 font-medium">{m.mode}</td>
                    <td className="py-1">{formatNumber(m.requests)}</td>
                    <td className="py-1 font-mono">{formatNumber(m.tokens_saved)}</td>
                    <td className="py-1 font-mono">{formatCurrency(m.cost_saved_usd, { digits: 4 })}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </>
      )}
    </section>
  )
}
