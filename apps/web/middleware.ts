import { encode, getToken } from 'next-auth/jwt'
import { NextResponse, type NextRequest } from 'next/server'
import { needsRefresh, refreshAccessToken, signedOut } from '@/lib/session-refresh'

// Public routes: landing, login, first-run setup, email verification, password reset and
// SSO callbacks. Every other page requires a session (NextAuth's withAuth did this before;
// it can't refresh tokens, so this middleware does both).
const PUBLIC_PAGE = /^\/(?:$|login|setup|verify-email|forgot-password|reset-password|auth\/oidc|auth\/oauth2)(?:\/|$)/

const COOKIE_NAMES = ['__Secure-next-auth.session-token', 'next-auth.session-token']
// The NextAuth cookie's lifetime (lib/auth.ts SESSION_MAX_AGE_SECONDS).
const SESSION_MAX_AGE_SECONDS = 7 * 24 * 60 * 60

function sessionCookieName(request: NextRequest): string {
  const existing = COOKIE_NAMES.find((name) => request.cookies.has(name))
  if (existing) return existing
  const secure = (process.env.NEXTAUTH_URL ?? '').startsWith('https://') || request.nextUrl.protocol === 'https:'
  return secure ? COOKIE_NAMES[0] : COOKIE_NAMES[1]
}

/**
 * Keeps the dashboard's short-lived API access key fresh (review P-06). When the key in
 * the session cookie is about to expire, the refresh token (also in the cookie) buys a
 * new one from POST /auth/refresh; the new cookie goes to the browser and to this
 * request's downstream handlers (BFF proxy, server components), so they use the new key.
 */
export async function middleware(request: NextRequest) {
  const { pathname } = request.nextUrl
  const isApi = pathname.startsWith('/api/')
  const secret = process.env.NEXTAUTH_SECRET

  let token = await getToken({ req: request, secret })
  let newCookie: string | null = null
  let clearCookie = false
  if (token && secret && needsRefresh(token)) {
    const outcome = await refreshAccessToken(token)
    if (outcome.status === 'refreshed') {
      token = outcome.token
      newCookie = await encode({ token, secret, maxAge: SESSION_MAX_AGE_SECONDS })
    } else if (outcome.status === 'expired') {
      token = signedOut(token)
      clearCookie = true
    }
  }

  if (!isApi && !PUBLIC_PAGE.test(pathname) && !token?.apiKey) {
    const login = new URL('/login', request.url)
    login.searchParams.set('callbackUrl', `${pathname}${request.nextUrl.search}`)
    const redirect = NextResponse.redirect(login)
    if (clearCookie) redirect.cookies.delete(sessionCookieName(request))
    return redirect
  }

  if (!newCookie && !clearCookie) return NextResponse.next()

  const name = sessionCookieName(request)
  // Downstream handlers read the refreshed cookie from the request headers.
  const forwarded = new Headers(request.headers)
  const others = request.cookies
    .getAll()
    .filter((c) => !COOKIE_NAMES.some((n) => c.name === n || c.name.startsWith(`${n}.`)))
    .map((c) => `${c.name}=${c.value}`)
  if (newCookie) others.push(`${name}=${newCookie}`)
  forwarded.set('cookie', others.join('; '))
  const response = NextResponse.next({ request: { headers: forwarded } })
  if (newCookie) {
    response.cookies.set(name, newCookie, {
      httpOnly: true,
      sameSite: 'lax',
      path: '/',
      secure: name.startsWith('__Secure-'),
      maxAge: SESSION_MAX_AGE_SECONDS,
    })
  } else {
    response.cookies.delete(name)
  }
  return response
}

export const config = {
  // NextAuth's own routes (/api/auth) refresh in the jwt callback; /api/setup and the
  // vendored public libraries under /vendor (Redoc for /api-docs, W2-D) are public.
  matcher: ['/((?!api/auth|api/setup|vendor/|_next/static|_next/image|favicon.ico).*)'],
}
