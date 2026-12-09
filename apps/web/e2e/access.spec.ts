import { expect, request, test, type Page } from '@playwright/test'

// Explicit 403 page (review ui-fixes #3, W3.5 #31). A throwaway workspace viewer is created
// through the public API, opens pages its role can't see, and must get the 403 page (what is
// missing, who to ask), not a redirect, an empty state or an error. Pages the viewer may open
// still render. The viewer is removed from the workspace and the org at the end.
// Needs E2E_API_URL (default http://127.0.0.1:8201) and the development bootstrap admin.
const EMAIL = process.env.E2E_EMAIL ?? 'admin@runledger.local'
const PASSWORD = process.env.E2E_PASSWORD ?? 'runledger'
const API = process.env.E2E_API_URL ?? 'http://127.0.0.1:8201'
const VIEWER_PASSWORD = 'Viewer-pass-2026!'

async function signIn(page: Page, email: string, password: string) {
  await page.goto('/login')
  await page.locator('#email').fill(email)
  await page.locator('input[type="password"]').first().fill(password)
  await page.locator('button[type="submit"]').first().click()
  await page.waitForURL((url) => !url.pathname.startsWith('/login'), { timeout: 30_000 })
}

test('a viewer gets an explicit 403 page on admin pages, and normal pages still load', async ({ page }) => {
  test.setTimeout(120_000)
  const api = await request.newContext({ baseURL: API })
  const login = await api.post('/auth/login', { data: { email: EMAIL, password: PASSWORD } })
  expect(login.status(), 'admin signs in to the API').toBe(200)
  const admin = { Authorization: `Bearer ${(await login.json()).api_key}` }

  const email = `w35c-viewer-${Date.now()}@verify.test`
  const invited = await api.post('/users/invite', { headers: admin, data: { email, role: 'viewer', skip_verification: true } })
  expect(invited.status(), await invited.text()).toBe(201)
  const member = await invited.json()
  const userId: string = member.user_id
  try {
    // First sign-in: replace the temporary password through the API, as the user would.
    const first = await api.post('/auth/login', { data: { email, password: member.temporary_password } })
    expect(first.status()).toBe(200)
    const changed = await api.put('/users/me', {
      headers: { Authorization: `Bearer ${(await first.json()).api_key}` },
      data: { current_password: member.temporary_password, password: VIEWER_PASSWORD },
    })
    expect(changed.status(), await changed.text()).toBe(200)

    await signIn(page, email, VIEWER_PASSWORD)

    for (const [path, pageName, needs] of [
      ['/budgets', 'Budgets', 'org billing admin'],
      ['/gateway?tab=routes', 'Model Gateway', 'workspace admin'],
      ['/audit', 'Audit Log', 'org auditor'],
      ['/settings', 'Platform Settings', 'platform admin'],
    ] as const) {
      await page.goto(path)
      expect(new URL(page.url()).pathname, `${path} is not redirected`).toBe(path.split('?')[0])
      const forbidden = page.getByTestId('forbidden-page')
      await expect(forbidden, `${path} shows the 403 page`).toBeVisible()
      await expect(forbidden.getByRole('heading', { level: 1 })).toHaveText(`You don't have access to ${pageName}`)
      await expect(forbidden).toContainText(needs)
      await expect(forbidden).toContainText('workspace viewer')
      await expect(forbidden).toContainText('Who to ask')
    }

    // Pages the viewer can see are not gated.
    await page.goto('/workflows')
    await expect(page.getByTestId('forbidden-page')).toHaveCount(0)
    await expect(page.getByRole('heading', { level: 1 }).first()).toBeVisible()
  } finally {
    await api.delete(`/users/${userId}`, { headers: admin })
    await api.delete(`/org/members/${userId}`, { headers: admin })
    await api.dispose()
  }
})

test('an admin never sees the 403 page on admin pages', async ({ page }) => {
  await signIn(page, EMAIL, PASSWORD)
  for (const path of ['/budgets', '/gateway', '/audit', '/settings']) {
    await page.goto(path)
    await expect(page.getByTestId('forbidden-page'), path).toHaveCount(0)
  }
})
