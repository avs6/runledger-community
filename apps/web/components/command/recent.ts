'use client'

import { BFF_SESSION_KEY } from '@/lib/api/client'
import { recordRecentItem, type RecentType } from '@/lib/api/preferences'
import { NAV_TARGETS } from './actions'

const UUID = '[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}'
const DETAIL: { type: RecentType; re: RegExp; label: string }[] = [
  { type: 'run', re: new RegExp(`^/runs/(${UUID})$`, 'i'), label: 'Run' },
  { type: 'workflow', re: new RegExp(`^/workflows/(${UUID})$`, 'i'), label: 'Workflow' },
  { type: 'api_key', re: new RegExp(`^/api-keys/(${UUID})$`, 'i'), label: 'API key' },
]

// Set when the palette navigates with a real title, so the page-visit tracker does not
// overwrite that label with a generic one.
let titledHref: string | null = null

export function noteTitledVisit(href: string) {
  titledHref = href.split('?')[0]
}

/** Work out the recent item for a pathname: an entity detail page or a known page. */
export function recentFor(pathname: string): { type: RecentType; id: string; label: string; href: string } | null {
  for (const d of DETAIL) {
    const m = pathname.match(d.re)
    if (m) return { type: d.type, id: m[1], label: `${d.label} ${m[1].slice(0, 8)}`, href: pathname }
  }
  const nav = NAV_TARGETS.find((t) => t.href === pathname)
  return nav ? { type: 'page', id: nav.href, label: nav.label, href: nav.href } : null
}

/** Record a page visit as a recent item (fire and forget). */
export function trackVisit(pathname: string) {
  if (titledHref === pathname) {
    titledHref = null
    return
  }
  const item = recentFor(pathname)
  if (item) void recordRecentItem(BFF_SESSION_KEY, item).catch(() => {})
}

/** Record an item the user picked by name (palette search hit). */
export function trackTitled(item: { type: RecentType; id: string; label: string; href: string }) {
  noteTitledVisit(item.href)
  void recordRecentItem(BFF_SESSION_KEY, item).catch(() => {})
}
