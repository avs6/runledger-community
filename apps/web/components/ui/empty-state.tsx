'use client'

import { useState, type ComponentType, type ReactNode } from 'react'
import Link from 'next/link'
import { Check, Copy, ExternalLink, Inbox } from 'lucide-react'
import { docsUrl } from '@/lib/docs'
import { EMPTY_STATES, type EmptyStateContent, type EmptyStateKind } from '@/lib/empty-states'

export interface EmptyStateSnippet {
  /** Short label above the block, e.g. "curl" or "Python". */
  label?: string
  code: string
}

/** A copyable code block for empty states (the first request, an SDK call). */
export function CopySnippet({ snippet }: { snippet: EmptyStateSnippet }) {
  const [copied, setCopied] = useState(false)
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(snippet.code)
      setCopied(true)
      window.setTimeout(() => setCopied(false), 1500)
    } catch {
      /* clipboard blocked: the text stays selectable */
    }
  }
  return (
    <div className="w-full max-w-xl overflow-hidden rounded-lg border border-slate-200 text-left dark:border-slate-700">
      <div className="flex items-center justify-between bg-slate-50 px-3 py-1 text-[11px] text-slate-500 dark:bg-slate-800/60 dark:text-slate-400">
        <span>{snippet.label ?? 'Snippet'}</span>
        <button type="button" onClick={copy} className="inline-flex items-center gap-1 rounded px-1.5 py-0.5 hover:bg-slate-200 dark:hover:bg-slate-700" aria-label={`Copy ${snippet.label ?? 'snippet'}`}>
          {copied ? <Check className="h-3 w-3" aria-hidden="true" /> : <Copy className="h-3 w-3" aria-hidden="true" />}
          {copied ? 'Copied' : 'Copy'}
        </button>
      </div>
      <pre tabIndex={0} className="overflow-x-auto bg-slate-950 p-3 text-[11px] leading-relaxed text-slate-100"><code>{snippet.code}</code></pre>
    </div>
  )
}

/**
 * What to show when a list or section has no data: what it is, the next action, and
 * (optionally) a copy-paste snippet and a docs link. For the core entities use
 * `<EntityEmptyState kind="budgets" />`, which fills these from lib/empty-states.ts.
 */
export function EmptyState({
  title,
  description,
  icon: Icon = Inbox,
  action,
  secondaryAction,
  snippet,
  docsPath,
  compact = false,
}: {
  title: string
  description?: string
  icon?: ComponentType<{ className?: string }>
  action?: ReactNode
  secondaryAction?: ReactNode
  snippet?: EmptyStateSnippet
  /** Path under docs/, e.g. "finops/budgets.mdx". */
  docsPath?: string
  compact?: boolean
}) {
  return (
    <div className={`flex flex-col items-center justify-center text-center ${compact ? 'gap-1 py-6' : 'gap-2 py-12'}`}>
      <Icon className={`${compact ? 'h-5 w-5' : 'h-8 w-8'} text-slate-300 dark:text-slate-600`} aria-hidden="true" />
      <p className="text-sm font-medium text-slate-700 dark:text-slate-200">{title}</p>
      {description && <p className="max-w-md text-xs text-slate-500 dark:text-slate-400">{description}</p>}
      {(action || secondaryAction) && (
        <div className="mt-2 flex flex-wrap items-center justify-center gap-2">
          {action}
          {secondaryAction}
        </div>
      )}
      {snippet && <div className="mt-3 flex w-full justify-center"><CopySnippet snippet={snippet} /></div>}
      {docsPath && (
        <a href={docsUrl(docsPath)} target="_blank" rel="noopener noreferrer" className="mt-1 inline-flex items-center gap-1 text-xs text-indigo-600 hover:underline dark:text-indigo-400">
          Learn more in the docs <ExternalLink className="h-3 w-3" aria-hidden="true" />
        </a>
      )}
    </div>
  )
}

const CTA_CLASS = 'inline-flex items-center gap-1 rounded-lg bg-indigo-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-indigo-700'
const SECONDARY_CLASS = 'inline-flex items-center gap-1 rounded-lg border border-slate-200 px-3 py-1.5 text-sm text-slate-700 hover:bg-slate-50 dark:border-slate-700 dark:text-slate-200 dark:hover:bg-slate-800'

/**
 * Empty state for a core entity list, with the shared copy, CTA, snippet and docs link.
 * `onCreate` replaces the CTA link with a button (for pages that open a create dialog);
 * `canCreate={false}` hides the CTA for read-only roles.
 */
export function EntityEmptyState({
  kind,
  onCreate,
  canCreate = true,
  compact,
  icon,
}: {
  kind: EmptyStateKind
  onCreate?: () => void
  canCreate?: boolean
  compact?: boolean
  icon?: ComponentType<{ className?: string }>
}) {
  const c: EmptyStateContent = EMPTY_STATES[kind]
  let action: ReactNode = null
  if (canCreate && c.cta) {
    action = onCreate
      ? <button type="button" onClick={onCreate} className={CTA_CLASS}>{c.cta.label}</button>
      : <Link href={c.cta.href} className={CTA_CLASS}>{c.cta.label}</Link>
  }
  const secondary = c.secondary ? <Link href={c.secondary.href} className={SECONDARY_CLASS}>{c.secondary.label}</Link> : null
  return (
    <EmptyState
      title={c.title}
      description={c.description}
      action={action}
      secondaryAction={secondary}
      snippet={c.snippet}
      docsPath={c.docs}
      compact={compact}
      icon={icon}
    />
  )
}
