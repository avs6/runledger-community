import Link from 'next/link'
import UsageView from './_components/UsageView'
import EngineeringView from './_components/EngineeringView'
import ScorecardsView from './_components/ScorecardsView'
import { tabPanelProps } from '@/components/ui/tablist'
import { TabLink } from '@/components/ui/tab-link'

/**
 * Model Usage, Scorecards and Engineering were three pages over the same model telemetry
 * (review ui-fixes #7, W2-A); they are tabs of one page now. Old URLs redirect here with the tab.
 */
const TABS = [
  { id: 'usage', label: 'Usage' },
  { id: 'scorecards', label: 'Scorecards' },
  { id: 'engineering', label: 'Engineering' },
] as const
type Tab = (typeof TABS)[number]['id']

interface PageProps {
  searchParams?: { tab?: string; range?: string; scope?: string }
}

export default function ModelUsagePage({ searchParams = {} }: PageProps) {
  const tab: Tab = TABS.some((t) => t.id === searchParams.tab) ? (searchParams.tab as Tab) : 'usage'
  const hrefFor = (id: Tab) => {
    const params = new URLSearchParams()
    if (id !== 'usage') params.set('tab', id)
    if (searchParams.range) params.set('range', searchParams.range)
    if (searchParams.scope && id === 'usage') params.set('scope', searchParams.scope)
    const qs = params.toString()
    return `/model-usage${qs ? `?${qs}` : ''}`
  }

  return (
    <div className="space-y-4">
      <div role="tablist" aria-label="Model usage views" className="flex gap-1 rounded-xl border border-slate-200 bg-slate-50 p-0.5 dark:border-slate-700 dark:bg-slate-800/50">
        {TABS.map((t) => (
          <TabLink
            key={t.id}
            href={hrefFor(t.id)}
            prefix="model-usage"
            tabKey={t.id}
            selected={tab === t.id}
            className={`flex-1 rounded-lg px-3 py-1.5 text-center text-xs font-semibold transition-all ${
              tab === t.id
                ? 'bg-white text-blue-700 shadow-sm dark:bg-slate-900 dark:text-blue-300'
                : 'text-slate-500 hover:text-slate-800 dark:text-slate-400 dark:hover:text-white'
            }`}
          >
            {t.label}
          </TabLink>
        ))}
      </div>
      <div {...tabPanelProps('model-usage', tab)} className="focus:outline-none">
        {tab === 'usage' && <UsageView searchParams={searchParams} />}
        {tab === 'scorecards' && <ScorecardsView />}
        {tab === 'engineering' && <EngineeringView searchParams={searchParams} />}
      </div>
    </div>
  )
}
