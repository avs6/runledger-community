import { expect, test, type Page } from '@playwright/test'

// Wave 4 (W4-C): the route's Headroom panel and the recorded-savings displays.
//
// The Headroom runtime (compiler stage, gateway_requests columns, decision trace) is W4-A's;
// where a check needs a value only that runtime produces, the BFF response is fulfilled with
// the shared contract's shape (page.route), so the UI is checked against the contract on any
// stack. Throwaway data (one route) is created through the BFF and deleted at the end.
const EMAIL = process.env.E2E_EMAIL ?? 'admin@runledger.local'
const PASSWORD = process.env.E2E_PASSWORD ?? 'runledger'

async function signIn(page: Page) {
  await page.goto('/login')
  await page.locator('#email').fill(EMAIL)
  await page.locator('input[type="password"]').first().fill(PASSWORD)
  await page.locator('button[type="submit"]').first().click()
  await page.waitForURL((url) => !url.pathname.startsWith('/login'), { timeout: 30_000 })
}

async function bff<T>(page: Page, method: string, path: string, body?: unknown): Promise<{ status: number; body: T }> {
  return page.evaluate(
    async ({ method, path, body }) => {
      const r = await fetch(`/api/rl${path}`, {
        method,
        headers: { 'Content-Type': 'application/json' },
        body: body === undefined ? undefined : JSON.stringify(body),
      })
      const text = await r.text()
      return { status: r.status, body: text ? JSON.parse(text) : null }
    },
    { method, path, body },
  )
}

test('route Headroom panel: settings, validation, preview, no retired stages', async ({ page }) => {
  await signIn(page)
  const alias = `e2e-headroom-${Date.now().toString(36)}`
  const created = await bff<{ id: string }>(page, 'POST', '/gateway/routes', {
    alias,
    provider: 'openai',
    target_model: 'gpt-4o-mini',
    context_compiler_enabled: true,
    context_compiler_config: { headroom: { enabled: false } },
  })
  expect(created.status, JSON.stringify(created.body)).toBe(201)
  try {
    await page.goto(`/gateway?tab=routes&routeq=${alias}`, { waitUntil: 'networkidle' })

    // Retired stages are gone from the create form.
    await page.getByRole('button', { name: 'Add Route' }).click()
    await page.locator('#context-compiler').check()
    await expect(page.getByText('Prompt compression (LLMLingua-2)')).toHaveCount(0)
    await expect(page.locator('#compress')).toHaveCount(0)
    await expect(page.getByRole('group', { name: 'Headroom token saving' }).first()).toBeVisible()
    await page.getByRole('button', { name: 'Cancel' }).first().click()

    // Edit the throwaway route: Headroom section with the contract's defaults.
    await page.getByRole('button', { name: `Edit route ${alias}` }).click()
    const panel = page.getByRole('group', { name: 'Headroom token saving' })
    await expect(panel).toBeVisible()
    await page.locator('#route-edit-headroom-enabled').check()
    const mode = page.locator('#route-edit-headroom-mode')
    await expect(mode).toHaveValue('cache')
    await expect(page.locator('#route-edit-headroom-mode-help')).toContainText('prompt cache')
    await mode.selectOption('agent')
    await expect(page.locator('#route-edit-headroom-mode-help')).toContainText('Lossless')
    await mode.selectOption('token')
    await expect(page.locator('#route-edit-headroom-kompress')).toBeChecked()
    await expect(page.locator('#route-edit-headroom-protect')).toHaveValue('2')
    await expect(page.locator('#route-edit-headroom-min-tokens')).toHaveValue('500')
    await expect(page.locator('#route-edit-headroom-lossless')).not.toBeChecked()
    const verbosity = page.locator('#route-edit-headroom-verbosity')
    await expect(verbosity).not.toBeChecked()
    await expect(page.locator('#route-edit-headroom-verbosity-help')).toContainText('Changes model behaviour')

    // Inline validation (useFormErrors / FieldError): focus moves to the bad field.
    const minTokens = page.locator('#route-edit-headroom-min-tokens')
    await minTokens.fill('2000000')
    await page.getByRole('button', { name: 'Save changes' }).click()
    await expect(minTokens).toHaveAttribute('aria-invalid', 'true')
    await expect(page.locator('#route-edit-headroom-min-tokens-error')).toContainText('between 0 and 1,000,000')
    await expect(minTokens).toBeFocused()
    await minTokens.fill('800')
    await expect(minTokens).not.toHaveAttribute('aria-invalid', 'true')

    // Preview on a sample request: the panel sends the unsaved config; the runtime's answer
    // is fulfilled with the contract shape (W4-A's compiler is not required here).
    let sent: Record<string, unknown> | null = null
    await page.route('**/api/rl/gateway/routes/preview', async (route) => {
      sent = route.request().postDataJSON()
      await route.fulfill({
        json: {
          alias, decision_reason: 'priority', policy_type: null, selected_route_id: created.body.id,
          est_input_tokens: 1200, est_output_tokens: 256, est_cost_usd: '0.00030000', p50_latency_ms: null,
          fallback_aliases: [], candidates: [], warnings: [],
          headroom: {
            status: 'applied', mode: 'token', reason: null, tokens_before: 1800, tokens_after: 1100,
            tokens_saved: 700, cost_saved_usd: '0.00010500', config: {},
          },
        },
      })
    })
    await panel.getByText('Preview on a sample request').click()
    await panel.getByRole('button', { name: 'Preview' }).click()
    const result = panel.getByTestId('headroom-preview')
    await expect(result).toBeVisible()
    await expect(result).toContainText('Applied')
    await expect(result).toContainText('1,800 → 1,100')
    await expect(result).toContainText('700 tokens (39%)')
    await expect(result).toContainText('decision.headroom')
    expect(sent).not.toBeNull()
    expect((sent as unknown as { include_headroom: boolean }).include_headroom).toBe(true)
    expect((sent as unknown as { headroom: Record<string, unknown> }).headroom).toMatchObject({ enabled: true, mode: 'token', min_tokens: 800, verbosity_steering: false })
    await page.unroute('**/api/rl/gateway/routes/preview')

    // Save: the route keeps the Headroom config (merge mode, only the headroom key changes).
    await page.getByRole('button', { name: 'Save changes' }).click()
    await page.getByRole('button', { name: 'Save change', exact: true }).click()
    await expect.poll(async () => {
      const r = await bff<{ context_compiler_config: { headroom?: Record<string, unknown> } }>(page, 'GET', `/gateway/routes/${created.body.id}`)
      return r.body?.context_compiler_config?.headroom ?? null
    }).toMatchObject({ enabled: true, mode: 'token', min_tokens: 800 })
  } finally {
    await bff(page, 'DELETE', `/gateway/routes/${created.body.id}`)
  }
})

