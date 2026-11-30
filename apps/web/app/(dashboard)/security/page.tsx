'use client'

import { Suspense, useCallback, useEffect, useState } from 'react'
import { useSession } from 'next-auth/react'
import { toast } from 'sonner'
import { Pencil, RefreshCw, Shield, Trash2, X } from 'lucide-react'
import { PageHeader } from '@/components/ui/page-header'
import { useConfirm } from '@/components/ui/confirm-dialog'
import { AuthProvidersCard } from './_components/AuthProvidersCard'
import { SecretInput } from '@/components/ui/secret-input'
import { SecretsInventory } from './_components/SecretsInventory'
import { useRole } from '@/components/rbac/useRole'
import { createIpAclRule, createOidcProvider, deleteIpAclRule, deleteOidcProvider, getAccessGroups, getSecuritySettings, listIpAclRules, listOidcProviders, testIpAcl, updateIpAclRule, updateOidcProvider, updateSecuritySettings } from '@/lib/api'
import type { AccessGroupResponse, IpAclRuleResponse, OIDCProviderResponse, WorkspaceSecuritySettings } from '@/types/api'
import { useFormErrors } from '@/lib/form-errors'
import { FieldError } from '@/components/ui/field-error'

const inputCls =
  'rounded border border-gray-300 bg-white px-3 py-1.5 text-sm text-gray-900 placeholder:text-gray-400 focus:outline-none focus:ring-2 focus:ring-indigo-500 dark:border-gray-600 dark:bg-gray-800 dark:text-gray-100 dark:placeholder:text-gray-500 dark:focus:ring-indigo-400'


