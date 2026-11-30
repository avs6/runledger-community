'use client'

import { Suspense, useCallback, useEffect, useRef, useState } from 'react'
import { usePathname, useRouter, useSearchParams } from 'next/navigation'
import { useSession } from 'next-auth/react'
import { Bookmark, Check, Pin, PinOff, Trash2 } from 'lucide-react'
import { toast } from 'sonner'
import { withUndo } from '@/components/ui/undo-toast'
import { deleteSavedView, listSavedViews, saveView } from '@/lib/api/preferences'
import type { SavedView, SavedViewPage } from '@/types/api'
import { useFormErrors } from '@/lib/form-errors'
import { FieldError } from '@/components/ui/field-error'

/** Query keys that are paging state, not part of a saved view. */
const TRANSIENT_KEYS = new Set(['cursor', 'page', 'offset'])

export function viewQuery(params: URLSearchParams): string {
  const out = new URLSearchParams()
  params.forEach((value, key) => {
    if (!TRANSIENT_KEYS.has(key) && value) out.set(key, value)
  })
  out.sort()
  return out.toString()
}

/**
 * Per-user saved views and pinned filters for an Observe list page: a name plus the
 * page's filter query string, stored by the preferences API (`/preferences`,
 * kind `saved_view` / `pinned_filter`, scope = page). Pinned filters show as chips next
 * to the menu for one-click filtering. Deleting a view offers Undo (it is saved again).
 */
