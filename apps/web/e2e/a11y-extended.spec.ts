import { expect, test, type Page } from '@playwright/test'
import { horizontalOverflow, scan, sidebarHrefs, signIn } from './a11y-helpers'

// More accessibility checks (review W2-B3), next to a11y.spec.ts:
//
//  - 200 % zoom (1.4.4, 1.4.10): a 1280 × 800 screen at 200 % is a 640 × 400 CSS viewport. Every
//    nav page gets an axe pass there and must not scroll sideways.
//  - Text spacing (1.4.12): the WCAG text-spacing overrides are injected on key pages, and text in
//    the shared components must not be clipped or overlap.
//  - Accessibility-tree snapshots: landmark, role and name regressions in the main flows
//    (sign-in, shell and nav, a DataTable page, a form with errors, a confirm dialog).
//
// Run with data: set E2E_SEED_TRAFFIC=1 and the throwaway stack URLs (see e2e/fixtures/seed-traffic.ts).

test.describe('200 % zoom (640 px CSS viewport)', () => {
  test.use({ viewport: { width: 640, height: 400 } })

  test('nav pages have no serious axe violations and no horizontal page scroll', async ({ page }) => {
    test.setTimeout(8 * 60_000)
    await page.emulateMedia({ reducedMotion: 'reduce' })
    await signIn(page)
    await page.goto('/workflows', { waitUntil: 'networkidle' })
    const hrefs = await sidebarHrefs(page)
    expect(hrefs.length, 'sidebar links found').toBeGreaterThan(20)
    const failures: string[] = []
    for (const href of hrefs) {
      await page.goto(href, { waitUntil: 'networkidle' })
      const overflow = await horizontalOverflow(page)
      if (overflow > 1) failures.push(`${href} (200%): page scrolls horizontally by ${overflow}px`)
      failures.push(...(await scan(page, `${href} (200%)`)))
    }
    if (failures.length) console.log(failures.join('\n'))
    expect(failures, failures.join('\n')).toEqual([])
  })
})

// The WCAG 1.4.12 test values: line height 1.5, paragraph spacing 2× font size, letter spacing
// 0.12×, word spacing 0.16×.
const TEXT_SPACING_CSS = `
  *, *::before, *::after { line-height: 1.5 !important; letter-spacing: 0.12em !important; word-spacing: 0.16em !important; }
  p { margin-bottom: 2em !important; }
`
// Pages that between them use every shared component: shell, tabs, DataTable, cards, forms.
const TEXT_SPACING_PAGES = ['/workflows', '/agents', '/runs', '/gateway', '/budgets', '/api-keys', '/alert-rules', '/settings']

