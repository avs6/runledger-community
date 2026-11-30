'use client'

import { useEffect, useState, useCallback, useMemo, useRef } from 'react'
import { useSession } from 'next-auth/react'
import Link from 'next/link'
import { toast } from 'sonner'
import {
  BarChart2, Layers, TrendingDown, TrendingUp,
  RefreshCw, Download, SlidersHorizontal, ArrowUpRight,
  Zap, Clock, Activity, PieChart as PieIcon,
  GitBranch, Target, Workflow, Grid3x3, Radio, Maximize2, Minimize2,
} from 'lucide-react'
import { Skeleton } from '@/components/ui/skeleton'
import {
  getAnalyticsSummary, getSpendOverTime, getSpendByModel,
  getSpendByFeature, getRuns, API_URL,
} from '@/lib/api'
import { SectionError } from '@/components/ui/async-card'
import type {
  AnalyticsSummary, SpendOverTime, SpendByModel,
  SpendByFeature, RunListItem,
} from '@/types/api'
import {
  AreaChart, Area, BarChart, Bar, PieChart, Pie, Cell,
  XAxis, YAxis, Tooltip, ResponsiveContainer, CartesianGrid,
  RadialBarChart, RadialBar, Legend,
  RadarChart, Radar, PolarGrid, PolarAngleAxis, PolarRadiusAxis,
} from 'recharts'
import { modelColor } from '@/lib/modelColors'
import { PALETTE, CHART_UI } from '@/lib/tokens'
import { ModalFrame } from '@/components/ui/modal-frame'
import { ScrollRegion } from '@/components/ui/scroll-region'
import { ChartFrame, shortLabel, useCompactChart } from '@/components/ui/chart-frame'
import { describeMultiSeries, describeParts, fmtCount, fmtUsd } from '@/lib/chart-summary'

function fmt$(v: string | number) {
  const n = typeof v === 'string' ? parseFloat(v) : v
  if (isNaN(n)) return '$0.00'
  if (n >= 1000) return `$${n.toLocaleString(undefined, { maximumFractionDigits: 0 })}`
  if (n >= 1) return `$${n.toFixed(2)}`
  if (n >= 0.001) return `$${n.toFixed(4)}`
  return `$${n.toFixed(6)}`
}

