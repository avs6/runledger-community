'use client'

import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useRouter } from 'next/navigation'
import { useTheme } from 'next-themes'
import * as DialogPrimitive from '@radix-ui/react-dialog'
import { ArrowRight, Clock, Command, KeyRound, Keyboard, Loader2, Play, Route, Search, Settings2, Workflow } from 'lucide-react'
import { toast } from 'sonner'
import { BFF_SESSION_KEY } from '@/lib/api/client'
import { globalSearch, listPreferences, clearPreferences, type Preference, type SearchHit } from '@/lib/api/preferences'
import { cn } from '@/lib/utils'
import { NAV_TARGETS } from './actions'
import { setPreferenceSettings, usePreferenceSettings } from './preferences-store'
import { trackTitled } from './recent'
import { Kbd } from './ShortcutsHelp'

interface Item {
  id: string
  group: string
  label: string
  hint?: string | null
  icon: React.ComponentType<{ className?: string }>
  run: () => void
}

const TYPE_ICON: Record<string, React.ComponentType<{ className?: string }>> = {
  run: Play,
  workflow: Workflow,
  api_key: KeyRound,
  route: Route,
  page: ArrowRight,
}
const TYPE_LABEL: Record<string, string> = { run: 'Runs', workflow: 'Workflows', api_key: 'API keys', route: 'Gateway routes' }

function matches(text: string, q: string) {
  return text.toLowerCase().includes(q.toLowerCase())
}

