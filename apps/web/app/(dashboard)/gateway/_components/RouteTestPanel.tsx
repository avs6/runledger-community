'use client'

import { useMemo, useState } from 'react'
import { FlaskConical, RefreshCw } from 'lucide-react'
import { previewGatewayRoute, type GatewayRoutePreview } from '@/lib/api/gateway'
import { apiErrorMessage } from '@/lib/api'
import { SectionError } from '@/components/ui/async-card'
import { parseCsvTags } from './shared'
import { useGateway } from './useGatewayState'
import { ScrollRegion } from '@/components/ui/scroll-region'
import { formatCurrency } from '@/lib/format'
import { HeadroomFiguresLine } from '@/components/gateway/headroom'
import type { HeadroomConfig } from '@/types/api'

function usd(value: string | null): string {
  return formatCurrency(value, { empty: 'unpriced' })
}

/** Sample requests for the Headroom preview: the content types it compresses differently. */
const SAMPLES: { label: string; prompt: string }[] = [
  {
    label: 'Tool output (JSON)',
    prompt: `Which orders are late? Tool result:\n${JSON.stringify(
      Array.from({ length: 40 }, (_, i) => ({
        order_id: `ord_${1000 + i}`,
        status: i % 7 === 0 ? 'late' : 'on_time',
        carrier: ['ups', 'dhl', 'fedex'][i % 3],
        eta_days: (i % 5) + 1,
        warehouse: 'eu-west-2',
        notes: '',
      })),
    )}`,
  },
  {
    label: 'Log excerpt',
    prompt: `Why did the deploy fail?\n${Array.from({ length: 60 }, (_, i) =>
      `2026-12-07T10:${String(i % 60).padStart(2, '0')}:00Z ${i === 47 ? 'ERROR db migration 112 timed out after 30s' : 'INFO healthcheck ok service=api latency_ms=12'}`,
    ).join('\n')}`,
  },
  { label: 'Short prompt', prompt: 'Summarise this support ticket in two sentences.' },
]

/**
 * Test request (ENH): dry-run an alias through the same route selection the gateway uses,
 * and show the chosen route, its estimated cost and its recent latency. No provider call.
 *
 * With `headroom` (the route panel's "Preview on a sample request", W4-C) it also runs the
 * sample through the context compiler with that Headroom config and shows tokens before and
 * after and the decision's `headroom` object. Compact mode renders no <form>, so it can sit
 * inside the route form.
 */
