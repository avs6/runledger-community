'use client'

import { useEffect, type RefObject } from 'react'

/**
 * Close a popover/dropdown on a click outside `refs` or on Escape (which also returns focus to
 * `returnFocus`, usually the toggle button). Replaces the invisible full-screen click-catcher
 * divs, which keyboard and screen-reader users can't use (review W2-B).
 */
export function useDismiss(
  open: boolean,
  close: () => void,
  refs: RefObject<HTMLElement>[],
  returnFocus?: RefObject<HTMLElement>,
) {
  useEffect(() => {
    if (!open) return
    function onPointer(e: MouseEvent) {
      const target = e.target as Node
      if (refs.some((r) => r.current?.contains(target))) return
      close()
    }
    function onKey(e: KeyboardEvent) {
      if (e.key !== 'Escape') return
      close()
      returnFocus?.current?.focus()
    }
    document.addEventListener('mousedown', onPointer)
    document.addEventListener('keydown', onKey)
    return () => {
      document.removeEventListener('mousedown', onPointer)
      document.removeEventListener('keydown', onKey)
    }
    // refs are stable ref objects
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, close])
}
