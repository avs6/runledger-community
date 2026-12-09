'use client'

import { useEffect, useState } from 'react'
import Link from 'next/link'
import { useSession } from 'next-auth/react'
import { toast } from 'sonner'
import {
  Plus,
  Users,
  Shield,
  DollarSign,
  Trash2,
  Edit2,
  X,
  UserPlus,
  UserMinus,
  Layers,
} from 'lucide-react'
import {
  getAccessGroups,
  getAccessGroupDashboard,
  createAccessGroup,
  updateAccessGroup,
  deleteAccessGroup,
  getAccessGroupMembers,
  addAccessGroupMember,
  removeAccessGroupMember,
  listOrgUsers,
  listGuardrailRules,
  listGuardrailTemplates,
  type OrgUser,
} from '@/lib/api'
import type {
  AccessGroupDashboardItem,
  AccessGroupMemberResponse,
  GuardrailRuleResponse,
  GuardrailTemplate,
} from '@/types/api'
import { useRole } from '@/components/rbac/useRole'
import { num } from '@/lib/utils'
import { ModalFrame } from '@/components/ui/modal-frame'
import { useConfirm } from '@/components/ui/confirm-dialog'
import { useFormErrors } from '@/lib/form-errors'
import { FieldError } from '@/components/ui/field-error'
import { EntityEmptyState } from '@/components/ui/empty-state'

const inputCls =
  'w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 placeholder:text-slate-400 focus:outline-none focus:ring-2 focus:ring-blue-500 dark:border-slate-700 dark:bg-slate-950 dark:text-slate-100'

