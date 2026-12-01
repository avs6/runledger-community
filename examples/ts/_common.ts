/**
 * Shared helper for the TypeScript examples (mirrors ../_common.py).
 *
 *   RUNLEDGER_BASE_URL     API / control plane          (default http://localhost:8201)
 *   RUNLEDGER_GATEWAY_URL  gateway runtime (gateway-rs) (default http://localhost:8210)
 *   RUNLEDGER_EMAIL / RUNLEDGER_PASSWORD   a dashboard user, for management calls
 *   RUNLEDGER_API_KEY      optional workspace key for data-plane calls; when unset a
 *                          temporary key is minted with the session and revoked on exit
 *
 * Management calls use the signed-in session (15-minute key, refreshed with the refresh
 * token); SDK, ingest and gateway traffic use the workspace API key.
 */

import { randomUUID } from 'node:crypto'

export const BASE_URL = (process.env['RUNLEDGER_BASE_URL'] ?? 'http://localhost:8201').replace(/\/$/, '')
export const GATEWAY_URL = (process.env['RUNLEDGER_GATEWAY_URL'] ?? 'http://localhost:8210').replace(/\/$/, '')
export const EXAMPLE_PROVIDER = process.env['RUNLEDGER_EXAMPLE_PROVIDER'] ?? 'ollama'
export const EXAMPLE_MODEL = process.env['RUNLEDGER_EXAMPLE_MODEL'] ?? 'llama3'

const cleanups: Array<[string, () => Promise<unknown>]> = []

export function onExit(label: string, fn: () => Promise<unknown>): void {
  cleanups.push([label, fn])
}

export function suffix(): string {
  return randomUUID().slice(0, 6)
}

export function step(title: string): void {
  console.log(`\n── ${title}`)
}

export function check(condition: unknown, message: string): asserts condition {
  if (!condition) throw new Error(message)
}

export async function waitFor<T>(fn: () => Promise<T | undefined | null | false>, timeoutMs = 20_000): Promise<T | undefined> {
  const deadline = Date.now() + timeoutMs
  for (;;) {
    const value = await fn()
    if (value || Date.now() > deadline) return value || undefined
    await new Promise((r) => setTimeout(r, 1000))
  }
}

// ── Management session ───────────────────────────────────────────────────────

interface LoginBody {
  api_key: string
  refresh_token?: string
  access_expires_at?: string
  workspace_id: string
}

export class Session {
  private key = ''
  private refreshToken = ''
  private expiresAt = 0

  static async signIn(email: string, password: string): Promise<Session> {
    const s = new Session()
    const res = await fetch(`${BASE_URL}/auth/login`, {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ email, password }),
    })
    if (!res.ok) throw new Error(`sign-in failed: ${res.status} ${await res.text()}`)
    s.adopt((await res.json()) as LoginBody)
    return s
  }

  private adopt(body: LoginBody): void {
    this.key = body.api_key
    this.refreshToken = body.refresh_token ?? this.refreshToken
    this.expiresAt = body.access_expires_at ? Date.parse(body.access_expires_at) : Date.now() + 15 * 60_000
  }

  private async ensureFresh(): Promise<void> {
    if (this.refreshToken && Date.now() > this.expiresAt - 60_000) {
      const res = await fetch(`${BASE_URL}/auth/refresh`, {
        method: 'POST',
        headers: { 'content-type': 'application/json' },
        body: JSON.stringify({ refresh_token: this.refreshToken }),
      })
      if (!res.ok) throw new Error(`refresh failed: ${res.status}`)
      this.adopt((await res.json()) as LoginBody)
    }
  }

  /** Call the API; throws with the response body unless the status is 2xx. */
  async call<T = any>(method: string, path: string, body?: unknown): Promise<T> {
    await this.ensureFresh()
    const res = await fetch(`${BASE_URL}${path}`, {
      method,
      headers: { authorization: `Bearer ${this.key}`, 'content-type': 'application/json' },
      body: body === undefined ? undefined : JSON.stringify(body),
    })
    if (!res.ok) throw new Error(`${method} ${path} -> ${res.status}: ${(await res.text()).slice(0, 300)}`)
    return (res.status === 204 ? undefined : await res.json()) as T
  }

  async logout(): Promise<void> {
    await fetch(`${BASE_URL}/auth/logout`, { method: 'POST', headers: { authorization: `Bearer ${this.key}` } })
  }
}

let session: Session | undefined
export async function management(): Promise<Session> {
  if (!session) {
    const email = process.env['RUNLEDGER_EMAIL']
    const password = process.env['RUNLEDGER_PASSWORD']
    if (!email || !password) {
      console.error('Set RUNLEDGER_EMAIL and RUNLEDGER_PASSWORD (a dashboard user) for management calls.')
      process.exit(2)
    }
    session = await Session.signIn(email, password)
    const s = session
    onExit('sign out', () => s.logout())
  }
  return session
}

// ── Data plane ───────────────────────────────────────────────────────────────

let key: string | undefined
export async function apiKey(): Promise<string> {
  if (key) return key
  const fromEnv = process.env['RUNLEDGER_API_KEY']
  if (fromEnv && !fromEnv.endsWith('...')) return (key = fromEnv)
  const s = await management()
  const created = await s.call<{ id: string; key: string }>('POST', '/settings/api-keys', { name: `example-ts-${suffix()}` })
  onExit('revoke temporary key', () => s.call('DELETE', `/settings/api-keys/${created.id}`))
  return (key = created.key)
}

/** A gateway route alias for this run (deleted on exit). */
export async function ensureChatRoute(): Promise<string> {
  const s = await management()
  const alias = `examples-chat-${suffix()}`
  const route = await s.call<{ id: string }>('POST', '/gateway/routes', {
    alias,
    provider: EXAMPLE_PROVIDER,
    target_model: EXAMPLE_MODEL,
    priority: 10,
  })
  onExit(`delete route ${alias}`, () => s.call('DELETE', `/gateway/routes/${route.id}`))
  return alias
}

/** The base URL to give an OpenAI-compatible SDK so it talks to the gateway. */
export const openaiBaseURL = `${GATEWAY_URL}/gateway`

/** Run an example: exit 0 on success, 1 on failure; clean-ups always run. */
export function run(main: () => Promise<void>): void {
  main()
    .then(async () => {
      await runCleanups()
      console.log('\nOK')
      process.exit(0)
    })
    .catch(async (err: unknown) => {
      console.error(`\nFAILED: ${err instanceof Error ? err.message : String(err)}`)
      await runCleanups()
      process.exit(1)
    })
}

async function runCleanups(): Promise<void> {
  while (cleanups.length) {
    const [label, fn] = cleanups.pop()!
    try {
      await fn()
    } catch (err) {
      console.log(`   (clean-up '${label}' skipped: ${err instanceof Error ? err.message : err})`)
    }
  }
}
