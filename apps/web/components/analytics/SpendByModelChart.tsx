'use client'

import { useEffect, useState } from 'react'
import { useTheme } from 'next-themes'
import type { ModelSpend } from '@/types/api'
import type { ValueType } from 'recharts/types/component/DefaultTooltipContent'
import {
  Bar,
  BarChart,
  CartesianGrid,
  Legend,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts'
import { PALETTE } from '@/lib/tokens'
import { ChartFrame, shortLabel, useCompactChart } from '@/components/ui/chart-frame'
import { describeParts, fmtUsd } from '@/lib/chart-summary'

interface Props {
  items: ModelSpend[]
}

function valueToNumber(value: ValueType | undefined): number | null {
  if (typeof value === 'number') return value
  if (typeof value === 'string') {
    const parsed = Number(value)
    return Number.isFinite(parsed) ? parsed : null
  }
  if (Array.isArray(value) && value.length > 0) {
    return valueToNumber(value[0])
  }
  return null
}

export default function SpendByModelChart({ items }: Props) {
  const { resolvedTheme } = useTheme()
  const [mounted, setMounted] = useState(false)
  const compact = useCompactChart()
  useEffect(() => { setMounted(true) }, [])

  const isDark = mounted && resolvedTheme === 'dark'
  const gridColor = isDark ? PALETTE.gray700 : PALETTE.gray200
  const tickColor = isDark ? PALETTE.gray400 : PALETTE.gray500
  const tooltipStyle = {
    backgroundColor: isDark ? PALETTE.gray800 : PALETTE.white,
    border: `1px solid ${isDark ? PALETTE.gray700 : PALETTE.gray200}`,
    color: isDark ? PALETTE.gray100 : PALETTE.gray900,
    fontSize: 12,
  }

  if (items.length === 0) {
    return (
      <div className="flex h-48 items-center justify-center text-sm text-muted-foreground">
        No data for this period
      </div>
    )
  }

  const chartData = items.slice(0, 10).map((m) => ({
    model: m.model,
    input: parseFloat(m.cost_usd) * (m.input_tokens / (m.input_tokens + m.output_tokens || 1)),
    output: parseFloat(m.cost_usd) * (m.output_tokens / (m.input_tokens + m.output_tokens || 1)),
  }))

  type Row = (typeof chartData)[number]
  return (
    <ChartFrame
      label="Spend by model"
      summary={describeParts('Spend by model (top 10)', chartData.map((d) => ({ name: d.model, value: d.input + d.output })))}
      columns={[
        { key: 'model', header: 'Model', value: (r: Row) => r.model },
        { key: 'input', header: 'Input cost', numeric: true, value: (r: Row) => fmtUsd(r.input) },
        { key: 'output', header: 'Output cost', numeric: true, value: (r: Row) => fmtUsd(r.output) },
        { key: 'total', header: 'Total', numeric: true, value: (r: Row) => fmtUsd(r.input + r.output) },
      ]}
      rows={chartData}
    >
    <ResponsiveContainer width="100%" height={240}>
      <BarChart
        layout="vertical"
        data={chartData}
        margin={{ top: 4, right: 16, left: 8, bottom: 0 }}
      >
        <CartesianGrid strokeDasharray="3 3" stroke={gridColor} horizontal={false} />
        <XAxis
          type="number"
          tick={{ fontSize: 11, fill: tickColor }}
          tickLine={false}
          axisLine={false}
          tickFormatter={(v: number) => `$${v.toFixed(3)}`}
          minTickGap={compact ? 24 : 8}
        />
        <YAxis
          type="category"
          dataKey="model"
          tick={{ fontSize: 11, fill: tickColor }}
          tickLine={false}
          axisLine={false}
          width={compact ? 84 : 120}
          tickFormatter={(v: string) => shortLabel(v, compact ? 11 : 18)}
        />
        <Tooltip
          formatter={(value) => {
            const numeric = valueToNumber(value) ?? 0
            return [`$${numeric.toFixed(6)}`, 'Cost']
          }}
          contentStyle={tooltipStyle}
        />
        <Legend wrapperStyle={{ fontSize: 11, color: tickColor }} />
        <Bar dataKey="input" name="Input" stackId="a" fill={PALETTE.indigo500} />
        <Bar dataKey="output" name="Output" stackId="a" fill={PALETTE.indigo300} />
      </BarChart>
    </ResponsiveContainer>
    </ChartFrame>
  )
}
