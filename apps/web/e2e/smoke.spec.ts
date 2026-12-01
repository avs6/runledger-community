import { expect, test, type Page } from '@playwright/test'

// Signs in once, then opens every page in the six-area sidebar (collapsed areas included) and
// fails on a server error, a Next.js error page, an error toast or a missing breadcrumb trail.
// Credentials come from the environment; the defaults are the local seed's platform admin
// (apps/api seed, ENVIRONMENT=development), never a real account.
const EMAIL = process.env.E2E_EMAIL ?? 'admin@runledger.local'
const PASSWORD = process.env.E2E_PASSWORD ?? 'runledger'

const AREAS = ['Workflows', 'Runs', 'Gateway', 'Governance', 'FinOps', 'Admin']

async function signIn(page: Page) {
  await page.goto('/login')
  await page.locator('#email').fill(EMAIL)
  await page.locator('input[type="password"]').first().fill(PASSWORD)
  await page.locator('button[type="submit"]').first().click()
  await page.waitForURL((url) => !url.pathname.startsWith('/login'), { timeout: 30_000 })
}

test('the sidebar has the six areas, and every page in them loads with breadcrumbs', async ({ page }) => {
  // One test visits every page in the nav (40+), so it needs more than the 60 s default.
  test.setTimeout(5 * 60_000)
  await signIn(page)
  await page.goto('/workflows')
  const nav = page.getByRole('navigation', { name: 'Main' })
  for (const area of AREAS) await expect(nav.getByRole('button', { name: area })).toBeVisible()

  // Collapsed areas keep their links in the DOM (hidden), so this sees every page.
  const hrefs = await page.locator('aside nav a[href^="/"]').evaluateAll((links) =>
    Array.from(new Set(links.map((a) => (a as HTMLAnchorElement).getAttribute('href') ?? ''))).filter(Boolean),
  )
  expect(hrefs.length, 'sidebar links found').toBeGreaterThan(20)

  const failures: string[] = []
  for (const href of hrefs) {
    const serverErrors: string[] = []
    const onResponse = (res: { status(): number; url(): string }) => {
      if (res.status() >= 500 && !res.url().includes('/_next/')) serverErrors.push(`${res.status()} ${res.url()}`)
    }
    page.on('response', onResponse)
    const started = Date.now()
    const resp = await page.goto(href, { waitUntil: 'networkidle' })
    if (process.env.E2E_TIMINGS) console.log(`${href} ${Date.now() - started} ms`)
    page.off('response', onResponse)
    if (!resp || resp.status() >= 500) failures.push(`${href}: page returned ${resp?.status()}`)
    if (await page.getByText('Application error: a client-side exception has occurred').count()) failures.push(`${href}: client-side exception`)
    if (await page.locator('[data-sonner-toast][data-type="error"]').count()) failures.push(`${href}: error toast`)
    if (!(await page.getByRole('navigation', { name: 'Breadcrumb' }).count())) failures.push(`${href}: no breadcrumbs`)
    for (const e of serverErrors) failures.push(`${href}: ${e}`)
  }
  expect(failures, failures.join('\n')).toEqual([])
})

test('old URLs redirect to the merged page, keeping the tab and the query string', async ({ page }) => {
  await signIn(page)
  const cases: [string, string, Record<string, string>][] = [
    ['/sessions?end_user_id=u1', '/runs', { tab: 'sessions', end_user_id: 'u1' }],
    ['/request-explorer?model=gpt-4o', '/runs', { tab: 'requests', model: 'gpt-4o' }],
    ['/model-scorecards', '/model-usage', { tab: 'scorecards' }],
    ['/engineering?range=7d', '/model-usage', { tab: 'engineering', range: '7d' }],
    ['/provider-profiles', '/gateway', { tab: 'providers' }],
    ['/ai-hub', '/gateway', { tab: 'catalog' }],
    ['/rate-limits', '/gateway', { tab: 'rate-limits' }],
    ['/mcp', '/mcp-registry', { tab: 'setup' }],
    ['/datasets', '/evaluation', { tab: 'datasets' }],
    ['/experiments?mode=replay', '/evaluation', { tab: 'experiments', mode: 'replay' }],
    ['/analytics/breakdown', '/analytics', {}],
    ['/team-models', '/gateway', { tab: 'providers' }],
    ['/projects', '/workspace', {}],
    // Evaluation's Prompts tab duplicated /prompts and was removed (W3.5 #22).
    ['/evaluation?tab=prompts', '/prompts', {}],
  ]
  for (const [from, path, query] of cases) {
    await page.goto(from)
    const url = new URL(page.url())
    expect(url.pathname, from).toBe(path)
    for (const [k, v] of Object.entries(query)) expect(url.searchParams.get(k), `${from} ${k}`).toBe(v)
  }
})