export default function AccessGroupsPage() {
  const { confirm, dialog: confirmDialog } = useConfirm()
  const { data: session } = useSession()
  const apiKey = (session as any)?.apiKey
  const { isWorkspaceAdmin } = useRole()
  const canManage = isWorkspaceAdmin

  const [groups, setGroups] = useState<AccessGroupDashboardItem[]>([])
  const [loading, setLoading] = useState(true)

  // ── Create / Edit modal state ──────────────────────────────────────────────
  const [showCreateModal, setShowCreateModal] = useState(false)
  const [editingGroup, setEditingGroup] = useState<AccessGroupDashboardItem | null>(null)
  const [name, setName] = useState('')
  const [description, setDescription] = useState('')
  const fe = useFormErrors({ name: 'access-groups-group-name', description: 'access-groups-description' })
  const [guardrailProfile, setGuardrailProfile] = useState('default')
  const [saving, setSaving] = useState(false)

  // ── Member management modal state ──────────────────────────────────────────
  const [managingGroup, setManagingGroup] = useState<AccessGroupDashboardItem | null>(null)
  const [groupMembers, setGroupMembers] = useState<AccessGroupMemberResponse[]>([])
  const [allUsers, setAllUsers] = useState<OrgUser[]>([])
  const [guardrailRules, setGuardrailRules] = useState<GuardrailRuleResponse[]>([])
  const [guardrailTemplates, setGuardrailTemplates] = useState<GuardrailTemplate[]>([])
  const [selectedUserId, setSelectedUserId] = useState('')
  const [loadingMembers, setLoadingMembers] = useState(false)
  const [addingMember, setAddingMember] = useState(false)

  async function loadData() {
    if (!apiKey) return
    setLoading(true)
    try {
      const [dashboardRes, rulesRes, tplRes] = await Promise.all([
        getAccessGroupDashboard(apiKey),
        listGuardrailRules(apiKey).catch(() => ({ items: [], total: 0 })),
        listGuardrailTemplates(apiKey).catch(() => []),
      ])
      setGroups(dashboardRes.groups)
      setGuardrailRules(rulesRes.items)
      setGuardrailTemplates(tplRes)
    } catch (err) {
      console.error(err)
      toast.error('Failed to load access groups')
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    loadData()
  }, [apiKey])

  function resetForm() {
    setName('')
    setDescription('')
    setGuardrailProfile('default')
    setEditingGroup(null)
  }

  function openEdit(group: AccessGroupDashboardItem) {
    if (!canManage) return
    setEditingGroup(group)
    setName(group.name)
    setDescription('')
    setGuardrailProfile(group.guardrail_profile ?? 'default')
    setShowCreateModal(true)
  }

  async function handleSaveGroup(e: React.FormEvent) {
    e.preventDefault()
    if (!apiKey || !canManage) return
    if (!fe.check({ name: !name.trim() && 'Enter a group name' })) return
    setSaving(true)
    try {
      const payload = {
        name: name.trim(),
        description: description.trim() || undefined,
        guardrail_profile: guardrailProfile,
      }

      if (editingGroup) {
        await updateAccessGroup(apiKey, editingGroup.id, payload)
        toast.success('Access group updated')
      } else {
        await createAccessGroup(apiKey, payload)
        toast.success('Access group created')
      }
      setShowCreateModal(false)
      resetForm()
      loadData()
    } catch (err) {
      fe.fail(err, 'Failed to save access group')
    } finally {
      setSaving(false)
    }
  }

  async function handleDeleteGroup(group: AccessGroupDashboardItem) {
    if (!apiKey || !canManage || !(await confirm({ title: `Deactivate access group "${group.name}"?`, description: 'Members lose the access this group grants.', confirmLabel: 'Deactivate', destructive: true }))) return
    try {
      await deleteAccessGroup(apiKey, group.id)
      toast.success('Access group deactivated')
      loadData()
    } catch (err) {
      console.error(err)
      toast.error('Failed to delete access group')
    }
  }

  async function openMemberManagement(group: AccessGroupDashboardItem) {
    if (!apiKey || !canManage) return
    setManagingGroup(group)
    setLoadingMembers(true)
    try {
      const [membersRes, usersRes] = await Promise.all([
        getAccessGroupMembers(apiKey, group.id),
        listOrgUsers(apiKey).catch(() => []),
      ])
      setGroupMembers(membersRes.items)
      setAllUsers(usersRes)
    } catch (err) {
      console.error(err)
      toast.error('Failed to load group members')
    } finally {
      setLoadingMembers(false)
    }
  }

  async function handleAddMember(e: React.FormEvent) {
    e.preventDefault()
    if (!apiKey || !managingGroup || !selectedUserId || !canManage) return
    setAddingMember(true)
    try {
      await addAccessGroupMember(apiKey, managingGroup.id, { user_id: selectedUserId })
      toast.success('Member added to access group')
      setSelectedUserId('')
      openMemberManagement(managingGroup)
      loadData()
    } catch (err) {
      console.error(err)
      toast.error('Failed to add member')
    } finally {
      setAddingMember(false)
    }
  }

  async function handleRemoveMember(userId: string) {
    if (!apiKey || !managingGroup || !canManage) return
    try {
      await removeAccessGroupMember(apiKey, managingGroup.id, userId)
      toast.success('Member removed')
      openMemberManagement(managingGroup)
      loadData()
    } catch (err) {
      console.error(err)
      toast.error('Failed to remove member')
    }
  }

  if (!apiKey) return <div className="p-8 text-slate-500">Sign in to view access groups.</div>

  const totalMembers = groups.reduce((sum, g) => sum + g.member_count, 0)
  const activeGroups = groups.filter((g) => g.is_active).length

  return (
    <div className="space-y-5">
      {/* Hero Card */}
      <div className="rounded-2xl border border-slate-200 bg-white/90 p-5 shadow-sm dark:border-slate-800 dark:bg-slate-900/80">
        <div className="flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
          <div className="flex items-center gap-3">
            <span className="rounded-xl bg-indigo-100 p-2 ring-1 ring-indigo-200 dark:bg-indigo-500/20 dark:ring-indigo-500/30">
              <Layers className="h-5 w-5 text-indigo-600 dark:text-indigo-400" />
            </span>
            <div>
              <h1 className="text-2xl font-semibold tracking-tight text-slate-900 dark:text-white">
                Access Groups
              </h1>
              <p className="mt-0.5 text-sm text-slate-500">
                Group-based permissions with dashboard filtering profiles, guardrails, and budget policies.
              </p>
            </div>
          </div>
          <button
            onClick={() => {
              if (!canManage) return
              resetForm()
              setShowCreateModal(true)
            }}
            disabled={!canManage}
            className="inline-flex items-center gap-2 rounded-xl bg-blue-600 px-4 py-2.5 text-sm font-semibold text-white shadow-sm hover:bg-blue-700 transition"
          >
            <Plus className="h-4 w-4" />
            {canManage ? 'Create Access Group' : 'Workspace Admin Required'}
          </button>
        </div>

        {/* KPI Strip */}
        <div className="mt-4 grid grid-cols-3 gap-2">
          <div className="rounded-lg border border-slate-200 bg-slate-50/80 px-3 py-2 dark:border-slate-700 dark:bg-slate-800/60">
            <p className="text-[10px] font-medium uppercase tracking-wider text-slate-500">Active Groups</p>
            <p className="mt-0.5 text-sm font-bold text-slate-900 dark:text-white">{activeGroups}</p>
          </div>
          <div className="rounded-lg border border-slate-200 bg-slate-50/80 px-3 py-2 dark:border-slate-700 dark:bg-slate-800/60">
            <p className="text-[10px] font-medium uppercase tracking-wider text-slate-500">Assigned Members</p>
            <p className="mt-0.5 text-sm font-bold text-slate-900 dark:text-white">{totalMembers}</p>
          </div>
          <div className="rounded-lg border border-slate-200 bg-slate-50/80 px-3 py-2 dark:border-slate-700 dark:bg-slate-800/60">
            <p className="text-[10px] font-medium uppercase tracking-wider text-slate-500">Guardrail Envelopes</p>
            <p className="mt-0.5 text-sm font-bold text-slate-900 dark:text-white">{groups.length}</p>
          </div>
        </div>
      </div>

      {!canManage && (
        <div className="rounded-2xl border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-800 dark:border-amber-900/40 dark:bg-amber-950/40 dark:text-amber-200">
          Access Groups are workspace-scoped governance controls. You can review the dashboard here, but editing groups and membership requires workspace-admin access.
        </div>
      )}

      {/* Group Cards Grid */}
      {loading ? (
        <div className="rounded-2xl border border-dashed border-slate-300 p-8 text-center text-sm text-slate-500">
          Loading access groups...
        </div>
      ) : groups.length === 0 ? (
        <EntityEmptyState kind="access_groups" />
      ) : (
        <div className="grid gap-6 md:grid-cols-2 xl:grid-cols-3">
          {groups.map((group) => (
            <div
              key={group.id}
              className="flex flex-col justify-between rounded-2xl border border-slate-200 bg-white p-5 shadow-sm transition hover:shadow-md dark:border-slate-800 dark:bg-slate-900"
            >
              <div>
                <div className="flex items-start justify-between gap-3">
                  <div>
                    <h3 className="text-lg font-semibold text-slate-900 dark:text-white">
                      {group.name}
                      {group.scim_managed && (
                        <span
                          title="Provisioned by your identity provider over SCIM: its next sync overwrites the name and members"
                          className="ml-2 align-middle rounded bg-sky-100 px-1.5 py-0.5 text-[10px] font-semibold text-sky-700 dark:bg-sky-900/40 dark:text-sky-300"
                        >
                          SCIM
                        </span>
                      )}
                    </h3>
                    <span
                      className={`mt-1 inline-flex rounded-full px-2.5 py-0.5 text-[11px] font-semibold ${
                        group.is_active
                          ? 'bg-emerald-50 text-emerald-700 dark:bg-emerald-950 dark:text-emerald-300'
                          : 'bg-slate-100 text-slate-600 dark:bg-slate-800 dark:text-slate-400'
                      }`}
                    >
                      {group.is_active ? 'Active' : 'Inactive'}
                    </span>
                  </div>
                  <div className="flex items-center gap-1">
                    <button
                      onClick={() => openEdit(group)}
                      disabled={!canManage}
                      title="Edit group"
                      aria-label={`Edit access group ${group.name}`}
                      className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-100 hover:text-slate-700 dark:hover:bg-slate-800 dark:hover:text-slate-200"
                    >
                      <Edit2 className="h-4 w-4" />
                    </button>
                    <button
                      onClick={() => handleDeleteGroup(group)}
                      disabled={!canManage}
                      title="Deactivate group"
                      className="rounded-lg p-1.5 text-slate-400 hover:bg-rose-50 hover:text-rose-600 dark:hover:bg-rose-950/40 dark:hover:text-rose-400"
                    >
                      <Trash2 className="h-4 w-4" />
                    </button>
                  </div>
                </div>

                <div className="mt-4 space-y-2 text-sm text-slate-600 dark:text-slate-300">
                  <div className="flex items-center gap-2">
                    <Users className="h-4 w-4 text-slate-400" />
                    <span>{group.member_count} member{group.member_count !== 1 ? 's' : ''}</span>
                  </div>
                  <div className="flex items-center gap-2">
                    <DollarSign className="h-4 w-4 text-slate-400" />
                    <Link
                      href={`/budgets?tab=policies&scope_type=access_group&scope_id=${encodeURIComponent(group.id)}`}
                      className="text-blue-600 hover:underline dark:text-blue-400"
                    >
                      Manage budget policies
                    </Link>
                  </div>
                  <div className="flex items-center gap-2">
                    <Shield className="h-4 w-4 text-slate-400" />
                    <span>Guardrails: <strong className="font-medium text-slate-800 dark:text-slate-200">{group.guardrail_profile || 'default'}</strong></span>
                  </div>
                </div>

                {group.dashboard_filters && Object.keys(group.dashboard_filters).length > 0 && (
                  <div className="mt-4 rounded-xl bg-slate-50 p-3 text-xs text-slate-600 dark:bg-slate-800/60 dark:text-slate-300">
                    <p className="font-semibold text-slate-700 dark:text-slate-200 mb-1">Dashboard Filters</p>
                    <pre tabIndex={0} className="overflow-x-auto font-mono text-[11px]">
                      {JSON.stringify(group.dashboard_filters, null, 2)}
                    </pre>
                  </div>
                )}
              </div>

              <div className="mt-4 flex flex-wrap items-center gap-2">
                <Link
                  href={`/analytics?scope=workspace&access_group_id=${encodeURIComponent(group.id)}`}
                  className="rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1 text-xs font-medium text-slate-600 hover:border-blue-300 hover:bg-blue-50 hover:text-blue-700 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-300 dark:hover:bg-slate-700"
                >
                  Analytics
                </Link>
                <Link
                  href={`/budgets?tab=policies&scope_type=access_group&scope_id=${encodeURIComponent(group.id)}`}
                  className="rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1 text-xs font-medium text-slate-600 hover:border-blue-300 hover:bg-blue-50 hover:text-blue-700 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-300 dark:hover:bg-slate-700"
                >
                  Budgets
                </Link>
                <Link
                  href={`/billing?access_group_id=${encodeURIComponent(group.id)}`}
                  className="rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1 text-xs font-medium text-slate-600 hover:border-blue-300 hover:bg-blue-50 hover:text-blue-700 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-300 dark:hover:bg-slate-700"
                >
                  Billing
                </Link>
                <button
                  onClick={() => openMemberManagement(group)}
                  disabled={!canManage}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1 text-xs font-medium text-slate-600 hover:border-blue-300 hover:bg-blue-50 hover:text-blue-700 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-300 dark:hover:bg-slate-700"
                >
                  <Users className="h-3 w-3" />
                  Manage Members ({group.member_count})
                </button>
              </div>
            </div>
          ))}
        </div>
      )}

      {/* ── Create / Edit Access Group Modal ───────────────────────────────── */}
      {showCreateModal && (
        <ModalFrame onClose={() => setShowCreateModal(false)} className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-4 backdrop-blur-sm">
          <div className="w-full max-w-lg rounded-2xl bg-white p-6 shadow-xl dark:bg-slate-900 dark:border dark:border-slate-800">
            <div className="flex items-center justify-between border-b border-slate-100 pb-4 dark:border-slate-800">
              <h2 className="text-lg font-semibold text-slate-900 dark:text-white">
                {editingGroup ? 'Edit Access Group' : 'Create Access Group'}
              </h2>
              <button aria-label="Close"
                onClick={() => setShowCreateModal(false)}
                className="rounded-lg p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-600 dark:hover:bg-slate-800"
              >
                <X aria-hidden="true" className="h-5 w-5" />
              </button>
            </div>

            <form onSubmit={handleSaveGroup} noValidate className="mt-4 space-y-4">
              <div>
                <label htmlFor="access-groups-group-name" className="block text-xs font-medium text-slate-700 dark:text-slate-300 mb-1">
                  Group Name *
                </label>
                <input id="access-groups-group-name"
                  {...fe.field('name')}
                  type="text"
                  autoComplete="off"
                  required
                  placeholder="e.g. Finance Analytics Team"
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  className={inputCls}
                />
                <FieldError form={fe} name="name" />
              </div>

              <div>
                <label htmlFor="access-groups-description" className="block text-xs font-medium text-slate-700 dark:text-slate-300 mb-1">
                  Description
                </label>
                <textarea id="access-groups-description"
                  placeholder="Brief description of the group's purpose..."
                  value={description}
                  onChange={(e) => setDescription(e.target.value)}
                  className={`${inputCls} min-h-16`}
                />
              </div>

              <p className="rounded-lg bg-slate-50 px-3 py-2 text-xs text-slate-500 dark:bg-slate-800/60 dark:text-slate-400">
                Spend limits for this group are managed as budget policies (scope: access group) on the Budgets page,
                so they share the same enforcement and alerting as every other budget.
              </p>

              <div>
                <label htmlFor="access-groups-guardrail-safety-profile-rule-enforcemen" className="block text-xs font-medium text-slate-700 dark:text-slate-300 mb-1">
                  Guardrail Safety Profile / Rule Enforcement
                </label>
                <select id="access-groups-guardrail-safety-profile-rule-enforcemen"
                  value={guardrailProfile}
                  onChange={(e) => setGuardrailProfile(e.target.value)}
                  className={inputCls}
                >
                  <option value="default">Default Workspace Safety</option>
                  <option value="strict">Strict Protection (High Sensitivity)</option>
                  <option value="lenient">Lenient (Development / Sandbox)</option>
                  <optgroup label="Active Workspace Rules">
                    {guardrailRules.map((r) => (
                      <option key={r.id} value={`rule:${r.name}`}>
                        {r.name} ({r.severity.toUpperCase()} • {r.mode})
                      </option>
                    ))}
                  </optgroup>
                  <optgroup label="Safety Templates">
                    {guardrailTemplates.map((t) => (
                      <option key={t.template_id} value={`template:${t.template_id}`}>
                        Template: {t.name}
                      </option>
                    ))}
                  </optgroup>
                </select>
              </div>

              <div className="mt-6 flex justify-end gap-2 pt-4 border-t border-slate-100 dark:border-slate-800">
                <button
                  type="button"
                  onClick={() => setShowCreateModal(false)}
                  className="rounded-lg border border-slate-300 px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50 dark:border-slate-700 dark:text-slate-300 dark:hover:bg-slate-800"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={saving || !name.trim()}
                  className="rounded-lg bg-blue-600 px-4 py-2 text-sm font-semibold text-white shadow-sm hover:bg-blue-700 disabled:opacity-50"
                >
                  {saving ? 'Saving...' : editingGroup ? 'Update Group' : 'Create Group'}
                </button>
              </div>
            </form>
          </div>
        </ModalFrame>
      )}

      {/* ── Manage Members Modal ───────────────────────────────────────────── */}
      {managingGroup && (
        <ModalFrame onClose={() => setManagingGroup(null)} className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-4 backdrop-blur-sm">
          <div className="w-full max-w-xl rounded-2xl bg-white p-6 shadow-xl dark:bg-slate-900 dark:border dark:border-slate-800">
            <div className="flex items-center justify-between border-b border-slate-100 pb-4 dark:border-slate-800">
              <div>
                <h2 className="text-lg font-semibold text-slate-900 dark:text-white">
                  Manage Group Members
                </h2>
                <p className="text-xs text-slate-500">{managingGroup.name}</p>
              </div>
              <button aria-label="Close"
                onClick={() => setManagingGroup(null)}
                className="rounded-lg p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-600 dark:hover:bg-slate-800"
              >
                <X aria-hidden="true" className="h-5 w-5" />
              </button>
            </div>

            {/* Add Member Form */}
            <form onSubmit={handleAddMember} className="mt-4 flex gap-2">
              <label className="grid min-w-0 gap-1">
                <span className="text-[11px] font-medium text-slate-600 dark:text-slate-300">Selected user ID</span>
                <select
                  value={selectedUserId}
                  onChange={(e) => setSelectedUserId(e.target.value)}
                  className={`${inputCls} flex-1`}
                >
                  <option value="">Select a user to add...</option>
                  {allUsers
                    .filter((u) => !groupMembers.some((m) => m.user_id === u.id))
                    .map((user) => (
                      <option key={user.id} value={user.id}>
                        {user.full_name || user.email} ({user.email})
                      </option>
                    ))}
                </select>
              </label>
              <button
                type="submit"
                disabled={addingMember || !selectedUserId}
                className="inline-flex items-center gap-1.5 rounded-lg bg-blue-600 px-4 py-2 text-sm font-semibold text-white shadow-sm hover:bg-blue-700 disabled:opacity-50"
              >
                <UserPlus className="h-4 w-4" />
                Add Member
              </button>
            </form>

            {/* Existing Members Table */}
            <div className="mt-6">
              <h4 className="text-xs font-semibold uppercase tracking-wider text-slate-500 mb-3">
                Current Members ({groupMembers.length})
              </h4>
              {loadingMembers ? (
                <p className="text-xs text-slate-400">Loading members...</p>
              ) : groupMembers.length === 0 ? (
                <div className="rounded-xl border border-dashed border-slate-200 p-6 text-center text-xs text-slate-500">
                  No users assigned to this access group yet.
                </div>
              ) : (
                <div className="max-h-60 overflow-y-auto rounded-xl border border-slate-200 dark:border-slate-800">
                  <table className="w-full text-xs">
                    <thead className="bg-slate-50 text-left font-medium text-slate-500 dark:bg-slate-800/60">
                      <tr>
                        <th className="px-3 py-2">User ID / Email</th>
                        <th className="px-3 py-2">Role</th>
                        <th className="px-3 py-2 text-right">Action</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
                      {groupMembers.map((m) => {
                        const matchedUser = allUsers.find((u) => u.id === m.user_id)
                        return (
                          <tr key={m.id} className="hover:bg-slate-50/50 dark:hover:bg-slate-800/40">
                            <td className="px-3 py-2.5 font-medium text-slate-800 dark:text-slate-200">
                              {matchedUser ? `${matchedUser.full_name || matchedUser.email} (${matchedUser.email})` : m.user_id}
                            </td>
                            <td className="px-3 py-2.5 text-slate-500">{m.role || 'member'}</td>
                            <td className="px-3 py-2.5 text-right">
                              <button
                                onClick={() => handleRemoveMember(m.user_id)}
                                title="Remove member"
                                aria-label={`Remove ${matchedUser ? matchedUser.email : m.user_id} from group`}
                                className="inline-flex items-center gap-1 rounded-md px-2 py-1 text-[11px] font-semibold text-rose-600 hover:bg-rose-50 dark:hover:bg-rose-950/40"
                              >
                                <UserMinus className="h-3.5 w-3.5" />
                                Remove
                              </button>
                            </td>
                          </tr>
                        )
                      })}
                    </tbody>
                  </table>
                </div>
              )}
            </div>

            <div className="mt-6 flex justify-end pt-4 border-t border-slate-100 dark:border-slate-800">
              <button
                type="button"
                onClick={() => setManagingGroup(null)}
                className="rounded-lg border border-slate-300 px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50 dark:border-slate-700 dark:text-slate-300 dark:hover:bg-slate-800"
              >
                Close
              </button>
            </div>
          </div>
        </ModalFrame>
      )}
      {confirmDialog}
    </div>
  )
}
