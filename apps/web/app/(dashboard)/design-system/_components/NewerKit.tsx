'use client'

import { useEffect, useMemo, useState } from 'react'
import { Archive, Command, Keyboard } from 'lucide-react'
import { toast } from 'sonner'
import { Bar, BarChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { ReactFlow, ReactFlowProvider, type Edge, type Node } from '@xyflow/react'
import '@xyflow/react/dist/style.css'
import { AsyncCard } from '@/components/ui/async-card'
import { CopyId } from '@/components/ui/copy-id'
import { Time } from '@/components/ui/time'
import { withUndo } from '@/components/ui/undo-toast'
import { BulkActionBar, SelectBox, useSelection } from '@/components/ui/bulk-actions'
import { ChartFrame } from '@/components/ui/chart-frame'
import { ScrollRegion } from '@/components/ui/scroll-region'
import { FieldError } from '@/components/ui/field-error'
import { LoadStatus } from '@/components/ui/load-status'
import { FlowKeyboardControls, FLOW_KEYBOARD_HELP, flowCanvasProps, useFlowHelpId } from '@/components/ui/flow-keyboard'
import { LiveAnnouncer, LiveToggle, useNewItemsMessage } from '@/components/ui/live'
import { openCommandPalette, openShortcutsHelp } from '@/components/command/CommandCenter'
import { useFormErrors } from '@/lib/form-errors'
import { describeSeries, fmtUsd } from '@/lib/chart-summary'
import { CHART_SERIES, CHART_UI } from '@/lib/tokens'
import { UNITS, formatCount, formatCurrency, formatNumber, formatPercent } from '@/lib/format'

const BTN =
  'inline-flex items-center gap-1.5 rounded-lg border border-slate-200 px-3 py-1.5 text-sm text-slate-700 hover:bg-slate-50 dark:border-slate-700 dark:text-slate-200 dark:hover:bg-slate-800'
const INPUT =
  'w-full rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-sm text-slate-900 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100'

const SPEND = [
  { day: 'Mon', spend: 1.2 },
  { day: 'Tue', spend: 2.4 },
  { day: 'Wed', spend: 0.9 },
  { day: 'Thu', spend: 3.1 },
  { day: 'Fri', spend: 2.2 },
]

const WIDE_COLUMNS = ['Route', 'Provider', 'Model', 'Region', 'Model calls', 'Spend', 'p95 latency', 'Cache hit rate', 'Errors']

const FLOW_NODES: Node[] = [
  { id: 'req', position: { x: 0, y: 40 }, data: { label: 'Request' } },
  { id: 'route', position: { x: 180, y: 40 }, data: { label: 'Route: support' } },
  { id: 'model', position: { x: 360, y: 40 }, data: { label: 'gpt-4o-mini' } },
]
const FLOW_EDGES: Edge[] = [
  { id: 'e1', source: 'req', target: 'route' },
  { id: 'e2', source: 'route', target: 'model' },
]

/** Live examples of the kit added in Waves 2–3 (review W3.5 #23). */
export function NewerKit() {
  return (
    <>
      <CommandPaletteDemo />
      <IdsAndTime />
      <UndoAndBulk />
      <FormatterDemo />
      <ChartFrameDemo />
      <ScrollRegionDemo />
      <FieldErrorDemo />
      <LoadStatusDemo />
      <FlowKeyboardDemo />
      <LiveDemo />
    </>
  )
}

function CommandPaletteDemo() {
  return (
    <AsyncCard title="Command palette and shortcuts" description="⌘K / Ctrl+K anywhere: jump to a page, search entities, run actions. ? lists every shortcut (components/command).">
      <div className="flex flex-wrap gap-2">
        <button type="button" className={BTN} onClick={() => openCommandPalette()}>
          <Command className="h-4 w-4" aria-hidden="true" /> Open the palette
        </button>
        <button type="button" className={BTN} onClick={() => openShortcutsHelp()}>
          <Keyboard className="h-4 w-4" aria-hidden="true" /> Keyboard shortcuts
        </button>
      </div>
    </AsyncCard>
  )
}

function IdsAndTime() {
  // Fixed at first render so the example doesn't drift while you look at it.
  const [iso] = useState(() => new Date(Date.now() - 42 * 60_000).toISOString())
  return (
    <AsyncCard title="CopyId and Time" description="Every id gets CopyId; every timestamp gets <Time>, which follows the user's relative/absolute setting (press t to switch).">
      <div className="flex flex-wrap items-center gap-4 text-sm text-slate-700 dark:text-slate-200">
        <span className="flex items-center gap-1">Run <CopyId value="0f9c2b7e-61a4-4d0e-9a51-3c2d7e8b1f40" /></span>
        <span className="flex items-center gap-1">Icon only <CopyId value="rl-key-7d3e" iconOnly /></span>
        <span>Started <Time iso={iso} /></span>
      </div>
    </AsyncCard>
  )
}

function UndoAndBulk() {
  const rows = useMemo(() => ['support-bot', 'triage', 'summarize', 'extract'], [])
  const [archived, setArchived] = useState<string[]>([])
  const selection = useSelection()
  const archive = (names: string[]) =>
    withUndo({
      run: async () => setArchived((prev) => prev.concat(names.filter((n) => !prev.includes(n)))),
      undo: async () => setArchived((prev) => prev.filter((n) => !names.includes(n))),
      message: `Archived ${formatCount(names.length, ['workflow', 'workflows'])}`,
      onChange: selection.clear,
    })
  return (
    <AsyncCard title="Undo toast and bulk actions" description="withUndo for reversible actions (archive, restore); useSelection + SelectBox + BulkActionBar only where the API has a bulk endpoint.">
      <BulkActionBar count={selection.ids.length} onClear={selection.clear}>
        <button type="button" className={BTN} onClick={() => void archive(selection.ids)}>
          <Archive className="h-3.5 w-3.5" aria-hidden="true" /> Archive
        </button>
      </BulkActionBar>
      <ul className="mt-2 divide-y divide-slate-100 text-sm dark:divide-slate-800">
        {rows.map((name) => (
          <li key={name} className="flex items-center gap-2 py-1.5 text-slate-700 dark:text-slate-200">
            <SelectBox checked={selection.selected.has(name)} onChange={() => selection.toggle(name)} label={`Select workflow ${name}`} />
            <span className={archived.includes(name) ? 'line-through opacity-60' : ''}>{name}</span>
            {archived.includes(name) && <span className="text-xs text-slate-500 dark:text-slate-400">archived</span>}
          </li>
        ))}
      </ul>
    </AsyncCard>
  )
}

function FormatterDemo() {
  const rows: [string, string][] = [
    ['formatCurrency(0.0123)', formatCurrency(0.0123)],
    ['formatCurrency(1234.5)', formatCurrency(1234.5)],
    ["formatCurrency('12.3', { digits: 4 })", formatCurrency('12.3', { digits: 4 })],
    ['formatNumber(12345, { compact: true })', formatNumber(12345, { compact: true })],
    ['formatPercent(0.1234, { fraction: true })', formatPercent(0.1234, { fraction: true })],
    ['formatPercent(5, { signed: true })', formatPercent(5, { signed: true })],
    ['formatCount(1, UNITS.runs)', formatCount(1, UNITS.runs)],
    ['formatCount(1520, UNITS.modelCalls)', formatCount(1520, UNITS.modelCalls)],
    ['formatCount(87, UNITS.requests)', formatCount(87, UNITS.requests)],
  ]
  return (
    <AsyncCard title="Formatters and units" description="lib/format.ts: one way to show money, numbers, percentages and counts. Runs, model calls and requests are different units; always say which.">
      <dl className="grid gap-x-6 gap-y-1 text-xs sm:grid-cols-2">
        {rows.map(([call, out]) => (
          <div key={call} className="flex justify-between gap-3 border-b border-slate-100 py-1 dark:border-slate-800">
            <dt><code className="text-slate-600 dark:text-slate-300">{call}</code></dt>
            <dd className="font-mono text-slate-900 dark:text-white">{out}</dd>
          </div>
        ))}
      </dl>
    </AsyncCard>
  )
}

function ChartFrameDemo() {
  return (
    <AsyncCard title="ChartFrame" description="Every chart: a figure name, a text summary (lib/chart-summary.ts) and a View as table toggle. One unit per chart.">
      <ChartFrame
        label="Daily spend (demo)"
        summary={describeSeries('Daily spend', SPEND.map((r) => ({ x: r.day, y: r.spend })), fmtUsd)}
        columns={[
          { key: 'day', header: 'Day', value: (r) => r.day },
          { key: 'spend', header: 'Spend', numeric: true, value: (r) => fmtUsd(r.spend) },
        ]}
        rows={SPEND}
        rowKey={(r) => r.day}
        showSummary
      >
        <div className="h-40">
          <ResponsiveContainer width="100%" height="100%">
            <BarChart data={SPEND}>
              <XAxis dataKey="day" tick={{ fontSize: 10, fill: CHART_UI.axis }} />
              <YAxis tick={{ fontSize: 10, fill: CHART_UI.axis }} tickFormatter={(v) => formatCurrency(v, { digits: 0 })} width={40} />
              <Tooltip formatter={(v: unknown) => [fmtUsd(Number(v)), 'Spend']} />
              <Bar dataKey="spend" fill={CHART_SERIES[0]} />
            </BarChart>
          </ResponsiveContainer>
        </div>
      </ChartFrame>
    </AsyncCard>
  )
}

function ScrollRegionDemo() {
  return (
    <AsyncCard title="ScrollRegion" description="Wide custom tables scroll inside a named, keyboard-reachable region instead of widening the page on phones.">
      <ScrollRegion label="Wide table (demo)">
        <table className="w-full min-w-[900px] text-left text-xs">
          <thead>
            <tr>{WIDE_COLUMNS.map((c) => <th key={c} scope="col" className="px-2 py-1 font-medium text-slate-500">{c}</th>)}</tr>
          </thead>
          <tbody>
            <tr className="text-slate-700 dark:text-slate-200">
              {['support', 'openai', 'gpt-4o-mini', 'eu-west', formatNumber(1520), formatCurrency(3.21), '820 ms', formatPercent(31.2), '0'].map((v, i) => (
                <td key={WIDE_COLUMNS[i]} className="px-2 py-1">{v}</td>
              ))}
            </tr>
          </tbody>
        </table>
      </ScrollRegion>
    </AsyncCard>
  )
}

function FieldErrorDemo() {
  const [alias, setAlias] = useState('')
  const form = useFormErrors({ alias: 'ds-demo-alias' })
  return (
    <AsyncCard title="useFormErrors and FieldError" description="Errors sit under their field, are linked with aria-describedby, and focus moves to the first bad field.">
      <form
        noValidate
        onSubmit={(e) => {
          e.preventDefault()
          if (form.check({ alias: !alias.trim() && 'Enter an alias' })) toast.success(`Saved ${alias}`)
        }}
        className="flex flex-wrap items-start gap-2"
      >
        <div className="min-w-[14rem] flex-1">
          <label htmlFor="ds-demo-alias" className="mb-1 block text-xs font-medium text-slate-600 dark:text-slate-300">Route alias</label>
          <input id="ds-demo-alias" {...form.field('alias')} value={alias} onChange={(e) => { setAlias(e.target.value); form.clear('alias') }} className={INPUT} />
          <FieldError form={form} name="alias" />
        </div>
        <button type="submit" className={`${BTN} mt-5`}>Save</button>
      </form>
    </AsyncCard>
  )
}

function LoadStatusDemo() {
  const [loading, setLoading] = useState(false)
  const [count, setCount] = useState(0)
  return (
    <AsyncCard title="LoadStatus" description="A section that loads on its own announces, once and politely, when the load finishes.">
      <div aria-busy={loading} className="flex items-center gap-3 text-sm text-slate-700 dark:text-slate-200">
        <button
          type="button"
          className={BTN}
          onClick={() => {
            setLoading(true)
            window.setTimeout(() => { setCount((c) => c + 3); setLoading(false) }, 600)
          }}
        >
          Load more
        </button>
        <span>{loading ? 'Loading…' : formatCount(count, UNITS.runs)}</span>
        <LoadStatus label="Runs" loading={loading} empty={count === 0} count={count} />
      </div>
    </AsyncCard>
  )
}

function FlowKeyboardDemo() {
  const helpId = useFlowHelpId()
  return (
    <AsyncCard title="Flow keyboard" description="React Flow canvases get FlowKeyboardControls: arrows pan, + and − zoom, 0 fits, Enter opens the focused node. Pair with a GraphList view.">
      <p id={helpId} className="mb-2 text-xs text-slate-500 dark:text-slate-400">{FLOW_KEYBOARD_HELP}</p>
      <div className="h-40 overflow-hidden rounded-lg border border-slate-200 dark:border-slate-700">
        <ReactFlowProvider>
          <ReactFlow nodes={FLOW_NODES} edges={FLOW_EDGES} nodesDraggable={false} nodesConnectable={false} fitView {...flowCanvasProps('Demo request path', helpId)}>
            <FlowKeyboardControls helpId={helpId} onActivateNode={(id) => toast(`Opened ${id}`)} />
          </ReactFlow>
        </ReactFlowProvider>
      </div>
    </AsyncCard>
  )
}

function LiveDemo() {
  const [paused, setPaused] = useState(false)
  const [ids, setIds] = useState<string[]>(['r1', 'r2'])
  useEffect(() => {
    if (paused) return
    const t = window.setInterval(() => setIds((prev) => [`r${prev.length + 1}`, ...prev].slice(0, 6)), 5000)
    return () => window.clearInterval(t)
  }, [paused])
  const message = useNewItemsMessage(ids, ['request', 'requests'], paused)
  return (
    <AsyncCard title="Live toggle and announcer" description="Anything refreshing every 30 s or faster can be paused (WCAG 2.2.2); new items are announced politely without moving focus.">
      <div className="flex flex-wrap items-center gap-3 text-sm text-slate-700 dark:text-slate-200">
        <LiveToggle paused={paused} onToggle={() => setPaused((p) => !p)} what="demo feed" />
        <span>{formatCount(ids.length, UNITS.requests)} in the feed (one added every 5 s)</span>
        <LiveAnnouncer message={message} />
      </div>
    </AsyncCard>
  )
}