/** ⌘K: global search (GET /search) plus navigation and display actions. */
export function CommandPalette({
  open,
  onOpenChange,
  onShowShortcuts,
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
  onShowShortcuts: () => void
}) {
  const router = useRouter()
  const { resolvedTheme, setTheme } = useTheme()
  const settings = usePreferenceSettings()
  const [query, setQuery] = useState('')
  const [hits, setHits] = useState<SearchHit[]>([])
  const [searching, setSearching] = useState(false)
  const [searchError, setSearchError] = useState<string | null>(null)
  const [skipped, setSkipped] = useState<string[]>([])
  const [recent, setRecent] = useState<Preference[]>([])
  const [active, setActive] = useState(0)
  const listRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    if (!open) return
    setQuery('')
    setHits([])
    setActive(0)
    listPreferences(BFF_SESSION_KEY, { kind: 'recent_item', limit: 8 }).then(setRecent).catch(() => setRecent([]))
  }, [open])

  useEffect(() => {
    const q = query.trim()
    if (!open || !q) { setHits([]); setSearchError(null); setSearching(false); return }
    const ctrl = new AbortController()
    setSearching(true)
    const t = window.setTimeout(() => {
      globalSearch(BFF_SESSION_KEY, q, { limit: 20, signal: ctrl.signal })
        .then((r) => { setHits(r.items); setSkipped(r.skipped_types); setSearchError(null) })
        .catch((err: unknown) => {
          if ((err as Error).name !== 'AbortError') setSearchError(err instanceof Error ? err.message : 'Search failed')
        })
        .finally(() => { if (!ctrl.signal.aborted) setSearching(false) })
    }, 180)
    return () => { ctrl.abort(); window.clearTimeout(t) }
  }, [query, open])

  const go = useCallback((href: string) => { onOpenChange(false); router.push(href) }, [onOpenChange, router])

  const items = useMemo<Item[]>(() => {
    const q = query.trim()
    const out: Item[] = []
    if (!q) {
      for (const r of recent) {
        const href = typeof r.value.href === 'string' ? r.value.href : null
        if (!href) continue
        out.push({ id: `recent-${r.id}`, group: 'Recent', label: String(r.value.label ?? r.name), hint: r.scope === 'page' ? 'Page' : r.scope.replace('_', ' '), icon: TYPE_ICON[r.scope] ?? Clock, run: () => go(href) })
      }
    }
    for (const h of hits) {
      out.push({
        id: `hit-${h.type}-${h.id}`,
        group: TYPE_LABEL[h.type] ?? h.type,
        label: h.title,
        hint: h.subtitle,
        icon: TYPE_ICON[h.type] ?? Search,
        run: () => { trackTitled({ type: h.type, id: h.id, label: h.title, href: h.href }); go(h.href) },
      })
    }
    for (const t of NAV_TARGETS) {
      if (q && !matches(`${t.label} ${t.keywords ?? ''}`, q)) continue
      out.push({ id: `nav-${t.href}`, group: 'Go to', label: t.label, hint: t.key ? `g ${t.key}` : null, icon: ArrowRight, run: () => go(t.href) })
    }
    const actions: Item[] = [
      {
        id: 'act-time', group: 'Actions', icon: Clock, hint: 't',
        label: settings.time_format === 'relative' ? 'Show absolute times' : 'Show relative times',
        run: () => { onOpenChange(false); void setPreferenceSettings({ time_format: settings.time_format === 'relative' ? 'absolute' : 'relative' }).catch(() => toast.error('Could not save the setting')) },
      },
      {
        id: 'act-density', group: 'Actions', icon: Settings2, hint: 'Shift D',
        label: settings.density === 'compact' ? 'Comfortable density' : 'Compact density',
        run: () => { onOpenChange(false); void setPreferenceSettings({ density: settings.density === 'compact' ? 'comfortable' : 'compact' }).catch(() => toast.error('Could not save the setting')) },
      },
      { id: 'act-theme', group: 'Actions', icon: Settings2, label: resolvedTheme === 'dark' ? 'Light theme' : 'Dark theme', run: () => { onOpenChange(false); setTheme(resolvedTheme === 'dark' ? 'light' : 'dark') } },
      { id: 'act-keys', group: 'Actions', icon: Keyboard, hint: '?', label: 'Keyboard shortcuts', run: () => { onOpenChange(false); onShowShortcuts() } },
      { id: 'act-new-wf', group: 'Actions', icon: Workflow, label: 'New workflow (guided setup)', run: () => go('/workflows/new') },
      {
        id: 'act-clear-recent', group: 'Actions', icon: Clock, label: 'Clear recent items',
        run: () => { void clearPreferences(BFF_SESSION_KEY, 'recent_item').then(() => { setRecent([]); toast.success('Recent items cleared') }).catch(() => toast.error('Could not clear recent items')) },
      },
    ]
    out.push(...actions.filter((a) => !q || matches(a.label, q)))
    return out
  }, [query, recent, hits, settings, resolvedTheme, setTheme, go, onOpenChange, onShowShortcuts])

  useEffect(() => { setActive(0) }, [query, hits.length])
  useEffect(() => {
    listRef.current?.querySelector<HTMLElement>(`[data-index="${active}"]`)?.scrollIntoView({ block: 'nearest' })
  }, [active])

  function onKeyDown(e: React.KeyboardEvent) {
    if (e.key === 'ArrowDown') { e.preventDefault(); setActive((i) => Math.min(i + 1, items.length - 1)) }
    else if (e.key === 'ArrowUp') { e.preventDefault(); setActive((i) => Math.max(i - 1, 0)) }
    else if (e.key === 'Enter') { e.preventDefault(); items[active]?.run() }
  }

  const groups: { group: string; entries: { item: Item; index: number }[] }[] = []
  items.forEach((item, index) => {
    const last = groups[groups.length - 1]
    if (last && last.group === item.group) last.entries.push({ item, index })
    else groups.push({ group: item.group, entries: [{ item, index }] })
  })
  return (
    <DialogPrimitive.Root open={open} onOpenChange={onOpenChange}>
      <DialogPrimitive.Portal>
        <DialogPrimitive.Overlay className="fixed inset-0 z-[100] bg-black/40" />
        <DialogPrimitive.Content
          onKeyDown={onKeyDown}
          className="fixed left-1/2 top-[12vh] z-[100] w-[calc(100%-2rem)] max-w-xl -translate-x-1/2 overflow-hidden rounded-xl border border-slate-200 bg-white shadow-2xl focus:outline-none dark:border-slate-700 dark:bg-slate-900"
        >
          <DialogPrimitive.Title className="sr-only">Command palette</DialogPrimitive.Title>
          <DialogPrimitive.Description className="sr-only">Search runs, workflows, API keys and routes, or run an action.</DialogPrimitive.Description>
          <div className="flex items-center gap-2 border-b border-slate-200 px-3 dark:border-slate-700">
            {searching ? <Loader2 className="h-4 w-4 animate-spin text-slate-400" aria-hidden /> : <Search className="h-4 w-4 text-slate-500 dark:text-slate-400" aria-hidden />}
            <input
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Search runs, workflows, keys, routes… or type a command"
              aria-label="Search or run a command"
              role="combobox"
              aria-expanded="true"
              aria-controls="command-palette-list"
              aria-activedescendant={items[active] ? `cmd-${items[active].id}` : undefined}
              maxLength={200}
              className="h-12 flex-1 bg-transparent text-sm text-slate-900 outline-none placeholder:text-slate-500 dark:text-white dark:placeholder:text-slate-400"
            />
            <Kbd>Esc</Kbd>
          </div>
          {searchError && <p role="alert" className="px-4 pt-2 text-xs text-status-error">{searchError}</p>}
          {/* Options are reached with the arrow keys (aria-activedescendant on the input), not Tab. */}
          <div id="command-palette-list" ref={listRef} role="listbox" aria-label="Results" className="max-h-[55vh] overflow-y-auto p-2">
            {groups.map(({ group, entries }) => {
              const headerId = `cmd-group-${group.replace(/\W+/g, '-').toLowerCase()}`
              return (
                <div key={group} role="group" aria-labelledby={headerId}>
                  <p id={headerId} role="presentation" className="px-2 pb-1 pt-2 text-[10px] font-semibold uppercase tracking-wider text-slate-500 dark:text-slate-400">{group}</p>
                  {entries.map(({ item, index }) => {
                    const Icon = item.icon
                    return (
                      <div
                        key={item.id}
                        id={`cmd-${item.id}`}
                        role="option"
                        tabIndex={-1}
                        aria-selected={index === active}
                        data-index={index}
                        onMouseMove={() => setActive(index)}
                        onClick={() => item.run()}
                        onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); item.run() } }}
                        className={cn('flex w-full cursor-pointer items-center gap-2.5 rounded-lg px-2 py-2 text-left text-sm', index === active ? 'bg-blue-50 text-blue-900 dark:bg-slate-800 dark:text-white' : 'text-slate-700 dark:text-slate-200')}
                      >
                        <Icon className="h-4 w-4 shrink-0 text-slate-500 dark:text-slate-400" />
                        <span className="flex-1 truncate">{item.label}</span>
                        {item.hint && <span className="shrink-0 truncate text-[11px] text-slate-500 dark:text-slate-400">{item.hint}</span>}
                      </div>
                    )
                  })}
                </div>
              )
            })}
          </div>
          {items.length === 0 && !searching && (
            <p role="status" className="px-4 pb-6 pt-2 text-center text-sm text-slate-500 dark:text-slate-400">No matches for “{query.trim()}”.</p>
          )}
          {skipped.includes('api_key') && query.trim() && (
            <p className="px-4 pb-2 text-[11px] text-slate-500 dark:text-slate-400">API keys are searched for workspace admins only.</p>
          )}
          <div className="flex items-center gap-3 border-t border-slate-200 px-3 py-2 text-[11px] text-slate-500 dark:border-slate-700 dark:text-slate-400">
            <span className="flex items-center gap-1"><Kbd>↑</Kbd><Kbd>↓</Kbd> move</span>
            <span className="flex items-center gap-1"><Kbd>↵</Kbd> open</span>
            <span className="ml-auto flex items-center gap-1"><Command className="h-3 w-3" aria-hidden /> K anywhere</span>
          </div>
        </DialogPrimitive.Content>
      </DialogPrimitive.Portal>
    </DialogPrimitive.Root>
  )
}
