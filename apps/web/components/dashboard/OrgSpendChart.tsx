'use client'

import { useEffect, useState } from 'react'
import { useTheme } from 'next-themes'
import type { OrgDashboardWorkspace } from '@/types/api'
import {
  BarChart, Bar, XAxis, YAxis, CartesianGrid,
  Tooltip, ResponsiveContainer, Cell,
} from 'recharts'
import { PALETTE, seriesColor } from '@/lib/tokens'
import { ChartFrame, shortLabel, useCompactChart } from '@/components/ui/chart-frame'
import { describeParts, fmtUsd } from '@/lib/chart-summary'

interface Props { workspaces: OrgDashboardWorkspace[] }

export default function OrgSpendChart({ workspaces }: Props) {
  const { resolvedTheme } = useTheme()
  const [mounted, setMounted] = useState(false)
  const compact = useCompactChart()
  useEffect(() => { setMounted(true) }, [])
  const isDark = mounted && resolvedTheme === 'dark'

  const data = workspaces
    .slice(0, 10)
    .map(ws => ({ name: ws.name, cost: parseFloat(ws.cost_usd) || 0 }))
    .filter(d => d.cost > 0)

  if (data.length === 0) {
    return (
      <div className="flex h-52 items-center justify-center text-sm text-muted-foreground">
        No spend data yet
      </div>
    )
  }

  const tickColor = isDark ? PALETTE.gray500 : PALETTE.gray400
  const gridColor = isDark ? 'rgba(255,255,255,0.04)' : 'rgba(0,0,0,0.04)'

  type Row = (typeof data)[number]
  return (
    <ChartFrame
      label="Spend by workspace"
      summary={describeParts('Spend by workspace (top 10)', data.map((d) => ({ name: d.name, value: d.cost })))}
      columns={[
        { key: 'name', header: 'Workspace', value: (r: Row) => r.name },
        { key: 'cost', header: 'Spend', numeric: true, value: (r: Row) => fmtUsd(r.cost) },
      ]}
      rows={data}
    >
    <ResponsiveContainer width="100%" height={220}>
      <BarChart
        layout="vertical"
        data={data}
        margin={{ top: 0, right: 16, left: 0, bottom: 0 }}
      >
        <CartesianGrid strokeDasharray="0" stroke={gridColor} horizontal={false} />
        <XAxis
          type="number"
          tick={{ fontSize: 10, fill: tickColor }}
          tickLine={false}
          axisLine={false}
          tickFormatter={(v: number) => v >= 0.01 ? `$${v.toFixed(2)}` : `$${v.toFixed(4)}`}
        />
        <YAxis
          type="category"
          dataKey="name"
          tick={{ fontSize: 11, fill: tickColor }}
          tickLine={false}
          axisLine={false}
          width={compact ? 80 : 96}
          tickFormatter={(v: string) => shortLabel(v, compact ? 10 : 14)}
        />
        <Tooltip
          formatter={(v: unknown) => [`$${((v as number) ?? 0).toFixed(6)}`, 'Spend']}
          contentStyle={{
            backgroundColor: isDark ? PALETTE.slate900 : PALETTE.white,
            border: `1px solid ${isDark ? PALETTE.slate800 : PALETTE.slate200}`,
            borderRadius: 10,
            fontSize: 12,
          }}
        />
        <Bar dataKey="cost" radius={[0, 4, 4, 0]} maxBarSize={18}>
          {data.map((_, i) => (
            <Cell key={i} fill={seriesColor(i)} />
          ))}
        </Bar>
      </BarChart>
    </ResponsiveContainer>
    </ChartFrame>
  )
}
