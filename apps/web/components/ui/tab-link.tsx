'use client'

import Link from 'next/link'
import type { ReactNode } from 'react'
import { tabProps } from './tablist'

/**
 * A tab that navigates (URL-synced tab bars rendered by server components, e.g. Model Usage).
 * Server components can't pass the keyboard handler from `tabProps` to <Link>, so this small
 * client wrapper does it.
 */
export function TabLink({ prefix, tabKey, selected, href, className, children }: {
  prefix: string
  tabKey: string
  selected: boolean
  href: string
  className?: string
  children: ReactNode
}) {
  return (
    <Link href={href} {...tabProps(prefix, tabKey, selected)} className={className}>
      {children}
    </Link>
  )
}
