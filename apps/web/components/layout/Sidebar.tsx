'use client'

import { useEffect, useState } from 'react'
import Link from 'next/link'
import { usePathname } from 'next/navigation'
import { ChevronDown } from 'lucide-react'
import RunLedgerLogo from '@/components/brand/RunLedgerLogo'
import { useRole } from '@/components/rbac/useRole'
import { NAV_AREAS, findNavItem, visibleItems, type AreaId, type NavItem } from '@/lib/nav'

const STORAGE_KEY = 'runledger.sidebar.areas'

/**
 * Six areas (Workflows · Runs · Gateway · Governance · FinOps · Admin) from lib/nav.ts. The area
 * holding the current page is always open; the others open and close on click and the choice is
 * remembered. Collapsed areas keep their links in the DOM (hidden) so the smoke test sees them.
 */
export default function Sidebar() {
  const pathname = usePathname()
  const roles = useRole()
  const current = findNavItem(pathname)
  const [open, setOpen] = useState<Partial<Record<AreaId, boolean>>>({})

  useEffect(() => {
    try {
      const saved = window.localStorage.getItem(STORAGE_KEY)
      if (saved) setOpen(JSON.parse(saved) as Partial<Record<AreaId, boolean>>)
    } catch {
      /* storage unavailable: start collapsed */
    }
  }, [])

  // Arriving in an area opens it, even if it was collapsed earlier.
  const currentArea = current?.area.id
  useEffect(() => {
    if (currentArea) setOpen((prev) => (prev[currentArea] === false ? { ...prev, [currentArea]: true } : prev))
  }, [currentArea])

  function isOpen(id: AreaId, state = open) {
    return state[id] ?? id === currentArea
  }

  function toggle(id: AreaId) {
    setOpen((prev) => {
      const next = { ...prev, [id]: !isOpen(id, prev) }
      try { window.localStorage.setItem(STORAGE_KEY, JSON.stringify(next)) } catch { /* ignore */ }
      return next
    })
  }

  function NavLink({ item }: { item: NavItem }) {
    const active = current?.item.href === item.href
    const Icon = item.icon
    return (
      <Link
        href={item.href}
        aria-current={active ? 'page' : undefined}
        className={`group relative flex items-center gap-2.5 rounded-xl px-2.5 py-1.5 text-[13px] font-medium tracking-[-0.01em] transition-all duration-150 ${
          active
            ? 'bg-blue-100 text-slate-950 shadow-sm ring-1 ring-blue-200 dark:bg-blue-500/15 dark:text-blue-100 dark:ring-blue-500/30 dark:shadow-none'
            : 'text-slate-600 hover:bg-blue-50 hover:text-slate-950 dark:text-slate-400 dark:hover:bg-slate-800/50 dark:hover:text-slate-100'
        }`}
      >
        {active && <span className="absolute left-0 top-1/2 h-4 w-0.5 -translate-y-1/2 rounded-full bg-blue-500" />}
        <Icon className={`h-4 w-4 shrink-0 ${active ? 'text-blue-700 dark:text-blue-400' : 'text-slate-500 group-hover:text-slate-700 dark:text-slate-500 dark:group-hover:text-slate-300'}`} />
        <span className="truncate">{item.label}</span>
      </Link>
    )
  }

  return (
    <aside className="flex h-full w-60 min-h-0 flex-col overflow-hidden border-r border-slate-200 bg-[#eef3f8]/95 px-3 py-4 backdrop-blur-xl dark:border-[#252830] dark:bg-[#151821]">
      <div className="mb-4 shrink-0 px-2">
        <RunLedgerLogo markSize={30} />
      </div>

      <div className="min-h-0 flex-1 overflow-y-auto pr-1">
        <nav aria-label="Main" className="flex flex-col gap-1">
          {NAV_AREAS.map((area) => {
            const items = visibleItems(area, roles)
            if (items.length === 0) return null
            const expanded = isOpen(area.id)
            const AreaIcon = area.icon
            const here = current?.area.id === area.id
            const panelId = `nav-area-${area.id}`
            return (
              <div key={area.id}>
                <button
                  type="button"
                  onClick={() => toggle(area.id)}
                  aria-expanded={expanded}
                  aria-controls={panelId}
                  className={`flex w-full items-center gap-2.5 rounded-xl px-2.5 py-2 text-[13px] font-semibold transition-colors ${
                    here
                      ? 'text-slate-950 dark:text-slate-50'
                      : 'text-slate-700 hover:bg-blue-50 hover:text-slate-950 dark:text-slate-300 dark:hover:bg-slate-800/60 dark:hover:text-slate-100'
                  }`}
                >
                  <AreaIcon className={`h-4 w-4 shrink-0 ${here ? 'text-blue-700 dark:text-blue-400' : 'text-slate-500'}`} />
                  <span>{area.label}</span>
                  <ChevronDown className={`ml-auto h-3 w-3 text-slate-400 transition-transform ${expanded ? '' : '-rotate-90'}`} aria-hidden="true" />
                </button>
                <div
                  id={panelId}
                  hidden={!expanded}
                  className={`ml-3 mt-0.5 flex-col gap-0.5 border-l border-slate-200 pl-1.5 dark:border-slate-700 ${expanded ? 'flex' : 'hidden'}`}
                >
                  {items.map((item) => (
                    <NavLink key={item.href} item={item} />
                  ))}
                </div>
              </div>
            )
          })}
        </nav>
      </div>
    </aside>
  )
}
