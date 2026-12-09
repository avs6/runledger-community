// Global setup: wait until the API and the web app answer before any spec runs.
//
// Right after the API container is recreated it hangs up for a few seconds. A sign-in submitted
// then shows the error and stays on /login, so specs failed with a 30 s waitForURL timeout
// (the W4 "access.spec sign-in flake"). This waits up to E2E_READY_TIMEOUT_MS (default 120 s)
// for the API's /health/ready and the web app's /login to return 200, then runs the optional
// traffic seed.
import seedTraffic from './seed-traffic'

const API = process.env.E2E_API_URL ?? 'http://127.0.0.1:8201'
const WEB = process.env.E2E_BASE_URL ?? 'http://localhost:3201'

async function answers(url: string): Promise<boolean> {
  try {
    const res = await fetch(url, { redirect: 'manual', signal: AbortSignal.timeout(5_000) })
    return res.status === 200
  } catch {
    return false
  }
}

export default async function waitReady() {
  const deadline = Date.now() + Number(process.env.E2E_READY_TIMEOUT_MS ?? 120_000)
  const targets = [`${API}/health/ready`, `${WEB}/login`]
  for (const url of targets) {
    while (!(await answers(url))) {
      if (Date.now() > deadline) throw new Error(`${url} did not answer 200 before the e2e run`)
      await new Promise((r) => setTimeout(r, 1_000))
    }
  }
  if (process.env.E2E_SEED_TRAFFIC) await seedTraffic()
}