function fmtTokens(n: number) {
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(2)}M`
  if (n >= 1_000) return `${(n / 1_000).toFixed(1)}K`
  return String(n)
}

function fmtDuration(ms: number | null | undefined) {
  if (!ms) return '--'
  if (ms < 1000) return `${ms}ms`
  return `${(ms / 1000).toFixed(1)}s`
}

type Preset = '5m' | '15m' | '30m' | '1h' | '3h' | '6h' | '12h' | '24h' | '7d' | '30d' | '90d'
type SpendGranularity = 'minute' | '5min' | 'hourly' | 'daily'
type RunStatusFilter = 'all' | 'succeeded' | 'failed' | 'running' | 'cancelled'
type ModelMetric = 'cost' | 'tokens' | 'calls'
type FeatureMetric = 'cost' | 'runs' | 'calls'
type AnalyticsBreakdownClientProps = {
  embedded?: boolean
  initialPreset?: Preset
  apiKey?: string
  /** Scope and access group of the page around it: every chart honours them (O-06). */
  scope?: 'workspace' | 'org' | 'platform'
  accessGroupId?: string
}
type LoadingKey = 'summary' | 'spendTime' | 'byModel' | 'byFeature' | 'runs'

const LOAD_TIMEOUT_MS = 15_000
const LOADING_OFF: Record<LoadingKey, boolean> = {
  summary: false,
  spendTime: false,
  byModel: false,
  byFeature: false,
  runs: false,
}
const LOADING_ON: Record<LoadingKey, boolean> = {
  summary: true,
  spendTime: true,
  byModel: true,
  byFeature: true,
  runs: true,
}

function withTimeout<T>(promise: Promise<T>, label: string): Promise<T> {
  let timeoutId: ReturnType<typeof setTimeout> | undefined
  const timeout = new Promise<never>((_, reject) => {
    timeoutId = setTimeout(() => reject(new Error(`${label} timed out`)), LOAD_TIMEOUT_MS)
  })
  return Promise.race([promise, timeout]).finally(() => {
    if (timeoutId) clearTimeout(timeoutId)
  })
}

const PRESETS: { v: Preset; label: string }[] = [
  { v: '5m', label: '5m' },
  { v: '15m', label: '15m' },
  { v: '30m', label: '30m' },
  { v: '1h', label: '1h' },
  { v: '3h', label: '3h' },
  { v: '6h', label: '6h' },
  { v: '12h', label: '12h' },
  { v: '24h', label: '24h' },
  { v: '7d', label: '7d' },
  { v: '30d', label: '30d' },
  { v: '90d', label: '90d' },
]

function presetWindow(p: Preset) {
  const now = new Date()
  const from = new Date(now)
  if (p === '5m') from.setMinutes(from.getMinutes() - 5)
  if (p === '15m') from.setMinutes(from.getMinutes() - 15)
  if (p === '30m') from.setMinutes(from.getMinutes() - 30)
  if (p === '1h') from.setHours(from.getHours() - 1)
  if (p === '3h') from.setHours(from.getHours() - 3)
  if (p === '6h') from.setHours(from.getHours() - 6)
  if (p === '12h') from.setHours(from.getHours() - 12)
  if (p === '24h') from.setHours(from.getHours() - 24)
  if (p === '7d') from.setDate(from.getDate() - 7)
  if (p === '30d') from.setDate(from.getDate() - 30)
  if (p === '90d') from.setDate(from.getDate() - 90)
  return { from: from.toISOString(), to: now.toISOString() }
}

function presetGranularity(p: Preset): SpendGranularity {
  if (['5m', '15m', '30m', '1h'].includes(p)) return 'minute'
  if (['3h', '6h', '12h'].includes(p)) return '5min'
  if (p === '24h') return 'hourly'
  return 'daily'
}

function presetSubtitle(p: Preset, granularity: SpendGranularity) {
  const labels: Record<SpendGranularity, string> = {
    minute: 'Minute',
    '5min': '5-minute',
    hourly: 'Hourly',
    daily: 'Daily',
  }
  return `${labels[granularity]} - last ${p}`
}

const kpiColorMap: Record<string, { border: string; bg: string }> = {
  teal: { border: 'border-teal-200/60 dark:border-teal-800/40', bg: 'bg-teal-50/50 dark:bg-teal-950/20' },
  violet: { border: 'border-violet-200/60 dark:border-violet-800/40', bg: 'bg-violet-50/50 dark:bg-violet-950/20' },
  blue: { border: 'border-blue-200/60 dark:border-blue-800/40', bg: 'bg-blue-50/50 dark:bg-blue-950/20' },
  cyan: { border: 'border-cyan-200/60 dark:border-cyan-800/40', bg: 'bg-cyan-50/50 dark:bg-cyan-950/20' },
  amber: { border: 'border-amber-200/60 dark:border-amber-800/40', bg: 'bg-amber-50/50 dark:bg-amber-950/20' },
  emerald: { border: 'border-emerald-200/60 dark:border-emerald-800/40', bg: 'bg-emerald-50/50 dark:bg-emerald-950/20' },
}

function KpiStrip({ summary, prev }: { summary: AnalyticsSummary; prev?: AnalyticsSummary }) {
  const totalTokens = summary.total_input_tokens + summary.total_output_tokens
  const delta = summary.cost_delta_pct !== null ? parseFloat(summary.cost_delta_pct ?? '0') : null
  const avgCost = summary.run_count > 0 ? parseFloat(summary.total_cost_usd) / summary.run_count : 0
  const ioRatio = summary.total_output_tokens > 0 ? (summary.total_input_tokens / summary.total_output_tokens).toFixed(1) : '--'

  const cards = [
    {
      label: 'Total Spend',
      value: fmt$(summary.total_cost_usd),
      delta,
      sub: prev ? `prev: ${fmt$(prev.total_cost_usd)}` : undefined,
      color: 'teal',
    },
    { label: 'Runs', value: summary.run_count.toLocaleString(), color: 'violet', sub: `${summary.call_count.toLocaleString()} LLM calls` },
    { label: 'Tokens', value: fmtTokens(totalTokens), color: 'blue', sub: `I/O ratio: ${ioRatio}:1` },
    { label: 'Avg Cost/Run', value: fmt$(avgCost), color: 'cyan' },
    { label: 'LLM Calls', value: summary.call_count.toLocaleString(), color: 'amber' },
    { label: 'Input Tokens', value: fmtTokens(summary.total_input_tokens), color: 'emerald', sub: `${fmtTokens(summary.total_output_tokens)} output` },
  ]

  return (
    <div className="grid grid-cols-2 gap-2 lg:grid-cols-3 xl:grid-cols-6">
      {cards.map(c => {
        const cm = kpiColorMap[c.color] ?? kpiColorMap.blue
        return (
          <div key={c.label} className={`rounded-xl border ${cm.border} ${cm.bg} p-3`}>
            <p className="text-[10px] font-semibold uppercase tracking-widest text-slate-400 dark:text-slate-500">{c.label}</p>
            <p className="mt-1 text-xl font-bold text-slate-900 dark:text-white">{c.value}</p>
            {c.sub && <p className="mt-0.5 text-[10px] text-slate-400">{c.sub}</p>}
            {'delta' in c && c.delta !== undefined && c.delta !== null && (
              <div className={`mt-1 flex items-center gap-1 text-[10px] font-medium ${c.delta >= 0 ? 'text-rose-500' : 'text-emerald-500'}`}>
                {c.delta >= 0 ? <TrendingUp className="h-2.5 w-2.5" /> : <TrendingDown className="h-2.5 w-2.5" />}
                {c.delta >= 0 ? '+' : ''}{c.delta.toFixed(1)}%
              </div>
            )}
          </div>
        )
      })}
    </div>
  )
}

function SpendChart({ data }: { data: SpendOverTime }) {
  const compact = useCompactChart()
  const formatter = new Intl.DateTimeFormat(
    undefined,
    data.granularity === 'daily'
      ? { month: 'short', day: 'numeric' }
      : { hour: 'numeric', minute: '2-digit' },
  )
  const points = data.points.map(p => ({
    date: formatter.format(new Date(p.period)),
    cost: parseFloat(p.cost_usd),
    calls: p.call_count,
    input: p.input_tokens,
    output: p.output_tokens,
  }))
  if (points.length === 0) return <EmptyState label="No spend data for this period" />
  type Row = (typeof points)[number]
  return (
    <ChartFrame
      label="Spend over time"
      summary={describeMultiSeries('Spend and LLM calls', points, (r) => r.date, [
        { name: 'Spend', value: (r) => r.cost },
      ]) + ` ${fmtCount(points.reduce((s, p) => s + p.calls, 0))} LLM calls in total.`}
      columns={[
        { key: 'date', header: 'Period', value: (r: Row) => r.date },
        { key: 'cost', header: 'Cost', numeric: true, value: (r: Row) => fmtUsd(r.cost) },
        { key: 'calls', header: 'LLM calls', numeric: true, value: (r: Row) => fmtCount(r.calls) },
      ]}
      rows={points}
    >
    <ResponsiveContainer width="100%" height={260}>
      <AreaChart data={points} margin={{ top: 4, right: 8, left: 0, bottom: 0 }}>
        <defs>
          <linearGradient id="g1" x1="0" y1="0" x2="0" y2="1">
            <stop offset="5%" stopColor={PALETTE.teal600} stopOpacity={0.3} />
            <stop offset="95%" stopColor={PALETTE.teal600} stopOpacity={0} />
          </linearGradient>
          <linearGradient id="g2" x1="0" y1="0" x2="0" y2="1">
            <stop offset="5%" stopColor={PALETTE.violet600} stopOpacity={0.2} />
            <stop offset="95%" stopColor={PALETTE.violet600} stopOpacity={0} />
          </linearGradient>
        </defs>
        <CartesianGrid strokeDasharray="3 3" stroke="currentColor" className="text-slate-200 dark:text-slate-700" />
        <XAxis dataKey="date" tick={{ fontSize: 10, fill: CHART_UI.axis }} minTickGap={compact ? 28 : 12} interval="preserveStartEnd" />
        <YAxis yAxisId="cost" tick={{ fontSize: 10, fill: CHART_UI.axis }} tickFormatter={v => `$${v}`} width={compact ? 44 : 60} />
        <YAxis yAxisId="calls" orientation="right" tick={{ fontSize: 10, fill: CHART_UI.axis }} width={compact ? 32 : 60} />
        <Tooltip
          contentStyle={{ backgroundColor: 'rgba(15,23,42,0.95)', border: '1px solid rgba(100,116,139,0.3)', borderRadius: '10px', fontSize: '11px', color: PALETTE.slate200 }}
          formatter={(v: unknown, name: unknown) => { const n = Number(v); return [String(name) === 'cost' ? `$${n.toFixed(4)}` : n.toLocaleString(), String(name) === 'cost' ? 'Cost' : 'LLM Calls'] }}
        />
        <Area yAxisId="cost" type="monotone" dataKey="cost" stroke={PALETTE.teal600} strokeWidth={2} fill="url(#g1)" />
        <Area yAxisId="calls" type="monotone" dataKey="calls" stroke={PALETTE.violet600} strokeWidth={1.5} fill="url(#g2)" strokeDasharray="4 2" />
      </AreaChart>
    </ResponsiveContainer>
    </ChartFrame>
  )
}

function TokenChart({ data }: { data: SpendOverTime }) {
  const compact = useCompactChart()
  const formatter = new Intl.DateTimeFormat(
    undefined,
    data.granularity === 'daily'
      ? { month: 'short', day: 'numeric' }
      : { hour: 'numeric', minute: '2-digit' },
  )
  const points = data.points.map(p => ({
    date: formatter.format(new Date(p.period)),
    input: p.input_tokens,
    output: p.output_tokens,
  }))
  if (points.length === 0) return <EmptyState label="No token data" />
  type Row = (typeof points)[number]
  return (
    <ChartFrame
      label="Token volume"
      summary={describeMultiSeries('Tokens', points, (r) => r.date, [
        { name: 'Input', value: (r) => r.input },
        { name: 'Output', value: (r) => r.output },
      ], fmtCount)}
      columns={[
        { key: 'date', header: 'Period', value: (r: Row) => r.date },
        { key: 'input', header: 'Input tokens', numeric: true, value: (r: Row) => fmtCount(r.input) },
        { key: 'output', header: 'Output tokens', numeric: true, value: (r: Row) => fmtCount(r.output) },
      ]}
      rows={points}
    >
    <ResponsiveContainer width="100%" height={200}>
      <BarChart data={points} margin={{ top: 4, right: 8, left: 0, bottom: 0 }}>
        <CartesianGrid strokeDasharray="3 3" stroke="currentColor" className="text-slate-200 dark:text-slate-700" />
        <XAxis dataKey="date" tick={{ fontSize: 9, fill: CHART_UI.axis }} minTickGap={compact ? 28 : 12} interval="preserveStartEnd" />
        <YAxis tick={{ fontSize: 9, fill: CHART_UI.axis }} tickFormatter={v => fmtTokens(v)} width={compact ? 40 : 60} />
        <Tooltip
          contentStyle={{ backgroundColor: 'rgba(15,23,42,0.95)', border: '1px solid rgba(100,116,139,0.3)', borderRadius: '10px', fontSize: '11px', color: PALETTE.slate200 }}
          formatter={(v: unknown, name: unknown) => [fmtTokens(Number(v)), String(name) === 'input' ? 'Input Tokens' : 'Output Tokens']}
        />
        <Bar dataKey="input" stackId="tok" fill={PALETTE.blue600} radius={[0, 0, 0, 0]} />
        <Bar dataKey="output" stackId="tok" fill={PALETTE.cyan500} radius={[2, 2, 0, 0]} />
      </BarChart>
    </ResponsiveContainer>
    </ChartFrame>
  )
}

function ModelChart({ data }: { data: SpendByModel }) {
  if (data.items.length === 0) return <EmptyState label="No model data" />
  const pie = data.items.map(m => ({
    name: m.model,
    provider: m.provider,
    value: parseFloat(m.cost_usd),
    tokens: m.input_tokens + m.output_tokens,
    calls: m.call_count,
    color: modelColor(m.model),
  }))
  return (
    <div className="space-y-3">
      <figure className="m-0" aria-label={describeParts('Spend by model', pie)}>
      <ResponsiveContainer width="100%" height={220}>
        <PieChart accessibilityLayer={false}>
          <Pie
            data={pie}
            dataKey="value"
            nameKey="name"
            cx="50%"
            cy="50%"
            innerRadius={50}
            outerRadius={85}
            paddingAngle={2}
            label={({ name, percent }: { name?: string; percent?: number }) => `${name ?? ''} ${((percent ?? 0) * 100).toFixed(0)}%`}
            labelLine={false}
            isAnimationActive={false}
          >
            {pie.map((entry, i) => <Cell key={i} fill={entry.color} stroke="none" />)}
          </Pie>
          <Tooltip
            contentStyle={{ backgroundColor: 'rgba(15,23,42,0.95)', border: '1px solid rgba(100,116,139,0.3)', borderRadius: '10px', fontSize: '11px', color: PALETTE.slate200 }}
            formatter={(v: unknown) => fmt$(Number(v))}
          />
        </PieChart>
      </ResponsiveContainer>
      </figure>
      <div className="flex flex-wrap gap-1.5" aria-hidden>
        {pie.map((entry, i) => (
          <span key={i} className="inline-flex items-center gap-1.5 rounded-full bg-slate-100 px-2 py-0.5 text-[10px] font-semibold text-slate-600 dark:bg-slate-800 dark:text-slate-300">
            <span className="h-2 w-2 rounded-full" style={{ backgroundColor: entry.color }} />
            {entry.name}
          </span>
        ))}
      </div>
      <ScrollRegion label="Models">
        <table className="w-full text-xs">
          <thead>
            <tr className="border-b border-slate-100 text-slate-400 dark:border-slate-700 dark:text-slate-500">
              <th scope="col" className="pb-1.5 text-left font-medium">Model</th>
              <th scope="col" className="pb-1.5 text-right font-medium">Cost</th>
              <th scope="col" className="pb-1.5 text-right font-medium">Tokens</th>
              <th scope="col" className="pb-1.5 text-right font-medium">Calls</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-50 dark:divide-slate-800">
            {data.items.map((m, i) => (
              <tr key={i} className="hover:bg-slate-50 dark:hover:bg-slate-800/40">
                <td className="flex items-center gap-1.5 py-1.5 font-mono text-slate-800 dark:text-slate-200">
                  <span className="h-2 w-2 shrink-0 rounded-full" style={{ background: modelColor(m.model) }} />
                  {m.model}
                </td>
                <td className="py-1.5 text-right font-medium text-slate-700 dark:text-slate-300">{fmt$(m.cost_usd)}</td>
                <td className="py-1.5 text-right text-slate-400 dark:text-slate-500">{fmtTokens(m.input_tokens + m.output_tokens)}</td>
                <td className="py-1.5 text-right text-slate-400 dark:text-slate-500">{m.call_count}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </ScrollRegion>
    </div>
  )
}

function ModelCostBars({ data, metric }: { data: SpendByModel; metric: ModelMetric }) {
  const compact = useCompactChart()
  if (data.items.length === 0) return <EmptyState label="No model data" />
  const bars = data.items.map(m => ({
    name: m.model,
    cost: parseFloat(m.cost_usd),
    tokens: m.input_tokens + m.output_tokens,
    calls: m.call_count,
    input: m.input_tokens,
    output: m.output_tokens,
    color: modelColor(m.model),
  }))
  const metricLabel = metric === 'cost' ? 'Cost' : metric === 'tokens' ? 'Tokens' : 'Calls'
  type Row = (typeof bars)[number]
  return (
    <ChartFrame
      label={`Model ranking by ${metricLabel.toLowerCase()}`}
      summary={describeParts(`${metricLabel} by model`, bars.map((b) => ({ name: b.name, value: b[metric] })), metric === 'cost' ? fmtUsd : fmtCount)}
      columns={[
        { key: 'name', header: 'Model', value: (r: Row) => r.name },
        { key: 'cost', header: 'Cost', numeric: true, value: (r: Row) => fmtUsd(r.cost) },
        { key: 'tokens', header: 'Tokens', numeric: true, value: (r: Row) => fmtCount(r.tokens) },
        { key: 'calls', header: 'Calls', numeric: true, value: (r: Row) => fmtCount(r.calls) },
      ]}
      rows={bars}
    >
    <ResponsiveContainer width="100%" height={Math.max(160, bars.length * 32)}>
      <BarChart data={bars} layout="vertical" margin={{ left: 8, right: 16 }}>
        <CartesianGrid strokeDasharray="3 3" horizontal={false} stroke="currentColor" className="text-slate-200 dark:text-slate-700" />
        <XAxis type="number" tick={{ fontSize: 10, fill: CHART_UI.axis }} tickFormatter={v => metric === 'cost' ? `$${v}` : fmtTokens(Number(v))} />
        <YAxis type="category" dataKey="name" tick={{ fontSize: 10, fill: CHART_UI.axis }} width={compact ? 84 : 120} tickFormatter={(v: string) => shortLabel(v, compact ? 12 : 20)} />
        <Tooltip
          contentStyle={{ backgroundColor: 'rgba(15,23,42,0.95)', border: '1px solid rgba(100,116,139,0.3)', borderRadius: '10px', fontSize: '11px', color: PALETTE.slate200 }}
          formatter={(v: unknown) => [metric === 'cost' ? fmt$(Number(v)) : Number(v).toLocaleString(), metricLabel]}
        />
        <Bar dataKey={metric} radius={[0, 6, 6, 0]}>
          {bars.map((entry, i) => <Cell key={i} fill={entry.color} />)}
        </Bar>
      </BarChart>
    </ResponsiveContainer>
    </ChartFrame>
  )
}

function FeatureChart({ data, metric }: { data: SpendByFeature; metric: FeatureMetric }) {
  const compact = useCompactChart()
  if (data.items.length === 0) return <EmptyState label="No feature data" />
  const bars = data.items
    .filter(f => f.feature_tag)
    .map(f => ({ name: f.feature_tag!, cost: parseFloat(f.cost_usd), runs: f.run_count, calls: f.call_count }))
  const metricLabel = metric === 'cost' ? 'Cost' : metric === 'runs' ? 'Runs' : 'Calls'
  type Row = (typeof bars)[number]
  return (
    <ChartFrame
      label={`Feature tags by ${metricLabel.toLowerCase()}`}
      summary={describeParts(`${metricLabel} by feature tag`, bars.map((b) => ({ name: b.name, value: b[metric] })), metric === 'cost' ? fmtUsd : fmtCount)}
      columns={[
        { key: 'name', header: 'Feature tag', value: (r: Row) => r.name },
        { key: 'cost', header: 'Cost', numeric: true, value: (r: Row) => fmtUsd(r.cost) },
        { key: 'runs', header: 'Runs', numeric: true, value: (r: Row) => fmtCount(r.runs) },
        { key: 'calls', header: 'Calls', numeric: true, value: (r: Row) => fmtCount(r.calls) },
      ]}
      rows={bars}
    >
    <ResponsiveContainer width="100%" height={Math.max(160, bars.length * 28)}>
      <BarChart data={bars} layout="vertical" margin={{ left: 8, right: 16 }}>
        <CartesianGrid strokeDasharray="3 3" horizontal={false} stroke="currentColor" className="text-slate-200 dark:text-slate-700" />
        <XAxis type="number" tick={{ fontSize: 10, fill: CHART_UI.axis }} tickFormatter={v => metric === 'cost' ? `$${v}` : fmtTokens(Number(v))} />
        <YAxis type="category" dataKey="name" tick={{ fontSize: 10, fill: CHART_UI.axis }} width={compact ? 84 : 120} tickFormatter={(v: string) => shortLabel(v, compact ? 12 : 20)} />
        <Tooltip
          contentStyle={{ backgroundColor: 'rgba(15,23,42,0.95)', border: '1px solid rgba(100,116,139,0.3)', borderRadius: '10px', fontSize: '11px', color: PALETTE.slate200 }}
          formatter={(v: unknown) => [metric === 'cost' ? fmt$(Number(v)) : Number(v).toLocaleString(), metricLabel]}
        />
        <Bar dataKey={metric} fill={PALETTE.violet600} radius={[0, 6, 6, 0]} />
      </BarChart>
    </ResponsiveContainer>
    </ChartFrame>
  )
}

function LiveActivityBar({ runs }: { runs: RunListItem[] }) {
  const sorted = [...runs]
    .sort((a, b) => new Date(a.started_at).getTime() - new Date(b.started_at).getTime())
    .slice(-80)
  const models = Array.from(new Set(sorted.map(r => r.primary_model).filter(Boolean) as string[]))

  if (sorted.length === 0) {
    return <div className="flex h-full w-full items-center justify-center text-sm text-slate-500">No activity in this window.</div>
  }

  return (
    <div>
      <p className="sr-only">
        {sorted.length} most recent runs, oldest first. {sorted.filter(r => r.status === 'failed' || r.status === 'cancelled').length} failed or cancelled. Each bar links to its run.
      </p>
      <div className="flex h-36 items-end gap-[3px] rounded-xl border border-slate-200 bg-slate-50/80 p-3 dark:border-slate-700 dark:bg-slate-950/50">
        {sorted.map(run => {
          const tokenCount = (run.total_input_tokens ?? 0) + (run.total_output_tokens ?? 0)
          const height = Math.max(12, Math.min(120, 12 + tokenCount / 50))
          const failed = run.status === 'failed' || run.status === 'cancelled'
          return (
            <Link
              key={run.id}
              href={`/runs/${run.id}`}
              title={`${run.primary_model ?? 'Unknown'} / ${run.feature_tag ?? 'untagged'} / ${run.status}`}
              aria-label={`Run ${run.status}: ${run.primary_model ?? 'unknown model'}, ${run.feature_tag ?? 'untagged'}, ${fmtTokens(tokenCount)} tokens`}
              className="min-w-[4px] flex-1 rounded-t-sm transition hover:opacity-70"
              style={{
                height,
                // Failures are striped as well as red so they don't rely on colour alone (WCAG 1.4.1).
                background: failed
                  ? `repeating-linear-gradient(135deg, ${PALETTE.red500} 0 3px, ${PALETTE.white} 3px 5px)`
                  : `linear-gradient(180deg, ${modelColor(run.primary_model)}, ${modelColor(run.primary_model)}88)`,
              }}
            />
          )
        })}
      </div>
      <div className="mt-2 flex flex-wrap gap-1.5">
        {models.slice(0, 12).map(model => (
          <span key={model} className="inline-flex items-center gap-1 rounded-full bg-slate-100 px-2 py-0.5 text-[10px] font-semibold text-slate-600 dark:bg-slate-800 dark:text-slate-300">
            <span className="h-2 w-2 rounded-full" style={{ backgroundColor: modelColor(model) }} />
            {model}
          </span>
        ))}
        <span className="inline-flex items-center gap-1 rounded-full bg-red-50 px-2 py-0.5 text-[10px] font-semibold text-red-600 dark:bg-red-950/30 dark:text-red-400">
          <span className="h-2 w-2 rounded-full" style={{ background: `repeating-linear-gradient(135deg, ${PALETTE.red500} 0 2px, ${PALETTE.white} 2px 3px)` }} />
          Failed (striped)
        </span>
      </div>
    </div>
  )
}

function StatusDonut({ runs }: { runs: RunListItem[] }) {
  const succeeded = runs.filter(r => r.status === 'succeeded').length
  const failed = runs.filter(r => r.status === 'failed').length
  const running = runs.filter(r => r.status === 'running').length
  const cancelled = runs.filter(r => r.status === 'cancelled').length
  const total = runs.length
  if (total === 0) return <EmptyState label="No runs" />

  const pie = [
    { name: 'Succeeded', value: succeeded, color: PALETTE.green500 },
    { name: 'Failed', value: failed, color: PALETTE.red500 },
    { name: 'Running', value: running, color: PALETTE.blue500 },
    { name: 'Cancelled', value: cancelled, color: PALETTE.slate400 },
  ].filter(s => s.value > 0)

  const successRate = total > 0 ? Math.round((succeeded / total) * 100) : 0

  return (
    <ChartFrame
      label="Run health"
      summary={`${total} runs: ${pie.map((s) => `${s.value} ${s.name.toLowerCase()}`).join(', ')}. Success rate ${successRate}%.`}
      columns={[
        { key: 'name', header: 'Status', value: (r: (typeof pie)[number]) => r.name },
        { key: 'value', header: 'Runs', numeric: true, value: (r: (typeof pie)[number]) => fmtCount(r.value) },
        { key: 'share', header: 'Share', numeric: true, value: (r: (typeof pie)[number]) => `${((r.value / total) * 100).toFixed(1)}%` },
      ]}
      rows={pie}
    >
    <div className="flex flex-col items-center gap-3">
      <div className="relative">
        <ResponsiveContainer width={180} height={180}>
          <PieChart accessibilityLayer={false}>
            <Pie data={pie} dataKey="value" nameKey="name" cx="50%" cy="50%" innerRadius={55} outerRadius={75} paddingAngle={2} stroke="none">
              {pie.map((entry, i) => <Cell key={i} fill={entry.color} />)}
            </Pie>
            <Tooltip
              contentStyle={{ backgroundColor: 'rgba(15,23,42,0.95)', border: '1px solid rgba(100,116,139,0.3)', borderRadius: '10px', fontSize: '11px', color: PALETTE.slate200 }}
            />
          </PieChart>
        </ResponsiveContainer>
        <div className="absolute inset-0 flex flex-col items-center justify-center">
          <span className="text-2xl font-bold text-slate-900 dark:text-white">{successRate}%</span>
          <span className="text-[10px] text-slate-400">success</span>
        </div>
      </div>
      <div className="flex flex-wrap justify-center gap-2">
        {pie.map(s => (
          <span key={s.name} className="inline-flex items-center gap-1 text-[10px] font-medium text-slate-500 dark:text-slate-400">
            <span className="h-2 w-2 rounded-full" style={{ backgroundColor: s.color }} />
            {s.name} ({s.value})
          </span>
        ))}
      </div>
    </div>
    </ChartFrame>
  )
}

function LatencyDistribution({ runs }: { runs: RunListItem[] }) {
  const durations = runs.map(r => r.duration_ms).filter((d): d is number => d != null && d > 0)
  if (durations.length === 0) return <EmptyState label="No latency data" />

  const buckets = [
    { label: '<250ms', min: 0, max: 250 },
    { label: '250-500ms', min: 250, max: 500 },
    { label: '500ms-1s', min: 500, max: 1000 },
    { label: '1-2s', min: 1000, max: 2000 },
    { label: '2-5s', min: 2000, max: 5000 },
    { label: '5s+', min: 5000, max: Infinity },
  ]

  const data = buckets.map(b => ({
    name: b.label,
    count: durations.filter(d => d >= b.min && d < b.max).length,
  }))

  const p50 = durations.sort((a, b) => a - b)[Math.floor(durations.length * 0.5)]
  const p95 = durations.sort((a, b) => a - b)[Math.floor(durations.length * 0.95)]
  const p99 = durations.sort((a, b) => a - b)[Math.floor(durations.length * 0.99)]

  return (
    <ChartFrame
      label="Response time distribution"
      summary={`${durations.length} runs with a duration. P50 ${fmtDuration(p50)}, P95 ${fmtDuration(p95)}, P99 ${fmtDuration(p99)}. ${data.map((d) => `${d.name}: ${d.count}`).join(', ')}.`}
      columns={[
        { key: 'name', header: 'Duration', value: (r: (typeof data)[number]) => r.name },
        { key: 'count', header: 'Runs', numeric: true, value: (r: (typeof data)[number]) => fmtCount(r.count) },
      ]}
      rows={data}
    >
    <div className="space-y-3">
      <ResponsiveContainer width="100%" height={160}>
        <BarChart data={data} margin={{ top: 4, right: 8, left: 0, bottom: 0 }}>
          <CartesianGrid strokeDasharray="3 3" stroke="currentColor" className="text-slate-200 dark:text-slate-700" />
          <XAxis dataKey="name" tick={{ fontSize: 9, fill: CHART_UI.axis }} />
          <YAxis tick={{ fontSize: 9, fill: CHART_UI.axis }} />
          <Tooltip
            contentStyle={{ backgroundColor: 'rgba(15,23,42,0.95)', border: '1px solid rgba(100,116,139,0.3)', borderRadius: '10px', fontSize: '11px', color: PALETTE.slate200 }}
          />
          <Bar dataKey="count" fill={PALETTE.amber500} radius={[4, 4, 0, 0]} />
        </BarChart>
      </ResponsiveContainer>
      <div className="flex justify-center gap-4 text-[10px]">
        <span className="text-slate-400">P50: <span className="font-bold text-slate-700 dark:text-slate-200">{fmtDuration(p50)}</span></span>
        <span className="text-slate-400">P95: <span className="font-bold text-amber-600 dark:text-amber-400">{fmtDuration(p95)}</span></span>
        <span className="text-slate-400">P99: <span className="font-bold text-red-600 dark:text-red-400">{fmtDuration(p99)}</span></span>
      </div>
    </div>
    </ChartFrame>
  )
}

/* ── Activity Heatmap: runs by hour × day of week ── */
function ActivityHeatmap({ runs }: { runs: RunListItem[] }) {
  if (runs.length === 0) return <EmptyState label="No activity data" />
  const days = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat']
  const hours = Array.from({ length: 24 }, (_, i) => i)
  const grid: number[][] = days.map(() => hours.map(() => 0))

  for (const r of runs) {
    const d = new Date(r.started_at)
    grid[d.getDay()][d.getHours()]++
  }

  const max = Math.max(1, ...grid.flat())

  function cellColor(v: number) {
    if (v === 0) return 'rgba(100,116,139,0.06)'
    const t = v / max
    if (t < 0.25) return 'rgba(34,197,94,0.25)'
    if (t < 0.5) return 'rgba(34,197,94,0.5)'
    if (t < 0.75) return 'rgba(34,197,94,0.75)'
    return 'rgba(34,197,94,1)'
  }

  const total = grid.flat().reduce((a, b) => a + b, 0)
  let busiest = { d: 0, h: 0 }
  grid.forEach((row, di) => row.forEach((v, h) => { if (v > grid[busiest.d][busiest.h]) busiest = { d: di, h } }))
  const dayTotals = grid.map(row => row.reduce((a, b) => a + b, 0))
  const busiestDay = dayTotals.indexOf(Math.max(...dayTotals))
  const heatRows = days.map((d, di) => ({ day: d, counts: grid[di], total: dayTotals[di] }))
  const legendStops = [0, 0.25, 0.5, 0.75, 1]
  return (
    <ChartFrame
      label="Runs by day of week and hour"
      summary={`${total} runs by day of week and hour (local time). Busiest slot: ${days[busiest.d]} ${busiest.h}:00 with ${grid[busiest.d][busiest.h]} runs. Busiest day: ${days[busiestDay]} with ${dayTotals[busiestDay]} runs.`}
      columns={[
        { key: 'day', header: 'Day', value: (r: (typeof heatRows)[number]) => r.day },
        ...hours.map(h => ({ key: `h${h}`, header: `${h.toString().padStart(2, '0')}:00`, numeric: true, value: (r: (typeof heatRows)[number]) => r.counts[h] })),
        { key: 'total', header: 'Total', numeric: true, value: (r: (typeof heatRows)[number]) => r.total },
      ]}
      rows={heatRows}
    >
    <div className="space-y-1.5">
      <div className="flex items-start gap-1">
        <div className="flex w-8 shrink-0 flex-col gap-[3px] pt-5" aria-hidden>
          {days.map(d => <div key={d} className="flex h-[18px] items-center text-[9px] text-slate-400">{d}</div>)}
        </div>
        {/* Focusable so keyboard users can scroll it (axe scrollable-region-focusable). */}
        <div role="region" aria-label="Runs by day and hour heatmap; use View as table for the counts (scrollable)" tabIndex={0} className="flex-1 overflow-x-auto rounded focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-500">
          <div className="flex gap-[2px]" aria-hidden>
            {hours.map(h => (
              <div key={h} className="flex flex-col items-center gap-[3px]">
                <span className="text-[8px] text-slate-400">{h.toString().padStart(2, '0')}</span>
                {days.map((_, di) => (
                  <div
                    key={di}
                    title={`${days[di]} ${h}:00 — ${grid[di][h]} runs`}
                    className="h-[18px] w-[18px] rounded-[3px] transition-colors"
                    style={{ backgroundColor: cellColor(grid[di][h]) }}
                  />
                ))}
              </div>
            ))}
          </div>
        </div>
      </div>
      {/* Legend with numbers, so intensity can be read without comparing colours (WCAG 1.4.1). */}
      <div className="flex items-center justify-end gap-1.5 text-[9px] text-slate-500 dark:text-slate-400" aria-hidden>
        <span>Runs:</span>
        {legendStops.map((t, i) => (
          <span key={i} className="inline-flex items-center gap-0.5">
            <span className="h-3 w-3 rounded-[2px]" style={{ backgroundColor: cellColor(t * max) }} />
            {i === 0 ? '0' : `≤${Math.ceil(t * max)}`}
          </span>
        ))}
      </div>
    </div>
    </ChartFrame>
  )
}

/* ── Radar: model comparison across normalized dimensions ── */
function ModelRadar({ data, runs }: { data: SpendByModel; runs: RunListItem[] }) {
  if (data.items.length === 0) return <EmptyState label="No model data" />
  const top = data.items.slice(0, 6)
  const maxCost = Math.max(1, ...top.map(m => parseFloat(m.cost_usd)))
  const maxTokens = Math.max(1, ...top.map(m => m.input_tokens + m.output_tokens))
  const maxCalls = Math.max(1, ...top.map(m => m.call_count))
  const maxInput = Math.max(1, ...top.map(m => m.input_tokens))
  const maxOutput = Math.max(1, ...top.map(m => m.output_tokens))

  const modelRuns: Record<string, number[]> = {}
  for (const r of runs) {
    if (!r.primary_model || !r.duration_ms) continue
    const key = r.primary_model.toLowerCase()
    if (!modelRuns[key]) modelRuns[key] = []
    modelRuns[key].push(r.duration_ms)
  }

  const radarData = [
    { axis: 'Cost', ...Object.fromEntries(top.map(m => [m.model, Math.round((parseFloat(m.cost_usd) / maxCost) * 100)])) },
    { axis: 'Tokens', ...Object.fromEntries(top.map(m => [m.model, Math.round(((m.input_tokens + m.output_tokens) / maxTokens) * 100)])) },
    { axis: 'Calls', ...Object.fromEntries(top.map(m => [m.model, Math.round((m.call_count / maxCalls) * 100)])) },
    { axis: 'Input', ...Object.fromEntries(top.map(m => [m.model, Math.round((m.input_tokens / maxInput) * 100)])) },
    { axis: 'Output', ...Object.fromEntries(top.map(m => [m.model, Math.round((m.output_tokens / maxOutput) * 100)])) },
    { axis: 'Speed', ...Object.fromEntries(top.map(m => {
      const durations = modelRuns[m.model.toLowerCase()] ?? []
      const avg = durations.length > 0 ? durations.reduce((a, b) => a + b, 0) / durations.length : 5000
      return [m.model, Math.round(Math.max(0, (1 - avg / 10000)) * 100)]
    })) },
  ]

  type Row = (typeof radarData)[number]
  return (
    <ChartFrame
      label="Model fingerprint"
      summary={`Relative scores (0-100, 100 = highest among the top ${top.length} models) for cost, tokens, calls, input, output and speed. ${top.map(m => `${m.model}: cost ${(radarData[0] as Record<string, number | string>)[m.model]}, speed ${(radarData[5] as Record<string, number | string>)[m.model]}`).join('; ')}.`}
      columns={[
        { key: 'axis', header: 'Dimension', value: (r: Row) => r.axis },
        ...top.map(m => ({ key: m.model, header: m.model, numeric: true, value: (r: Row) => String((r as Record<string, number | string>)[m.model] ?? '') })),
      ]}
      rows={radarData}
    >
    <div className="space-y-2">
      <ResponsiveContainer width="100%" height={280}>
        <RadarChart cx="50%" cy="50%" outerRadius="70%" data={radarData}>
          <PolarGrid stroke={PALETTE.slate600} strokeOpacity={0.2} />
          <PolarAngleAxis dataKey="axis" tick={{ fontSize: 10, fill: CHART_UI.axis }} />
          <PolarRadiusAxis tick={false} axisLine={false} domain={[0, 100]} />
          {top.map(m => (
            <Radar key={m.model} name={m.model} dataKey={m.model} stroke={modelColor(m.model)} fill={modelColor(m.model)} fillOpacity={0.12} strokeWidth={2} />
          ))}
          <Tooltip contentStyle={{ backgroundColor: 'rgba(15,23,42,0.95)', border: '1px solid rgba(100,116,139,0.3)', borderRadius: '10px', fontSize: '11px', color: PALETTE.slate200 }} />
        </RadarChart>
      </ResponsiveContainer>
      <div className="flex flex-wrap justify-center gap-1.5">
        {top.map(m => (
          <span key={m.model} className="inline-flex items-center gap-1 rounded-full bg-slate-100 px-2 py-0.5 text-[10px] font-semibold text-slate-600 dark:bg-slate-800 dark:text-slate-300">
            <span className="h-2 w-2 rounded-full" style={{ backgroundColor: modelColor(m.model) }} />
            {m.model}
          </span>
        ))}
      </div>
    </div>
    </ChartFrame>
  )
}

/* ── Sankey: Model → Feature cost flow (pure SVG) ── */
function SankeyChart({ modelData, featureData, runs }: { modelData: SpendByModel; featureData: SpendByFeature; runs: RunListItem[] }) {
  const models = modelData.items.slice(0, 6)
  const features = featureData.items.filter(f => f.feature_tag).slice(0, 6)
  if (models.length === 0 || features.length === 0) return <EmptyState label="Need model + feature data for flow" />

  const flowMap: Record<string, Record<string, number>> = {}
  for (const r of runs) {
    const m = r.primary_model ?? 'unknown'
    const f = r.feature_tag ?? 'untagged'
    if (!flowMap[m]) flowMap[m] = {}
    flowMap[m][f] = (flowMap[m][f] ?? 0) + parseFloat(r.total_cost_usd ?? '0')
  }

  const modelNames = models.map(m => m.model)
  const featureNames = features.map(f => f.feature_tag!)

  const totalModelCost = Object.fromEntries(modelNames.map(m => [m, models.find(x => x.model === m)!].map(x => typeof x === 'string' ? x : parseFloat(x.cost_usd)))) as Record<string, number>
  for (const m of models) totalModelCost[m.model] = parseFloat(m.cost_usd)
  const totalFeatureCost: Record<string, number> = {}
  for (const f of features) totalFeatureCost[f.feature_tag!] = parseFloat(f.cost_usd)

  const maxLeftTotal = Math.max(1, ...Object.values(totalModelCost))
  const maxRightTotal = Math.max(1, ...Object.values(totalFeatureCost))

  const W = 700, H = 320, padY = 16, nodeW = 12, gapLeft = 6, gapRight = 6
  const leftUsable = H - padY * 2 - gapLeft * (modelNames.length - 1)
  const rightUsable = H - padY * 2 - gapRight * (featureNames.length - 1)
  const leftTotal = Object.values(totalModelCost).reduce((a, b) => a + b, 0)
  const rightTotal = Object.values(totalFeatureCost).reduce((a, b) => a + b, 0)

  const leftNodes: { name: string; y: number; h: number; color: string }[] = []
  let ly = padY
  for (const name of modelNames) {
    const h = Math.max(8, (totalModelCost[name] / leftTotal) * leftUsable)
    leftNodes.push({ name, y: ly, h, color: modelColor(name) })
    ly += h + gapLeft
  }

  const rightNodes: { name: string; y: number; h: number }[] = []
  let ry = padY
  for (const name of featureNames) {
    const h = Math.max(8, (totalFeatureCost[name] / rightTotal) * rightUsable)
    rightNodes.push({ name, y: ry, h })
    ry += h + gapRight
  }

  type Flow = { from: string; to: string; value: number }
  const flows: Flow[] = []
  for (const m of modelNames) {
    for (const f of featureNames) {
      const v = flowMap[m]?.[f]
      if (v && v > 0.0001) flows.push({ from: m, to: f, value: v })
    }
  }

  const leftOffsets: Record<string, number> = Object.fromEntries(leftNodes.map(n => [n.name, 0]))
  const rightOffsets: Record<string, number> = Object.fromEntries(rightNodes.map(n => [n.name, 0]))

  const paths = flows.map(f => {
    const ln = leftNodes.find(n => n.name === f.from)!
    const rn = rightNodes.find(n => n.name === f.to)!
    const lFrac = f.value / totalModelCost[f.from]
    const rFrac = f.value / totalFeatureCost[f.to]
    const lh = lFrac * ln.h
    const rh = rFrac * rn.h

    const y0 = ln.y + leftOffsets[f.from]
    const y1 = rn.y + rightOffsets[f.to]
    leftOffsets[f.from] += lh
    rightOffsets[f.to] += rh

    const x0 = 140 + nodeW
    const x1 = W - 140
    return { d: `M${x0},${y0} C${(x0 + x1) / 2},${y0} ${(x0 + x1) / 2},${y1} ${x1},${y1} L${x1},${y1 + rh} C${(x0 + x1) / 2},${y1 + rh} ${(x0 + x1) / 2},${y0 + lh} ${x0},${y0 + lh} Z`, color: modelColor(f.from), value: f.value, from: f.from, to: f.to }
  })

  type FlowRow = (typeof paths)[number]
  return (
    <ChartFrame
      label="Cost attribution flow from models to feature tags"
      summary={`${flows.length} model-to-feature flows across ${modelNames.length} models and ${featureNames.length} feature tags. Largest: ${[...flows].sort((a, b) => b.value - a.value).slice(0, 3).map(f => `${f.from} to ${f.to} ${fmt$(f.value)}`).join(', ') || 'none'}.`}
      columns={[
        { key: 'from', header: 'Model', value: (r: FlowRow) => r.from },
        { key: 'to', header: 'Feature tag', value: (r: FlowRow) => r.to },
        { key: 'value', header: 'Cost', numeric: true, value: (r: FlowRow) => fmt$(r.value) },
      ]}
      rows={[...paths].sort((a, b) => b.value - a.value)}
    >
    <ScrollRegion label="Cost attribution flow">
    <svg viewBox={`0 0 ${W} ${H}`} className="w-full min-w-[560px]" style={{ maxHeight: 320 }} aria-hidden>
      {paths.map((p, i) => (
        <path key={i} d={p.d} fill={p.color} fillOpacity={0.25} stroke={p.color} strokeWidth={0.5} strokeOpacity={0.4}>
          <title>{p.from} → {p.to}: {fmt$(p.value)}</title>
        </path>
      ))}
      {leftNodes.map(n => (
        <g key={`l-${n.name}`}>
          <rect x={140} y={n.y} width={nodeW} height={n.h} rx={3} fill={n.color} />
          <text x={136} y={n.y + n.h / 2} textAnchor="end" dominantBaseline="central" fontSize={10} fill={PALETTE.slate400}>{n.name}</text>
        </g>
      ))}
      {rightNodes.map(n => (
        <g key={`r-${n.name}`}>
          <rect x={W - 140} y={n.y} width={nodeW} height={n.h} rx={3} fill={PALETTE.violet600} />
          <text x={W - 140 + nodeW + 4} y={n.y + n.h / 2} dominantBaseline="central" fontSize={10} fill={PALETTE.slate400}>{n.name}</text>
        </g>
      ))}
    </svg>
    </ScrollRegion>
    </ChartFrame>
  )
}

/* ── Parallel Coordinates: model dimensions ── */
function ParallelCoordinates({ data, runs }: { data: SpendByModel; runs: RunListItem[] }) {
  const top = data.items.slice(0, 8)
  if (top.length === 0) return <EmptyState label="No model data" />

  const modelDurations: Record<string, number[]> = {}
  for (const r of runs) {
    if (!r.primary_model || !r.duration_ms) continue
    const key = r.primary_model.toLowerCase()
    if (!modelDurations[key]) modelDurations[key] = []
    modelDurations[key].push(r.duration_ms)
  }

  const axes = ['Cost', 'Input Tokens', 'Output Tokens', 'Calls', 'Avg Latency']
  const rawValues = top.map(m => {
    const durations = modelDurations[m.model.toLowerCase()] ?? []
    const avgLat = durations.length > 0 ? durations.reduce((a, b) => a + b, 0) / durations.length : 0
    return [parseFloat(m.cost_usd), m.input_tokens, m.output_tokens, m.call_count, avgLat]
  })

  const mins = axes.map((_, ai) => Math.min(...rawValues.map(v => v[ai])))
  const maxs = axes.map((_, ai) => Math.max(...rawValues.map(v => v[ai])))

  const W = 700, H = 260, padX = 60, padY = 30
  const axisSpacing = (W - padX * 2) / (axes.length - 1)

  function norm(val: number, ai: number) {
    const range = maxs[ai] - mins[ai]
    if (range === 0) return 0.5
    return (val - mins[ai]) / range
  }

  function yPos(normalized: number) {
    return padY + (1 - normalized) * (H - padY * 2)
  }

  const formatAxis = (ai: number, val: number) => {
    if (ai === 0) return fmt$(val)
    if (ai === 4) return fmtDuration(val)
    return fmtTokens(val)
  }

  const pcRows = top.map((m, mi) => ({ model: m.model, values: rawValues[mi] }))
  return (
    <ChartFrame
      label="Model comparison across cost, tokens, calls and latency"
      summary={`${top.length} models compared. ${axes.map((a, ai) => {
        const best = pcRows.reduce((x, y) => (y.values[ai] > x.values[ai] ? y : x))
        return `Highest ${a.toLowerCase()}: ${best.model} (${formatAxis(ai, best.values[ai])})`
      }).join('; ')}.`}
      columns={[
        { key: 'model', header: 'Model', value: (r: (typeof pcRows)[number]) => r.model },
        ...axes.map((a, ai) => ({ key: a, header: a, numeric: true, value: (r: (typeof pcRows)[number]) => formatAxis(ai, r.values[ai]) })),
      ]}
      rows={pcRows}
    >
    <ScrollRegion label="Model comparison">
    <svg viewBox={`0 0 ${W} ${H}`} className="w-full min-w-[560px]" style={{ maxHeight: 260 }} aria-hidden>
      {axes.map((label, ai) => {
        const x = padX + ai * axisSpacing
        return (
          <g key={label}>
            <line x1={x} y1={padY} x2={x} y2={H - padY} stroke={PALETTE.slate600} strokeWidth={1} strokeOpacity={0.3} />
            <text x={x} y={padY - 8} textAnchor="middle" fontSize={9} fill={PALETTE.slate400}>{label}</text>
            <text x={x} y={H - padY + 14} textAnchor="middle" fontSize={8} fill={PALETTE.slate500}>{formatAxis(ai, maxs[ai])}</text>
            <text x={x} y={H - 4} textAnchor="middle" fontSize={8} fill={PALETTE.slate500}>{formatAxis(ai, mins[ai])}</text>
          </g>
        )
      })}
      {top.map((m, mi) => {
        const points = rawValues[mi].map((v, ai) => {
          const x = padX + ai * axisSpacing
          const y = yPos(norm(v, ai))
          return `${x},${y}`
        }).join(' ')
        return (
          <polyline key={m.model} points={points} fill="none" stroke={modelColor(m.model)} strokeWidth={2} strokeOpacity={0.7}>
            <title>{m.model}</title>
          </polyline>
        )
      })}
      {top.map((m, mi) =>
        rawValues[mi].map((v, ai) => {
          const x = padX + ai * axisSpacing
          const y = yPos(norm(v, ai))
          return <circle key={`${mi}-${ai}`} cx={x} cy={y} r={3} fill={modelColor(m.model)} stroke="white" strokeWidth={1}>
            <title>{m.model}: {formatAxis(ai, v)}</title>
          </circle>
        }),
      )}
    </svg>
    </ScrollRegion>
    </ChartFrame>
  )
}

/* ── Ridge Plot: latency distributions per model ── */
function RidgePlot({ runs }: { runs: RunListItem[] }) {
  const modelDurations: Record<string, number[]> = {}
  for (const r of runs) {
    if (!r.primary_model || !r.duration_ms) continue
    const key = r.primary_model
    if (!modelDurations[key]) modelDurations[key] = []
    modelDurations[key].push(r.duration_ms)
  }

  const models = Object.entries(modelDurations)
    .filter(([, d]) => d.length >= 3)
    .sort((a, b) => b[1].length - a[1].length)
    .slice(0, 6)

  if (models.length === 0) return <EmptyState label="Need 3+ runs per model for ridge plot" />

  const allDurations = models.flatMap(([, d]) => d)
  const globalMax = Math.max(...allDurations)
  const bucketCount = 30
  const bucketSize = Math.max(1, globalMax / bucketCount)

  function buildDensity(durations: number[]) {
    const counts = Array(bucketCount).fill(0)
    for (const d of durations) {
      const idx = Math.min(bucketCount - 1, Math.floor(d / bucketSize))
      counts[idx]++
    }
    const maxCount = Math.max(1, ...counts)
    return counts.map(c => c / maxCount)
  }

  const W = 700, rowH = 50, padX = 100, padTop = 10
  const H = padTop + models.length * rowH + 20

  const pct = (d: number[], q: number) => { const s = [...d].sort((a, b) => a - b); return s[Math.min(s.length - 1, Math.floor(s.length * q))] }
  const ridgeRows = models.map(([model, d]) => ({ model, runs: d.length, p50: pct(d, 0.5), p95: pct(d, 0.95), max: Math.max(...d) }))
  type RidgeRow = (typeof ridgeRows)[number]
  return (
    <ChartFrame
      label="Latency profile by model"
      summary={`Latency distribution for ${models.length} models, 0 to ${fmtDuration(globalMax)}. ${ridgeRows.map(r => `${r.model}: median ${fmtDuration(r.p50)}, P95 ${fmtDuration(r.p95)}`).join('; ')}.`}
      columns={[
        { key: 'model', header: 'Model', value: (r: RidgeRow) => r.model },
        { key: 'runs', header: 'Runs', numeric: true, value: (r: RidgeRow) => fmtCount(r.runs) },
        { key: 'p50', header: 'P50', numeric: true, value: (r: RidgeRow) => fmtDuration(r.p50) },
        { key: 'p95', header: 'P95', numeric: true, value: (r: RidgeRow) => fmtDuration(r.p95) },
        { key: 'max', header: 'Max', numeric: true, value: (r: RidgeRow) => fmtDuration(r.max) },
      ]}
      rows={ridgeRows}
    >
    <div className="space-y-2">
      <ScrollRegion label="Latency profile">
      <svg viewBox={`0 0 ${W} ${H}`} className="w-full min-w-[560px]" style={{ maxHeight: Math.max(200, H) }} aria-hidden>
        {models.map(([model, durations], mi) => {
          const density = buildDensity(durations)
          const baseY = padTop + mi * rowH + rowH
          const areaW = W - padX - 20
          const points = density.map((d, i) => {
            const x = padX + (i / bucketCount) * areaW
            const y = baseY - d * (rowH - 8)
            return `${x},${y}`
          })
          const pathD = `M${padX},${baseY} L${points.join(' L')} L${padX + areaW},${baseY} Z`
          return (
            <g key={model}>
              <line x1={padX} y1={baseY} x2={W - 20} y2={baseY} stroke={PALETTE.slate600} strokeWidth={0.5} strokeOpacity={0.2} />
              <path d={pathD} fill={modelColor(model)} fillOpacity={0.35} stroke={modelColor(model)} strokeWidth={1.5} />
              <text x={padX - 6} y={baseY - rowH / 3} textAnchor="end" fontSize={10} fill={PALETTE.slate400}>{model}</text>
            </g>
          )
        })}
        {Array.from({ length: 6 }, (_, i) => {
          const v = (i / 5) * globalMax
          const x = padX + (i / 5) * (W - padX - 20)
          return (
            <text key={i} x={x} y={H - 4} textAnchor="middle" fontSize={8} fill={PALETTE.slate500}>{fmtDuration(v)}</text>
          )
        })}
      </svg>
      </ScrollRegion>
      <div className="flex flex-wrap justify-center gap-1.5" aria-hidden>
        {models.map(([model]) => (
          <span key={model} className="inline-flex items-center gap-1 rounded-full bg-slate-100 px-2 py-0.5 text-[10px] font-semibold text-slate-600 dark:bg-slate-800 dark:text-slate-300">
            <span className="h-2 w-2 rounded-full" style={{ backgroundColor: modelColor(model) }} />
            {model}
          </span>
        ))}
      </div>
    </div>
    </ChartFrame>
  )
}

function EmptyState({ label }: { label: string }) {
  return (
    <div className="flex items-center justify-center py-16 text-sm text-slate-400 dark:text-slate-500">{label}</div>
  )
}

function SelectControl({
  label,
  value,
  options,
  onChange,
}: {
  label: string
  value: string
  options: { value: string; label: string }[]
  onChange: (value: string) => void
}) {
  return (
    <label className="flex min-w-[140px] flex-col gap-1 text-[10px] font-semibold uppercase tracking-wide text-slate-400">
      {label}
      <select
        value={value}
        onChange={event => onChange(event.target.value)}
        className="h-8 rounded-md border border-slate-200 bg-white px-2 text-xs font-medium normal-case tracking-normal text-slate-700 outline-none transition focus:border-blue-400 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-200"
      >
        {options.map(option => (
          <option key={option.value} value={option.value}>{option.label}</option>
        ))}
      </select>
    </label>
  )
}

function PeriodControl({ value, onChange }: { value: Preset; onChange: (value: Preset) => void }) {
  return (
    <div className="flex flex-wrap items-center gap-2">
      <span className="text-[10px] font-semibold uppercase tracking-wide text-slate-400">Window</span>
      <div className="flex flex-wrap overflow-hidden rounded-lg border border-slate-200 bg-white text-sm shadow-sm dark:border-slate-700 dark:bg-slate-900">
        {PRESETS.map(({ v, label }) => (
          <button
            key={v}
            onClick={() => onChange(v)}
            className={`px-2.5 py-1 text-xs transition-colors ${
              value === v
                ? 'bg-blue-600 font-medium text-white'
                : 'bg-white text-slate-600 hover:bg-slate-50 dark:bg-slate-800 dark:text-slate-400 dark:hover:bg-slate-700'
            }`}
          >
            {label}
          </button>
        ))}
      </div>
    </div>
  )
}

function CardShell({
  title,
  sub,
  icon: Icon,
  children,
  action,
  controls,
  expanded,
  onToggle,
  elevated,
}: {
  title: string
  sub?: string
  icon?: React.ElementType
  children: React.ReactNode
  action?: React.ReactNode
  controls?: React.ReactNode
  expanded: boolean
  onToggle: () => void
  elevated?: boolean
}) {
  return (
    <div className={`overflow-hidden rounded-xl border border-slate-200 bg-white dark:border-slate-700 dark:bg-slate-900 ${elevated ? 'flex max-h-[calc(100vh-2rem)] min-h-[520px] flex-col shadow-2xl' : ''}`}>
      <div className="flex items-start justify-between gap-3 border-b border-slate-100 px-5 py-3 dark:border-slate-800">
        <div className="flex min-w-0 items-center gap-2">
          {Icon && <Icon className="h-4 w-4 shrink-0 text-blue-500 dark:text-blue-400" />}
          <div className="min-w-0">
            <p className="truncate text-sm font-semibold text-slate-900 dark:text-white">{title}</p>
            {sub && <p className="mt-0.5 text-[10px] text-slate-400">{sub}</p>}
          </div>
        </div>
        <div className="flex shrink-0 items-center gap-2">
          {action}
          <button onClick={onToggle} className="rounded-md p-1 text-slate-400 transition hover:bg-slate-100 hover:text-slate-600 dark:hover:bg-slate-800 dark:hover:text-slate-300" title={expanded ? 'Collapse' : 'Expand'}>
            {expanded ? <Minimize2 className="h-3.5 w-3.5" /> : <Maximize2 className="h-3.5 w-3.5" />}
          </button>
        </div>
      </div>
      {controls && expanded && (
        <div className="border-b border-slate-100 bg-slate-50/80 px-5 py-3 dark:border-slate-800 dark:bg-slate-950/30">
          <div className="flex flex-wrap items-end gap-3">{controls}</div>
        </div>
      )}
      <div className={`px-5 py-4 ${elevated ? 'min-h-0 flex-1 overflow-auto' : ''}`}>{children}</div>
    </div>
  )
}

function Card({ title, sub, icon, children, action, controls }: {
  title: string; sub?: string; icon?: React.ElementType; children: React.ReactNode; action?: React.ReactNode; controls?: React.ReactNode
}) {
  const [expanded, setExpanded] = useState(false)

  useEffect(() => {
    if (!expanded) return
    function onKeyDown(event: KeyboardEvent) {
      if (event.key === 'Escape') setExpanded(false)
    }
    document.body.style.overflow = 'hidden'
    document.addEventListener('keydown', onKeyDown)
    return () => {
      document.body.style.overflow = ''
      document.removeEventListener('keydown', onKeyDown)
    }
  }, [expanded])

  const shell = (
    <CardShell
      title={title}
      sub={sub}
      icon={icon}
      action={action}
      controls={controls}
      expanded={expanded}
      onToggle={() => setExpanded(value => !value)}
    >
      {children}
    </CardShell>
  )

  return (
    <>
      {shell}
      {expanded && (
        <ModalFrame onClose={() => setExpanded(false)} className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/40 p-4 backdrop-blur-sm">
          <div className="w-[min(1180px,calc(100vw-2rem))]">
            <CardShell
              title={title}
              sub={sub}
              icon={icon}
              action={action}
              controls={controls}
              expanded
              elevated
              onToggle={() => setExpanded(false)}
            >
              {children}
            </CardShell>
          </div>
        </ModalFrame>
      )}
    </>
  )
}

export default function AnalyticsBreakdownClient({ embedded, initialPreset = '24h', apiKey: apiKeyOverride, scope = 'workspace', accessGroupId }: AnalyticsBreakdownClientProps = {}) {
  const { data: session } = useSession()
  const apiKey = apiKeyOverride ?? (session as { apiKey?: string })?.apiKey
  const loadIdRef = useRef(0)

  const [preset, setPreset] = useState<Preset>(initialPreset)
  const [loadingState, setLoadingState] = useState<Record<LoadingKey, boolean>>(LOADING_ON)
  const [modelFilter, setModelFilter] = useState('all')
  const [featureFilter, setFeatureFilter] = useState('all')
  const [statusFilter, setStatusFilter] = useState<RunStatusFilter>('all')
  const [modelMetric, setModelMetric] = useState<ModelMetric>('cost')
  const [featureMetric, setFeatureMetric] = useState<FeatureMetric>('cost')

  const [summary, setSummary] = useState<AnalyticsSummary | null>(null)
  const [spendTime, setSpendTime] = useState<SpendOverTime | null>(null)
  const [byModel, setByModel] = useState<SpendByModel | null>(null)
  const [byFeature, setByFeature] = useState<SpendByFeature | null>(null)
  const [recentRuns, setRecentRuns] = useState<RunListItem[]>([])
  const [sectionErrors, setSectionErrors] = useState<string[]>([])

  useEffect(() => {
    setPreset(initialPreset)
  }, [initialPreset])

  const load = useCallback(async () => {
    const loadId = loadIdRef.current + 1
    loadIdRef.current = loadId
    const isCurrentLoad = () => loadIdRef.current === loadId

    if (!apiKey) {
      setSummary(null)
      setSpendTime(null)
      setByModel(null)
      setByFeature(null)
      setRecentRuns([])
      setLoadingState(LOADING_OFF)
      return
    }
    setLoadingState(LOADING_ON)
    const win = { ...presetWindow(preset), scope, access_group_id: accessGroupId }
    const gran = presetGranularity(preset)

    async function loadSection<T>(
      key: LoadingKey,
      label: string,
      promise: Promise<T>,
      apply: (value: T) => void,
    ) {
      try {
        const value = await withTimeout(promise, label)
        if (isCurrentLoad()) apply(value)
        return null
      } catch (error) {
        console.error(`[AnalyticsBreakdownClient] ${label} failed`, error)
        return error
      } finally {
        if (isCurrentLoad()) {
          setLoadingState(current => ({ ...current, [key]: false }))
        }
      }
    }

    const results = await Promise.all([
      loadSection('summary', 'Analytics summary', getAnalyticsSummary(apiKey, win), setSummary),
      loadSection('spendTime', 'Spend over time', getSpendOverTime(apiKey, gran, win), setSpendTime),
      loadSection('byModel', 'Spend by model', getSpendByModel(apiKey, win), setByModel),
      loadSection('byFeature', 'Spend by feature', getSpendByFeature(apiKey, win), setByFeature),
      scope === 'workspace'
        ? loadSection('runs', 'Recent runs', getRuns(apiKey, { limit: 80, from: win.from, to: win.to, access_group_id: accessGroupId, include_total: false }), result => setRecentRuns(result.items))
        : Promise.resolve(null).then(() => { setRecentRuns([]); setLoadingState(c => ({ ...c, runs: false })); return null }),
    ])
    const labels = ['Summary', 'Spend over time', 'Spend by model', 'Spend by workflow', 'Recent runs']
    if (isCurrentLoad()) setSectionErrors(labels.filter((_, i) => results[i]))
    const failures = results.filter(Boolean)
    if (isCurrentLoad() && failures.length === results.length) {
      toast.error('Failed to load analytics')
    }
  }, [apiKey, preset, scope, accessGroupId])

  useEffect(() => { load() }, [load])

  const summaryLoading = loadingState.summary
  const spendTimeLoading = loadingState.spendTime
  const modelLoading = loadingState.byModel
  const featureLoading = loadingState.byFeature
  const runsLoading = loadingState.runs
  const loading = Object.values(loadingState).some(Boolean)

  const filteredRuns = recentRuns.filter(run => {
    if (modelFilter !== 'all' && run.primary_model !== modelFilter) return false
    if (featureFilter !== 'all' && (run.feature_tag ?? 'untagged') !== featureFilter) return false
    if (statusFilter !== 'all' && run.status !== statusFilter) return false
    return true
  })
  const modelOptions = useMemo(() => Array.from(new Set([
    ...(byModel?.items.map(item => item.model) ?? []),
    ...(recentRuns.map(run => run.primary_model).filter(Boolean) as string[]),
  ])).sort(), [byModel, recentRuns])
  const featureOptions = useMemo(() => Array.from(new Set([
    ...(byFeature?.items.map(item => item.feature_tag ?? 'untagged') ?? []),
    ...recentRuns.map(run => run.feature_tag ?? 'untagged'),
  ])).sort(), [byFeature, recentRuns])
  const filteredByModel = byModel
    ? {
        ...byModel,
        items: byModel.items.filter(item => modelFilter === 'all' || item.model === modelFilter),
      }
    : null
  const filteredByFeature = byFeature
    ? {
        ...byFeature,
        items: byFeature.items.filter(item => featureFilter === 'all' || (item.feature_tag ?? 'untagged') === featureFilter),
      }
    : null
  const periodControl = <PeriodControl value={preset} onChange={setPreset} />
  const modelControl = (
    <SelectControl
      label="Model"
      value={modelFilter}
      onChange={setModelFilter}
      options={[{ value: 'all', label: 'All models' }, ...modelOptions.map(model => ({ value: model, label: model }))]}
    />
  )
  const featureControl = (
    <SelectControl
      label="Feature"
      value={featureFilter}
      onChange={setFeatureFilter}
      options={[{ value: 'all', label: 'All features' }, ...featureOptions.map(feature => ({ value: feature, label: feature }))]}
    />
  )
  const statusControl = (
    <SelectControl
      label="Status"
      value={statusFilter}
      onChange={value => setStatusFilter(value as RunStatusFilter)}
      options={[
        { value: 'all', label: 'All statuses' },
        { value: 'succeeded', label: 'Succeeded' },
        { value: 'failed', label: 'Failed' },
        { value: 'running', label: 'Running' },
        { value: 'cancelled', label: 'Cancelled' },
      ]}
    />
  )
  const modelMetricControl = (
    <SelectControl
      label="Metric"
      value={modelMetric}
      onChange={value => setModelMetric(value as ModelMetric)}
      options={[
        { value: 'cost', label: 'Cost' },
        { value: 'tokens', label: 'Tokens' },
        { value: 'calls', label: 'Calls' },
      ]}
    />
  )
  const featureMetricControl = (
    <SelectControl
      label="Metric"
      value={featureMetric}
      onChange={value => setFeatureMetric(value as FeatureMetric)}
      options={[
        { value: 'cost', label: 'Cost' },
        { value: 'runs', label: 'Runs' },
        { value: 'calls', label: 'Calls' },
      ]}
    />
  )

  async function handleExport(format: 'csv' | 'json') {
    if (!apiKey) return
    const win = presetWindow(preset)
    const qs = new URLSearchParams({ format, from: win.from, to: win.to })
    const base = API_URL
    const url = `${base}/analytics/export?${qs}`
    try {
      const r = await fetch(url, { headers: { Authorization: `Bearer ${apiKey}` } })
      if (!r.ok) throw new Error()
      const blob = await r.blob()
      const a = document.createElement('a')
      a.href = URL.createObjectURL(blob)
      a.download = `analytics-${preset}.${format}`
      a.click()
      toast.success(`Exported as ${format.toUpperCase()}`)
    } catch {
      toast.error('Export failed')
    }
  }

  return (
    <div className={embedded ? 'space-y-3' : 'max-w-7xl space-y-4'}>
      {sectionErrors.length > 0 && (
        <SectionError
          message={`Some charts failed to load: ${sectionErrors.join(', ')}. The rest are current.`}
          onRetry={load}
        />
      )}
      {!embedded && (
        <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
          <div>
            <div className="mb-1 flex items-center gap-2">
              <BarChart2 className="h-5 w-5 text-violet-600 dark:text-violet-400" />
              <h1 className="text-2xl font-bold tracking-tight text-slate-950 dark:text-white">Analytics Breakdown</h1>
            </div>
            <p className="text-sm text-slate-500 dark:text-slate-400">
              Cost, usage, and attribution charts — workspace-scoped.
            </p>
          </div>
          <div className="flex shrink-0 items-center gap-2">
            <button
              onClick={load}
              className="flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-sm text-slate-600 transition-colors hover:bg-slate-50 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-300 dark:hover:bg-slate-700"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${loading ? 'animate-spin' : ''}`} /> Refresh
            </button>
            <div className="group relative">
              <button className="flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-sm text-slate-600 transition-colors hover:bg-slate-50 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-300 dark:hover:bg-slate-700">
                <Download className="h-3.5 w-3.5" /> Export
              </button>
              <div className="absolute right-0 top-full z-10 mt-1 hidden min-w-[100px] flex-col overflow-hidden rounded-lg border border-slate-200 bg-white text-sm shadow-lg group-hover:flex dark:border-slate-700 dark:bg-slate-800">
                <button onClick={() => handleExport('csv')} className="px-4 py-2 text-left hover:bg-slate-50 dark:hover:bg-slate-700">CSV</button>
                <button onClick={() => handleExport('json')} className="px-4 py-2 text-left hover:bg-slate-50 dark:hover:bg-slate-700">JSON</button>
              </div>
            </div>
          </div>
        </div>
      )}

      {/* Period selector */}
      <div className="flex flex-wrap items-center gap-2">
        {embedded && (
          <button
            type="button"
            aria-label="Refresh"
            onClick={load}
            className="mr-1 flex items-center gap-1 rounded-md border border-slate-200 bg-white px-2 py-1 text-[11px] text-slate-500 transition hover:bg-slate-50 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-400"
          >
            <RefreshCw aria-hidden="true" className={`h-3 w-3 ${loading ? 'animate-spin' : ''}`} />
          </button>
        )}
        <SlidersHorizontal className="h-3.5 w-3.5 text-slate-400" />
        <span className="mr-1 text-xs font-medium uppercase tracking-wide text-slate-400">Period</span>
        <div className="flex flex-wrap overflow-hidden rounded-lg border border-slate-200 bg-white text-sm shadow-sm dark:border-slate-700 dark:bg-slate-900">
          {PRESETS.map(({ v, label }) => (
            <button
              key={v}
              onClick={() => setPreset(v)}
              className={`px-2.5 py-1 text-xs transition-colors ${
                preset === v
                  ? 'bg-blue-600 font-medium text-white'
                  : 'bg-white text-slate-600 hover:bg-slate-50 dark:bg-slate-800 dark:text-slate-400 dark:hover:bg-slate-700'
              }`}
            >
              {label}
            </button>
          ))}
        </div>
      </div>

      {/* KPI strip */}
      {summaryLoading && !summary ? (
        <div className="grid grid-cols-2 gap-2 lg:grid-cols-3 xl:grid-cols-6">
          {[0, 1, 2, 3, 4, 5].map(i => <Skeleton key={i} className="h-20 rounded-xl" />)}
        </div>
      ) : summary ? (
        <KpiStrip summary={summary} />
      ) : (
        <EmptyState label={apiKey ? 'Analytics summary unavailable' : 'Waiting for an API key'} />
      )}

      {/* Live Activity Bar */}
      <Card title="Live Model Activity" sub="Recent runs colored by model — bar height = token count" icon={Activity} controls={<>{periodControl}{modelControl}{featureControl}{statusControl}</>} action={
        <Link href="/runs" className="rounded-full border border-blue-200 bg-blue-50 px-3 py-1 text-[10px] font-semibold text-blue-700 transition hover:bg-blue-100 dark:border-blue-800 dark:bg-blue-950/50 dark:text-blue-300">
          All runs
        </Link>
      }>
        {filteredRuns.length > 0 ? <LiveActivityBar runs={filteredRuns} /> : runsLoading ? <Skeleton className="h-44 w-full rounded-lg" /> : <EmptyState label="No recent runs" />}
      </Card>

      {/* Spend over time + Token breakdown */}
      <div className="grid grid-cols-1 gap-3 xl:grid-cols-2">
        <Card title="Spend Over Time" sub={presetSubtitle(preset, presetGranularity(preset))} icon={TrendingUp} controls={periodControl} action={<ArrowUpRight className="h-4 w-4 text-slate-300 dark:text-slate-600" />}>
          {spendTime ? <SpendChart data={spendTime} /> : spendTimeLoading ? <Skeleton className="h-[260px] w-full rounded-lg" /> : <EmptyState label="Spend data unavailable" />}
        </Card>
        <Card title="Token Volume" sub="Input vs Output tokens stacked over time" icon={Zap} controls={periodControl}>
          {spendTime ? <TokenChart data={spendTime} /> : spendTimeLoading ? <Skeleton className="h-[200px] w-full rounded-lg" /> : <EmptyState label="Token data unavailable" />}
        </Card>
      </div>

      {/* Model spend + cost ranking */}
      <div className="grid grid-cols-1 gap-3 xl:grid-cols-2">
        <Card title="Spend by Model" sub="Cost distribution across all models" icon={PieIcon} controls={<>{periodControl}{modelControl}</>}>
          {filteredByModel ? <ModelChart data={filteredByModel} /> : modelLoading ? <Skeleton className="h-[220px] w-full rounded-lg" /> : <EmptyState label="Model data unavailable" />}
        </Card>
        <Card title="Model Cost Ranking" sub="Which models cost the most" icon={BarChart2} controls={<>{periodControl}{modelControl}{modelMetricControl}</>}>
          {filteredByModel ? <ModelCostBars data={filteredByModel} metric={modelMetric} /> : modelLoading ? <Skeleton className="h-[200px] w-full rounded-lg" /> : <EmptyState label="Model data unavailable" />}
        </Card>
      </div>

      {/* Run health + response times */}
      <div className="grid grid-cols-1 gap-3 xl:grid-cols-2">
        <Card title="Run Health" sub="Success vs failure across all runs" icon={Activity} controls={<>{periodControl}{modelControl}{featureControl}</>}>
          {filteredRuns.length > 0 ? <StatusDonut runs={filteredRuns} /> : runsLoading ? <Skeleton className="h-[200px] w-full rounded-lg" /> : <EmptyState label="No runs" />}
        </Card>
        <Card title="Response Times" sub="How fast are your LLM calls completing" icon={Clock} controls={<>{periodControl}{modelControl}{featureControl}{statusControl}</>}>
          {filteredRuns.length > 0 ? <LatencyDistribution runs={filteredRuns} /> : runsLoading ? <Skeleton className="h-[160px] w-full rounded-lg" /> : <EmptyState label="No data" />}
        </Card>
      </div>

      {/* Feature tags */}
      <Card title="Spend by Feature Tag" sub="Top features by cost" icon={Layers} controls={<>{periodControl}{featureControl}{featureMetricControl}</>}>
        {filteredByFeature ? <FeatureChart data={filteredByFeature} metric={featureMetric} /> : featureLoading ? <Skeleton className="h-[200px] w-full rounded-lg" /> : <EmptyState label="Feature data unavailable" />}
      </Card>

      {/* Usage patterns + model fingerprint */}
      <div className="grid grid-cols-1 gap-3 xl:grid-cols-2">
        <Card title="Usage Patterns" sub="When are your agents most active — by hour and day" icon={Grid3x3} controls={<>{periodControl}{modelControl}{featureControl}{statusControl}</>}>
          {filteredRuns.length > 0 ? <ActivityHeatmap runs={filteredRuns} /> : runsLoading ? <Skeleton className="h-[200px] w-full rounded-lg" /> : <EmptyState label="No activity data" />}
        </Card>
        <Card title="Model Fingerprint" sub="How each model compares across cost, speed, tokens, and volume" icon={Target} controls={<>{periodControl}{modelControl}{featureControl}{statusControl}</>}>
          {filteredByModel && filteredRuns.length > 0 ? <ModelRadar data={filteredByModel} runs={filteredRuns} /> : (modelLoading || runsLoading) ? <Skeleton className="h-[280px] w-full rounded-lg" /> : <EmptyState label="No model data" />}
        </Card>
      </div>

      {/* Cost attribution flow */}
      <Card title="Cost Attribution Flow" sub="How model spend flows into feature tags — trace where money goes" icon={Workflow} controls={<>{periodControl}{modelControl}{featureControl}{statusControl}</>}>
        {filteredByModel && filteredByFeature && filteredRuns.length > 0 ? (
          <SankeyChart modelData={filteredByModel} featureData={filteredByFeature} runs={filteredRuns} />
        ) : (modelLoading || featureLoading || runsLoading) ? <Skeleton className="h-[320px] w-full rounded-lg" /> : <EmptyState label="Need model + feature data" />}
      </Card>

      {/* Model comparison + latency profile */}
      <div className="grid grid-cols-1 gap-3 xl:grid-cols-2">
        <Card title="Model Comparison" sub="Side-by-side view of cost, tokens, calls, and latency per model" icon={GitBranch} controls={<>{periodControl}{modelControl}{featureControl}{statusControl}</>}>
          {filteredByModel && filteredRuns.length > 0 ? <ParallelCoordinates data={filteredByModel} runs={filteredRuns} /> : (modelLoading || runsLoading) ? <Skeleton className="h-[260px] w-full rounded-lg" /> : <EmptyState label="No model data" />}
        </Card>
        <Card title="Latency Profile" sub="Response time distribution for each model — where do they cluster" icon={Radio} controls={<>{periodControl}{modelControl}{featureControl}{statusControl}</>}>
          {filteredRuns.length > 0 ? <RidgePlot runs={filteredRuns} /> : runsLoading ? <Skeleton className="h-[260px] w-full rounded-lg" /> : <EmptyState label="No runs" />}
        </Card>
      </div>

      {/* Full model breakdown table (non-embedded only) */}
      {!embedded && byModel && byModel.items.length > 0 && (
        <Card title="Model Breakdown" sub="Full cost, token, and call detail per model" icon={Layers}>
          <div role="region" aria-label="Model breakdown (scrollable)" tabIndex={0} className="overflow-x-auto rounded focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-500">
            <table className="w-full text-sm">
              <thead className="border-b border-slate-200 bg-slate-50 dark:border-slate-700 dark:bg-slate-800">
                <tr>
                  <th className="px-4 py-2.5 text-left text-xs font-semibold uppercase tracking-wide text-slate-500">Provider</th>
                  <th className="px-4 py-2.5 text-left text-xs font-semibold uppercase tracking-wide text-slate-500">Model</th>
                  <th className="px-4 py-2.5 text-right text-xs font-semibold uppercase tracking-wide text-slate-500">Cost</th>
                  <th className="px-4 py-2.5 text-right text-xs font-semibold uppercase tracking-wide text-slate-500">Input Tokens</th>
                  <th className="px-4 py-2.5 text-right text-xs font-semibold uppercase tracking-wide text-slate-500">Output Tokens</th>
                  <th className="px-4 py-2.5 text-right text-xs font-semibold uppercase tracking-wide text-slate-500">Calls</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 dark:divide-slate-700/50">
                {byModel.items.map((m, i) => (
                  <tr key={i} className="transition-colors hover:bg-slate-50 dark:hover:bg-slate-800/40">
                    <td className="px-4 py-2.5 text-slate-500 dark:text-slate-400">{m.provider}</td>
                    <td className="px-4 py-2.5 font-mono text-sm font-medium dark:text-slate-200">
                      <span className="mr-1.5 inline-block h-2 w-2 rounded-full" style={{ backgroundColor: modelColor(m.model) }} />
                      {m.model}
                    </td>
                    <td className="px-4 py-2.5 text-right font-mono font-semibold text-violet-700 dark:text-violet-400">{fmt$(m.cost_usd)}</td>
                    <td className="px-4 py-2.5 text-right text-slate-500">{m.input_tokens.toLocaleString()}</td>
                    <td className="px-4 py-2.5 text-right text-slate-500">{m.output_tokens.toLocaleString()}</td>
                    <td className="px-4 py-2.5 text-right text-slate-500">{m.call_count}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Card>
      )}
    </div>
  )
}
