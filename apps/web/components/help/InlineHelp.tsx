'use client'

import { useEffect, useId, useRef, useState, type ReactNode } from 'react'
import { ExternalLink, HelpCircle } from 'lucide-react'
import { docsUrl } from '@/lib/docs'

/** Shared copy for the product's core terms, so every page explains them the same way. */
export const HELP_TOPICS = {
  workflow: {
    title: 'Workflow',
    body: 'A named piece of AI work (a support bot, a code reviewer). Runs are attributed to it from its feature tag, its gateway alias or an explicit workflow header, and its budgets, policies and evaluations hang off it.',
    docs: 'concepts.mdx',
  },
  feature_tag: {
    title: 'Feature tag',
    body: 'The label a run carries (SDK, header or OTLP attribute). Workflows, budgets, chargeback and analytics all scope by it.',
    docs: 'finops/attribution.mdx',
  },
  gateway_route: {
    title: 'Gateway route',
    body: 'Maps an alias your code calls (for example "support") to a provider model. Routing, fallbacks, caching and per-route limits are applied here at request time.',
    docs: 'gateway/routing.mdx',
  },
  budget: {
    title: 'Budget',
    body: 'A spend limit for the workspace, a feature tag (workflow) or an API key. The gateway checks it before each request and alerts, downgrades or blocks when it is reached.',
    docs: 'finops/budgets.mdx',
  },
  tool_policy: {
    title: 'Tool policy',
    body: 'Allow, deny or require approval for a tool call. The same evaluator runs in the gateway, MCP and /tools/check, so the decision is identical everywhere.',
    docs: 'governance/tool-governance.mdx',
  },
  guardrail: {
    title: 'Guardrail',
    body: 'A content rule (PII, prompt injection, keywords) evaluated on gateway traffic before or after the model call.',
    docs: 'gateway/runtime-controls.mdx',
  },
  approval: {
    title: 'Approval',
    body: 'A request for a sensitive change (budget increase, prompt promotion, tool allow) that a workspace admin decides. Pending approvals appear in the notification bell.',
    docs: 'governance/approvals.mdx',
  },
  alert_rule: {
    title: 'Alert rule',
    body: 'A threshold on a metric (error rate, p95 latency, spend velocity). Each time it fires it is recorded and shown in the notification bell.',
    docs: 'governance/alerts.mdx',
  },
  api_key: {
    title: 'API key',
    body: 'Authenticates SDK, gateway, OTLP and MCP traffic. Scopes (read, write, ingest, gateway, mcp) limit what a key can do; budgets can target a single key.',
    docs: 'administration/api-keys.mdx',
  },
  run: {
    title: 'Run',
    body: 'One execution of an agent or workflow: its model calls, tool calls, spans, cost and outcome.',
    docs: 'observability/runs.mdx',
  },
} as const

export type HelpTopic = keyof typeof HELP_TOPICS

type Props =
  | { topic: HelpTopic; title?: string; children?: ReactNode; docsPath?: string; anchor?: string; className?: string }
  | { topic?: undefined; title: string; children: ReactNode; docsPath?: string; anchor?: string; className?: string }

/**
 * A small "What is this?" button next to a heading or field. Opens a short explanation
 * with a link to the docs. Use `topic` for the shared terms, or pass `title`/children.
 */
export function InlineHelp(props: Props) {
  const preset = props.topic ? HELP_TOPICS[props.topic] : undefined
  const title = props.title ?? preset?.title ?? ''
  const body = props.children ?? preset?.body
  const docsPath = props.docsPath ?? preset?.docs
  const [open, setOpen] = useState(false)
  const ref = useRef<HTMLSpanElement>(null)
  const id = useId()

  useEffect(() => {
    if (!open) return
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') setOpen(false) }
    const onClick = (e: MouseEvent) => { if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false) }
    document.addEventListener('keydown', onKey)
    document.addEventListener('mousedown', onClick)
    return () => {
      document.removeEventListener('keydown', onKey)
      document.removeEventListener('mousedown', onClick)
    }
  }, [open])

  return (
    <span ref={ref} className={`relative inline-flex align-middle ${props.className ?? ''}`}>
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        aria-expanded={open}
        aria-controls={id}
        aria-label={`What is ${title.toLowerCase() || 'this'}?`}
        className="rounded-full p-0.5 text-slate-400 hover:text-indigo-600 focus:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500 dark:text-slate-500 dark:hover:text-indigo-400"
      >
        <HelpCircle className="h-3.5 w-3.5" aria-hidden="true" />
      </button>
      {open && (
        <span
          id={id}
          role="dialog"
          aria-label={title}
          className="absolute left-0 top-full z-50 mt-1 block w-72 rounded-lg border border-slate-200 bg-white p-3 text-left text-xs font-normal normal-case tracking-normal text-slate-600 shadow-lg dark:border-slate-700 dark:bg-slate-900 dark:text-slate-300"
        >
          <span className="block text-sm font-semibold text-slate-900 dark:text-white">{title}</span>
          {body && <span className="mt-1 block leading-relaxed">{body}</span>}
          {docsPath && (
            <a
              href={docsUrl(docsPath, props.anchor)}
              target="_blank"
              rel="noopener noreferrer"
              className="mt-2 inline-flex items-center gap-1 font-medium text-indigo-600 hover:underline dark:text-indigo-400"
            >
              Read the docs <ExternalLink className="h-3 w-3" aria-hidden="true" />
            </a>
          )}
        </span>
      )}
    </span>
  )
}