test('recorded Headroom savings: FinOps savings card and the request explorer', async ({ page }) => {
  await signIn(page)

  // FinOps savings page (server-rendered): the Headroom card is always labelled as recorded.
  await page.goto('/cost-savings?scope=workspace&tab=savings', { waitUntil: 'networkidle' })
  const card = page.getByTestId('headroom-recorded-savings')
  await expect(card).toBeVisible()
  await expect(card).toContainText('Recorded savings, not modelled')
  await expect(card.getByRole('heading', { name: 'Headroom token saving' })).toBeVisible()

  // The savings API carries the headroom block with its basis.
  const savings = await bff<{ headroom?: { basis: string; tokens_saved: number } }>(page, 'GET', '/analytics/savings')
  expect(savings.status).toBe(200)
  expect(savings.body.headroom?.basis).toBe('recorded')

  // Request explorer (client DataTable): the Headroom column renders the contract's fields.
  await page.route(/\/api\/rl\/analytics\/request-explorer\?/, async (route) => {
    await route.fulfill({
      headers: { 'X-Total-Count': '1', 'X-Has-More': 'false' },
      json: {
        items: [{
          id: 'pc-1', run_id: '00000000-0000-4000-8000-000000000001', provider: 'openai', model: 'gpt-4o-mini',
          intent: null, feature_tag: 'support', end_user_id: null, cost_usd: '0.0012', baseline_cost_usd: null,
          savings_usd: null, optimization_applied: null, input_tokens: 1100, output_tokens: 80, latency_ms: 900,
          status: 'success', created_at: new Date().toISOString(), tags: [],
          headroom_status: 'applied', headroom_mode: 'cache', headroom_reason: null,
          headroom_tokens_saved: 700, headroom_cost_saved_usd: '0.000105',
        }],
        total: 1, page: 1, page_size: 10,
      },
    })
  })
  await page.goto('/runs?tab=requests', { waitUntil: 'networkidle' })
  const table = page.getByRole('table', { name: 'Requests', exact: true })
  await expect(table.getByRole('columnheader', { name: 'Headroom saved', exact: true })).toBeVisible()
  await expect(table).toContainText('Applied')
  await expect(table).toContainText('700')
  await expect(page.locator('#rx-headroom')).toBeVisible()

  // Sorting by the column asks the API for the server-side Headroom sort.
  const sorted = page.waitForRequest((r) => r.url().includes('/analytics/request-explorer') && r.url().includes('sort=headroom_tokens_saved'))
  await table.getByRole('columnheader', { name: 'Headroom saved', exact: true }).getByRole('button').click()
  await sorted
})
