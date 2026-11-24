import type { KeyboardEvent } from 'react'

/**
 * WAI-ARIA tabs keyboard support for hand-built tab bars (review W2-B).
 *
 *   <div role="tablist" aria-label="Gateway sections">
 *     {tabs.map((t) => <button {...tabProps('gateway', t.id, t.id === active)} onClick={…}>…)}
 *   </div>
 *   <div {...tabPanelProps('gateway', active)}>…</div>
 *
 * Arrow Left/Right (and Up/Down) move to the previous/next tab, Home/End to the first/last;
 * the focused tab is activated (automatic activation, by clicking it, so links navigate and
 * buttons run their own onClick). Only the selected tab is in the Tab order (roving tabindex).
 */
export function onTabKeyDown(e: KeyboardEvent<HTMLElement>) {
  const keys = ['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown', 'Home', 'End']
  if (!keys.includes(e.key)) return
  const list = e.currentTarget.closest('[role="tablist"]')
  if (!list) return
  const tabs = Array.from(list.querySelectorAll<HTMLElement>('[role="tab"]')).filter(
    (t) => !t.hasAttribute('disabled') && t.getAttribute('aria-disabled') !== 'true',
  )
  if (tabs.length === 0) return
  const current = tabs.findIndex((t) => t === document.activeElement)
  let next = current
  if (e.key === 'Home') next = 0
  else if (e.key === 'End') next = tabs.length - 1
  else if (e.key === 'ArrowLeft' || e.key === 'ArrowUp') next = current <= 0 ? tabs.length - 1 : current - 1
  else next = current === -1 || current === tabs.length - 1 ? 0 : current + 1
  e.preventDefault()
  tabs[next].focus()
  tabs[next].click()
}

/** id / role / aria-selected / aria-controls / roving tabIndex for one tab. */
export function tabProps(prefix: string, key: string, selected: boolean) {
  return {
    id: `${prefix}-tab-${key}`,
    role: 'tab' as const,
    'aria-selected': selected,
    'aria-controls': `${prefix}-panel`,
    tabIndex: selected ? 0 : -1,
    onKeyDown: onTabKeyDown,
  }
}

/** Props for the panel shown under the tab bar, labelled by the selected tab. */
export function tabPanelProps(prefix: string, selectedKey: string) {
  return {
    id: `${prefix}-panel`,
    role: 'tabpanel' as const,
    'aria-labelledby': `${prefix}-tab-${selectedKey}`,
    tabIndex: 0,
  }
}
