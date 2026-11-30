import AxeBuilder from '@axe-core/playwright'
import { appendFileSync } from 'node:fs'
import type { Page } from '@playwright/test'

// Shared by the accessibility specs (review W2-B, W2-B3).
// Credentials: the local seed's platform admin (ENVIRONMENT=development), as in smoke.spec.ts.
export const EMAIL = process.env.E2E_EMAIL ?? 'admin@runledger.local'
export const PASSWORD = process.env.E2E_PASSWORD ?? 'runledger'
export const THEME_KEY = 'runledger-theme-v3'
export const WCAG_TAGS = ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa']

export async function signIn(page: Page) {
  await page.goto('/login')
  await page.locator('#email').fill(EMAIL)
  await page.locator('input[type="password"]').first().fill(PASSWORD)
  await page.locator('button[type="submit"]').first().click()
  await page.waitForURL((url) => !url.pathname.startsWith('/login'), { timeout: 30_000 })
}

export async function navHrefs(page: Page): Promise<string[]> {
  await page.goto('/workflows')
  return page.locator('aside nav a[href^="/"]').evaluateAll((links) =>
    Array.from(new Set(links.map((a) => (a as HTMLAnchorElement).getAttribute('href') ?? ''))).filter(Boolean),
  )
}

export async function scan(page: Page, label: string): Promise<string[]> {
  // Let charts and async cards settle; animations off so colour checks see final values.
  await page.waitForLoadState('networkidle')
  await page.waitForTimeout(300)
  // nextjs-portal is the dev-server overlay (absent in production builds).
  const results = await new AxeBuilder({ page }).withTags(WCAG_TAGS).exclude('nextjs-portal').analyze()
  const out: string[] = []
  // E2E_A11Y_REPORT=<file> appends every violation node (any impact) as JSON lines, for triage.
  if (process.env.E2E_A11Y_REPORT) {
    for (const v of results.violations) for (const n of v.nodes) {
      appendFileSync(process.env.E2E_A11Y_REPORT, JSON.stringify({ page: label, id: v.id, impact: v.impact, target: n.target.join(' '), html: n.html.slice(0, 300), summary: n.failureSummary?.slice(0, 300) }) + '\n')
    }
  }
  for (const v of results.violations) {
    const line = `${label}: [${v.impact}] ${v.id} (${v.nodes.length}) ${v.nodes.slice(0, 3).map((n) => n.target.join(' ')).join(' | ')}`
    if (v.impact === 'serious' || v.impact === 'critical') out.push(line)
    else if (process.env.E2E_A11Y_VERBOSE) console.log(`minor ${line}`)
  }
  return out
}


/** Horizontal overflow of the document or of <main> (the dashboard scrolls inside main). */
export async function horizontalOverflow(page: Page): Promise<number> {
  return page.evaluate(() => {
    const doc = document.documentElement
    const main = document.querySelector('main')
    return Math.max(doc.scrollWidth - doc.clientWidth, main ? main.scrollWidth - main.clientWidth : 0)
  })
}

/** Every sidebar link, including those in collapsed areas (they stay in the DOM). */
export async function sidebarHrefs(page: Page): Promise<string[]> {
  return page.locator('aside nav a[href^="/"]').evaluateAll((links) =>
    Array.from(new Set(links.map((a) => (a as HTMLAnchorElement).getAttribute('href') ?? ''))).filter(Boolean),
  )
}
