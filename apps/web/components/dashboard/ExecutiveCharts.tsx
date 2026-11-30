'use client'

import {
  Area,
  AreaChart,
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts'
import { PALETTE } from '@/lib/tokens'
import { ChartFrame, shortLabel, useCompactChart } from '@/components/ui/chart-frame'
import { describeMultiSeries, describeParts } from '@/lib/chart-summary'

export interface ExecutiveTrendPoint {
  period: string
  projected: number
  actual: number
  optimized: number
}

export interface ExecutiveWaterfallPoint {
  name: string
  value: number
  kind: 'start' | 'saving' | 'end'
}

export interface ExecutiveSavingsPoint {
  name: string
  value: number
  color: string
}

function money(value: number) {
  if (!Number.isFinite(value)) return '$0'
  if (Math.abs(value) >= 1) return `$${value.toFixed(2)}`
  if (Math.abs(value) >= 0.001) return `$${value.toFixed(4)}`
  return `$${value.toFixed(6)}`
}

export function ExecutiveTrendChart({ data }: { data: ExecutiveTrendPoint[] }) {
  const compact = useCompactChart()
  if (data.length === 0) {
    return <div className="flex h-64 items-center justify-center text-sm text-muted-foreground">No trend data for this period</div>
  }

  const series = [
    { name: 'Projected', value: (r: ExecutiveTrendPoint) => r.projected },
    { name: 'Actual', value: (r: ExecutiveTrendPoint) => r.actual },
    { name: 'Optimized', value: (r: ExecutiveTrendPoint) => r.optimized },
  ]
  return (
    <ChartFrame
      label="Projected, actual and optimized spend"
      summary={describeMultiSeries('Spend trend', data, (r) => r.period, series, money)}
      columns={[
        { key: 'period', header: 'Period', value: (r: ExecutiveTrendPoint) => r.period },
        { key: 'projected', header: 'Projected', numeric: true, value: (r: ExecutiveTrendPoint) => money(r.projected) },
        { key: 'actual', header: 'Actual', numeric: true, value: (r: ExecutiveTrendPoint) => money(r.actual) },
        { key: 'optimized', header: 'Optimized', numeric: true, value: (r: ExecutiveTrendPoint) => money(r.optimized) },
      ]}
      rows={data}
    >
    <ResponsiveContainer width="100%" height={280}>
      <AreaChart data={data} margin={{ top: 12, right: 18, left: 0, bottom: 0 }}>
        <defs>
          <linearGradient id="executiveActual" x1="0" y1="0" x2="0" y2="1">
            <stop offset="5%" stopColor={PALETTE.blue600} stopOpacity={0.22} />
            <stop offset="95%" stopColor={PALETTE.blue600} stopOpacity={0} />
          </linearGradient>
          <linearGradient id="executiveOptimized" x1="0" y1="0" x2="0" y2="1">
            <stop offset="5%" stopColor={PALETTE.emerald600} stopOpacity={0.18} />
            <stop offset="95%" stopColor={PALETTE.emerald600} stopOpacity={0} />
          </linearGradient>
        </defs>
        <CartesianGrid stroke="rgba(15,23,42,0.06)" vertical={false} />
        <XAxis dataKey="period" tick={{ fontSize: 11, fill: PALETTE.slate500 }} tickLine={false} axisLine={false} minTickGap={compact ? 28 : 12} interval="preserveStartEnd" />
        <YAxis tick={{ fontSize: 11, fill: PALETTE.slate500 }} tickLine={false} axisLine={false} tickFormatter={money} width={compact ? 56 : 70} />
        <Tooltip
          formatter={(value: unknown, name: unknown) => [money(Number(value)), String(name ?? '')]}
          contentStyle={{ borderRadius: 12, border: `1px solid ${PALETTE.mist200}`, boxShadow: '0 10px 30px rgba(15,23,42,0.12)' }}
        />
        <Area type="monotone" dataKey="projected" stroke={PALETTE.slate400} strokeDasharray="5 5" strokeWidth={2} fill="transparent" name="Projected" />
        <Area type="monotone" dataKey="actual" stroke={PALETTE.blue600} strokeWidth={2.5} fill="url(#executiveActual)" name="Actual" />
        <Area type="monotone" dataKey="optimized" stroke={PALETTE.emerald600} strokeWidth={2.5} fill="url(#executiveOptimized)" name="Optimized" />
      </AreaChart>
    </ResponsiveContainer>
    </ChartFrame>
  )
}

export function ExecutiveWaterfallChart({ data }: { data: ExecutiveWaterfallPoint[] }) {
  const compact = useCompactChart()
  if (data.length === 0) {
    return <div className="flex h-64 items-center justify-center text-sm text-muted-foreground">No savings waterfall yet</div>
  }

  const kindLabel = { start: 'Starting spend', saving: 'Saving', end: 'Ending spend' } as const
  return (
    <ChartFrame
      label="Savings waterfall"
      summary={`Savings waterfall: ${data.map((p) => `${p.name} ${money(p.value)}`).join(', ')}.`}
      columns={[
        { key: 'name', header: 'Step', value: (r: ExecutiveWaterfallPoint) => r.name },
        { key: 'kind', header: 'Kind', value: (r: ExecutiveWaterfallPoint) => kindLabel[r.kind] },
        { key: 'value', header: 'Amount', numeric: true, value: (r: ExecutiveWaterfallPoint) => money(r.value) },
      ]}
      rows={data}
    >
    <ResponsiveContainer width="100%" height={260}>
      <BarChart data={data} margin={{ top: 14, right: 14, left: 0, bottom: 0 }}>
        <CartesianGrid stroke="rgba(15,23,42,0.06)" vertical={false} />
        <XAxis dataKey="name" tick={{ fontSize: 11, fill: PALETTE.slate500 }} tickLine={false} axisLine={false} interval={0} angle={compact ? -25 : 0} textAnchor={compact ? 'end' : 'middle'} height={compact ? 52 : 30} tickFormatter={(v: string) => (compact ? shortLabel(v, 12) : v)} />
        <YAxis tick={{ fontSize: 11, fill: PALETTE.slate500 }} tickLine={false} axisLine={false} tickFormatter={money} width={70} />
        <Tooltip
          formatter={(value: unknown) => money(Number(value))}
          contentStyle={{ borderRadius: 12, border: `1px solid ${PALETTE.mist200}`, boxShadow: '0 10px 30px rgba(15,23,42,0.12)' }}
        />
        <Bar dataKey="value" radius={[8, 8, 0, 0]}>
          {data.map((point) => (
            <Cell
              key={point.name}
              fill={point.kind === 'saving' ? PALETTE.emerald500 : point.kind === 'end' ? PALETTE.blue600 : PALETTE.slate500}
            />
          ))}
        </Bar>
      </BarChart>
    </ResponsiveContainer>
    </ChartFrame>
  )
}

export function ExecutiveSavingsBars({ data }: { data: ExecutiveSavingsPoint[] }) {
  const total = data.reduce((sum, point) => sum + point.value, 0)
  if (total <= 0) {
    return <div className="flex h-64 items-center justify-center text-sm text-muted-foreground">No savings attribution captured yet</div>
  }

  return (
    <div className="space-y-4" role="list" aria-label={describeParts('Savings by source', data)}>
      {data.map((point) => {
        const width = Math.max((point.value / total) * 100, 3)
        return (
          <div key={point.name} role="listitem">
            <div className="mb-1 flex items-center justify-between text-xs">
              <span className="font-medium text-slate-700">{point.name}</span>
              <span className="font-mono font-semibold text-slate-900">{money(point.value)}</span>
            </div>
            <div className="h-3 overflow-hidden rounded-full bg-slate-100" aria-hidden>
              <div className="h-full rounded-full" style={{ width: `${width}%`, backgroundColor: point.color }} />
            </div>
          </div>
        )
      })}
    </div>
  )
}
