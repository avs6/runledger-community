'use client'

// SCIM 2.0 provisioning (Wave 5.5 #18): org admins create the bearer tokens an identity
// provider (Okta, Entra ID, OneLogin, …) uses on /scim/v2, choose the workspace it
// provisions into, the default role, and which SCIM groups map to higher roles.

import { useCallback, useEffect, useState } from 'react'
import { toast } from 'sonner'
import { Copy, KeyRound, Pencil, Plus, Trash2, X } from 'lucide-react'
import { useConfirm } from '@/components/ui/confirm-dialog'

interface ScimToken {
  id: string
  name: string
  workspace_id: string
  workspace_name: string | null
  token_prefix: string
  default_role: string
  group_roles: Record<string, string>
  created_at: string | null
  last_used_at: string | null
  revoked_at: string | null
  scim_base_url: string
}

interface WorkspaceOption {
  id: string
  name: string
}

const ROLE_LABELS: Record<string, string> = {
  viewer: 'Viewer',
  workspace_contributor: 'Contributor',
  workspace_editor: 'Editor',
  workspace_admin: 'Workspace admin',
}

const inputCls =
  'rounded border border-gray-300 dark:border-gray-600 bg-white dark:bg-gray-800 text-gray-900 dark:text-gray-100 px-3 py-1.5 text-sm placeholder:text-gray-400 dark:placeholder:text-gray-500 focus:outline-none focus:ring-2 focus:ring-indigo-500 dark:focus:ring-indigo-400'

type MappingRow = { group: string; role: string }

function toRows(map: Record<string, string>): MappingRow[] {
  return Object.entries(map).map(([group, role]) => ({ group, role }))
}

function toMap(rows: MappingRow[]): Record<string, string> {
  const out: Record<string, string> = {}
  for (const r of rows) if (r.group.trim()) out[r.group.trim()] = r.role
  return out
}

function when(value: string | null): string {
  return value ? new Date(value).toLocaleString() : '—'
}

