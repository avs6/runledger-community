'use client'

import { useEffect, useState } from 'react'
import { useTheme } from 'next-themes'
import type { FeatureSpend } from '@/types/api'
import { Cell, Legend, Pie, PieChart, ResponsiveContainer, Tooltip } from 'recharts'
import type { ValueType } from 'recharts/types/component/DefaultTooltipContent'
import { PALETTE, seriesColor } from '@/lib/tokens'
import { ChartFrame } from '@/components/ui/chart-frame'
import { describeParts, fmtUsd } from '@/lib/chart-summary'

interface Props {
  items: FeatureSpend[]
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

export default function SpendByFeatureChart({ items }: Props) {
  const { resolvedTheme } = useTheme()
  const [mounted, setMounted] = useState(false)
  useEffect(() => { setMounted(true) }, [])

  const isDark = mounted && resolvedTheme === 'dark'
  const tooltipStyle = {
    backgroundColor: isDark ? PALETTE.gray800 : PALETTE.white,
    border: `1px solid ${isDark ? PALETTE.gray700 : PALETTE.gray200}`,
    color: isDark ? PALETTE.gray100 : PALETTE.gray900,
    fontSize: 12,
  }
  const legendColor = isDark ? PALETTE.gray400 : PALETTE.gray500

  if (items.length === 0) {
    return (
      <div className="flex h-48 items-center justify-center text-sm text-muted-foreground">
        No data for this period
      </div>
    )
  }

  const chartData = items.map((f) => ({
    name: f.feature_tag ?? '(untagged)',
    value: parseFloat(f.cost_usd),
  }))

  const total = chartData.reduce((s, d) => s + d.value, 0)
  type Row = (typeof chartData)[number]
  return (
    <ChartFrame
      label="Spend by feature"
      summary={describeParts('Spend by feature tag', chartData)}
      columns={[
        { key: 'name', header: 'Feature tag', value: (r: Row) => r.name },
        { key: 'value', header: 'Cost', numeric: true, value: (r: Row) => fmtUsd(r.value) },
        { key: 'share', header: 'Share', numeric: true, value: (r: Row) => (total > 0 ? `${((r.value / total) * 100).toFixed(1)}%` : '—') },
      ]}
      rows={chartData}
    >
    <ResponsiveContainer width="100%" height={240}>
      <PieChart accessibilityLayer={false}>
        <Pie
          data={chartData}
          cx="50%"
          cy="50%"
          innerRadius={60}
          outerRadius={90}
          dataKey="value"
          paddingAngle={2}
        >
          {chartData.map((_, i) => (
            <Cell key={i} fill={seriesColor(i)} />
          ))}
        </Pie>
        <Tooltip
          formatter={(value) => {
            const numeric = valueToNumber(value) ?? 0
            return [`$${numeric.toFixed(6)}`, 'Cost']
          }}
          contentStyle={tooltipStyle}
        />
        <Legend wrapperStyle={{ fontSize: 11, color: legendColor }} />
      </PieChart>
    </ResponsiveContainer>
    </ChartFrame>
  )
}