function SavedViewsMenuInner({ page }: { page: SavedViewPage }) {
  const { data: session } = useSession()
  const apiKey = (session as { apiKey?: string } | null)?.apiKey
  const router = useRouter()
  const pathname = usePathname()
  const params = useSearchParams()
  const [open, setOpen] = useState(false)
  const [views, setViews] = useState<SavedView[]>([])
  const [pins, setPins] = useState<SavedView[]>([])
  const [error, setError] = useState<string | null>(null)
  const [name, setName] = useState('')
  const viewErrors = useFormErrors({ name: 'saved-view-name' })
  const ref = useRef<HTMLDivElement>(null)

  const current = viewQuery(new URLSearchParams(params.toString()))

  const load = useCallback(async () => {
    if (!apiKey) return
    try {
      const [v, p] = await Promise.all([
        listSavedViews(apiKey, page),
        listSavedViews(apiKey, page, 'pinned_filter'),
      ])
      setViews(v)
      setPins(p)
      setError(null)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not load saved views')
    }
  }, [apiKey, page])

  useEffect(() => { void load() }, [load])
  useEffect(() => { if (open) void load() }, [open, load])

  useEffect(() => {
    const close = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false)
    }
    document.addEventListener('mousedown', close)
    return () => document.removeEventListener('mousedown', close)
  }, [])

  async function onSave() {
    if (!apiKey || !name.trim()) return
    try {
      await saveView(apiKey, { page, name: name.trim(), query: current })
      toast.success(`Saved view "${name.trim()}"`)
      setName('')
      await load()
    } catch (err) {
      viewErrors.fail(err, 'Could not save view')
    }
  }

  async function onDelete(view: SavedView) {
    if (!apiKey) return
    const pin = pins.find(p => p.name === view.name)
    await withUndo({
      run: async () => {
        await deleteSavedView(apiKey, view.id)
        if (pin) await deleteSavedView(apiKey, pin.id)
      },
      undo: async () => {
        await saveView(apiKey, { page, name: view.name, query: view.query })
        if (pin) await saveView(apiKey, { page, name: pin.name, query: pin.query }, 'pinned_filter')
      },
      message: `Deleted saved view "${view.name}"`,
      undoneMessage: `Restored "${view.name}"`,
      onChange: () => void load(),
    })
  }

  async function onTogglePin(view: SavedView) {
    if (!apiKey) return
    const pin = pins.find(p => p.name === view.name)
    try {
      if (pin) await deleteSavedView(apiKey, pin.id)
      else await saveView(apiKey, { page, name: view.name, query: view.query }, 'pinned_filter')
      await load()
    } catch (err) {
      toast.error(err instanceof Error ? err.message : 'Could not update the pin')
    }
  }

  const apply = (query: string) => router.push(query ? `${pathname}?${query}` : pathname)

  return (
    <div ref={ref} className="relative flex items-center gap-1.5">
      {pins.length > 0 && (
        <div role="group" aria-label="Pinned filters" className="hidden max-w-md flex-wrap gap-1 md:flex">
          {pins.map(pin => (
            <button
              key={pin.id}
              type="button"
              aria-pressed={pin.query === current}
              onClick={() => apply(pin.query === current ? '' : pin.query)}
              className={`h-7 max-w-[10rem] truncate rounded-full border px-2.5 text-xs font-medium ${pin.query === current ? 'border-primary bg-primary text-primary-foreground' : 'border-input bg-background hover:bg-accent'}`}
            >
              {pin.name}
            </button>
          ))}
        </div>
      )}
      <button
        type="button"
        onClick={() => setOpen(o => !o)}
        aria-expanded={open}
        aria-haspopup="menu"
        className="flex h-8 items-center gap-1.5 rounded-lg border border-input bg-background px-3 text-sm font-medium shadow-sm hover:bg-accent"
      >
        <Bookmark className="h-3.5 w-3.5" aria-hidden /> Views
      </button>
      {open && (
        <div role="menu" className="absolute right-0 top-full z-30 mt-1 w-72 rounded-xl border border-border bg-popover p-2 shadow-lg">
          {error && <p role="alert" className="px-2 py-1 text-xs text-status-error">{error}</p>}
          {views.length === 0 && !error ? (
            <p className="px-2 py-1.5 text-xs text-muted-foreground">No saved views yet. Set filters, then save them here.</p>
          ) : (
            <ul className="max-h-60 overflow-y-auto">
              {views.map(view => (
                <li key={view.id} className="flex items-center gap-1">
                  <button
                    type="button"
                    role="menuitem"
                    className="flex flex-1 items-center gap-2 truncate rounded-md px-2 py-1.5 text-left text-sm hover:bg-accent"
                    onClick={() => { setOpen(false); apply(view.query) }}
                  >
                    {view.query === current ? <Check className="h-3.5 w-3.5 text-status-success" aria-label="Active" /> : <span className="w-3.5" />}
                    <span className="truncate">{view.name}</span>
                  </button>
                  <button
                    type="button"
                    aria-label={pins.some(p => p.name === view.name) ? `Unpin ${view.name}` : `Pin ${view.name} as a filter chip`}
                    aria-pressed={pins.some(p => p.name === view.name)}
                    onClick={() => void onTogglePin(view)}
                    className="rounded-md p-1 text-muted-foreground hover:bg-accent hover:text-foreground"
                  >
                    {pins.some(p => p.name === view.name) ? <PinOff className="h-3.5 w-3.5" /> : <Pin className="h-3.5 w-3.5" />}
                  </button>
                  <button
                    type="button"
                    aria-label={`Delete saved view ${view.name}`}
                    onClick={() => void onDelete(view)}
                    className="rounded-md p-1 text-muted-foreground hover:bg-accent hover:text-status-error"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                </li>
              ))}
            </ul>
          )}
          <form
            className="mt-2 flex items-end gap-1 border-t border-border pt-2"
            onSubmit={e => { e.preventDefault(); void onSave() }}
          >
            <div className="grid min-w-0 gap-1 flex-1">
              <label htmlFor="saved-view-name" className="text-[11px] font-medium text-slate-600 dark:text-slate-300">Saved view name</label>
              <input id="saved-view-name" autoComplete="off" {...viewErrors.field('name')}
                value={name}
                onChange={e => setName(e.target.value)}
                placeholder="Name the current filters"
                maxLength={120}
                className="h-8 flex-1 rounded-md border border-input bg-background px-2 text-sm"
              />
              <FieldError form={viewErrors} name="name" />
            </div>
            <button type="submit" disabled={!name.trim()} className="h-8 rounded-md bg-primary px-3 text-xs font-semibold text-primary-foreground disabled:opacity-50">
              Save
            </button>
          </form>
        </div>
      )}
    </div>
  )
}

export default function SavedViewsMenu({ page }: { page: SavedViewPage }) {
  return (
    <Suspense fallback={null}>
      <SavedViewsMenuInner page={page} />
    </Suspense>
  )
}