export default function ScimProvisioning({
  apiKey,
  apiBase,
  workspaces,
}: {
  apiKey: string
  apiBase: string
  workspaces: WorkspaceOption[]
}) {
  const { confirm, dialog } = useConfirm()
  const [tokens, setTokens] = useState<ScimToken[]>([])
  const [roles, setRoles] = useState<string[]>(Object.keys(ROLE_LABELS))
  const [loaded, setLoaded] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [editing, setEditing] = useState<ScimToken | 'new' | null>(null)
  const [name, setName] = useState('')
  const [workspaceId, setWorkspaceId] = useState('')
  const [defaultRole, setDefaultRole] = useState('viewer')
  const [rows, setRows] = useState<MappingRow[]>([])
  const [saving, setSaving] = useState(false)
  const [created, setCreated] = useState<{ token: string; url: string } | null>(null)

  const headers = { Authorization: `Bearer ${apiKey}`, 'Content-Type': 'application/json' }

  const load = useCallback(async () => {
    if (!apiKey) return
    try {
      const r = await fetch(`${apiBase}/scim-tokens`, { headers })
      if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail ?? `HTTP ${r.status}`)
      const body = await r.json()
      setTokens(body.items)
      setRoles(body.roles)
      setError(null)
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Failed to load SCIM tokens')
    } finally {
      setLoaded(true)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [apiKey, apiBase])

  useEffect(() => {
    load()
  }, [load])

  function openNew() {
    setEditing('new')
    setName('')
    setWorkspaceId(workspaces[0]?.id ?? '')
    setDefaultRole('viewer')
    setRows([])
  }

  function openEdit(t: ScimToken) {
    setEditing(t)
    setName(t.name)
    setWorkspaceId(t.workspace_id)
    setDefaultRole(t.default_role)
    setRows(toRows(t.group_roles))
  }

  async function save(e: React.FormEvent) {
    e.preventDefault()
    if (!name.trim()) return
    setSaving(true)
    try {
      const isNew = editing === 'new'
      const body = isNew
        ? { name: name.trim(), workspace_id: workspaceId || null, default_role: defaultRole, group_roles: toMap(rows) }
        : { name: name.trim(), default_role: defaultRole, group_roles: toMap(rows) }
      const r = await fetch(isNew ? `${apiBase}/scim-tokens` : `${apiBase}/scim-tokens/${(editing as ScimToken).id}`, {
        method: isNew ? 'POST' : 'PUT',
        headers,
        body: JSON.stringify(body),
      })
      const data = await r.json().catch(() => ({}))
      if (!r.ok) throw new Error(typeof data.detail === 'string' ? data.detail : `HTTP ${r.status}`)
      if (isNew) setCreated({ token: data.token, url: data.scim_base_url })
      toast.success(isNew ? 'SCIM token created' : 'SCIM token updated')
      setEditing(null)
      await load()
    } catch (err) {
      toast.error(err instanceof Error ? err.message : 'Save failed')
    } finally {
      setSaving(false)
    }
  }

  async function revoke(t: ScimToken) {
    const ok = await confirm({
      title: `Revoke "${t.name}"?`,
      description:
        'The identity provider can no longer provision or deprovision anyone with this token. Users it already provisioned keep their access.',
      confirmLabel: 'Revoke',
      destructive: true,
    })
    if (!ok) return
    const r = await fetch(`${apiBase}/scim-tokens/${t.id}`, { method: 'DELETE', headers })
    if (r.ok) {
      toast.success('SCIM token revoked')
      await load()
    } else {
      toast.error('Revoke failed')
    }
  }

  function copy(text: string) {
    navigator.clipboard?.writeText(text).then(() => toast.success('Copied'))
  }

  return (
    <section aria-labelledby="scim-heading">
      <div className="flex items-center gap-2 mb-2">
        <KeyRound className="h-5 w-5 text-indigo-500" />
        <h2 id="scim-heading" className="text-base font-semibold text-gray-900 dark:text-gray-100">
          SCIM provisioning
        </h2>
      </div>
      <p className="mb-4 text-sm text-gray-500 dark:text-gray-400">
        Let your identity provider create, update and remove members. SCIM groups become access groups in the
        token&apos;s workspace, and can raise a member&apos;s workspace role.
      </p>

      {created && (
        <div role="status" className="mb-4 rounded-lg border border-amber-300 bg-amber-50 p-4 text-sm dark:border-amber-700 dark:bg-amber-900/20">
          <div className="flex items-start justify-between gap-2">
            <p className="font-medium text-amber-800 dark:text-amber-200">
              Copy the token now: it is not shown again.
            </p>
            <button aria-label="Dismiss" onClick={() => setCreated(null)} className="text-amber-700 hover:text-amber-900">
              <X className="h-4 w-4" />
            </button>
          </div>
          <dl className="mt-2 grid gap-2">
            {[
              ['SCIM base URL', created.url],
              ['Token', created.token],
            ].map(([label, value]) => (
              <div key={label} className="flex items-center gap-2">
                <dt className="w-28 shrink-0 text-xs text-amber-700 dark:text-amber-300">{label}</dt>
                <dd className="min-w-0 flex-1 truncate font-mono text-xs text-gray-900 dark:text-gray-100">{value}</dd>
                <button aria-label={`Copy ${label}`} onClick={() => copy(value)} className="rounded p-1 text-amber-700 hover:bg-amber-100 dark:hover:bg-amber-900/40">
                  <Copy className="h-3.5 w-3.5" />
                </button>
              </div>
            ))}
          </dl>
        </div>
      )}

      <div className="rounded-lg border border-gray-200 dark:border-gray-700 overflow-hidden">
        {!loaded ? (
          <div className="p-6 text-center text-sm text-gray-400">Loading…</div>
        ) : error ? (
          <div role="alert" className="p-6 text-center text-sm text-red-600 dark:text-red-400">{error}</div>
        ) : tokens.length === 0 ? (
          <div className="p-6 text-center text-sm text-gray-400">
            No SCIM tokens. Create one and paste it, with the base URL, into your identity provider&apos;s SCIM app.
          </div>
        ) : (
          <table className="w-full text-sm">
            <thead className="bg-gray-50 dark:bg-gray-800 text-xs text-gray-500 dark:text-gray-400">
              <tr>
                <th className="px-4 py-2 text-left font-medium">Token</th>
                <th className="px-4 py-2 text-left font-medium">Workspace</th>
                <th className="px-4 py-2 text-left font-medium">Roles</th>
                <th className="px-4 py-2 text-left font-medium">Last used</th>
                <th className="px-4 py-2" />
              </tr>
            </thead>
            <tbody className="divide-y divide-gray-100 dark:divide-gray-800">
              {tokens.map((t) => (
                <tr key={t.id} className={`bg-white dark:bg-gray-900 ${t.revoked_at ? 'opacity-60' : ''}`}>
                  <td className="px-4 py-3">
                    <p className="font-medium text-gray-900 dark:text-gray-100">{t.name}</p>
                    <p className="font-mono text-xs text-gray-400">{t.token_prefix}…</p>
                  </td>
                  <td className="px-4 py-3 text-gray-700 dark:text-gray-300">{t.workspace_name ?? t.workspace_id}</td>
                  <td className="px-4 py-3 text-xs text-gray-600 dark:text-gray-300">
                    <p>Default: {ROLE_LABELS[t.default_role] ?? t.default_role}</p>
                    {Object.entries(t.group_roles).map(([g, r]) => (
                      <p key={g}>
                        {g} → {ROLE_LABELS[r] ?? r}
                      </p>
                    ))}
                  </td>
                  <td className="px-4 py-3 text-xs text-gray-500">
                    {t.revoked_at ? <span className="text-red-600 dark:text-red-400">Revoked {when(t.revoked_at)}</span> : when(t.last_used_at)}
                  </td>
                  <td className="px-4 py-3 text-right whitespace-nowrap">
                    {!t.revoked_at && (
                      <>
                        <button aria-label={`Edit ${t.name}`} onClick={() => openEdit(t)} className="rounded p-1 text-gray-400 hover:bg-gray-100 hover:text-gray-700 dark:hover:bg-gray-700">
                          <Pencil className="h-4 w-4" />
                        </button>
                        <button aria-label={`Revoke ${t.name}`} onClick={() => revoke(t)} className="rounded p-1 text-gray-400 hover:bg-red-50 hover:text-red-600 dark:hover:bg-red-900/30">
                          <Trash2 className="h-4 w-4" />
                        </button>
                      </>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>

      {editing ? (
        <form onSubmit={save} className="mt-3 rounded-lg border border-gray-200 dark:border-gray-700 p-4 space-y-3">
          <div className="grid gap-3 sm:grid-cols-3">
            <label className="flex flex-col gap-1 text-xs text-gray-500">
              Name
              <input className={inputCls} value={name} onChange={(e) => setName(e.target.value)} placeholder="Okta" required maxLength={200} />
            </label>
            <label className="flex flex-col gap-1 text-xs text-gray-500">
              Workspace
              <select
                className={inputCls}
                value={workspaceId}
                onChange={(e) => setWorkspaceId(e.target.value)}
                disabled={editing !== 'new'}
              >
                {workspaces.map((w) => (
                  <option key={w.id} value={w.id}>
                    {w.name}
                  </option>
                ))}
              </select>
            </label>
            <label className="flex flex-col gap-1 text-xs text-gray-500">
              Default role
              <select className={inputCls} value={defaultRole} onChange={(e) => setDefaultRole(e.target.value)}>
                {roles.map((r) => (
                  <option key={r} value={r}>
                    {ROLE_LABELS[r] ?? r}
                  </option>
                ))}
              </select>
            </label>
          </div>
          <fieldset className="space-y-2">
            <legend className="text-xs text-gray-500">SCIM group → workspace role (a member gets the highest)</legend>
            {rows.map((row, i) => (
              <div key={i} className="flex items-center gap-2">
                <input
                  aria-label="SCIM group name"
                  className={`${inputCls} flex-1`}
                  value={row.group}
                  placeholder="Engineers"
                  onChange={(e) => setRows(rows.map((r, j) => (j === i ? { ...r, group: e.target.value } : r)))}
                />
                <select
                  aria-label="Role"
                  className={inputCls}
                  value={row.role}
                  onChange={(e) => setRows(rows.map((r, j) => (j === i ? { ...r, role: e.target.value } : r)))}
                >
                  {roles.map((r) => (
                    <option key={r} value={r}>
                      {ROLE_LABELS[r] ?? r}
                    </option>
                  ))}
                </select>
                <button type="button" aria-label="Remove mapping" onClick={() => setRows(rows.filter((_, j) => j !== i))} className="rounded p-1 text-gray-400 hover:text-red-600">
                  <X className="h-4 w-4" />
                </button>
              </div>
            ))}
            <button type="button" onClick={() => setRows([...rows, { group: '', role: 'workspace_editor' }])} className="text-xs text-indigo-600 hover:underline dark:text-indigo-400">
              + Add a group mapping
            </button>
          </fieldset>
          <div className="flex gap-2">
            <button type="submit" disabled={saving || !name.trim()} className="rounded bg-indigo-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-indigo-700 disabled:opacity-50">
              {saving ? 'Saving…' : editing === 'new' ? 'Create token' : 'Save'}
            </button>
            <button type="button" onClick={() => setEditing(null)} className="text-sm text-gray-500 hover:text-gray-700">
              Cancel
            </button>
          </div>
        </form>
      ) : (
        <button onClick={openNew} className="mt-3 flex items-center gap-1.5 rounded bg-indigo-600 px-3 py-1.5 text-sm text-white hover:bg-indigo-700">
          <Plus className="h-4 w-4" />
          New SCIM token
        </button>
      )}
      {dialog}
    </section>
  )
}
