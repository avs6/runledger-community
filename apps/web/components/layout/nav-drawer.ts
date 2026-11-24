'use client'

import { useSyncExternalStore } from 'react'

/**
 * Open/closed state of the sidebar drawer on small screens (below `lg`), shared by the
 * TopBar menu button and the Sidebar. On large screens the sidebar is always shown and this
 * state is ignored.
 */
let open = false
const listeners = new Set<() => void>()

function emit() {
  listeners.forEach((l) => l())
}

export function setNavDrawerOpen(next: boolean) {
  if (open === next) return
  open = next
  emit()
}

export function useNavDrawerOpen(): boolean {
  return useSyncExternalStore(
    (l) => { listeners.add(l); return () => { listeners.delete(l) } },
    () => open,
    () => false,
  )
}

/** id of the sidebar element, for the menu button's aria-controls. */
export const NAV_DRAWER_ID = 'app-sidebar'
