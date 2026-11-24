'use client'

import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import Script from 'next/script'
import { useSession } from 'next-auth/react'
import { BookOpen, Download, ExternalLink, Play, Search } from 'lucide-react'
import { PageHeader } from '@/components/ui/page-header'
import { SectionError } from '@/components/ui/async-card'
import { InlineHelp } from '@/components/help/InlineHelp'
import { apiFetch, apiRequest } from '@/lib/api'
import { PUBLIC_API_URL } from '@/lib/endpoints'
import { REDOC_PRIMARY } from '@/lib/tokens'

type OpenApiSpec = {
  info?: { title?: string; version?: string }
  paths?: Record<string, Record<string, { summary?: string; tags?: string[]; operationId?: string }>>
}

type RedocGlobal = { init: (spec: unknown, options: Record<string, unknown>, el: HTMLElement, cb?: (err?: unknown) => void) => void }

const METHODS = ['get', 'post', 'put', 'patch', 'delete'] as const
type Method = (typeof METHODS)[number]

interface Operation { method: Method; path: string; summary: string; tag: string; operationId?: string }

/** Paths the dashboard proxy never forwards (admin secret / service channel). */
const BLOCKED = /^\/(admin|internal)(\/|$)/

function operationsOf(spec: OpenApiSpec | null): Operation[] {
  if (!spec?.paths) return []
  const ops: Operation[] = []
  for (const [path, item] of Object.entries(spec.paths)) {
    for (const m of METHODS) {
      const op = item[m]
      if (!op) continue
      ops.push({ method: m, path, summary: op.summary ?? '', tag: op.tags?.[0] ?? 'other', operationId: op.operationId })
    }
  }
  return ops
}

const METHOD_CLASS: Record<Method, string> = {
  get: 'text-emerald-700 dark:text-emerald-300',
  post: 'text-blue-700 dark:text-blue-300',
  put: 'text-amber-700 dark:text-amber-300',
  patch: 'text-amber-700 dark:text-amber-300',
  delete: 'text-rose-700 dark:text-rose-300',
}

