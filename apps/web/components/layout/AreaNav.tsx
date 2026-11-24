'use client'

import { useEffect } from 'react'
import Link from 'next/link'
import { usePathname, useSearchParams } from 'next/navigation'
import { ChevronRight } from 'lucide-react'
import { useRole } from '@/components/rbac/useRole'
import { breadcrumbsFor, findNavItem, visibleItems } from '@/lib/nav'

/**
 * Breadcrumbs (Area › Page › tab or entity) and the current area's pages as tabs, above every
 * dashboard page. Both come from lib/nav.ts, the same list the sidebar uses.
 */
export default function AreaNav() {
  const pathname = usePathname()
  const searchParams = useSearchParams()
  const roles = useRole()
  const hit = findNavItem(pathname)
  const crumbs = hit ? breadcrumbsFor(pathname, searchParams.get('tab')) : []
  const titleParts = [...crumbs].reverse().map((c) => c.label).filter((l, i, all) => i === 0 || l !== all[i - 1])
  const title = titleParts.length ? `${titleParts.join(' · ')} · RunLedger` : null

  // Each page gets a descriptive document title (WCAG 2.4.2), e.g. "Routes · Gateway · RunLedger".
  useEffect(() => {
    if (title) document.title = title
  }, [title])

  if (!hit) return null
  const tabs = visibleItems(hit.area, roles)

  return (
    <div className="mb-4 space-y-2" data-testid="area-nav">
      <nav aria-label="Breadcrumb">
        <ol className="flex flex-wrap items-center gap-1 text-[11px] text-slate-500 dark:text-slate-400">
          {crumbs.map((c, i) => (
            <li key={`${c.label}-${i}`} className="flex items-center gap-1">
              {i > 0 && <ChevronRight className="h-3 w-3" aria-hidden="true" />}
              {c.href ? (
                <Link href={c.href} className="hover:text-slate-800 hover:underline dark:hover:text-slate-200">{c.label}</Link>
              ) : (
                <span aria-current="page" className="font-medium text-slate-700 dark:text-slate-200">{c.label}</span>
              )}
            </li>
          ))}
        </ol>
      </nav>
      {tabs.length > 1 && (
        <nav aria-label={`${hit.area.label} pages`} className="-mx-1 overflow-x-auto">
          <ul className="flex min-w-max items-center gap-1 border-b border-slate-200 px-1 dark:border-slate-700">
            {tabs.map((item) => {
              const active = item.href === hit.item.href
              return (
                <li key={item.href}>
                  <Link
                    href={item.href}
                    aria-current={active ? 'page' : undefined}
                    className={`-mb-px inline-flex items-center border-b-2 px-3 py-1.5 text-xs font-semibold transition-colors ${
                      active
                        ? 'border-blue-600 text-blue-700 dark:border-blue-400 dark:text-blue-300'
                        : 'border-transparent text-slate-500 hover:border-slate-300 hover:text-slate-800 dark:text-slate-400 dark:hover:text-slate-200'
                    }`}
                  >
                    {item.label}
                  </Link>
                </li>
              )
            })}
          </ul>
        </nav>
      )}
    </div>
  )
}