async function textSpacingProblems(page: Page, href: string): Promise<string[]> {
  return page.evaluate((label) => {
    const problems: string[] = []
    const describe = (el: Element) => {
      const text = (el.textContent ?? '').replace(/\s+/g, ' ').trim().slice(0, 40)
      const id = el.id ? `#${el.id}` : ''
      return `${el.tagName.toLowerCase()}${id} "${text}"`
    }
    const visible = (el: Element) => {
      const r = el.getBoundingClientRect()
      return r.width > 0 && r.height > 0 && getComputedStyle(el).visibility !== 'hidden'
    }
    // Text containers in the shared kit: header, nav, breadcrumbs, headings, buttons, tabs,
    // table cells, labels, badges, status lines and field messages.
    const selector = [
      'header a', 'header button', 'nav a', 'nav button', 'main h1', 'main h2', 'main h3',
      'main button', 'main [role="tab"]', 'main th', 'main td', 'main label', 'main [role="status"]',
      'main p', 'main li',
    ].join(',')
    const els = Array.from(document.querySelectorAll(selector)).filter((el) => visible(el) && (el.textContent ?? '').trim())
    for (const el of els) {
      const cs = getComputedStyle(el)
      // Deliberate one-line truncation shows the full text on hover/focus (title or tooltip).
      if (cs.textOverflow === 'ellipsis' || (cs as CSSStyleDeclaration & { webkitLineClamp?: string }).webkitLineClamp !== 'none') continue
      const he = el as HTMLElement
      const clipX = cs.overflowX === 'hidden' || cs.overflowX === 'clip'
      const clipY = cs.overflowY === 'hidden' || cs.overflowY === 'clip'
      if ((clipX && he.scrollWidth > he.clientWidth + 1) || (clipY && he.scrollHeight > he.clientHeight + 1)) {
        problems.push(`${label}: clipped ${describe(el)} (${he.scrollWidth}×${he.scrollHeight} in ${he.clientWidth}×${he.clientHeight})`)
      }
    }
    // Overlap: sibling controls (buttons, links, tabs) must not cover each other.
    const controls = Array.from(document.querySelectorAll('header a, header button, nav a, nav button, main button, main a, main [role="tab"]')).filter(visible)
    const byParent = new Map<Element, Element[]>()
    for (const c of controls) {
      const p = c.parentElement
      if (!p) continue
      byParent.set(p, [...(byParent.get(p) ?? []), c])
    }
    for (const siblings of Array.from(byParent.values())) {
      for (let i = 0; i < siblings.length; i++) {
        for (let j = i + 1; j < siblings.length; j++) {
          const a = siblings[i].getBoundingClientRect()
          const b = siblings[j].getBoundingClientRect()
          const w = Math.min(a.right, b.right) - Math.max(a.left, b.left)
          const h = Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top)
          if (w > 2 && h > 2) problems.push(`${label}: ${describe(siblings[i])} overlaps ${describe(siblings[j])}`)
        }
      }
    }
    return problems
  }, href)
}

test('text spacing (1.4.12): no clipped or overlapping text in key components', async ({ page }) => {
  test.setTimeout(4 * 60_000)
  await page.emulateMedia({ reducedMotion: 'reduce' })
  await signIn(page)
  const failures: string[] = []
  for (const href of TEXT_SPACING_PAGES) {
    await page.goto(href, { waitUntil: 'networkidle' })
    await page.addStyleTag({ content: TEXT_SPACING_CSS })
    await page.waitForTimeout(200)
    failures.push(...(await textSpacingProblems(page, href)))
  }
  if (failures.length) console.log(failures.join('\n'))
  expect(failures, failures.join('\n')).toEqual([])
})