export function RouteTestPanel({ fixedAlias, headroom, compact = false }: { fixedAlias?: string; headroom?: HeadroomConfig; compact?: boolean } = {}) {
  const { apiKey, gatewayRoutes } = useGateway()
  const aliases = useMemo(
    () => Array.from(new Set(gatewayRoutes.map((r) => r.alias))).sort(),
    [gatewayRoutes],
  )
  const [model, setModel] = useState('')
  const [prompt, setPrompt] = useState(headroom ? SAMPLES[0].prompt : SAMPLES[2].prompt)
  const [tags, setTags] = useState('')
  const [region, setRegion] = useState('')
  const [outputTokens, setOutputTokens] = useState('256')
  const [withHeadroom, setWithHeadroom] = useState(Boolean(headroom))
  const [running, setRunning] = useState(false)
  const [error, setError] = useState('')
  const [result, setResult] = useState<GatewayRoutePreview | null>(null)
  const alias = fixedAlias?.trim() || model || aliases[0] || ''
  const aliasKnown = aliases.includes(alias)

  async function run(e?: React.FormEvent) {
    e?.preventDefault()
    if (!apiKey || !alias) return
    setRunning(true)
    setError('')
    try {
      setResult(
        await previewGatewayRoute(apiKey, {
          model: alias,
          prompt,
          tags: parseCsvTags(tags),
          region: region.trim() || null,
          expected_output_tokens: parseInt(outputTokens, 10) || 0,
          include_headroom: withHeadroom,
          headroom: headroom ? { ...headroom } : null,
        }),
      )
    } catch (err) {
      setError(apiErrorMessage(err, 'Test request failed'))
    } finally {
      setRunning(false)
    }
  }

  const input = 'rounded-lg border border-slate-200 bg-white px-2 py-1 text-xs dark:border-slate-700 dark:bg-slate-900'
  const runButton = (
    <button
      type={compact ? 'button' : 'submit'}
      onClick={compact ? () => void run() : undefined}
      disabled={running || !alias}
      className="flex items-center gap-1 rounded-lg bg-violet-600 px-3 py-1 text-xs font-semibold text-white hover:bg-violet-700 disabled:opacity-50"
    >
      {running && <RefreshCw className="h-3 w-3 animate-spin" aria-hidden />}{compact ? 'Preview' : 'Run'}
    </button>
  )

  const controls = compact ? (
    <div className="flex flex-col gap-2">
      <div className="flex flex-wrap items-end gap-2">
        <label className="flex flex-col gap-0.5 text-[10px] text-slate-500">Sample
          <select aria-label="Sample request" onChange={(e) => setPrompt(SAMPLES[Number(e.target.value)].prompt)} className={input} defaultValue="0">
            {SAMPLES.map((s, i) => <option key={s.label} value={i}>{s.label}</option>)}
          </select>
        </label>
        {!fixedAlias && (
          <label className="flex flex-col gap-0.5 text-[10px] text-slate-500">Alias
            <select aria-label="Alias to preview" value={alias} onChange={(e) => setModel(e.target.value)} className={input}>
              {aliases.length === 0 && <option value="">No routes yet</option>}
              {aliases.map((a) => <option key={a} value={a}>{a}</option>)}
            </select>
          </label>
        )}
        {runButton}
      </div>
      <label className="flex flex-col gap-0.5 text-[10px] text-slate-500">Sample request
        <textarea aria-label="Sample request text" rows={4} value={prompt} onChange={(e) => setPrompt(e.target.value)} className={`${input} font-mono text-[10px]`} />
      </label>
      {fixedAlias !== undefined && !aliasKnown && (
        <p className="text-[10px] text-slate-500">Save the route first: the preview resolves &lsquo;{alias || 'its alias'}&rsquo; through the routing table.</p>
      )}
    </div>
  ) : (
    <form onSubmit={run} className="grid grid-cols-1 gap-2 md:grid-cols-6">
      <label className="flex flex-col gap-0.5 text-[10px] text-slate-500">Alias
        <select aria-label="Alias to test" value={alias} onChange={(e) => setModel(e.target.value)} className={input}>
          {aliases.length === 0 && <option value="">No routes yet</option>}
          {aliases.map((a) => <option key={a} value={a}>{a}</option>)}
        </select>
      </label>
      <label className="flex flex-col gap-0.5 text-[10px] text-slate-500 md:col-span-2">Prompt
        <input aria-label="Test prompt" value={prompt} onChange={(e) => setPrompt(e.target.value)} className={input} />
      </label>
      <label className="flex flex-col gap-0.5 text-[10px] text-slate-500">Tags
        <input aria-label="Request tags, comma separated" value={tags} onChange={(e) => setTags(e.target.value)} placeholder="tier:gold" className={input} />
      </label>
      <label className="flex flex-col gap-0.5 text-[10px] text-slate-500">Region
        <input aria-label="Preferred region" value={region} onChange={(e) => setRegion(e.target.value)} placeholder="any" className={input} />
      </label>
      <div className="flex items-end gap-2">
        <label className="flex flex-1 flex-col gap-0.5 text-[10px] text-slate-500">Output tokens
          <input aria-label="Expected output tokens" type="number" min={0} value={outputTokens} onChange={(e) => setOutputTokens(e.target.value)} className={input} />
        </label>
        {runButton}
      </div>
      <label className="flex items-center gap-1 text-[10px] text-slate-500 md:col-span-6">
        <input type="checkbox" checked={withHeadroom} onChange={(e) => setWithHeadroom(e.target.checked)} />
        Also run the route&apos;s Headroom stage on the prompt (tokens before and after)
      </label>
    </form>
  )

  const body = (
    <>
      {controls}
      {error && <div className="mt-2"><SectionError message={error} /></div>}
      {result && (
        <div className="mt-3 space-y-2" aria-live="polite">
          {result.headroom && (
            <div className="space-y-1 rounded-lg border border-emerald-200 bg-emerald-50/50 p-2 dark:border-emerald-900 dark:bg-emerald-950/20" data-testid="headroom-preview">
              <HeadroomFiguresLine data={result.headroom} />
              <p className="break-all font-mono text-[10px] text-slate-500" title="The decision trace's headroom object">
                decision.headroom = {JSON.stringify({
                  status: result.headroom.status,
                  mode: result.headroom.mode,
                  tokens_saved: result.headroom.tokens_saved,
                  cost_saved_usd: result.headroom.cost_saved_usd,
                  reason: result.headroom.reason,
                })}
              </p>
            </div>
          )}
          <div className="flex flex-wrap gap-3 text-xs">
            <span><span className="text-slate-500">Decision:</span> <code className="font-mono">{result.decision_reason}</code></span>
            {result.policy_type && <span><span className="text-slate-500">Policy:</span> {result.policy_type}</span>}
            <span><span className="text-slate-500">Est. cost:</span> <b>{usd(result.est_cost_usd)}</b> ({result.est_input_tokens} in / {result.est_output_tokens} out)</span>
            <span><span className="text-slate-500">p50 latency:</span> <b>{result.p50_latency_ms ? `${parseFloat(result.p50_latency_ms).toFixed(0)} ms` : 'no traffic yet'}</b></span>
            {result.fallback_aliases.length > 0 && <span><span className="text-slate-500">Fallbacks:</span> {result.fallback_aliases.join(' → ')}</span>}
          </div>
          {result.warnings.map((w) => (
            <p key={w} className="text-xs text-status-warning">{w}</p>
          ))}
          {!compact && result.candidates.length > 0 && (
            <ScrollRegion label="Candidate routes">
              <table className="w-full text-left text-xs" aria-label="Candidate routes">
                <thead>
                  <tr className="border-b border-slate-200 text-slate-500 dark:border-slate-700">
                    <th scope="col" className="py-1 font-medium">Route</th>
                    <th scope="col" className="py-1 font-medium">Priority</th>
                    <th scope="col" className="py-1 font-medium">Region</th>
                    <th scope="col" className="py-1 font-medium">Est. cost</th>
                    <th scope="col" className="py-1 font-medium">p50 / p95 (7d)</th>
                  </tr>
                </thead>
                <tbody>
                  {result.candidates.map((c) => (
                    <tr key={c.route_id} className={`border-b border-slate-100 dark:border-slate-800 ${c.selected ? 'bg-violet-50 font-semibold dark:bg-violet-950/30' : ''}`}>
                      <td className="py-1">{c.selected && <span className="mr-1 text-violet-600">●</span>}{c.provider}/{c.target_model}</td>
                      <td className="py-1">{c.priority}</td>
                      <td className="py-1">{c.region ?? '—'}</td>
                      <td className="py-1">{usd(c.est_cost_usd)}</td>
                      <td className="py-1">{c.p50_latency_ms ? `${parseFloat(c.p50_latency_ms).toFixed(0)} / ${parseFloat(c.p95_latency_ms ?? '0').toFixed(0)} ms (${c.sample_size})` : '—'}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </ScrollRegion>
          )}
        </div>
      )}
    </>
  )

  if (compact) return <div data-testid="headroom-preview-panel">{body}</div>
  return (
    <section className="rounded-xl border border-slate-200 bg-white p-4 dark:border-slate-700 dark:bg-slate-900" aria-labelledby="route-test-title">
      <div className="mb-2 flex items-center gap-2">
        <FlaskConical className="h-4 w-4 text-violet-500" aria-hidden />
        <h2 id="route-test-title" className="text-sm font-semibold text-slate-900 dark:text-white">Test request</h2>
        <span className="text-[10px] text-slate-500">Dry run · same selection as the gateway · no provider call</span>
      </div>
      {body}
    </section>
  )
}
