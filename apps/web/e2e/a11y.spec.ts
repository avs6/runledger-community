import { expect, test } from '@playwright/test'
import { THEME_KEY, horizontalOverflow, navHrefs, scan, sidebarHrefs, signIn } from './a11y-helpers'

// Automated WCAG 2.1 AA checks (review W2-B). Signs in once per test, then runs axe-core on every
// page in the six-area sidebar, in light and in dark mode, plus one pass at a 375 px phone
// viewport. Fails on serious or critical violations; moderate/minor ones are logged only.
// More checks (200 % zoom, text spacing, accessibility-tree snapshots) are in a11y-extended.spec.ts.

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

    const hrefs = await sidebarHrefs(page)
    const failures: string[] = []
    for (const href of hrefs) {
      await page.goto(href, { waitUntil: 'networkidle' })
      const overflow = await horizontalOverflow(page)
      if (overflow > 1) failures.push(`${href} (375px): page scrolls horizontally by ${overflow}px`)
      failures.push(...(await scan(page, `${href} (375px)`)))
    }
    if (failures.length) console.log(failures.join('\n'))
    expect(failures, failures.join('\n')).toEqual([])
  })
})
