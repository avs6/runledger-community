'use client'

import { useEffect, useRef } from 'react'
import { NAV_TARGETS } from './actions'

/** True when the key press belongs to a text field, so single-key shortcuts stay out of the way. */
export function isTypingTarget(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false
  if (target.isContentEditable) return true
  const tag = target.tagName
  return tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT'
}

export interface ShortcutHandlers {
  openPalette: () => void
  openHelp: () => void
  navigate: (href: string) => void
  toggleTime: () => void
  toggleDensity: () => void
}

const CHORD_MS = 1200

/** The global keyboard layer: ⌘K, `/`, `?`, `g <key>` navigation, `t` and `Shift+D`. */
export function useShortcuts(handlers: ShortcutHandlers) {
  const ref = useRef(handlers)
  ref.current = handlers

  useEffect(() => {
    let chordAt = 0
    function onKey(e: KeyboardEvent) {
      const h = ref.current
      if ((e.metaKey || e.ctrlKey) && !e.altKey && e.key.toLowerCase() === 'k') {
        e.preventDefault()
        h.openPalette()
        return
      }
      if (e.metaKey || e.ctrlKey || e.altKey || e.defaultPrevented || isTypingTarget(e.target)) return
      // Leave keys alone while a dialog (palette, cheat sheet, confirm) is open.
      if (document.querySelector('[role="dialog"][data-state="open"], [role="alertdialog"][data-state="open"]')) return

      if (chordAt && Date.now() - chordAt < CHORD_MS) {
        chordAt = 0
        const target = NAV_TARGETS.find((t) => t.key === e.key.toLowerCase())
        if (target) {
          e.preventDefault()
          h.navigate(target.href)
        }
        return
      }
      chordAt = 0
      if (e.key === 'g') { chordAt = Date.now(); return }
      if (e.key === '/') { e.preventDefault(); h.openPalette(); return }
      if (e.key === '?') { e.preventDefault(); h.openHelp(); return }
      if (e.key === 't') { h.toggleTime(); return }
      if (e.key === 'D' && e.shiftKey) { h.toggleDensity() }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])
}
