import AxeBuilder from '@axe-core/playwright'
import { appendFileSync } from 'node:fs'
import { expect, test, type Page } from '@playwright/test'

// Automated WCAG 2.1 AA checks (review W2-B). Signs in once per test, then runs axe-core on every
// page in the six-area sidebar, in light and in dark mode, plus one pass at a 375 px phone
// viewport. Fails on serious or critical violations; moderate/minor ones are logged only.
// Credentials: the local seed's platform admin (ENVIRONMENT=development), as in smoke.spec.ts.
const EMAIL = process.env.E2E_EMAIL ?? 'admin@runledger.local'
const PASSWORD = process.env.E2E_PASSWORD ?? 'runledger'
const THEME_KEY = 'runledger-theme-v3'
const WCAG_TAGS = ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa']

async function signIn(page: Page) {
  await page.goto('/login')
  await page.locator('#email').fill(EMAIL)
  await page.locator('input[type="password"]').first().fill(PASSWORD)
  await page.locator('button[type="submit"]').first().click()
  await page.waitForURL((url) => !url.pathname.startsWith('/login'), { timeout: 30_000 })
}

async function navHrefs(page: Page): Promise<string[]> {
  await page.goto('/workflows')
  return page.locator('aside nav a[href^="/"]').evaluateAll((links) =>
    Array.from(new Set(links.map((a) => (a as HTMLAnchorElement).getAttribute('href') ?? ''))).filter(Boolean),
  )
}

async function scan(page: Page, label: string): Promise<string[]> {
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

for (const theme of ['light', 'dark'] as const) {
  test(`every nav page has no serious or critical axe violations (${theme})`, async ({ page }) => {
    test.setTimeout(8 * 60_000)
    await page.addInitScript(([key, value]) => { try { window.localStorage.setItem(key, value) } catch { /* ignore */ } }, [THEME_KEY, theme])
    await page.emulateMedia({ colorScheme: theme, reducedMotion: 'reduce' })
    await signIn(page)
    const hrefs = await navHrefs(page)
    expect(hrefs.length, 'sidebar links found').toBeGreaterThan(20)
    const failures: string[] = []
    for (const href of hrefs) {
      await page.goto(href, { waitUntil: 'networkidle' })
      await expect(page.locator('html')).toHaveClass(new RegExp(theme === 'dark' ? '\\bdark\\b' : '^(?!.*\\bdark\\b)'))
      failures.push(...(await scan(page, `${href} (${theme})`)))
    }
    if (failures.length) console.log(failures.join('\n'))
    expect(failures, failures.join('\n')).toEqual([])
  })
}

test('the sign-in page has no serious or critical axe violations', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' })
  await page.goto('/login')
  const failures = await scan(page, '/login')
  expect(failures, failures.join('\n')).toEqual([])
})

test.describe('phone viewport (375 px)', () => {
  test.use({ viewport: { width: 375, height: 812 }, isMobile: true, hasTouch: true })

  test('nav pages have no serious axe violations, no horizontal page scroll, and the sidebar is a drawer', async ({ page }) => {
    test.setTimeout(8 * 60_000)
    await page.emulateMedia({ reducedMotion: 'reduce' })
    await signIn(page)
    await page.goto('/workflows', { waitUntil: 'networkidle' })

    // The sidebar is off-canvas until the menu button opens it; Escape closes it again.
    const menu = page.getByRole('button', { name: 'Open navigation' })
    await expect(menu).toBeVisible()
    await expect(page.getByRole('navigation', { name: 'Main' })).toBeHidden()
    await menu.click()
    await expect(page.getByRole('navigation', { name: 'Main' })).toBeVisible()
    await page.keyboard.press('Escape')
    await expect(page.getByRole('navigation', { name: 'Main' })).toBeHidden()
    await expect(menu).toBeFocused()

    const hrefs = await page.locator('aside nav a[href^="/"]').evaluateAll((links) =>
      Array.from(new Set(links.map((a) => (a as HTMLAnchorElement).getAttribute('href') ?? ''))).filter(Boolean),
    )
    const failures: string[] = []
    for (const href of hrefs) {
      await page.goto(href, { waitUntil: 'networkidle' })
      // The dashboard scrolls inside <main>, so check both the document and the main region.
      const overflow = await page.evaluate(() => {
        const doc = document.documentElement
        const main = document.querySelector('main')
        return Math.max(doc.scrollWidth - doc.clientWidth, main ? main.scrollWidth - main.clientWidth : 0)
      })
      if (overflow > 1) failures.push(`${href} (375px): page scrolls horizontally by ${overflow}px`)
      failures.push(...(await scan(page, `${href} (375px)`)))
    }
    if (failures.length) console.log(failures.join('\n'))
    expect(failures, failures.join('\n')).toEqual([])
  })
})