export default function SecurityPage() {
  const { data: session } = useSession()
  const apiKey = (session as { apiKey?: string })?.apiKey
  const { isOrgAdmin, isPlatformAdmin } = useRole()
  const canManage = isOrgAdmin || isPlatformAdmin
  const { confirm, dialog } = useConfirm()

  const [settings, setSettings] = useState<WorkspaceSecuritySettings | null>(null)
  const [loading, setLoading] = useState(false)
  const [saving, setSaving] = useState(false)
  const [oidcProviders, setOidcProviders] = useState<OIDCProviderResponse[]>([])
  const [ipAclRules, setIpAclRules] = useState<IpAclRuleResponse[]>([])

  const [requiredFields, setRequiredFields] = useState('')
  const [requiredMode, setRequiredMode] = useState('warn')

  const [editingOidcId, setEditingOidcId] = useState<string | null>(null)
  const [oidcName, setOidcName] = useState('')
  const oidcErrors = useFormErrors({ name: 'oidc-name', issuer_url: 'oidc-issuer', discovery_url: 'oidc-discovery', jwks_uri: 'oidc-jwks', claim_mappings: 'oidc-claims' })
  const [oidcIssuerUrl, setOidcIssuerUrl] = useState('')
  const [oidcAudience, setOidcAudience] = useState('')
  const [oidcDiscoveryUrl, setOidcDiscoveryUrl] = useState('')
  const [oidcJwksUri, setOidcJwksUri] = useState('')
  const [oidcClientId, setOidcClientId] = useState('')
  // Write-only: undefined keeps the stored secret (review S-03).
  const [oidcClientSecret, setOidcClientSecret] = useState<string | undefined>(undefined)
  const [oidcClaimMappingsStr, setOidcClaimMappingsStr] = useState('{"workspace_id":"workspace_id"}')
  const [oidcIsActive, setOidcIsActive] = useState(true)

  const [editingAclId, setEditingAclId] = useState<string | null>(null)
  const [scopeType, setScopeType] = useState('workspace')
  const [cidr, setCidr] = useState('')
  const aclErrors = useFormErrors({ cidr: 'acl-cidr', access_group_id: 'acl-group', priority: 'acl-priority' })
  const [aclAction, setAclAction] = useState('allow')
  const [apiKeyId, setApiKeyId] = useState('')
  const [accessGroupId, setAccessGroupId] = useState('')
  const [accessGroups, setAccessGroups] = useState<AccessGroupResponse[]>([])
  const [priority, setPriority] = useState('100')
  const [description, setDescription] = useState('')

  const [testIp, setTestIp] = useState('')
  const [testResult, setTestResult] = useState<string | null>(null)

  const resetOidcForm = useCallback(() => {
    setEditingOidcId(null)
    setOidcName('')
    setOidcIssuerUrl('')
    setOidcAudience('')
    setOidcDiscoveryUrl('')
    setOidcJwksUri('')
    setOidcClientId('')
    setOidcClientSecret(undefined)
    setOidcClaimMappingsStr('{"workspace_id":"workspace_id"}')
    setOidcIsActive(true)
  }, [])

  const resetAclForm = useCallback(() => {
    setEditingAclId(null)
    setScopeType('workspace')
    setCidr('')
    setAclAction('allow')
    setApiKeyId('')
    setAccessGroupId('')
    setPriority('100')
    setDescription('')
  }, [])

  const load = useCallback(async () => {
    if (!apiKey || !canManage) return
    setLoading(true)
    try {
      const [settingsData, providersData, rulesData] = await Promise.all([
        getSecuritySettings(apiKey),
        listOidcProviders(apiKey),
        listIpAclRules(apiKey)])
      getAccessGroups(apiKey)
        .then((groups) => setAccessGroups(groups.items))
        .catch(() => setAccessGroups([]))
      setSettings(settingsData)
      setRequiredFields(settingsData.required_metadata_fields.join(', '))
      setRequiredMode(settingsData.required_metadata_mode)
      setOidcProviders(providersData.items)
      setIpAclRules(rulesData.items)
    } catch {
      toast.error('Failed to load enterprise security settings')
    } finally {
      setLoading(false)
    }
  }, [apiKey, canManage])

  useEffect(() => {
    void load()
  }, [load])

  async function handleSaveSettings() {
    if (!apiKey) return
    setSaving(true)
    try {
      const updated = await updateSecuritySettings(apiKey, {
        required_metadata_fields: requiredFields.split(',').map((v) => v.trim()).filter(Boolean),
        required_metadata_mode: requiredMode,
      })
      setSettings(updated)
      toast.success('Security settings saved')
    } catch {
      toast.error('Failed to save security settings')
    } finally {
      setSaving(false)
    }
  }

  async function handleSaveOidcProvider(e: React.FormEvent) {
    e.preventDefault()
    if (!apiKey) return
    let claimMappings: Record<string, unknown> = {}
    let claimsError = ''
    try { claimMappings = JSON.parse(oidcClaimMappingsStr || '{}') } catch { claimsError = 'Claim mappings must be valid JSON' }
    if (!oidcErrors.check({
      name: !oidcName.trim() && 'Enter a provider name',
      issuer_url: !/^https?:\/\/\S+$/.test(oidcIssuerUrl.trim()) && 'Enter the issuer URL, starting with https://',
      claim_mappings: claimsError,
    })) return
    try {
      if (editingOidcId) {
        const updated = await updateOidcProvider(apiKey, editingOidcId, {
          name: oidcName.trim(),
          issuer_url: oidcIssuerUrl.trim(),
          audience: oidcAudience.trim() || null,
          discovery_url: oidcDiscoveryUrl.trim() || null,
          jwks_uri: oidcJwksUri.trim() || null,
          client_id: oidcClientId.trim() || null,
          ...(oidcClientSecret ? { client_secret: oidcClientSecret } : {}),
          claim_mappings: claimMappings,
          is_active: oidcIsActive,
        })
        setOidcProviders((prev) => prev.map((item) => (item.id === updated.id ? updated : item)))
        toast.success('OIDC provider updated')
      } else {
        const created = await createOidcProvider(apiKey, {
          name: oidcName.trim(),
          issuer_url: oidcIssuerUrl.trim(),
          audience: oidcAudience.trim() || null,
          discovery_url: oidcDiscoveryUrl.trim() || null,
          jwks_uri: oidcJwksUri.trim() || null,
          client_id: oidcClientId.trim() || null,
          ...(oidcClientSecret ? { client_secret: oidcClientSecret } : {}),
          claim_mappings: claimMappings,
          is_active: oidcIsActive,
        })
        setOidcProviders((prev) => [...prev, created])
        toast.success('OIDC provider added')
      }
      resetOidcForm()
    } catch (err) {
      oidcErrors.fail(err, editingOidcId ? 'Failed to update OIDC provider' : 'Failed to add OIDC provider')
    }
  }

  function startEditOidcProvider(provider: OIDCProviderResponse) {
    setEditingOidcId(provider.id)
    setOidcName(provider.name)
    setOidcIssuerUrl(provider.issuer_url)
    setOidcAudience(provider.audience ?? '')
    setOidcDiscoveryUrl(provider.discovery_url ?? '')
    setOidcJwksUri(provider.jwks_uri ?? '')
    setOidcClientId(provider.client_id ?? '')
    setOidcClientSecret(undefined)
    setOidcClaimMappingsStr(JSON.stringify(provider.claim_mappings ?? {}, null, 2))
    setOidcIsActive(provider.is_active)
  }

  async function handleDeleteOidcProvider(id: string) {
    if (!apiKey) return
    const ok = await confirm({ title: 'Delete this OIDC provider?', description: 'Tokens from this issuer stop authenticating. Its client secret is deleted.', confirmLabel: 'Delete', destructive: true })
    if (!ok) return
    try {
      await deleteOidcProvider(apiKey, id)
      setOidcProviders((prev) => prev.filter((item) => item.id !== id))
      if (editingOidcId === id) resetOidcForm()
      toast.success('OIDC provider deleted')
    } catch {
      toast.error('Failed to delete OIDC provider')
    }
  }

  async function handleSaveIpAclRule(e: React.FormEvent) {
    e.preventDefault()
    if (!apiKey) return
    if (!aclErrors.check({
      cidr: !cidr.trim() && 'Enter an IP range in CIDR form, like 203.0.113.0/24',
      access_group_id: (scopeType === 'access_group' || scopeType === 'team') && !accessGroupId && 'Choose an access group',
      priority: priority.trim() !== '' && !/^\d+$/.test(priority.trim()) && 'Enter a whole number',
    })) return
    try {
      if (editingAclId) {
        const updated = await updateIpAclRule(apiKey, editingAclId, {
          api_key_id: apiKeyId.trim() || null,
          ...(scopeType === 'access_group' || scopeType === 'team' ? { access_group_id: accessGroupId || null } : {}),
          cidr: cidr.trim(),
          action: aclAction,
          priority: parseInt(priority, 10) || 100,
          description: description.trim() || null,
        })
        setIpAclRules((prev) => prev.map((item) => (item.id === updated.id ? updated : item)))
        toast.success('IP ACL rule updated')
      } else {
        const created = await createIpAclRule(apiKey, {
          scope_type: scopeType,
          cidr: cidr.trim(),
          action: aclAction,
          api_key_id: apiKeyId.trim() || null,
          access_group_id: scopeType === 'access_group' ? accessGroupId || null : null,
          priority: parseInt(priority, 10) || 100,
          description: description.trim() || null,
        })
        setIpAclRules((prev) => [...prev, created])
        toast.success('IP ACL rule created')
      }
      resetAclForm()
    } catch (err) {
      aclErrors.fail(err, editingAclId ? 'Failed to update IP ACL rule' : 'Failed to create IP ACL rule')
    }
  }

  function startEditIpAclRule(rule: IpAclRuleResponse) {
    setEditingAclId(rule.id)
    setScopeType(rule.scope_type)
    setAccessGroupId(rule.access_group_id ?? '')
    setCidr(rule.cidr)
    setAclAction(rule.action)
    setApiKeyId(rule.api_key_id ?? '')
    setPriority(String(rule.priority))
    setDescription(rule.description ?? '')
  }

  async function handleDeleteIpAclRule(id: string) {
    if (!apiKey) return
    const ok = await confirm({ title: 'Delete this IP ACL rule?', description: 'Gateway traffic is evaluated without it immediately.', confirmLabel: 'Delete', destructive: true })
    if (!ok) return
    try {
      await deleteIpAclRule(apiKey, id)
      setIpAclRules((prev) => prev.filter((item) => item.id !== id))
      if (editingAclId === id) resetAclForm()
      toast.success('IP ACL rule deleted')
    } catch {
      toast.error('Failed to delete IP ACL rule')
    }
  }

  async function handleTestIp() {
    if (!apiKey || !testIp.trim()) return
    try {
      const result = await testIpAcl(apiKey, { ip: testIp.trim(), api_key_id: apiKeyId.trim() || null })
      setTestResult(result.allowed ? 'Allowed' : 'Denied')
    } catch {
      toast.error('Failed to run ACL simulation')
    }
  }

  if (!canManage) {
    return (
      <div className="p-8">
        <h1 className="text-2xl font-bold text-slate-900 dark:text-white">Security</h1>
        <p className="mt-4 text-sm text-slate-500">Enterprise security controls require org-admin access.</p>
      </div>
    )
  }

  return (
    <div className="mx-auto max-w-6xl space-y-8 p-8">
      {dialog}
      <PageHeader
        title="Enterprise Security"
        icon={Shield}
        description="Stored secrets, sign-in providers, IP allow and deny policies, and required metadata."
        actions={
          <button
            type="button"
            onClick={() => void load()}
            disabled={loading}
            aria-label="Refresh security settings"
            className="flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-sm text-slate-600 hover:bg-slate-50 disabled:opacity-50 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-300 dark:hover:bg-slate-700"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? 'animate-spin' : ''}`} aria-hidden="true" />
            {loading ? 'Refreshing...' : 'Refresh'}
          </button>
        }
      />

      {apiKey && (
        <Suspense fallback={null}>
          <SecretsInventory apiKey={apiKey} />
        </Suspense>
      )}

      <section className="grid gap-4 rounded-xl border border-slate-200 bg-white p-4 dark:border-slate-700 dark:bg-slate-800/40 lg:grid-cols-2">
        <div className="lg:col-span-2">
          <h2 className="text-base font-semibold dark:text-white">Workspace Security Posture</h2>
          <p className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">
            Set request metadata enforcement (Reject is enforced by the gateway).
          </p>
        </div>
        <label className="text-sm">
          <span className="mb-1 block text-xs text-slate-500 dark:text-slate-400">Required metadata fields</span>
          <input value={requiredFields} onChange={(e) => setRequiredFields(e.target.value)} className={`${inputCls} w-full`} placeholder="user_id, session_id, workflow_id" />
        </label>
        <label className="text-sm">
          <span className="mb-1 block text-xs text-slate-500 dark:text-slate-400">Enforcement mode</span>
          <select value={requiredMode} onChange={(e) => setRequiredMode(e.target.value)} className={`${inputCls} w-full`}>
            <option value="warn">Warn only</option>
            <option value="reject">Reject request</option>
          </select>
        </label>
        <div className="lg:col-span-2">
          <button onClick={() => void handleSaveSettings()} disabled={saving || !settings} className="rounded-lg bg-indigo-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-indigo-700 disabled:opacity-50">
            {saving ? 'Saving...' : 'Save security settings'}
          </button>
        </div>
      </section>

      <section className="grid gap-6 lg:grid-cols-2">
        <div className="space-y-4 rounded-xl border border-slate-200 bg-white p-4 dark:border-slate-700 dark:bg-slate-800/40">
          <div className="flex items-start justify-between gap-3">
            <div>
              <h2 className="text-base font-semibold dark:text-white">OIDC Providers</h2>
              <p className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">
                Manage external issuers for gateway-level bearer auth and claim mapping.
              </p>
            </div>
            {editingOidcId && (
              <button type="button" onClick={resetOidcForm} aria-label="Cancel editing the OIDC provider" className="rounded-lg border border-slate-200 p-2 text-slate-500 hover:bg-slate-50 dark:border-slate-700 dark:text-slate-300 dark:hover:bg-slate-700">
                <X className="h-4 w-4" aria-hidden="true" />
              </button>
            )}
          </div>
          <form onSubmit={handleSaveOidcProvider} noValidate className="grid gap-3">
            <div className="grid min-w-0 gap-1">
              <label htmlFor="oidc-name" className="text-[11px] font-medium text-slate-600 dark:text-slate-300">Provider name</label>
              <input id="oidc-name" autoComplete="off" {...oidcErrors.field('name')} value={oidcName} onChange={(e) => setOidcName(e.target.value)} className={inputCls} placeholder="Okta production" required />
              <FieldError form={oidcErrors} name="name" />
            </div>
            <div className="grid min-w-0 gap-1">
              <label htmlFor="oidc-issuer" className="text-[11px] font-medium text-slate-600 dark:text-slate-300">Issuer URL</label>
              <input id="oidc-issuer" autoComplete="url" {...oidcErrors.field('issuer_url')} value={oidcIssuerUrl} onChange={(e) => setOidcIssuerUrl(e.target.value)} className={inputCls} placeholder="https://issuer.example.com" required />
              <FieldError form={oidcErrors} name="issuer_url" />
            </div>
            <label className="grid min-w-0 gap-1">
              <span className="text-[11px] font-medium text-slate-600 dark:text-slate-300">Audience</span>
              <input value={oidcAudience} onChange={(e) => setOidcAudience(e.target.value)} className={inputCls} placeholder="Audience (optional)" />
            </label>
            <div className="grid min-w-0 gap-1">
              <label htmlFor="oidc-discovery" className="text-[11px] font-medium text-slate-600 dark:text-slate-300">Discovery URL</label>
              <input id="oidc-discovery" autoComplete="url" {...oidcErrors.field('discovery_url')} value={oidcDiscoveryUrl} onChange={(e) => setOidcDiscoveryUrl(e.target.value)} className={inputCls} placeholder="Discovery URL (optional)" />
              <FieldError form={oidcErrors} name="discovery_url" />
            </div>
            <div className="grid min-w-0 gap-1">
              <label htmlFor="oidc-jwks" className="text-[11px] font-medium text-slate-600 dark:text-slate-300">JWKS URI</label>
              <input id="oidc-jwks" autoComplete="url" {...oidcErrors.field('jwks_uri')} value={oidcJwksUri} onChange={(e) => setOidcJwksUri(e.target.value)} className={inputCls} placeholder="JWKS URI (optional)" />
              <FieldError form={oidcErrors} name="jwks_uri" />
            </div>
            <label className="grid min-w-0 gap-1">
              <span className="text-[11px] font-medium text-slate-600 dark:text-slate-300">Client ID</span>
              <input value={oidcClientId} onChange={(e) => setOidcClientId(e.target.value)} className={inputCls} placeholder="Client ID (for SSO sign-in)" />
            </label>
            <SecretInput
              key={editingOidcId ?? 'new'}
              id="oidc-client-secret"
              label="Client secret"
              stored={oidcProviders.find((p) => p.id === editingOidcId)?.client_secret}
              value={oidcClientSecret}
              onChange={setOidcClientSecret}
            />
            <textarea id="oidc-claims" {...oidcErrors.field('claim_mappings')} value={oidcClaimMappingsStr} onChange={(e) => setOidcClaimMappingsStr(e.target.value)} className={`${inputCls} min-h-[100px]`} aria-label="Claim mappings JSON" />
            <FieldError form={oidcErrors} name="claim_mappings" />
            <label className="flex items-center gap-2 text-sm text-slate-600 dark:text-slate-300">
              <input type="checkbox" checked={oidcIsActive} onChange={(e) => setOidcIsActive(e.target.checked)} />
              Active
            </label>
            <button type="submit" className="rounded-lg bg-indigo-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-indigo-700">
              {editingOidcId ? 'Save OIDC provider' : 'Add OIDC provider'}
            </button>
          </form>
          <div className="space-y-2">
            {oidcProviders.length === 0 ? (
              <p className="text-sm text-slate-400">No OIDC providers configured.</p>
            ) : (
              oidcProviders.map((provider) => (
                <div key={provider.id} className="flex items-start justify-between gap-3 rounded-lg border border-slate-200 p-3 dark:border-slate-700">
                  <div className="min-w-0">
                    <p className="font-medium dark:text-slate-100">{provider.name}</p>
                    <p className="mt-1 break-all font-mono text-xs text-slate-500 dark:text-slate-400">{provider.issuer_url}</p>
                    <p className="mt-1 text-[11px] text-slate-500 dark:text-slate-400">
                      audience {provider.audience ?? 'unset'} · {provider.is_active ? 'active' : 'inactive'} · client secret {provider.client_secret ? 'stored' : 'not set'}
                    </p>
                  </div>
                  <div className="flex gap-2">
                    <button type="button" onClick={() => startEditOidcProvider(provider)} aria-label={`Edit ${provider.name}`} className="rounded-lg border border-slate-200 p-2 text-slate-600 hover:bg-slate-50 dark:border-slate-700 dark:text-slate-300 dark:hover:bg-slate-700">
                      <Pencil className="h-4 w-4" aria-hidden="true" />
                    </button>
                    <button type="button" onClick={() => void handleDeleteOidcProvider(provider.id)} aria-label={`Delete ${provider.name}`} className="rounded-lg border border-red-200 p-2 text-red-600 hover:bg-red-50 dark:border-red-900/40 dark:text-red-300 dark:hover:bg-red-950/30">
                      <Trash2 className="h-4 w-4" aria-hidden="true" />
                    </button>
                  </div>
                </div>
              ))
            )}
          </div>
        </div>

        <div className="space-y-4 rounded-xl border border-slate-200 bg-white p-4 dark:border-slate-700 dark:bg-slate-800/40">
          <div className="flex items-start justify-between gap-3">
            <div>
              <h2 className="text-base font-semibold dark:text-white">IP ACLs</h2>
              <p className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">
                Allow or deny gateway traffic by workspace, API key or access group, then simulate request outcomes. The first matching rule wins; with allow rules, unlisted IPs are refused.
              </p>
            </div>
            {editingAclId && (
              <button type="button" onClick={resetAclForm} aria-label="Cancel editing the IP ACL rule" className="rounded-lg border border-slate-200 p-2 text-slate-500 hover:bg-slate-50 dark:border-slate-700 dark:text-slate-300 dark:hover:bg-slate-700">
                <X className="h-4 w-4" aria-hidden="true" />
              </button>
            )}
          </div>

          <form onSubmit={handleSaveIpAclRule} noValidate className="grid gap-3 sm:grid-cols-2">
            <select value={scopeType} onChange={(e) => setScopeType(e.target.value)} className={inputCls} disabled={Boolean(editingAclId)} aria-label="Rule scope">
              <option value="workspace">workspace</option>
              <option value="api_key">api_key</option>
              <option value="access_group">access group</option>
              {(isPlatformAdmin || scopeType === 'global') && <option value="global">global (all workspaces)</option>}
              {scopeType === 'team' && <option value="team">legacy team</option>}
            </select>
            <select value={aclAction} onChange={(e) => setAclAction(e.target.value)} className={inputCls} aria-label="Rule action">
              <option value="allow">allow</option>
              <option value="deny">deny</option>
            </select>
            <div className="grid min-w-0 gap-1 sm:col-span-2">
              <label htmlFor="acl-cidr" className="text-[11px] font-medium text-slate-600 dark:text-slate-300">CIDR</label>
              <input id="acl-cidr" autoComplete="off" {...aclErrors.field('cidr')} value={cidr} onChange={(e) => setCidr(e.target.value)} className={`${inputCls} sm:col-span-2`} placeholder="203.0.113.0/24" required />
              <FieldError form={aclErrors} name="cidr" />
            </div>
            <label className="grid min-w-0 gap-1 sm:col-span-2">
              <span className="text-[11px] font-medium text-slate-600 dark:text-slate-300">API key ID</span>
              <input value={apiKeyId} onChange={(e) => setApiKeyId(e.target.value)} className={`${inputCls} sm:col-span-2`} placeholder="API key ID (optional)" />
            </label>
            {(scopeType === 'access_group' || scopeType === 'team') && (
              <div className="grid gap-1 sm:col-span-2">
              <select id="acl-group" {...aclErrors.field('access_group_id')} value={accessGroupId} onChange={(e) => setAccessGroupId(e.target.value)} className={`${inputCls} sm:col-span-2`} required aria-label="Access group">
                <option value="">Select an access group…</option>
                {accessGroups.map((group) => (
                  <option key={group.id} value={group.id}>{group.name}</option>
                ))}
              </select>
              <FieldError form={aclErrors} name="access_group_id" />
              </div>
            )}
            <div className="grid min-w-0 gap-1">
              <label htmlFor="acl-priority" className="text-[11px] font-medium text-slate-600 dark:text-slate-300">Priority</label>
              <input id="acl-priority" {...aclErrors.field('priority')} value={priority} onChange={(e) => setPriority(e.target.value)} className={inputCls} placeholder="100" />
              <FieldError form={aclErrors} name="priority" />
            </div>
            <label className="grid min-w-0 gap-1">
              <span className="text-[11px] font-medium text-slate-600 dark:text-slate-300">Description</span>
              <input value={description} onChange={(e) => setDescription(e.target.value)} className={inputCls} placeholder="Description" />
            </label>
            <div className="sm:col-span-2">
              <button type="submit" className="rounded-lg bg-indigo-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-indigo-700">
                {editingAclId ? 'Save ACL rule' : 'Add ACL rule'}
              </button>
            </div>
          </form>

          <div className="rounded-lg border border-slate-200 p-3 dark:border-slate-700">
            <p className="text-xs font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400">Policy Simulator</p>
            <div className="mt-2 flex flex-wrap gap-2">
              <label className="grid min-w-0 gap-1 min-w-[220px]">
                <span className="text-[11px] font-medium text-slate-600 dark:text-slate-300">IP address to simulate</span>
                <input value={testIp} onChange={(e) => setTestIp(e.target.value)} className={`${inputCls} min-w-[220px]`} placeholder="198.51.100.10" />
              </label>
              <button onClick={() => void handleTestIp()} className="rounded-lg border border-slate-200 px-3 py-1.5 text-sm text-slate-600 hover:bg-slate-50 dark:border-slate-700 dark:text-slate-300 dark:hover:bg-slate-700">
                Simulate
              </button>
              {testResult && (
                <span className={`rounded-full px-2 py-1 text-xs font-semibold ${testResult === 'Allowed' ? 'bg-emerald-100 text-emerald-700 dark:bg-emerald-900/30 dark:text-emerald-300' : 'bg-red-100 text-red-700 dark:bg-red-900/30 dark:text-red-300'}`}>
                  {testResult}
                </span>
              )}
            </div>
          </div>

          <div className="space-y-2">
            {ipAclRules.length === 0 ? (
              <p className="text-sm text-slate-400">No IP ACL rules configured.</p>
            ) : (
              ipAclRules.map((rule) => (
                <div key={rule.id} className="flex items-start justify-between gap-3 rounded-lg border border-slate-200 p-3 dark:border-slate-700">
                  <div>
                    <p className="font-mono text-sm dark:text-slate-100">{rule.cidr}</p>
                    <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">
                      {rule.action} · {rule.scope_type === 'access_group'
                        ? `access group ${accessGroups.find((g) => g.id === rule.access_group_id)?.name ?? rule.access_group_id ?? ''}`
                        : rule.scope_type} · priority {rule.priority}
                    </p>
                    {rule.team_name && !rule.access_group_id && (
                      <p className="mt-1 text-xs font-medium text-amber-700 dark:text-amber-400">
                        Legacy team rule &ldquo;{rule.team_name}&rdquo; — inactive. Edit it to assign an access group, or delete it.
                      </p>
                    )}
                    {rule.description && <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">{rule.description}</p>}
                  </div>
                  <div className="flex gap-2">
                    <button type="button" onClick={() => startEditIpAclRule(rule)} aria-label={`Edit IP ACL rule ${rule.cidr}`} className="rounded-lg border border-slate-200 p-2 text-slate-600 hover:bg-slate-50 dark:border-slate-700 dark:text-slate-300 dark:hover:bg-slate-700">
                      <Pencil className="h-4 w-4" aria-hidden="true" />
                    </button>
                    <button type="button" onClick={() => void handleDeleteIpAclRule(rule.id)} aria-label={`Delete IP ACL rule ${rule.cidr}`} className="rounded-lg border border-red-200 p-2 text-red-600 hover:bg-red-50 dark:border-red-900/40 dark:text-red-300 dark:hover:bg-red-950/30">
                      <Trash2 className="h-4 w-4" aria-hidden="true" />
                    </button>
                  </div>
                </div>
              ))
            )}
          </div>
        </div>
      </section>

      {apiKey && (
        <section className="grid gap-6 lg:grid-cols-2" aria-label="Sign-in providers">
          <AuthProvidersCard apiKey={apiKey} kind="oauth2" />
          <AuthProvidersCard apiKey={apiKey} kind="ldap" />
        </section>
      )}
    </div>
  )
}