/** Send one request through the dashboard session (the BFF) and show the response. */
function TryIt({ apiKey, ops, picked }: { apiKey: string; ops: Operation[]; picked: Operation | null }) {
  const [method, setMethod] = useState<Method>('get')
  const [path, setPath] = useState('/onboarding/checklist')
  const [body, setBody] = useState('')
  const [result, setResult] = useState<{ status: number; ms: number; text: string } | null>(null)
  const [sending, setSending] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    if (!picked) return
    setMethod(picked.method)
    setPath(picked.path)
    setBody(picked.method === 'get' || picked.method === 'delete' ? '' : '{\n  \n}')
    setResult(null)
  }, [picked])

  const unresolved = /\{[^}]+\}/.test(path)
  const blocked = BLOCKED.test(path)

  const send = async () => {
    setError(null)
    if (!path.startsWith('/')) { setError('Paths start with "/".'); return }
    let payload: string | undefined
    if (body.trim() && method !== 'get') {
      try { payload = JSON.stringify(JSON.parse(body)) } catch { setError('The body is not valid JSON.'); return }
    }
    setSending(true)
    const started = performance.now()
    try {
      const res = await apiRequest(path, apiKey, {
        method: method.toUpperCase(),
        body: payload,
        headers: payload ? { 'Content-Type': 'application/json' } : undefined,
      })
      const raw = await res.text()
      let text = raw
      try { text = JSON.stringify(JSON.parse(raw), null, 2) } catch { /* not JSON */ }
      setResult({ status: res.status, ms: Math.round(performance.now() - started), text: text.length > 20000 ? `${text.slice(0, 20000)}\n…truncated` : text })
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Request failed')
    } finally {
      setSending(false)
    }
  }

  const known = ops.some((o) => o.method === method && o.path === path)

  return (
    <section aria-labelledby="try-it-heading" className="rounded-xl border border-slate-200 bg-white/90 p-4 shadow-sm dark:border-slate-800 dark:bg-slate-900/80">
      <h2 id="try-it-heading" className="flex items-center gap-1 text-sm font-semibold text-slate-900 dark:text-white">
        Try it
        <InlineHelp title="Try it">
          Requests go through the dashboard session, so they run as you, in the current workspace, with your role&apos;s permissions. Writes are real: they change data and are audited. For scripts, create an API key and call {PUBLIC_API_URL} directly.
        </InlineHelp>
      </h2>
      <div className="mt-3 flex flex-wrap gap-2">
        <label className="sr-only" htmlFor="try-method">Method</label>
        <select id="try-method" value={method} onChange={(e) => setMethod(e.target.value as Method)} className="rounded-lg border border-slate-200 bg-white px-2 py-1.5 text-sm uppercase dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100">
          {METHODS.map((m) => <option key={m} value={m}>{m.toUpperCase()}</option>)}
        </select>
        <label className="sr-only" htmlFor="try-path">Path</label>
        <input id="try-path" value={path} onChange={(e) => setPath(e.target.value)} spellCheck={false} className="min-w-[16rem] flex-1 rounded-lg border border-slate-200 bg-white px-3 py-1.5 font-mono text-sm dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100" />
        <button type="button" onClick={send} disabled={sending || unresolved || blocked} className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-indigo-700 disabled:opacity-50">
          <Play className="h-3.5 w-3.5" aria-hidden="true" /> {sending ? 'Sending…' : 'Send'}
        </button>
      </div>
      {unresolved && <p className="mt-1 text-xs text-status-warning">Replace the {'{placeholders}'} in the path with real ids.</p>}
      {blocked && <p className="mt-1 text-xs text-status-error">/admin and /internal endpoints aren&apos;t available from the dashboard.</p>}
      {!known && !unresolved && ops.length > 0 && <p className="mt-1 text-xs text-slate-500">This method and path aren&apos;t in the spec; the API may answer 404 or 405.</p>}
      {method !== 'get' && (
        <>
          <label htmlFor="try-body" className="mt-3 block text-xs font-medium text-slate-600 dark:text-slate-300">JSON body</label>
          <textarea id="try-body" value={body} onChange={(e) => setBody(e.target.value)} rows={5} spellCheck={false} className="mt-1 w-full rounded-lg border border-slate-200 bg-white p-2 font-mono text-xs dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100" />
        </>
      )}
      {error && <div className="mt-3"><SectionError message={error} /></div>}
      {result && (
        <div className="mt-3">
          <p className="text-xs text-slate-500 dark:text-slate-400">
            <span className={`font-semibold ${result.status < 400 ? 'text-status-success' : 'text-status-error'}`}>{result.status}</span> · {result.ms} ms
          </p>
          <pre tabIndex={0} className="mt-1 max-h-96 overflow-auto rounded-lg bg-slate-950 p-3 text-[11px] leading-relaxed text-slate-100">{result.text || '(empty body)'}</pre>
        </div>
      )}
    </section>
  )
}

/**
 * API Explorer: the live OpenAPI spec rendered with Redoc (vendored, served from this
 * origin so the CSP holds), an endpoint finder, and a try-it console that runs as the
 * signed-in user through the BFF.
 */
