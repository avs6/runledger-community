'use client'

import { useEffect, useRef, useState } from 'react'
import { useTheme } from 'next-themes'
import type { ModelSpend } from '@/types/api'
import {
  PieChart, Pie, Cell, Tooltip, ResponsiveContainer, Legend,
} from 'recharts'
import ChartTooltip from './ChartTooltip'
import ChartExportButton from './ChartExportButton'
import { PALETTE, seriesColor } from '@/lib/tokens'
import { ChartFrame } from '@/components/ui/chart-frame'
import { describeParts, fmtUsd } from '@/lib/chart-summary'

interface Props {
  items: ModelSpend[]
  showExport?: boolean
}

export default function ModelDonutChart({ items, showExport = true }: Props) {
  const { resolvedTheme } = useTheme()
  const [mounted, setMounted] = useState(false)
  const chartWrapRef = useRef<HTMLDivElement>(null)
  useEffect(() => { setMounted(true) }, [])
  const isDark = mounted && resolvedTheme === 'dark'

  if (items.length === 0) {
    return (
      <div className="flex h-52 items-center justify-center text-sm text-muted-foreground">
        No model data
      </div>
    )
  }

  const total = items.reduce((s, m) => s + parseFloat(m.cost_usd), 0)
  const data = items.slice(0, 8).map((m, i) => ({
    name: m.model,
    value: parseFloat(m.cost_usd),
    pct: total > 0 ? (parseFloat(m.cost_usd) / total * 100).toFixed(1) : '0',
    color: seriesColor(i),
  }))

  type Row = (typeof data)[number]
  return (
    <ChartFrame
      label="Spend by model"
      summary={describeParts('Spend by model', items.map((m) => ({ name: m.model, value: parseFloat(m.cost_usd) })))}
      columns={[
        { key: 'name', header: 'Model', value: (r: Row) => r.name },
        { key: 'value', header: 'Spend', numeric: true, value: (r: Row) => fmtUsd(r.value) },
        { key: 'pct', header: 'Share', numeric: true, value: (r: Row) => `${r.pct}%` },
      ]}
      rows={data}
      actions={showExport ? (
        <ChartExportButton
          chartRef={chartWrapRef}
          filename="spend-by-model"
          data={items.map(m => ({ model: m.model, provider: m.provider, cost_usd: m.cost_usd, calls: m.call_count }))}
        />
      ) : undefined}
    >
    <div ref={chartWrapRef} className="relative">
      <ResponsiveContainer width="100%" height={220}>
        <PieChart accessibilityLayer={false}>
          <Pie
            data={data}
            cx="50%"
            cy="45%"
            innerRadius="52%"
            outerRadius="78%"
            paddingAngle={2}
            dataKey="value"
          >
            {data.map((d, i) => (
              <Cell key={i} fill={d.color} stroke="transparent" className="cursor-pointer transition-opacity hover:opacity-80" />
            ))}
          </Pie>
          <Tooltip
            content={
              <ChartTooltip
                formatRows={(payload: ReadonlyArray<{ payload?: Record<string, unknown> }>) =>
                  payload.map((p: { payload?: Record<string, unknown> }) => {
                    const entry = p.payload as typeof data[number]
                    return {
                      label: entry.name,
                      value: `$${entry.value.toFixed(6)} (${entry.pct}%)`,
                      color: entry.color,
                    }
                  })
                }
              />
            }
          />
          <Legend
            iconType="circle"
            iconSize={8}
            formatter={(value: unknown, entry: unknown) => {
              const label = String(value)
              const pct = (entry as { payload?: { pct?: string } })?.payload?.pct
              return (
                <span style={{ fontSize: 11, color: isDark ? PALETTE.slate400 : PALETTE.slate500 }}>
                  {label.length > 16 ? label.slice(0, 14) + '…' : label}
                  {pct && <span style={{ marginLeft: 4, opacity: 0.7 }}>{pct}%</span>}
                </span>
              )
            }}
          />
        </PieChart>
      </ResponsiveContainer>
    </div>
    </ChartFrame>
  )
}
