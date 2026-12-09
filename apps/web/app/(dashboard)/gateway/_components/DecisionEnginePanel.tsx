'use client'

import { useCallback, useEffect, useState } from 'react'
import { getGatewayEngine, updateGatewayEngine } from '@/lib/api'
import type { GatewayDecisionEngine, GatewayEngineState } from '@/types/api'
import { AsyncCard } from '@/components/ui/async-card'

const ENGINES: { value: GatewayDecisionEngine; label: string; help: string }[] = [
  { value: 'python', label: 'Python', help: 'The control plane decides every request (the default).' },
  {
    value: 'shadow',
    label: 'Shadow',
    help: 'Python decides and is served; the gateway also decides, changing nothing, and counts whether the answers match.',
  },
  {
    value: 'rust',
    label: 'Rust',
    help: 'The gateway decides from the rule snapshot; anything it cannot decide falls back to Python.',
  },
]

function pct(value: number | null, digits = 2): string {
  return value == null ? '—' : `${(value * 100).toFixed(digits)}%`
}

/**
 * W5-B: which engine decides this workspace's gateway requests, with the shadow
 * evidence the switch to Rust requires. Rolling back is the same switch (no redeploy).
 */
export function DecisionEnginePanel({ apiKey, canManage }: { apiKey: string; canManage: boolean }) {
  const [state, setState] = useState<GatewayEngineState | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [choice, setChoice] = useState<GatewayDecisionEngine>('python')
  const [force, setForce] = useState(false)
  const [saving, setSaving] = useState(false)
  const [saveError, setSaveError] = useState<string | null>(null)

  const load = useCallback(async () => {
    setError(null)
    try {
      const next = await getGatewayEngine(apiKey)
      setState(next)
      setChoice(next.engine)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load the decision engine')
    }
  }, [apiKey])

  useEffect(() => {
    void load()
  }, [load])

  const save = async () => {
    setSaving(true)
    setSaveError(null)
    try {
      const next = await updateGatewayEngine(apiKey, { engine: choice, force: choice === 'rust' && force })
      setState(next)
      setChoice(next.engine)
      setForce(false)
    } catch (err) {
      setSaveError(err instanceof Error ? err.message : 'Failed to switch the engine')
    } finally {
      setSaving(false)
    }
  }

  const stats = state?.stats
  const window = stats?.window
  const needsForce = choice === 'rust' && state?.engine !== 'rust' && stats && !stats.ready_for_rust

  return (
    <section id="gateway-decision-engine">
      <AsyncCard
        title="Decision engine"
        description={`Which engine decides this workspace's gateway preflight: auth, IP ACL, limits, budgets, guardrails and route order. Numbers cover the last ${stats?.window_days ?? 7} days.`}
        loading={state === null && !error}
        error={error}
        onRetry={load}
      >
        {state && window && (
          <div className="space-y-3 text-sm">
            <fieldset className="space-y-1" disabled={!canManage || saving}>
              <legend className="mb-1 text-xs text-slate-500 dark:text-slate-400">Engine</legend>
              {ENGINES.map((e) => (
                <label key={e.value} className="flex cursor-pointer items-start gap-2">
                  <input
                    type="radio"
                    name="gateway-engine"
                    value={e.value}
                    checked={choice === e.value}
                    onChange={() => setChoice(e.value)}
                    className="mt-0.5 h-4 w-4 border-slate-300 text-violet-600 focus:ring-violet-500"
                  />
                  <span>
                    <span className="font-semibold text-slate-900 dark:text-slate-100">{e.label}</span>
                    {state.engine === e.value && <span className="ml-1 text-xs text-violet-700 dark:text-violet-300">(current)</span>}
                    <span className="block text-xs text-slate-500 dark:text-slate-400">{e.help}</span>
                  </span>
                </label>
              ))}
            </fieldset>
            {needsForce && (
              <label className="flex items-center gap-2 text-xs text-amber-700 dark:text-amber-400">
                <input type="checkbox" checked={force} onChange={(e) => setForce(e.target.checked)} disabled={!canManage || saving} />
                No mismatch-free shadow traffic yet: switch anyway (for an internal or test workspace)
              </label>
            )}
            {canManage && (
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={save}
                  disabled={saving || choice === state.engine || (needsForce && !force)}
                  className="rounded-lg bg-violet-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-violet-700 disabled:opacity-50"
                >
                  {saving ? 'Saving…' : 'Apply'}
                </button>
                {saveError && (
                  <span role="alert" className="text-xs text-red-600 dark:text-red-400">
                    {saveError}
                  </span>
                )}
              </div>
            )}
            <dl className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-6">
              {(
                [
                  ['Shadow compared', String(window.shadow_compared)],
                  ['Shadow mismatches', `${window.shadow_mismatches} (${pct(window.shadow_mismatch_rate, 3)})`],
                  ['Served by Rust', String(window.rust_served)],
                  ['Fallback rate', pct(window.fallback_rate, 1)],
                  ['Overhead p99', window.overhead_p99_ms == null ? '—' : `${window.overhead_p99_ms.toFixed(2)} ms`],
                  ['Ready for Rust', stats.ready_for_rust ? 'yes' : 'not yet'],
                ] as const
              ).map(([label, value]) => (
                <div key={label} className="rounded-lg border border-slate-200 px-3 py-2 dark:border-slate-700">
                  <dt className="text-xs text-slate-500 dark:text-slate-400">{label}</dt>
                  <dd className="mt-1 font-semibold text-slate-900 dark:text-slate-100">{value}</dd>
                </div>
              ))}
            </dl>
            {Object.keys(window.fallback_reasons).length > 0 && (
              <div>
                <div className="mb-1 text-xs text-slate-500 dark:text-slate-400">Fallbacks to Python, by reason</div>
                <ul className="flex flex-wrap gap-2">
                  {Object.entries(window.fallback_reasons).map(([reason, count]) => (
                    <li key={reason} className="rounded border border-slate-200 px-2 py-0.5 font-mono text-xs dark:border-slate-700">
                      {reason}: {count}
                    </li>
                  ))}
                </ul>
              </div>
            )}
            {stats.recent_mismatches.length > 0 && (
              <div>
                <div className="mb-1 text-xs text-slate-500 dark:text-slate-400">Recent shadow mismatches (fields that differed)</div>
                <ul className="divide-y divide-slate-100 dark:divide-slate-800">
                  {stats.recent_mismatches.map((m, i) => (
                    <li key={`${m.request_id}-${i}`} className="py-1.5 text-xs">
                      <span className="text-slate-500 dark:text-slate-400">{new Date(m.at).toLocaleString()}</span>{' '}
                      <span className="font-mono">
                        rust={m.rust} python={m.python}
                      </span>{' '}
                      <span className="font-mono text-amber-700 dark:text-amber-400">{m.paths.join(', ')}</span>
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </div>
        )}
      </AsyncCard>
    </section>
  )
}