export default function ApiDocsPage() {
  const { data: session } = useSession()
  const apiKey = (session as { apiKey?: string } | null)?.apiKey ?? ''
  const [spec, setSpec] = useState<OpenApiSpec | null>(null)
  const [specError, setSpecError] = useState<string | null>(null)
  const [redocReady, setRedocReady] = useState(false)
  const [redocError, setRedocError] = useState<string | null>(null)
  const [query, setQuery] = useState('')
  const [picked, setPicked] = useState<Operation | null>(null)
  const redocEl = useRef<HTMLDivElement>(null)

  const loadSpec = useCallback(async () => {
    if (!apiKey) return
    setSpecError(null)
    try {
      setSpec(await apiFetch<OpenApiSpec>('/openapi.json', apiKey))
    } catch {
      setSpecError('Couldn’t load the OpenAPI spec from the API.')
    }
  }, [apiKey])

  useEffect(() => { loadSpec() }, [loadSpec])

  useEffect(() => {
    const w = window as unknown as { Redoc?: RedocGlobal }
    if (!spec || !redocReady || !w.Redoc || !redocEl.current) return
    w.Redoc.init(
      spec,
      {
        scrollYOffset: 56,
        hideDownloadButton: true,
        expandResponses: '200,201',
        jsonSampleExpandLevel: 2,
        theme: { colors: { primary: { main: REDOC_PRIMARY } }, typography: { fontSize: '14px' } },
      },
      redocEl.current,
      (err) => { if (err) setRedocError('Redoc couldn’t render the spec.') },
    )
  }, [spec, redocReady])

  const ops = useMemo(() => operationsOf(spec), [spec])
  const matches = useMemo(() => {
    const q = query.trim().toLowerCase()
    if (!q) return []
    return ops.filter((o) => `${o.method} ${o.path} ${o.summary} ${o.tag}`.toLowerCase().includes(q)).slice(0, 12)
  }, [ops, query])

  const download = () => {
    if (!spec) return
    const url = URL.createObjectURL(new Blob([JSON.stringify(spec, null, 2)], { type: 'application/json' }))
    const a = document.createElement('a')
    a.href = url
    a.download = 'runledger-openapi.json'
    a.click()
    URL.revokeObjectURL(url)
  }

  return (
    <div className="mx-auto max-w-7xl space-y-5 px-4 py-8">
      <Script src="/vendor/redoc.standalone.js" strategy="afterInteractive" onReady={() => setRedocReady(true)} onError={() => setRedocError('The Redoc bundle is missing (run `npm run build`, which vendors it).')} />
      <PageHeader
        icon={BookOpen}
        title="API Explorer"
        description={`Every endpoint of this deployment's API${spec?.info?.version ? ` (v${spec.info.version})` : ''}, generated from its OpenAPI spec. Find an endpoint, read its schema, and try it as yourself.`}
        actions={
          <div className="flex items-center gap-2">
            <button type="button" onClick={download} disabled={!spec} className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-sm text-slate-700 hover:bg-slate-50 disabled:opacity-50 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200">
              <Download className="h-3.5 w-3.5" aria-hidden="true" /> openapi.json
            </button>
            <a href={`${PUBLIC_API_URL}/docs`} target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-sm text-slate-700 hover:bg-slate-50 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200">
              Swagger UI <ExternalLink className="h-3.5 w-3.5" aria-hidden="true" />
            </a>
          </div>
        }
      />

      {specError && <SectionError message={specError} onRetry={loadSpec} />}

      <section aria-label="Find an endpoint" className="rounded-xl border border-slate-200 bg-white/90 p-4 shadow-sm dark:border-slate-800 dark:bg-slate-900/80">
        <label htmlFor="endpoint-search" className="flex items-center gap-2 text-sm font-semibold text-slate-900 dark:text-white">
          <Search className="h-4 w-4 text-slate-400" aria-hidden="true" /> Find an endpoint
          {ops.length > 0 && <span className="text-xs font-normal text-slate-500">{ops.length} operations</span>}
        </label>
        <input
          id="endpoint-search"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder="budgets, /gateway/routes, notifications…"
          className="mt-2 w-full rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-sm dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100"
        />
        {matches.length > 0 && (
          <ul className="mt-2 divide-y divide-slate-100 rounded-lg border border-slate-100 dark:divide-slate-800 dark:border-slate-800">
            {matches.map((o) => (
              <li key={`${o.method} ${o.path}`}>
                <button type="button" onClick={() => setPicked(o)} className="flex w-full items-center gap-3 px-3 py-1.5 text-left text-sm hover:bg-slate-50 dark:hover:bg-slate-800/60">
                  <span className={`w-14 shrink-0 font-mono text-xs font-semibold uppercase ${METHOD_CLASS[o.method]}`}>{o.method}</span>
                  <span className="truncate font-mono text-xs text-slate-800 dark:text-slate-100">{o.path}</span>
                  <span className="ml-auto truncate text-xs text-slate-500">{o.summary}</span>
                </button>
              </li>
            ))}
          </ul>
        )}
      </section>

      <TryIt apiKey={apiKey} ops={ops} picked={picked} />

      <section aria-label="API reference" className="redoc-surface overflow-hidden rounded-xl border border-slate-200 bg-white shadow-sm dark:border-slate-800">
        {redocError ? (
          <div className="p-4"><SectionError message={redocError} /></div>
        ) : !spec || !redocReady ? (
          <p className="p-6 text-sm text-slate-500">Loading the reference…</p>
        ) : null}
        <div ref={redocEl} />
      </section>
    </div>
  )
}
