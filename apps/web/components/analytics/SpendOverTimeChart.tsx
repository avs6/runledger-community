'use client'

import { useEffect, useState } from 'react'
import { useTheme } from 'next-themes'
import type { SpendOverTime } from '@/types/api'
import type { ValueType } from 'recharts/types/component/DefaultTooltipContent'
import {
  CartesianGrid,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts'
import { PALETTE } from '@/lib/tokens'
import { ChartFrame, useCompactChart } from '@/components/ui/chart-frame'
import { describeSeries, fmtUsd } from '@/lib/chart-summary'

interface Props {
  data: SpendOverTime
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

function fmtPeriod(period: string, granularity: string): string {
  const d = new Date(period)
  if (granularity === 'hourly') {
    return d.toLocaleString([], { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' })
  }
  return d.toLocaleDateString([], { month: 'short', day: 'numeric' })
}

export default function SpendOverTimeChart({ data }: Props) {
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

  if (data.points.length === 0) {
    return (
      <div className="flex h-48 items-center justify-center text-sm text-muted-foreground">
        No data for this period
      </div>
    )
  }

  const chartData = data.points.map((p) => ({
    period: fmtPeriod(p.period, data.granularity),
    cost: parseFloat(p.cost_usd),
  }))

  type Row = (typeof chartData)[number]
  return (
    <ChartFrame
      label="Spend over time"
      summary={describeSeries('Spend', chartData.map((d) => ({ x: d.period, y: d.cost })))}
      columns={[
        { key: 'period', header: 'Period', value: (r: Row) => r.period },
        { key: 'cost', header: 'Cost', numeric: true, value: (r: Row) => fmtUsd(r.cost) },
      ]}
      rows={chartData}
    >
    <ResponsiveContainer width="100%" height={240}>
      <LineChart data={chartData} margin={{ top: 4, right: 16, left: 0, bottom: 0 }}>
        <CartesianGrid strokeDasharray="3 3" stroke={gridColor} />
        <XAxis
          dataKey="period"
          tick={{ fontSize: 11, fill: tickColor }}
          tickLine={false}
          axisLine={false}
          minTickGap={compact ? 28 : 12}
          interval="preserveStartEnd"
        />
        <YAxis
          tick={{ fontSize: 11, fill: tickColor }}
          tickLine={false}
          axisLine={false}
          tickFormatter={(v: number) => `$${v.toFixed(3)}`}
          width={compact ? 48 : 60}
        />
        <Tooltip
          formatter={(value) => {
            const numeric = valueToNumber(value) ?? 0
            return [`$${numeric.toFixed(6)}`, 'Cost']
          }}
          labelStyle={{ fontSize: 12, color: isDark ? PALETTE.gray100 : PALETTE.gray900 }}
          contentStyle={tooltipStyle}
        />
        <Line
          type="monotone"
          dataKey="cost"
          stroke={PALETTE.indigo500}
          strokeWidth={2}
          dot={false}
          activeDot={{ r: 4 }}
        />
      </LineChart>
    </ResponsiveContainer>
    </ChartFrame>
  )
}