test.describe('accessibility-tree snapshots', () => {
  test('sign-in page', async ({ page }) => {
    await page.goto('/login')
    await expect(page.locator('body')).toMatchAriaSnapshot(`
      - main:
        - heading "Sign in" [level=2]
        - textbox "Email"
        - textbox "Password"
        - button "Continue to RunLedger"
    `)
  })

  test('shell landmarks and the main navigation', async ({ page }) => {
    await signIn(page)
    await page.goto('/workflows', { waitUntil: 'networkidle' })
    await expect(page.getByRole('link', { name: 'Skip to main content' })).toBeAttached()
    await expect(page.getByRole('banner')).toBeVisible()
    await expect(page.getByRole('main')).toBeVisible()
    await expect(page.getByRole('navigation', { name: 'Main' })).toMatchAriaSnapshot(`
      - navigation "Main":
        - button "Workflows" [expanded]
        - link "Workflows"
        - link "Agents"
        - button "Runs"
        - button "Gateway"
        - button "Governance"
        - button "FinOps"
        - button "Admin"
    `)
    await expect(page.getByRole('navigation', { name: 'Breadcrumb' })).toMatchAriaSnapshot(`
      - navigation "Breadcrumb":
        - list:
          - listitem:
            - link "Workflows"
    `)
  })

  test('a DataTable page (Agents)', async ({ page }) => {
    await signIn(page)
    await page.goto('/agents', { waitUntil: 'networkidle' })
    // Without the traffic fixture the list may be empty (an empty state, no table): register
    // one agent through the UI so the table is there.
    if (!(await page.getByRole('table', { name: 'Agents' }).count())) {
      await page.getByRole('button', { name: 'Register agent' }).first().click()
      await page.getByRole('textbox', { name: 'Name' }).fill('a11y-snapshot-agent')
      await page.getByRole('button', { name: 'Register', exact: true }).click()
      await expect(page.getByRole('table', { name: 'Agents' })).toBeVisible()
    }
    await expect(page.getByRole('main')).toMatchAriaSnapshot(`
      - main:
        - heading "Agents" [level=1]
        - button "Register agent"
        - group "Status filter"
        - searchbox "Search Agents"
        - button "Columns"
        - button "CSV"
        - region "Agents (scrollable)":
          - table "Agents":
            - rowgroup:
              - row:
                - columnheader "Agent"
                - columnheader "Type"
                - columnheader "Status"
                - columnheader "Actions"
        - status: /\\d+ rows?/
    `)
    // Row actions carry the record name (2.4.6) when there is data.
    const rows = page.getByRole('table', { name: 'Agents' }).getByRole('row')
    if ((await rows.count()) > 1) await expect(page.getByRole('button', { name: /^Edit \S+/ }).first()).toBeVisible()
  })

  test('a form with errors: inline messages, aria-invalid and focus on the first bad field', async ({ page }) => {
    await signIn(page)
    await page.goto('/alert-rules', { waitUntil: 'networkidle' })
    await page.getByRole('button', { name: 'Add Rule' }).click()
    const name = page.getByRole('textbox', { name: 'Rule name' })
    await expect(name).toBeFocused()
    await expect(name).toHaveAttribute('aria-invalid', 'true')
    await expect(name).toHaveAccessibleName('Rule name')
    await expect(name).toHaveAccessibleDescription('Enter a rule name')
    await expect(page.getByRole('spinbutton', { name: 'Threshold' })).toHaveAccessibleDescription('Enter a threshold number')
    await expect(page.locator('form').first()).toMatchAriaSnapshot(`
      - textbox "Rule name"
      - paragraph: Enter a rule name
      - spinbutton "Threshold"
      - paragraph: Enter a threshold number
      - spinbutton "Window (minutes)"
      - button "Add Rule"
    `)
    // Fixing the fields clears the errors on the next submit.
    await name.fill(`a11y check ${Date.now()}`)
    await page.getByRole('spinbutton', { name: 'Threshold' }).fill('0.25')
    await page.getByRole('button', { name: 'Add Rule' }).click()
    await expect(name).not.toHaveAttribute('aria-invalid', 'true')
  })

  test('a confirm dialog (replaces window.confirm)', async ({ page }) => {
    await signIn(page)
    await page.goto('/alert-rules', { waitUntil: 'networkidle' })
    // Make sure a rule exists, through the form, so the test works on an empty stack too.
    const ruleName = `a11y dialog ${Date.now()}`
    await page.getByRole('textbox', { name: 'Rule name' }).fill(ruleName)
    await page.getByRole('spinbutton', { name: 'Threshold' }).fill('0.5')
    await page.getByRole('button', { name: 'Add Rule' }).click()
    await expect(page.getByText(ruleName)).toBeVisible()
    const row = page.getByRole('row').filter({ hasText: ruleName })
    const opener = row.getByRole('button', { name: /^Delete/ })
    await opener.click()
    const dialog = page.getByRole('dialog', { name: 'Delete this alert rule?' })
    await expect(dialog).toMatchAriaSnapshot(`
      - dialog "Delete this alert rule?":
        - heading "Delete this alert rule?" [level=2]
        - paragraph: It stops firing at once. This cannot be undone.
        - button "Cancel"
        - button "Delete"
    `)
    await expect(dialog.getByRole('button', { name: 'Delete' })).toBeFocused()
    await page.keyboard.press('Escape')
    await expect(dialog).toBeHidden()
    await expect(opener).toBeFocused()
    // Clean up through the dialog.
    await opener.click()
    await page.getByRole('dialog').getByRole('button', { name: 'Delete' }).click()
    await expect(page.getByText(ruleName)).toBeHidden()
  })
})
