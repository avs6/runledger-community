import { expect, test, type Page } from '@playwright/test'

// Charts, graphs and live views (review W2-B2): the "View as table" text alternative, keyboard
// use of the run graph (React Flow) and the Request Flow Sankey, and Pause on live views.
// Needs a workspace with some traffic; tests that find no data skip themselves rather than
// pass on an empty seed. Credentials: the local seed's platform admin (development only).
const EMAIL = process.env.E2E_EMAIL ?? 'admin@runledger.local'
const PASSWORD = process.env.E2E_PASSWORD ?? 'runledger'

async function signIn(page: Page) {
  await page.goto('/login')
  await page.locator('#email').fill(EMAIL)
  await page.locator('input[type="password"]').first().fill(PASSWORD)
  await page.locator('button[type="submit"]').first().click()
  await page.waitForURL((url) => !url.pathname.startsWith('/login'), { timeout: 30_000 })
}

test.beforeEach(async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' })
  await signIn(page)
})

test('a chart has a text summary and its "View as table" toggle shows the same data', async ({ page }) => {
  await page.goto('/analytics', { waitUntil: 'networkidle' })
  const frame = page.locator('figure[data-chart-frame]').first()
  test.skip(!(await frame.count()), 'no chart data in this workspace')

  // The figure is named and described by a summary with figures in it.
  await expect(frame).toHaveAttribute('aria-label', /.+/)
  const summary = await frame.locator('figcaption').textContent()
  expect(summary ?? '').toMatch(/\d/)

  const toggle = frame.getByRole('button', { name: /View as table/ })
  await expect(toggle).toHaveAttribute('aria-pressed', 'false')
  await toggle.focus()
  await page.keyboard.press('Enter')
  await expect(frame.getByRole('button', { name: /View as chart/ })).toHaveAttribute('aria-pressed', 'true')
  const table = frame.getByRole('table')
  await expect(table).toBeVisible()
  expect(await table.locator('tbody tr').count()).toBeGreaterThan(0)
  await expect(table.locator('thead th[scope="col"]').first()).toBeVisible()

  await frame.getByRole('button', { name: /View as chart/ }).click()
  await expect(frame.getByRole('table')).toHaveCount(0)
})

test('the activity heatmap is readable as a table', async ({ page }) => {
  await page.goto('/analytics', { waitUntil: 'networkidle' })
  const heat = page.locator('figure[data-chart-frame][aria-label^="Runs by day"]')
  test.skip(!(await heat.count()), 'no runs in this workspace')
  await expect(heat.locator('figcaption')).toContainText('Busiest slot')
  await heat.getByRole('button', { name: /View as table/ }).click()
  const rows = heat.getByRole('table').locator('tbody tr')
  await expect(rows).toHaveCount(7)
  await expect(heat.getByRole('columnheader', { name: '00:00' })).toBeVisible()
})

test('a run graph node opens from the keyboard, arrows pan, and a list view lists the nodes', async ({ page }) => {
  await page.goto('/runs?tab=runs', { waitUntil: 'networkidle' })
  const hrefs = await page.locator('a[href^="/runs/"]').evaluateAll((as) =>
    as.map((a) => a.getAttribute('href') ?? '').filter((h) => /^\/runs\/[0-9a-f-]{36}$/.test(h)),
  )
  test.skip(hrefs.length === 0, 'no runs in this workspace')
  await page.goto(hrefs[0], { waitUntil: 'networkidle' })

  const canvas = page.locator('.react-flow[aria-label^="Run graph"]')
  await expect(canvas).toBeVisible()
  await expect(canvas).toHaveAttribute('tabindex', '0')

  // Arrow keys on the canvas pan the viewport.
  const viewport = page.locator('.react-flow__viewport')
  const before = await viewport.getAttribute('style')
  await canvas.focus()
  await page.keyboard.press('ArrowLeft')
  await expect.poll(() => viewport.getAttribute('style')).not.toBe(before)

  // Visible pan/zoom controls exist.
  await expect(page.getByRole('button', { name: 'Pan up' })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Zoom in' })).toBeVisible()

  // Tab reaches a node; Enter opens the same detail sheet a click opens.
  const node = page.locator('.react-flow__node').first()
  const label = (await node.getAttribute('aria-label')) ?? ''
  expect(label).toMatch(/:/)
  await node.focus()
  await page.keyboard.press('Enter')
  const dialog = page.getByRole('dialog')
  await expect(dialog).toBeVisible()
  await expect(dialog.getByRole('heading').first()).toHaveText(label.split(':')[0])
  await page.keyboard.press('Escape')
  await expect(dialog).toHaveCount(0)

  // List view: every node and connection as a table.
  const list = page.locator('details[data-graph-list]')
  await list.locator('summary').click()
  const nodeCount = await page.locator('.react-flow__node').count()
  await expect(list.getByRole('table').first().locator('tbody tr')).toHaveCount(nodeCount)
  await list.getByRole('button', { name: /^Details / }).first().click()
  await expect(page.getByRole('dialog')).toBeVisible()
})

test('the Request Flow Sankey is keyboard-reachable and has a list view', async ({ page }) => {
  await page.goto('/request-flow', { waitUntil: 'networkidle' })
  const region = page.getByRole('region', { name: /request flow diagram/ })
  test.skip(!(await region.count()), 'no request flow data')
  await expect(region).toHaveAttribute('tabindex', '0')
  const links = region.locator('a[aria-label*="Open matching requests"]')
  expect(await links.count()).toBeGreaterThan(1)
  await links.first().focus()
  await expect(links.first()).toBeFocused()
  const list = page.locator('details[data-graph-list]')
  await list.locator('summary').click()
  expect(await list.getByRole('table').first().locator('tbody tr').count()).toBeGreaterThan(1)
})

test('live views have a Pause control', async ({ page }) => {
  await page.goto('/pipeline', { waitUntil: 'networkidle' })
  const pause = page.getByRole('button', { name: /Pause live request feed/ })
  await expect(pause).toHaveAttribute('aria-pressed', 'false')
  await pause.click()
  await expect(page.getByRole('button', { name: /Resume live request feed/ })).toHaveAttribute('aria-pressed', 'true')
  await expect(page.getByRole('status').filter({ hasText: '' }).first()).toBeAttached()

  await page.goto('/request-flow/live', { waitUntil: 'domcontentloaded' })
  await expect(page.getByRole('button', { name: /Pause live updates/ })).toBeVisible()
})
