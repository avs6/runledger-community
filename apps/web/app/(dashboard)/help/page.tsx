'use client'

import Link from 'next/link'
import { BookOpen, Code2, ExternalLink, HelpCircle, Rocket, Route } from 'lucide-react'
import { PageHeader } from '@/components/ui/page-header'
import { HELP_TOPICS } from '@/components/help/InlineHelp'
import { FirstRunChecklist } from '@/components/onboarding/FirstRunChecklist'
import { DOCS_BASE_URL, docsUrl } from '@/lib/docs'

/** Docs by area, in the order of the workflow: define, send, control, record, review, improve. */
const GUIDES: { area: string; links: { label: string; path: string; app?: string }[] }[] = [
  {
    area: 'Start',
    links: [
      { label: 'Quickstart', path: 'quickstart.mdx', app: '/onboarding' },
      { label: 'Concepts: workflows, runs, feature tags', path: 'concepts.mdx', app: '/workflows' },
      { label: 'Python SDK', path: 'instrumentation/python-sdk.mdx' },
      { label: 'TypeScript SDK', path: 'instrumentation/typescript-sdk.mdx' },
      { label: 'OTLP ingest', path: 'otlp.md', app: '/otlp' },
    ],
  },
  {
    area: 'Gateway',
    links: [
      { label: 'Overview', path: 'gateway/overview.mdx', app: '/gateway' },
      { label: 'Providers', path: 'gateway/providers.mdx', app: '/gateway?tab=routes' },
      { label: 'Routing and fallbacks', path: 'gateway/routing.mdx' },
      { label: 'Runtime controls', path: 'gateway/runtime-controls.mdx' },
      { label: 'Caching', path: 'gateway/caching.mdx' },
    ],
  },
  {
    area: 'Governance',
    links: [
      { label: 'Tool governance', path: 'governance/tool-governance.mdx', app: '/tool-registry' },
      { label: 'Approvals', path: 'governance/approvals.mdx', app: '/approvals' },
      { label: 'Alerts', path: 'governance/alerts.mdx', app: '/alert-rules' },
      { label: 'Prompts', path: 'governance/prompts.mdx', app: '/prompts' },
      { label: 'Audit log', path: 'governance/audit-log.mdx', app: '/audit' },
    ],
  },
  {
    area: 'FinOps',
    links: [
      { label: 'Budgets', path: 'finops/budgets.mdx', app: '/budgets' },
      { label: 'Attribution', path: 'finops/attribution.mdx' },
      { label: 'Chargeback', path: 'finops/chargeback.mdx', app: '/chargeback' },
      { label: 'Pricing', path: 'finops/pricing.mdx' },
    ],
  },
  {
    area: 'Observe',
    links: [
      { label: 'Runs', path: 'observability/runs.mdx', app: '/runs' },
      { label: 'Sessions', path: 'observability/sessions.mdx', app: '/sessions' },
      { label: 'Analytics', path: 'observability/analytics.mdx', app: '/analytics' },
    ],
  },
]

export default function HelpHubPage() {
  return (
    <div className="mx-auto max-w-6xl space-y-6 px-4 py-8">
      <PageHeader
        icon={HelpCircle}
        title="Help"
        description="Where to start, what the core terms mean, and the docs for each area. Look for the ? next to headings for help in place."
        actions={
          <a href={DOCS_BASE_URL} target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-sm text-slate-700 hover:bg-slate-50 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200">
            <BookOpen className="h-3.5 w-3.5" aria-hidden="true" /> All docs <ExternalLink className="h-3 w-3" aria-hidden="true" />
          </a>
        }
      />

      <div className="grid gap-3 sm:grid-cols-3">
        <Link href="/workflows/new" className="rounded-xl border border-slate-200 bg-white/90 p-4 hover:border-indigo-300 dark:border-slate-800 dark:bg-slate-900/80">
          <Route className="h-5 w-5 text-indigo-500" aria-hidden="true" />
          <p className="mt-2 text-sm font-semibold text-slate-900 dark:text-white">Set up a workflow</p>
          <p className="text-xs text-slate-500 dark:text-slate-400">Name the work, send its traffic, watch the first run land.</p>
        </Link>
        <Link href="/onboarding" className="rounded-xl border border-slate-200 bg-white/90 p-4 hover:border-indigo-300 dark:border-slate-800 dark:bg-slate-900/80">
          <Rocket className="h-5 w-5 text-indigo-500" aria-hidden="true" />
          <p className="mt-2 text-sm font-semibold text-slate-900 dark:text-white">Connection guides</p>
          <p className="text-xs text-slate-500 dark:text-slate-400">LiteLLM, LangGraph, Claude Code, Cursor and more, with snippets for this deployment.</p>
        </Link>
        <Link href="/api-docs" className="rounded-xl border border-slate-200 bg-white/90 p-4 hover:border-indigo-300 dark:border-slate-800 dark:bg-slate-900/80">
          <Code2 className="h-5 w-5 text-indigo-500" aria-hidden="true" />
          <p className="mt-2 text-sm font-semibold text-slate-900 dark:text-white">API Explorer</p>
          <p className="text-xs text-slate-500 dark:text-slate-400">Every endpoint with its schema, and a console to try it as yourself.</p>
        </Link>
      </div>

      <FirstRunChecklist compact />

      <section aria-labelledby="glossary-heading" className="rounded-xl border border-slate-200 bg-white/90 p-4 shadow-sm dark:border-slate-800 dark:bg-slate-900/80">
        <h2 id="glossary-heading" className="text-sm font-semibold text-slate-900 dark:text-white">Core terms</h2>
        <dl className="mt-3 grid gap-x-6 gap-y-3 sm:grid-cols-2">
          {Object.entries(HELP_TOPICS).map(([key, t]) => (
            <div key={key}>
              <dt className="text-sm font-medium text-slate-800 dark:text-slate-100">{t.title}</dt>
              <dd className="text-xs text-slate-500 dark:text-slate-400">
                {t.body}{' '}
                <a href={docsUrl(t.docs)} target="_blank" rel="noopener noreferrer" className="text-indigo-600 hover:underline dark:text-indigo-400">Docs</a>
              </dd>
            </div>
          ))}
        </dl>
      </section>

      <section aria-labelledby="guides-heading" className="rounded-xl border border-slate-200 bg-white/90 p-4 shadow-sm dark:border-slate-800 dark:bg-slate-900/80">
        <h2 id="guides-heading" className="text-sm font-semibold text-slate-900 dark:text-white">Guides by area</h2>
        <div className="mt-3 grid gap-4 sm:grid-cols-2 lg:grid-cols-5">
          {GUIDES.map((g) => (
            <div key={g.area}>
              <p className="text-xs font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400">{g.area}</p>
              <ul className="mt-1.5 space-y-1">
                {g.links.map((l) => (
                  <li key={l.path} className="text-sm">
                    <a href={docsUrl(l.path)} target="_blank" rel="noopener noreferrer" className="text-slate-700 hover:text-indigo-600 dark:text-slate-200 dark:hover:text-indigo-400">{l.label}</a>
                    {l.app && <Link href={l.app} className="ml-1.5 text-[11px] text-indigo-600 hover:underline dark:text-indigo-400">open</Link>}
                  </li>
                ))}
              </ul>
            </div>
          ))}
        </div>
      </section>
    </div>
  )
}
