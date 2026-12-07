import { expect, test, type Page } from '@playwright/test'

// Review Wave 3.5 #30: the capability-matrix lists on the shared DataTable. For each one, sign in,
// open the page, click a sortable header twice and check that the sort lands in the URL (with the
// table's own prefix), the header reports aria-sort, a server-mode table asks the API for that sort
// and gets a 200, and the page shows no error. Works on an empty stack: the header row is always
// drawn. Credentials default to the local seed's platform admin (ENVIRONMENT=development).
const EMAIL = process.env.E2E_EMAIL ?? 'admin@runledger.local'
const PASSWORD = process.env.E2E_PASSWORD ?? 'runledger'

async function signIn(page: Page) {
  await page.goto('/login')
  await page.locator('#email').fill(EMAIL)
  await page.locator('input[type="password"]').first().fill(PASSWORD)
  await page.locator('button[type="submit"]').first().click()
  await page.waitForURL((url) => !url.pathname.startsWith('/login'), { timeout: 30_000 })
}

interface ListCase {
  path: string
  table: string
  header: string
  prefix: string
  key: string
  /** API path the table fetches from (server mode); omitted for client-mode tables. */
  api?: string
}

const CASES: ListCase[] = [
  { path: '/outcomes', table: 'Outcome ledger', header: 'Value', prefix: 'led_', key: 'value_usd', api: '/outcomes?' },
  { path: '/evaluation?tab=scores', table: 'Recent scores', header: 'Value', prefix: 'score_', key: 'value', api: '/evaluations/scores?' },
  { path: '/gateway?tab=routes', table: 'Gateway routes', header: 'Priority', prefix: 'route', key: 'priority', api: '/gateway/routes?' },
  { path: '/guardrails?tab=rules', table: 'Guardrail rules', header: 'Rule', prefix: 'rule_', key: 'name', api: '/guardrails?' },
  { path: '/guardrails/violations', table: 'Guardrail violations', header: 'Timestamp', prefix: '', key: 'created_at', api: '/guardrails/events?' },
  { path: '/tool-registry?tab=policies', table: 'Tool policies', header: 'Policy', prefix: 'pol_', key: 'name', api: '/tool-policies?' },
  { path: '/chargeback?tab=allocations', table: 'Chargeback allocation', header: 'Cost', prefix: 'alloc_', key: 'cost_usd', api: '/billing/chargeback-report?' },
  { path: '/users', table: 'Users', header: 'User', prefix: '', key: 'email', api: '/users/all?' },
  { path: '/monitoring', table: 'Security events', header: 'Event type', prefix: 'ev_', key: 'event_type', api: '/analytics/monitoring/security-events?' },
  { path: '/agents', table: 'Agents', header: 'Agent', prefix: 'ag_', key: 'name', api: '/agents?' },
  { path: '/approvals', table: 'Approval requests', header: 'Requested by', prefix: 'approvals_', key: 'requested_by', api: '/approvals?' },
  { path: '/audit', table: 'Audit events', header: 'Action', prefix: 'audit_', key: 'action', api: '/audit/events?' },
]

test('capability-matrix lists sort on the server and keep the sort in the URL', async ({ page }) => {
  test.setTimeout(5 * 60_000)
  await signIn(page)
  const failures: string[] = []

  for (const c of CASES) {
    await page.goto(c.path, { waitUntil: 'networkidle' })
    const table = page.getByRole('table', { name: c.table, exact: true })
    if (!(await table.count())) {
      failures.push(`${c.path}: no table named “${c.table}”`)
      continue
    }
    const button = table.getByRole('columnheader', { name: c.header, exact: true }).getByRole('button')
    for (const dir of ['asc', 'desc'] as const) {
      const fetched = c.api
        ? page.waitForResponse((r) => r.url().includes(c.api!) && r.url().includes(`sort=${c.key}`) && r.url().includes(`dir=${dir}`), { timeout: 15_000 }).catch(() => null)
        : null
      await button.click()
      await expect(page).toHaveURL(new RegExp(`[?&]${c.prefix}sort=${c.key}(&|$)`))
      await expect(page).toHaveURL(new RegExp(`[?&]${c.prefix}dir=${dir}(&|$)`))
      await expect(table.getByRole('columnheader', { name: c.header, exact: true })).toHaveAttribute('aria-sort', dir === 'asc' ? 'ascending' : 'descending')
      if (fetched) {
        const resp = await fetched
        if (!resp) failures.push(`${c.path}: no ${c.api} request with sort=${c.key}&dir=${dir}`)
        else if (resp.status() !== 200) failures.push(`${c.path}: ${c.api} sort=${c.key}&dir=${dir} → ${resp.status()}`)
      }
    }
    if (await page.locator('[data-sonner-toast][data-type="error"]').count()) failures.push(`${c.path}: error toast`)
    if (await page.getByText('Application error: a client-side exception has occurred').count()) failures.push(`${c.path}: client-side exception`)

    // The sort survives a reload: it is read back from the URL.
    await page.reload({ waitUntil: 'networkidle' })
    await expect(page.getByRole('table', { name: c.table, exact: true }).getByRole('columnheader', { name: c.header, exact: true })).toHaveAttribute('aria-sort', 'descending')
  }
  expect(failures, failures.join('\n')).toEqual([])
})

// Review Wave 3.5 #24: the inline rename on /api-keys reports errors on the field, like the
// Gateway edit rows: aria-invalid, aria-describedby pointing at the message, and focus.
test('API key inline rename marks the name field and focuses it', async ({ page }) => {
  await signIn(page)
  const name = `e2e-rename-${Date.now().toString(36)}`
  const created = await page.evaluate(async (n) => {
    const r = await fetch('/api/rl/settings/api-keys', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name: n, scopes: ['ingest'] }),
    })
    return { status: r.status, body: await r.json() }
  }, name)
  expect(created.status, JSON.stringify(created.body)).toBe(201)
  const keyId: string = created.body.id
  try {
    await page.goto(`/api-keys?q=${name}`, { waitUntil: 'networkidle' })
    await page.getByRole('button', { name: `Edit API key ${name}` }).click()
    const input = page.locator('#api-key-edit-name')
    await input.fill('x'.repeat(256))
    await page.getByRole('button', { name: 'Save' }).click()
    await expect(input).toHaveAttribute('aria-invalid', 'true')
    await expect(input).toBeFocused()
    const describedBy = await input.getAttribute('aria-describedby')
    expect(describedBy, 'aria-describedby set').toBeTruthy()
    await expect(page.locator(`#${describedBy}`)).toContainText('255 characters')

    // Cancel clears the error; a valid rename saves.
    await page.getByRole('button', { name: 'Cancel' }).click()
    await page.getByRole('button', { name: `Edit API key ${name}` }).click()
    await expect(page.locator('#api-key-edit-name')).not.toHaveAttribute('aria-invalid', 'true')
    await page.locator('#api-key-edit-name').fill(`${name}-renamed`)
    await page.getByRole('button', { name: 'Save' }).click()
    await expect(page.locator('[data-sonner-toast]').filter({ hasText: 'API key updated' })).toBeVisible()
  } finally {
    await page.evaluate((id) => fetch(`/api/rl/settings/api-keys/${id}`, { method: 'DELETE' }), keyId)
  }
})
