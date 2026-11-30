import { defineConfig, devices } from '@playwright/test'

// Smoke tests against a running stack (review Wave 0.5). Locally: docker compose up, then
// `npm run e2e`. Point E2E_BASE_URL elsewhere to test another environment you own.
export default defineConfig({
  testDir: './e2e',
  // E2E_SEED_TRAFFIC=1 fills a throwaway stack with realistic traffic through the public APIs
  // before the run (e2e/fixtures/seed-traffic.ts; needs E2E_API_URL and E2E_GATEWAY_URL).
  globalSetup: process.env.E2E_SEED_TRAFFIC ? './e2e/fixtures/seed-traffic.ts' : undefined,
  timeout: 60_000,
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? [['github'], ['list']] : 'list',
  use: {
    baseURL: process.env.E2E_BASE_URL ?? 'http://localhost:3201',
    trace: 'retain-on-failure',
  },
  projects: [{ name: 'chromium', use: { ...devices['Desktop Chrome'] } }],
})
