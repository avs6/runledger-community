'use client'

import { usePreferenceSettings } from '@/components/command/preferences-store'
import { formatAge, formatTimestamp } from '@/lib/utils'

/**
 * A timestamp shown the way the user chose (relative "5m ago" or absolute), with the
 * other form in the tooltip. Toggle it from the user menu, the ⌘K palette or `t`.
 */
export function Time({ iso, className }: { iso: string | null | undefined; className?: string }) {
  const { time_format } = usePreferenceSettings()
  if (!iso) return <span className={className}>—</span>
  const relative = formatAge(iso)
  const absolute = formatTimestamp(iso)
  return (
    <time dateTime={iso} title={time_format === 'relative' ? absolute : relative} className={className}>
      {time_format === 'relative' ? relative : absolute}
    </time>
  )
}
