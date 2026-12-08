'use client'

import Link from 'next/link'
import { TrendingDown } from 'lucide-react'
import type { FlywheelRecommendation } from '@/types/api'
import { pctStr } from './shared'

const KIND_STYLE: Record<string, string> = {
  switch: 'bg-emerald-100 text-emerald-700 dark:bg-emerald-900/30 dark:text-emerald-300',
  explore: 'bg-amber-100 text-amber-700 dark:bg-amber-900/30 dark:text-amber-300',
  guardrail: 'bg-red-100 text-red-700 dark:bg-red-900/30 dark:text-red-300',
}

type HeadroomCheck = {
  mode?: string
  baseline_quality?: number | null
  proposed_quality?: number | null
  quality_ratio?: number | null
  threshold_ratio?: number
  sample_size?: number
  min_sample_size?: number
  passed?: boolean
}

const hrMode = (cfg: Record<string, unknown>) => (typeof cfg.headroom === 'string' ? cfg.headroom : 'off')

/** The Headroom part of a recommendation (Wave 4): the mode change and the quality check
 * against the uncompressed baseline (≥95% on ≥30 samples, from the Headroom spike). */
function HeadroomChange({ rec: r }: { rec: FlywheelRecommendation }) {
  const from = hrMode(r.current_config)
  const to = hrMode(r.proposed_config)
  if (from === to) return null
  const check = (r.proposed_config._headroom_check ?? null) as HeadroomCheck | null
  return (
    <p className="mt-1 text-[11px] text-emerald-800 dark:text-emerald-300" data-testid="flywheel-headroom">
      Headroom <span className="font-mono">{from}</span> → <span className="font-mono font-semibold">{to}</span>
      {check && (
        <span className="text-slate-500 dark:text-slate-400">
          {' '}· quality {check.quality_ratio != null ? `${Math.round(check.quality_ratio * 100)}%` : 'unmeasured'} of the uncompressed baseline
          {' '}(needs {Math.round((check.threshold_ratio ?? 0.95) * 100)}% on n≥{check.min_sample_size ?? 30}; n={check.sample_size ?? 0})
          {check.passed ? ' · passed' : ' · canary first'}
        </span>
      )}
    </p>
  )
}

/** What one Flywheel recommendation proposes and why. No actions: the Flywheel panel adds those. */
export function FlywheelRecommendationSummary({ rec: r }: { rec: FlywheelRecommendation }) {
  const { _headroom_check: _check, ...proposed } = r.proposed_config
  return (
    <div className="min-w-0">
      <div className="flex items-center gap-2">
        <span className={`rounded-full px-2 py-0.5 text-[10px] font-semibold ${KIND_STYLE[r.kind] ?? 'bg-slate-100 text-slate-600'}`}>{r.kind}</span>
        <span className="font-mono text-sm dark:text-slate-200 truncate">{r.segment_key}</span>
        <span className="text-[10px] text-slate-400">· {r.confidence} confidence · n={r.sample_size}</span>
      </div>
      <p className="mt-1.5 text-xs text-slate-600 dark:text-slate-300">{r.rationale}</p>
      <HeadroomChange rec={r} />
      <div className="mt-2 flex flex-wrap gap-x-5 gap-y-1 text-[11px] text-slate-500 dark:text-slate-400">
        <span>cost <span className={Number(r.est_cost_delta_pct) < 0 ? 'text-emerald-600 dark:text-emerald-400 font-semibold' : 'text-red-500 dark:text-red-400 font-semibold'}>{pctStr(r.est_cost_delta_pct)}</span></span>
        <span>quality {r.current_quality != null ? Number(r.current_quality).toFixed(2) : '—'} → {r.proposed_quality != null ? Number(r.proposed_quality).toFixed(2) : '—'} (SLA {Number(r.min_quality).toFixed(2)})</span>
        <span className="font-mono truncate">{JSON.stringify(proposed)}</span>
      </div>
    </div>
  )
}

/** Pending Flywheel recommendations for one route alias (Policies › Analyze). */
export function RecommendationPanel({ alias, recs }: { alias: string; recs: FlywheelRecommendation[] }) {
  return (
    <div className="space-y-2 rounded-xl border border-slate-200 dark:border-slate-700 bg-white/80 p-4 dark:bg-slate-900/20">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="flex items-center gap-1.5 text-sm font-semibold text-slate-800 dark:text-slate-100">
          <TrendingDown aria-hidden="true" className="h-4 w-4" />
          Flywheel recommendations
        </span>
        <Link href="/gateway?tab=advanced" className="text-xs font-medium text-indigo-600 hover:underline dark:text-indigo-400">
          {recs.length > 0 ? 'Review and apply in the Flywheel' : 'Open the Flywheel'}
        </Link>
      </div>
      {recs.length === 0 ? (
        <p className="text-sm text-slate-600 dark:text-slate-300">
          No pending recommendation for <span className="font-mono">{alias}</span>. The Flywheel makes one per alias
          when it is enabled and segments by alias.
        </p>
      ) : (
        recs.map((r) => <FlywheelRecommendationSummary key={r.id} rec={r} />)
      )}
    </div>
  )
}
