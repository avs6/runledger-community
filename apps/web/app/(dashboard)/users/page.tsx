'use client'

import { Modal as SharedModal } from '@/components/ui/modal'
import { Time } from '@/components/ui/time'
import { useCallback, useEffect, useMemo, useState, type FormEvent, type ReactNode } from 'react'
import { useSession } from 'next-auth/react'
import { toast } from 'sonner'
import {
  CheckCircle2,
  Circle,
  KeyRound,
  DollarSign,
  LogOut,
  Pencil,
  RefreshCw,
  Search,
  Shield,
  Trash2,
  UserPlus,
  Users,
  X,
} from 'lucide-react'
import { useRole } from '@/components/rbac/useRole'
import { useConfirm } from '@/components/ui/confirm-dialog'
import { useFormErrors } from '@/lib/form-errors'
import { FieldError } from '@/components/ui/field-error'
import { LoadStatus } from '@/components/ui/load-status'
import {
  createOrgUser,
  listOrgUsers,
  updateOrgUser,
  getAccessGroups,
  addAccessGroupMember,
  apiErrorMessage,
  revokeUserSessionsInOrg,
  type OrgUser, API_URL } from '@/lib/api'

const apiBase = API_URL // BFF proxy in the browser (review P-06)

const inputCls =
  'rounded-lg border border-slate-300 bg-white/90 px-3 py-1.5 text-sm text-slate-800 placeholder:text-slate-400 shadow-sm shadow-slate-200/40 focus:outline-none focus:ring-2 focus:ring-blue-500/30 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100 dark:shadow-slate-800/30'
const TABLE_HEAD =
  'px-4 py-3 text-left text-xs font-semibold uppercase tracking-[0.12em] text-slate-600 dark:text-slate-400'

function Avatar({ name, email }: { name: string | null; email: string }) {
  const initial = ((name ?? email)[0] ?? '?').toUpperCase()
  return (
    <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-gradient-to-br from-blue-500 to-slate-600 text-xs font-bold text-white">
      {initial}
    </div>
  )
}

function StatusBadge({ active }: { active: boolean }) {
  return (
    <span className={`inline-flex items-center gap-1.5 rounded-full px-2 py-0.5 text-xs font-medium ${
      active
        ? 'bg-emerald-100 text-emerald-700 dark:bg-emerald-500/20 dark:text-emerald-400'
        : 'bg-slate-100 text-slate-500 dark:bg-slate-800 dark:text-slate-400'
    }`}>
      <span className={`h-1.5 w-1.5 rounded-full ${active ? 'bg-emerald-500' : 'bg-slate-400'}`} />
      {active ? 'Active' : 'Inactive'}
    </span>
  )
}

