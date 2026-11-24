import type { ReactNode } from 'react'
import { notFound } from 'next/navigation'
import { getServerSession } from 'next-auth'
import { authOptions } from '@/lib/auth'
import { canSeeDesignSystem } from '@/lib/build-flags'

export const dynamic = 'force-dynamic'

/**
 * Hides the internal design-system reference from customer builds (ui-fixes #10):
 * a 404 unless this is a development build, the build set
 * NEXT_PUBLIC_ENABLE_DESIGN_SYSTEM=true, or the viewer is a platform admin.
 */
export default async function DesignSystemLayout({ children }: { children: ReactNode }) {
  const session = await getServerSession(authOptions)
  const isPlatformAdmin = Boolean((session as { isPlatformAdmin?: boolean } | null)?.isPlatformAdmin)
  if (!canSeeDesignSystem(isPlatformAdmin)) notFound()
  return <>{children}</>
}
