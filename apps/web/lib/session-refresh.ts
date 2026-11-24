/**
 * Short-lived dashboard access keys (review P-06).
 *
 * Sign-in returns a short-lived access key (15 min by default) and a refresh token. Both
 * live only in the encrypted, httpOnly NextAuth JWT cookie. Before the access key
 * expires, `middleware.ts` (every page and /api/rl request) and the NextAuth `jwt`
 * callback trade the refresh token for a new access key at POST /auth/refresh. A
 * stolen access key value stops working within minutes; logout revokes the session,
 * which kills the refresh token and every access key minted from it.
 *
 * Runs in the Edge runtime (middleware) and in Node (NextAuth), so it uses fetch only.
 */
import type { JWT } from 'next-auth/jwt'

const API_URL = (process.env.API_URL ?? process.env.NEXT_PUBLIC_API_URL ?? 'http://localhost:8201').replace(/\/$/, '')

/** Refresh this long before the access key expires, so in-flight requests don't race it. */
export const REFRESH_LEEWAY_MS = 60_000

export function needsRefresh(token: JWT | null | undefined, now = Date.now()): boolean {
  if (!token?.apiKey || !token.refreshToken) return false
  const expires = typeof token.accessExpiresAt === 'number' ? token.accessExpiresAt : 0
  return expires - REFRESH_LEEWAY_MS <= now
}

export function expiryMs(value: unknown): number | undefined {
  if (typeof value !== 'string' && typeof value !== 'number') return undefined
  const ms = typeof value === 'number' ? value : Date.parse(value)
  return Number.isFinite(ms) ? ms : undefined
}

export type RefreshOutcome =
  | { status: 'refreshed'; token: JWT }
  | { status: 'expired' } // the API refused the refresh token: the session is over
  | { status: 'unavailable' } // network / server error: keep the token and try later

/** Trade the token's refresh token for a new access key. Never throws. */
export async function refreshAccessToken(token: JWT): Promise<RefreshOutcome> {
  if (!token.refreshToken) return { status: 'expired' }
  try {
    const res = await fetch(`${API_URL}/auth/refresh`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ refresh_token: token.refreshToken }),
      cache: 'no-store',
    })
    if (res.status === 401 || res.status === 403) return { status: 'expired' }
    if (!res.ok) return { status: 'unavailable' }
    const data = (await res.json()) as { api_key?: string; access_expires_at?: string }
    if (!data.api_key) return { status: 'unavailable' }
    return {
      status: 'refreshed',
      token: { ...token, apiKey: data.api_key, accessExpiresAt: expiryMs(data.access_expires_at) },
    }
  } catch {
    return { status: 'unavailable' }
  }
}

/** A token with the session removed (the user is signed out on their next request). */
export function signedOut(token: JWT): JWT {
  const rest = { ...token }
  delete rest.apiKey
  delete rest.refreshToken
  delete rest.accessExpiresAt
  return rest
}
