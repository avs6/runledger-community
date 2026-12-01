'use client'

import Link from 'next/link'
import { usePathname } from 'next/navigation'
import { useSession } from 'next-auth/react'
import { ShieldOff } from 'lucide-react'
import { pageAccess } from '@/lib/nav'
import { docsUrl } from '@/lib/docs'
import { useRole, type RoleContext } from './useRole'

const TENANT_ROLE_LABELS: Record<string, string> = {
  org_admin: 'org admin',
  org_manager: 'org manager',
  org_member: 'org member',
  org_billing_admin: 'org billing admin',
  org_auditor: 'org auditor',
}

const WORKSPACE_ROLE_LABELS: Record<string, string> = {
  workspace_admin: 'workspace admin',
  workspace_editor: 'workspace editor',
  workspace_contributor: 'workspace contributor',
  member: 'workspace editor',
  viewer: 'workspace viewer',
}

function describeRoles(r: RoleContext): string {
  const parts: string[] = []
  if (r.workspaceRole) parts.push(WORKSPACE_ROLE_LABELS[r.workspaceRole] ?? r.workspaceRole)
  if (r.tenantRole) parts.push(TENANT_ROLE_LABELS[r.tenantRole] ?? r.tenantRole)
  return parts.length ? parts.join(' and ') : 'no workspace role'
}

/**
 * Explicit 403 for dashboard pages the signed-in role can't open (review ui-fixes #3,
 * W3.5 #31). The rule is the nav model's (lib/nav.ts `visible`), so a page is forbidden here
 * exactly when the sidebar hides it, and the API refuses its data with 403 as well. Instead
 * of a redirect or an empty page, it says what is missing and who can grant it.
 */
export function PageAccessGate({ children }: { children: React.ReactNode }) {
  const pathname = usePathname()
  const roles = useRole()
  const { status } = useSession()
  // Until the session has loaded, roles read as "none": don't flash a 403 at an admin.
  if (status !== 'authenticated') return <>{children}</>
  const access = pageAccess(pathname, roles)
  if (access.allowed) return <>{children}</>
  return <Forbidden page={access.match.item.label} area={access.match.area.label} requires={access.match.item.requires} roles={roles} />
}

export function Forbidden({
  page,
  area,
  requires,
  roles,
}: {
  page: string
  area: string
  requires?: string
  roles: RoleContext
}) {
  const askOrg = roles.isOrgElevated ? 'a platform admin' : 'a workspace admin or an org admin'
  return (
    <section
      aria-labelledby="forbidden-title"
      data-testid="forbidden-page"
      className="mx-auto mt-6 max-w-xl rounded-2xl border border-slate-200 bg-white p-6 shadow-sm dark:border-slate-700 dark:bg-slate-900"
    >
      <div className="flex items-start gap-3">
        <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-amber-100 text-amber-700 dark:bg-amber-900/40 dark:text-amber-300">
          <ShieldOff className="h-5 w-5" aria-hidden="true" />
        </span>
        <div className="min-w-0">
          <p className="text-xs font-semibold uppercase tracking-wider text-slate-500 dark:text-slate-400">403 · Not allowed</p>
          <h1 id="forbidden-title" className="mt-0.5 text-xl font-semibold text-slate-900 dark:text-white">
            You don&apos;t have access to {page}
          </h1>
        </div>
      </div>
      <dl className="mt-4 space-y-3 text-sm">
        <div>
          <dt className="font-medium text-slate-900 dark:text-white">What&apos;s missing</dt>
          <dd className="mt-0.5 text-slate-600 dark:text-slate-300">
            {area} › {page} is for {requires ?? 'another role'}. You&apos;re signed in as {describeRoles(roles)}.
          </dd>
        </div>
        <div>
          <dt className="font-medium text-slate-900 dark:text-white">Who to ask</dt>
          <dd className="mt-0.5 text-slate-600 dark:text-slate-300">
            Ask {askOrg} in your organization to change your role (Admin › Users). The role takes effect the next time you sign in.
          </dd>
        </div>
      </dl>
      <div className="mt-5 flex flex-wrap gap-2 text-sm">
        <Link href="/workflows" className="rounded-lg bg-indigo-600 px-3 py-1.5 font-medium text-white hover:bg-indigo-700">
          Go to Workflows
        </Link>
        <a
          href={docsUrl('governance/rbac.mdx')}
          target="_blank"
          rel="noreferrer"
          className="rounded-lg border border-slate-200 px-3 py-1.5 font-medium text-slate-700 hover:bg-slate-50 dark:border-slate-700 dark:text-slate-200 dark:hover:bg-slate-800"
        >
          Roles and permissions<span className="sr-only"> (opens in a new tab)</span>
        </a>
      </div>
    </section>
  )
}