export default function UsersPage() {
  const { confirm, dialog: confirmDialog } = useConfirm()
  const { data: session } = useSession()
  const apiKey = (session as { apiKey?: string } | null)?.apiKey ?? ''
  const { isOrgElevated } = useRole()
  const canManage = isOrgElevated

  const [users, setUsers] = useState<OrgUser[]>([])
  const [loading, setLoading] = useState(true)
  const [search, setSearch] = useState('')

  const [showCreate, setShowCreate] = useState(false)
  const [cEmail, setCEmail] = useState('')
  const createErrors = useFormErrors({ email: 'user-new-email', full_name: 'user-new-name', password: 'users-temporary-password-leave-blank-to-genera' })
  const [cName, setCName] = useState('')
  const [cPassword, setCPassword] = useState('')
  const [cSkipVerify, setCSkipVerify] = useState(false)
  const [issuedPassword, setIssuedPassword] = useState<{ email: string; password: string } | null>(null)
  const [cSelectedGroupIds, setCSelectedGroupIds] = useState<string[]>([])
  const [accessGroups, setAccessGroups] = useState<{ id: string; name: string }[]>([])
  const [creating, setCreating] = useState(false)

  const [editing, setEditing] = useState<OrgUser | null>(null)
  const [eName, setEName] = useState('')
  const editErrors = useFormErrors({ full_name: 'users-full-name', password: 'users-temporary-password-leave-blank-to-keep-t' })
  const [ePassword, setEPassword] = useState('')
  const [saving, setSaving] = useState(false)

  const load = useCallback(async () => {
    if (!apiKey || !canManage) {
      setLoading(false)
      return
    }
    setLoading(true)
    try {
      const [uList, agRes] = await Promise.all([
        listOrgUsers(apiKey),
        getAccessGroups(apiKey).catch(() => ({ items: [], total: 0 })),
      ])
      setUsers(uList)
      setAccessGroups(agRes.items || [])
    } catch (err) {
      toast.error(err instanceof Error ? err.message : 'Failed to load users')
    } finally {
      setLoading(false)
    }
  }, [apiKey, canManage])

  useEffect(() => { load() }, [load])

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase()
    if (!q) return users
    return users.filter(
      (u) => u.email.toLowerCase().includes(q) || (u.full_name ?? '').toLowerCase().includes(q)
    )
  }, [users, search])

  async function handleCreate(e: FormEvent) {
    e.preventDefault()
    if (!createErrors.check({ email: !/^\S+@\S+\.\S+$/.test(cEmail.trim()) && 'Enter an email address, like name@example.com' })) return
    setCreating(true)
    try {
      const u = await createOrgUser(apiKey, {
        email: cEmail.trim(),
        full_name: cName.trim() || null,
        temporary_password: cPassword.trim() || null,
        skip_verification: cSkipVerify,
      })
      if (cSelectedGroupIds.length > 0) {
        await Promise.allSettled(
          cSelectedGroupIds.map((groupId) =>
            addAccessGroupMember(apiKey, groupId, { user_id: u.id })
          )
        )
      }
      setUsers((prev) => [...prev, u])
      setShowCreate(false)
      if (u.temporary_password) setIssuedPassword({ email: u.email, password: u.temporary_password })
      setCEmail('')
      setCName('')
      setCPassword('')
      setCSkipVerify(false)
      setCSelectedGroupIds([])
      toast.success(
        `User ${u.email} created${cSelectedGroupIds.length > 0 ? ` and added to ${cSelectedGroupIds.length} Access Group(s)` : ''}.`
      )
    } catch (err) {
      createErrors.fail(err, 'Failed to create user')
    } finally {
      setCreating(false)
    }
  }

  function openEdit(u: OrgUser) {
    setEditing(u)
    setEName(u.full_name ?? '')
    setEPassword('')
  }

  async function handleSaveEdit(e: FormEvent) {
    e.preventDefault()
    if (!editing) return
    setSaving(true)
    try {
      const body: { full_name?: string; password?: string } = {}
      if (eName !== (editing.full_name ?? '')) body.full_name = eName
      if (ePassword.trim()) body.password = ePassword.trim()
      const u = await updateOrgUser(apiKey, editing.id, body)
      setUsers((prev) => prev.map((x) => (x.id === u.id ? u : x)))
      setEditing(null)
      toast.success('User updated')
    } catch (err) {
      editErrors.fail(err, 'Failed to update user')
    } finally {
      setSaving(false)
    }
  }

  async function toggleField(u: OrgUser, field: 'is_active' | 'email_verified') {
    const next = !u[field]
    const question =
      field === 'is_active'
        ? next
          ? `Reactivate ${u.email}?`
          : `Deactivate ${u.email}? They will be signed out everywhere and cannot sign in.`
        : next
          ? `Mark ${u.email} as verified without an email confirmation?`
          : `Mark ${u.email} as unverified? They will not be able to sign in until they verify.`
    if (!(await confirm({ title: question, confirmLabel: field === 'is_active' ? (next ? 'Reactivate' : 'Deactivate') : (next ? 'Mark verified' : 'Mark unverified'), destructive: !next }))) return
    try {
      const updated = await updateOrgUser(apiKey, u.id, { [field]: next })
      setUsers((prev) => prev.map((x) => (x.id === updated.id ? updated : x)))
    } catch (err) {
      toast.error(apiErrorMessage(err, 'Update failed'))
    }
  }

  async function handleSignOutEverywhere(u: OrgUser) {
    if (!(await confirm({ title: `Sign ${u.email} out of every workspace in this organization?`, confirmLabel: 'Sign out everywhere', destructive: true }))) return
    try {
      const res = await revokeUserSessionsInOrg(apiKey, u.id)
      toast.success(`Signed out ${res.revoked} session(s)`)
    } catch (err) {
      toast.error(apiErrorMessage(err, 'Could not sign the user out'))
    }
  }

  async function handleRemove(u: OrgUser) {
    if (!(await confirm({ title: `Remove ${u.email} from this organization?`, confirmLabel: 'Remove', destructive: true }))) return
    try {
      const res = await fetch(`${apiBase}/org/members/${u.id}`, {
        method: 'DELETE',
        headers: { Authorization: `Bearer ${apiKey}` },
      })
      if (!res.ok && res.status !== 204) throw new Error('remove failed')
      setUsers((prev) => prev.filter((x) => x.id !== u.id))
      toast.success('Removed from organization')
    } catch {
      toast.error('Failed to remove user')
    }
  }

  if (!canManage) {
    return (
      <div className="p-8">
        <h1 className="font-display text-2xl font-semibold tracking-[-0.04em] text-slate-950 dark:text-white">Users</h1>
        <p className="mt-4 text-sm text-slate-500 dark:text-slate-400">User management requires organization admin or manager access.</p>
      </div>
    )
  }

  return (
    <div className="space-y-5">
      {/* Hero card */}
      <div className="rounded-2xl border border-slate-200 bg-white/90 p-5 shadow-sm dark:border-slate-800 dark:bg-slate-900/80">
        <div className="flex items-start justify-between gap-4">
          <div className="flex items-start gap-3">
            <div className="rounded-xl bg-blue-100 p-2 ring-1 ring-blue-200 dark:bg-blue-500/20 dark:ring-blue-500/30">
              <Users className="h-5 w-5 text-blue-600 dark:text-blue-400" />
            </div>
            <div>
              <h1 className="text-2xl font-semibold tracking-tight text-slate-950 dark:text-white">Users</h1>
              <p className="mt-0.5 text-sm text-slate-500 dark:text-slate-400">
                Your organization&apos;s people. Create a user here, then add them to workspaces to grant access.
              </p>
            </div>
          </div>
          <div className="flex items-center gap-2">
            <button
              onClick={() => setShowCreate(true)}
              className="inline-flex items-center gap-2 rounded-lg bg-blue-600 px-3 py-2 text-sm font-medium text-white shadow-sm shadow-blue-500/20 hover:bg-blue-700"
            >
              <UserPlus className="h-4 w-4" /> New User
            </button>
            <button aria-label="Refresh" onClick={load} className="rounded-lg border border-slate-300 bg-white/70 p-2 text-slate-500 hover:bg-white dark:border-slate-700 dark:bg-slate-800 dark:hover:bg-slate-700">
              <RefreshCw aria-hidden="true" className="h-4 w-4" />
            </button>
          </div>
        </div>

        {/* Search bar inside hero */}
        <div className="relative mt-4 max-w-sm">
          <Search className="absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-slate-400" />
          <input aria-label="Search users" value={search} onChange={(e) => setSearch(e.target.value)} placeholder={`Search ${users.length} users...`} className={`${inputCls} w-full pl-8`} />
        </div>
      </div>

      <LoadStatus label="Users" loading={loading} empty={filtered.length === 0} count={filtered.length} />
      <div role="region" aria-label="Users (scrollable)" aria-busy={loading || undefined} tabIndex={0} className="overflow-x-auto rounded-xl border border-slate-300 bg-white/75 shadow-sm shadow-slate-300/30 dark:border-slate-700 dark:bg-slate-900">
        <table aria-label="Users" className="w-full text-sm">
          <thead className="bg-slate-100/80 dark:bg-slate-800/80">
            <tr>
              <th className={TABLE_HEAD}>User</th>
              <th className={TABLE_HEAD}>Org role</th>
              <th className={TABLE_HEAD}>Verified</th>
              <th className={TABLE_HEAD}>Status</th>
              <th className={TABLE_HEAD}>Last login</th>
              <th className={TABLE_HEAD} />
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-200 dark:divide-slate-700">
            {loading ? (
              <tr><td colSpan={6} className="px-4 py-8 text-center text-slate-400">Loading...</td></tr>
            ) : filtered.length === 0 ? (
              <tr><td colSpan={6} className="px-4 py-8 text-center text-slate-400">No users. Create one to get started.</td></tr>
            ) : filtered.map((u) => (
              <tr key={u.id} className="hover:bg-blue-50/60 dark:hover:bg-slate-800/60">
                <td className="px-4 py-3">
                  <div className="flex items-center gap-3">
                    <Avatar name={u.full_name} email={u.email} />
                    <div>
                      <div className="font-medium text-slate-900 dark:text-white">{u.full_name ?? '-'}</div>
                      <div className="text-xs text-slate-500">{u.email}</div>
                    </div>
                  </div>
                </td>
                <td className="px-4 py-3">
                  <span className="inline-flex items-center gap-1 rounded-full bg-slate-100 px-2 py-0.5 text-xs text-slate-600 dark:bg-slate-800 dark:text-slate-300">
                    {u.org_role === 'org_admin' && <Shield className="h-3 w-3" />}
                    {(u.org_role ?? 'org_member').replace('org_', '')}
                  </span>
                </td>
                <td className="px-4 py-3">
                  <button
                    onClick={() => toggleField(u, 'email_verified')}
                    disabled={u.can_manage_identity === false}
                    title={u.can_manage_identity === false ? 'Account is managed outside this organization' : 'Toggle verification'}
                    aria-label={`Toggle email verification for ${u.email}`}
                    className={`inline-flex items-center gap-1 text-xs disabled:cursor-not-allowed disabled:opacity-60 ${u.email_verified ? 'text-emerald-600' : 'text-slate-400 hover:text-slate-600'}`}
                  >
                    {u.email_verified ? <CheckCircle2 className="h-4 w-4" /> : <Circle className="h-4 w-4" />}
                    {u.email_verified ? 'Verified' : 'Unverified'}
                  </button>
                </td>
                <td className="px-4 py-3">
                  {u.org_status === 'invited' ? (
                    <span className="inline-flex rounded-full bg-amber-100 px-2 py-0.5 text-xs font-medium text-amber-700 dark:bg-amber-500/20 dark:text-amber-300">Invitation pending</span>
                  ) : (
                    <button
                      onClick={() => toggleField(u, 'is_active')}
                      disabled={u.can_manage_identity === false}
                      title={u.can_manage_identity === false ? 'Account is managed outside this organization' : 'Toggle active'}
                      aria-label={`Toggle active status for ${u.email}`}
                      className="disabled:cursor-not-allowed disabled:opacity-60"
                    >
                      <StatusBadge active={u.is_active} />
                    </button>
                  )}
                </td>
                <td className="px-4 py-3 text-xs text-slate-500">
                  {u.last_login_at ? <Time iso={u.last_login_at} /> : 'never'}
                </td>
                <td className="px-4 py-3">
                  <div className="flex items-center justify-end gap-3">
                    <a href={`/users/${u.id}`} title="Financial exposure" className="text-slate-400 hover:text-emerald-600"><DollarSign className="h-4 w-4" /></a>
                    {u.can_manage_identity !== false && (
                      <button onClick={() => openEdit(u)} title="Edit name / reset password" aria-label={`Edit ${u.email}`} className="text-slate-400 hover:text-blue-600"><Pencil className="h-4 w-4" /></button>
                    )}
                    <button onClick={() => handleSignOutEverywhere(u)} title="Sign out everywhere" aria-label={`Sign ${u.email} out everywhere`} className="text-slate-400 hover:text-amber-600"><LogOut className="h-4 w-4" /></button>
                    <button onClick={() => handleRemove(u)} title="Remove from org" aria-label={`Remove ${u.email} from organization`} className="text-slate-400 hover:text-red-600"><Trash2 className="h-4 w-4" /></button>
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {showCreate && (
        <Modal title="New user" onClose={() => setShowCreate(false)}>
          <form onSubmit={handleCreate} noValidate className="space-y-3">
            <div className="grid min-w-0 gap-1 w-full">
              <label htmlFor="user-new-email" className="text-[11px] font-medium text-slate-600 dark:text-slate-300">Email</label>
              <input id="user-new-email" autoComplete="email" {...createErrors.field('email')} data-autofocus type="email" required placeholder="Email" value={cEmail} onChange={(e) => setCEmail(e.target.value)} className={`${inputCls} w-full`} />
              <FieldError form={createErrors} name="email" />
            </div>
            <div className="grid min-w-0 gap-1 w-full">
              <label htmlFor="user-new-name" className="text-[11px] font-medium text-slate-600 dark:text-slate-300">Full name (optional)</label>
              <input id="user-new-name" autoComplete="name" {...createErrors.field('full_name')} type="text" placeholder="Full name (optional)" value={cName} onChange={(e) => setCName(e.target.value)} className={`${inputCls} w-full`} />
              <FieldError form={createErrors} name="full_name" />
            </div>
            <div>
              <label htmlFor="users-temporary-password-leave-blank-to-genera" className="text-xs text-slate-500">Temporary password (leave blank to generate one)</label>
              <input autoComplete="new-password" {...createErrors.field('password')} id="users-temporary-password-leave-blank-to-genera" type="text" value={cPassword} onChange={(e) => setCPassword(e.target.value)} placeholder="Generated automatically" className={`${inputCls} w-full`} />
              <FieldError form={createErrors} name="password" />
              <p className="mt-1 text-xs text-slate-500">The user must change it at first sign-in.</p>
            </div>
            <label className="flex items-center gap-2 text-sm text-slate-700 dark:text-slate-300">
              <input type="checkbox" checked={cSkipVerify} onChange={(e) => setCSkipVerify(e.target.checked)} className="h-4 w-4 rounded border-slate-300" />
              Mark email as verified (no verification email — use when SMTP is not configured)
            </label>
            {accessGroups.length > 0 && (
              <div className="pt-2">
                <p id="users-assign-groups" className="block text-xs font-semibold uppercase tracking-wider text-slate-600 dark:text-slate-400 mb-1.5">
                  Assign to Access Groups
                </p>
                <div role="group" aria-labelledby="users-assign-groups" className="max-h-32 overflow-y-auto space-y-1.5 rounded-lg border border-slate-200 bg-slate-50/80 p-2.5 dark:border-slate-700 dark:bg-slate-800/80">
                  {accessGroups.map((g) => {
                    const checked = cSelectedGroupIds.includes(g.id)
                    return (
                      <label key={g.id} className="flex items-center gap-2 text-xs text-slate-700 dark:text-slate-300 cursor-pointer">
                        <input
                          type="checkbox"
                          checked={checked}
                          onChange={(e) => {
                            if (e.target.checked) setCSelectedGroupIds((prev) => [...prev, g.id])
                            else setCSelectedGroupIds((prev) => prev.filter((id) => id !== g.id))
                          }}
                          className="h-3.5 w-3.5 rounded border-slate-300 text-blue-600 focus:ring-blue-500"
                        />
                        <span>{g.name}</span>
                      </label>
                    )
                  })}
                </div>
              </div>
            )}
            <div className="flex justify-end gap-2 pt-2">
              <button type="button" onClick={() => setShowCreate(false)} className="rounded-lg border border-slate-300 px-3 py-1.5 text-sm dark:border-slate-700">Cancel</button>
              <button type="submit" disabled={creating} className="rounded-lg bg-blue-600 px-3 py-1.5 text-sm text-white disabled:opacity-50">{creating ? 'Creating...' : 'Create user'}</button>
            </div>
          </form>
        </Modal>
      )}

      {issuedPassword && (
        <Modal title="Temporary password" onClose={() => setIssuedPassword(null)}>
          <p className="text-sm text-slate-600 dark:text-slate-300">
            Share this password with <b>{issuedPassword.email}</b> through a secure channel. It is shown only once and must be changed at first sign-in.
          </p>
          <code className="mt-3 block select-all rounded-lg bg-slate-100 px-3 py-2 font-mono text-sm dark:bg-slate-800 text-slate-800 dark:text-slate-100">{issuedPassword.password}</code>
          <div className="flex justify-end gap-2 pt-4">
            <button
              type="button"
              onClick={() => { navigator.clipboard?.writeText(issuedPassword.password); toast.success('Copied') }}
              className="rounded-lg border border-slate-300 px-3 py-1.5 text-sm dark:border-slate-700"
            >
              Copy
            </button>
            <button type="button" onClick={() => setIssuedPassword(null)} className="rounded-lg bg-blue-600 px-3 py-1.5 text-sm text-white">Done</button>
          </div>
        </Modal>
      )}

      {editing && (
        <Modal title={`Edit ${editing.email}`} onClose={() => setEditing(null)}>
          <form onSubmit={handleSaveEdit} noValidate className="space-y-3">
            <div>
              <label htmlFor="users-full-name" className="text-xs text-slate-500">Full name</label>
              <input autoComplete="name" {...editErrors.field('full_name')} id="users-full-name" type="text" value={eName} onChange={(e) => setEName(e.target.value)} className={`${inputCls} w-full`} />
              <FieldError form={editErrors} name="full_name" />
            </div>
            <div>
              <label htmlFor="users-temporary-password-leave-blank-to-keep-t" className="flex items-center gap-1 text-xs text-slate-500"><KeyRound className="h-3 w-3" /> Temporary password (leave blank to keep). The user is signed out and must change it.</label>
              <input autoComplete="new-password" {...editErrors.field('password')} id="users-temporary-password-leave-blank-to-keep-t" type="text" placeholder="********" value={ePassword} onChange={(e) => setEPassword(e.target.value)} className={`${inputCls} w-full`} />
              <FieldError form={editErrors} name="password" />
            </div>
            <div className="flex justify-end gap-2 pt-2">
              <button type="button" onClick={() => setEditing(null)} className="rounded-lg border border-slate-300 px-3 py-1.5 text-sm dark:border-slate-700">Cancel</button>
              <button type="submit" disabled={saving} className="rounded-lg bg-blue-600 px-3 py-1.5 text-sm text-white disabled:opacity-50">{saving ? 'Saving...' : 'Save'}</button>
            </div>
          </form>
        </Modal>
      )}
      {confirmDialog}
    </div>
  )
}

function Modal({ title, onClose, children }: { title: string; onClose: () => void; children: ReactNode }) {
  return <SharedModal title={title} onClose={onClose}>{children}</SharedModal>
}
