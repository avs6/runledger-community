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

/** What one Flywheel recommendation proposes and why. No actions: the Flywheel panel adds those. */
export function FlywheelRecommendationSummary({ rec: r }: { rec: FlywheelRecommendation }) {
  return (
    <div className="min-w-0">
      <div className="flex items-center gap-2">
        <span className={`rounded-full px-2 py-0.5 text-[10px] font-semibold ${KIND_STYLE[r.kind] ?? 'bg-slate-100 text-slate-600'}`}>{r.kind}</span>
        <span className="font-mono text-sm dark:text-slate-200 truncate">{r.segment_key}</span>
        <span className="text-[10px] text-slate-400">· {r.confidence} confidence · n={r.sample_size}</span>
      </div>
      <p className="mt-1.5 text-xs text-slate-600 dark:text-slate-300">{r.rationale}</p>
      <div className="mt-2 flex flex-wrap gap-x-5 gap-y-1 text-[11px] text-slate-500 dark:text-slate-400">
        <span>cost <span className={Number(r.est_cost_delta_pct) < 0 ? 'text-emerald-600 dark:text-emerald-400 font-semibold' : 'text-red-500 dark:text-red-400 font-semibold'}>{pctStr(r.est_cost_delta_pct)}</span></span>
        <span>quality {r.current_quality != null ? Number(r.current_quality).toFixed(2) : '—'} → {r.proposed_quality != null ? Number(r.proposed_quality).toFixed(2) : '—'} (SLA {Number(r.min_quality).toFixed(2)})</span>
        <span className="font-mono truncate">{JSON.stringify(r.proposed_config)}</span>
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
