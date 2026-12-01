import { getServerSession } from 'next-auth'
import { redirect } from 'next/navigation'
import { authOptions } from '@/lib/auth'
import { getSessionApiKey } from '@/lib/server-session'
import Sidebar from '@/components/layout/Sidebar'
import TopBar from '@/components/layout/TopBar'
import AreaNav from '@/components/layout/AreaNav'
import { Suspense } from 'react'
import SessionProvider from '@/components/layout/SessionProvider'
import PasswordChangeGate from '@/components/layout/PasswordChangeGate'
import { PageAccessGate } from '@/components/rbac/PageAccessGate'
import { ThemeProvider } from '@/components/providers/ThemeProvider'
import { Toaster } from 'sonner'

const API_URL =
  process.env.API_URL ?? process.env.NEXT_PUBLIC_API_URL ?? 'http://localhost:8201'

/**
 * Lightweight session probe (GET /auth/me). Returns false if the session key is
 * invalid (401: revoked, expired, user deactivated, access removed), true on
 * success or any non-401 error (fail-open so a network blip doesn't log everyone
 * out).
 */
async function isApiKeyValid(apiKey: string): Promise<boolean> {
  try {
    const res = await fetch(`${API_URL}/auth/me`, {
      headers: { Authorization: `Bearer ${apiKey}` },
      cache: 'no-store',
    })
    return res.status !== 401
  } catch {
    return true // network error — don't force sign-out
  }
}

export default async function DashboardLayout({
  children,
}: {
  children: React.ReactNode
}) {
  const session = await getServerSession(authOptions)
  if (!session) redirect('/login')

  // If the stored API key is stale (DB was wiped / key was revoked),
  // clear the session cookie by signing out and send to login.
  // session.apiKey is only the BFF placeholder; the real key comes from the cookie.
  const apiKey = await getSessionApiKey()
  const valid = apiKey ? await isApiKeyValid(apiKey) : false
  if (!valid) redirect('/api/auth/signout?callbackUrl=/login')

  return (
    <ThemeProvider>
      <SessionProvider session={session}>
        <PasswordChangeGate />
        <a
          href="#main-content"
          className="sr-only focus:not-sr-only focus:fixed focus:left-3 focus:top-3 focus:z-[200] focus:rounded-lg focus:bg-white focus:px-3 focus:py-2 focus:text-sm focus:font-semibold focus:text-blue-800 focus:shadow-lg dark:focus:bg-slate-900 dark:focus:text-blue-200"
        >
          Skip to main content
        </a>
        <div className="flex h-screen overflow-hidden bg-transparent">
          <Sidebar />
          <div className="flex min-w-0 flex-1 flex-col overflow-hidden">
            <TopBar />
            <main id="main-content" tabIndex={-1} className="min-w-0 flex-1 overflow-auto p-3 text-[15px] focus:outline-none sm:p-6">
              <div className="mx-auto w-full max-w-[1600px]">
                <Suspense fallback={null}>
                  <AreaNav />
                </Suspense>
                <PageAccessGate>{children}</PageAccessGate>
              </div>
            </main>
          </div>
        </div>
        <Toaster position="top-right" richColors />
      </SessionProvider>
    </ThemeProvider>
  )
}
