'use client'

import { useCallback, useEffect, useState } from 'react'
import Link from 'next/link'
import { useSession } from 'next-auth/react'
import { ArrowRight, CheckCircle2, Circle, ExternalLink, RefreshCw, Rocket, Route } from 'lucide-react'
import { getOnboardingChecklist, type ChecklistStep, type OnboardingChecklist } from '@/lib/api'
import { docsUrl } from '@/lib/docs'
import { InlineHelp, type HelpTopic } from '@/components/help/InlineHelp'
import { SectionError } from '@/components/ui/async-card'
import { Skeleton } from '@/components/ui/skeleton'

const STEP_HELP: Record<ChecklistStep['key'], HelpTopic> = {
  connect_provider: 'gateway_route',
  first_request: 'run',
  set_budget: 'budget',
  add_policy: 'tool_policy',
}

const CTA: Record<ChecklistStep['key'], string> = {
  connect_provider: 'Add a route',
  first_request: 'Get the snippet',
  set_budget: 'Create a budget',
  add_policy: 'Add a policy',
}

/**
 * The four first-run steps from GET /onboarding/checklist. Each is done only when the
 * records it describes exist (nothing is ticked by hand); defining the workflow itself
 * is the /workflows/new wizard, linked from here.
 */
export function FirstRunChecklist({ compact = false }: { compact?: boolean }) {
  const { data: session } = useSession()
  const apiKey = (session as { apiKey?: string } | null)?.apiKey ?? ''
  const [data, setData] = useState<OnboardingChecklist | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [loading, setLoading] = useState(false)

  const load = useCallback(async () => {
    if (!apiKey) return
    setLoading(true)
    setError(null)
    try {
      setData(await getOnboardingChecklist(apiKey))
    } catch {
      setError('Couldn’t load the first-run checklist.')
    } finally {
      setLoading(false)
    }
  }, [apiKey])

  useEffect(() => { load() }, [load])

  return (
    <section aria-labelledby="first-run-heading" className="rounded-2xl border border-slate-200 bg-white/90 p-5 shadow-sm dark:border-slate-800 dark:bg-slate-900/80">
      <div className="flex items-start justify-between gap-4">
        <div className="flex items-start gap-3">
          <div className="rounded-xl bg-indigo-100 p-2 ring-1 ring-indigo-200 dark:bg-indigo-500/20 dark:ring-indigo-500/30">
            <Rocket className="h-5 w-5 text-indigo-600 dark:text-indigo-400" aria-hidden="true" />
          </div>
          <div>
            <h1 id="first-run-heading" className="text-2xl font-semibold tracking-tight text-slate-950 dark:text-white">Get started</h1>
            <p className="mt-0.5 text-sm text-slate-500 dark:text-slate-400">
              Four steps to governed gateway traffic. Each one completes itself when RunLedger sees the real thing.
            </p>
          </div>
        </div>
        <button type="button" onClick={load} disabled={loading} className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 px-2.5 py-1.5 text-xs text-slate-600 hover:bg-slate-50 disabled:opacity-50 dark:border-slate-700 dark:text-slate-300 dark:hover:bg-slate-800">
          <RefreshCw className={`h-3.5 w-3.5 ${loading ? 'animate-spin' : ''}`} aria-hidden="true" /> Re-check
        </button>
      </div>

      {error && <div className="mt-4"><SectionError message={error} onRetry={load} /></div>}

      {!data && !error && (
        <div className="mt-4 space-y-2">
          {[0, 1, 2, 3].map((i) => <Skeleton key={i} className="h-14 w-full" />)}
        </div>
      )}

      {data && (
        <>
          <div className="mt-4 space-y-1.5">
            <div className="flex items-center justify-between text-xs">
              <span className="font-medium text-slate-600 dark:text-slate-300">{data.completed} of {data.total} steps done</span>
              <span className="font-bold text-indigo-600 dark:text-indigo-400">{data.pct}%</span>
            </div>
            <div className="h-2 w-full overflow-hidden rounded-full bg-slate-200 dark:bg-slate-700" role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={data.pct} aria-label="First-run progress">
              <div className="h-full rounded-full bg-indigo-500 transition-all duration-700" style={{ width: `${data.pct}%` }} />
            </div>
          </div>

          <div className={`mt-4 flex flex-wrap items-center justify-between gap-2 rounded-lg border px-3 py-2 text-sm ${data.workflow.defined ? 'border-slate-200 bg-slate-50/80 dark:border-slate-700 dark:bg-slate-800/40' : 'border-indigo-200 bg-indigo-50/80 dark:border-indigo-800 dark:bg-indigo-950/30'}`}>
            <span className="flex items-center gap-2 text-slate-700 dark:text-slate-200">
              <Route className="h-4 w-4 text-indigo-500" aria-hidden="true" />
              {data.workflow.defined
                ? `${data.workflow.count} workflow${data.workflow.count === 1 ? '' : 's'} defined.`
                : 'Start by naming the work: a workflow collects runs, cost, budgets and policies.'}
              <InlineHelp topic="workflow" />
            </span>
            <Link href={data.workflow.defined ? '/workflows' : data.workflow.wizard_href} className="inline-flex items-center gap-1 text-sm font-medium text-indigo-600 hover:underline dark:text-indigo-400">
              {data.workflow.defined ? 'View workflows' : 'Set up a workflow'} <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
            </Link>
          </div>

          <ol className="mt-3 space-y-2">
            {data.steps.map((step, i) => (
              <li key={step.key} className={`flex items-start gap-3 rounded-lg border p-3 ${step.done ? 'border-emerald-200 bg-emerald-50/50 dark:border-emerald-900/50 dark:bg-emerald-950/20' : 'border-slate-200 dark:border-slate-700'}`}>
                {step.done
                  ? <CheckCircle2 className="mt-0.5 h-5 w-5 shrink-0 text-status-success" aria-label="Done" />
                  : <Circle className="mt-0.5 h-5 w-5 shrink-0 text-slate-300 dark:text-slate-600" aria-label="Not done" />}
                <div className="min-w-0 flex-1">
                  <p className="flex items-center gap-1 text-sm font-medium text-slate-900 dark:text-white">
                    <span className="text-slate-400">{i + 1}.</span> {step.title}
                    <InlineHelp topic={STEP_HELP[step.key]} />
                  </p>
                  {!compact && <p className="text-xs text-slate-500 dark:text-slate-400">{step.description}</p>}
                  <p className={`mt-0.5 text-xs ${step.done ? 'text-emerald-700 dark:text-emerald-300' : 'text-slate-500 dark:text-slate-400'}`}>
                    {step.evidence}
                    {step.done && step.completed_at && <> · since {new Date(step.completed_at).toLocaleDateString()}</>}
                  </p>
                </div>
                <div className="flex shrink-0 flex-col items-end gap-1">
                  {!step.done && (
                    <Link href={step.href} className="inline-flex items-center gap-1 rounded-lg bg-indigo-600 px-2.5 py-1 text-xs font-medium text-white hover:bg-indigo-700">
                      {CTA[step.key]} <ArrowRight className="h-3 w-3" aria-hidden="true" />
                    </Link>
                  )}
                  <a href={docsUrl(step.docs_path)} target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-1 text-[11px] text-slate-500 hover:text-indigo-600 dark:text-slate-400">
                    Docs <ExternalLink className="h-3 w-3" aria-hidden="true" />
                  </a>
                </div>
              </li>
            ))}
          </ol>
        </>
      )}
    </section>
  )
}
