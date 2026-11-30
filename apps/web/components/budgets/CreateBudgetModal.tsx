'use client'

import { useEffect, useState } from 'react'
import { X } from 'lucide-react'
import type { Budget, BudgetSimulateResult } from '@/types/api'
import { createBudget, getAccessGroups, listApiKeys, simulateBudget } from '@/lib/api'
import { ModalFrame } from '@/components/ui/modal-frame'
import { useFormErrors } from '@/lib/form-errors'
import { FieldError } from '@/components/ui/field-error'

interface Props {
  apiKey: string
  onCreated: (budget: Budget) => void
  onClose: () => void
  initialScopeType?: Budget['scope_type']
  initialScopeId?: string
}

const fieldCls =
  'w-full rounded-md border border-gray-300 bg-white px-3 py-2 text-sm text-gray-900 placeholder:text-gray-400 focus:outline-none focus:ring-2 focus:ring-indigo-500 dark:border-gray-600 dark:bg-gray-800 dark:text-gray-100 dark:placeholder:text-gray-500'

const labelCls = 'mb-1 block text-sm font-medium text-gray-700 dark:text-gray-300'

interface ScopeOption {
  id: string
  label: string
}

export default function CreateBudgetModal({
  apiKey,
  onCreated,
  onClose,
  initialScopeType = 'workspace',
  initialScopeId = '',
}: Props) {
  const [scopeType, setScopeType] = useState<Budget['scope_type']>(initialScopeType)
  const [scopeId, setScopeId] = useState(initialScopeId)
  const [periodType, setPeriodType] = useState('daily')
  const [limitUsd, setLimitUsd] = useState('')
  const [action, setAction] = useState('block')
  const [downgradeModel, setDowngradeModel] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const budgetErrors = useFormErrors({ limit_usd: 'budget-limit', downgrade_to_model: 'budget-downgrade-model' })
  const [keyFilter, setKeyFilter] = useState('')
  const [simulation, setSimulation] = useState<BudgetSimulateResult | null>(null)
  const [simulating, setSimulating] = useState(false)

  const [accessGroups, setAccessGroups] = useState<ScopeOption[]>([])
  const [apiKeys, setApiKeys] = useState<ScopeOption[]>([])
  const [loadingEntities, setLoadingEntities] = useState(false)

  useEffect(() => {
    setScopeType(initialScopeType)
  }, [initialScopeType])

  useEffect(() => {
    setScopeId(initialScopeId)
  }, [initialScopeId])

  useEffect(() => {
    if (scopeType === 'access_group' && accessGroups.length === 0) {
      setLoadingEntities(true)
      getAccessGroups(apiKey)
        .then((resp) => {
          const items = Array.isArray(resp) ? resp : resp.items ?? []
          setAccessGroups(
            items.map((g: { id: string; name: string }) => ({ id: g.id, label: g.name }))
          )
        })
        .catch(() => {})
        .finally(() => setLoadingEntities(false))
    }
    if ((scopeType === 'api_key' || scopeType === 'model') && apiKeys.length === 0) {
      setLoadingEntities(true)
      listApiKeys(apiKey)
        .then((keys) => {
          setApiKeys(
            keys.map((k: { id: string; name?: string | null; key_prefix?: string }) => ({
              id: k.id,
              label: k.name || k.key_prefix || k.id.slice(0, 8),
            }))
          )
        })
        .catch(() => {})
        .finally(() => setLoadingEntities(false))
    }
  }, [scopeType, apiKey, accessGroups.length, apiKeys.length])

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault()
    setError(null)
    if (!budgetErrors.check({
      limit_usd: !(Number(limitUsd) > 0) && 'Enter a limit greater than 0, like 10.00',
      downgrade_to_model: (action === 'downgrade' || action === 'fallback') && !downgradeModel.trim() && 'Enter the model to switch to',
    })) return
    setSubmitting(true)
    try {
      const budget = await createBudget(apiKey, {
        scope_type: scopeType,
        scope_id: scopeType !== 'workspace' ? scopeId || null : null,
        api_key_id: scopeType === 'model' ? keyFilter || null : null,
        period_type: periodType,
        limit_usd: parseFloat(limitUsd),
        action,
        downgrade_to_model:
          action === 'downgrade' || action === 'fallback' ? downgradeModel || null : null,
      })
      onCreated(budget)
      onClose()
    } catch (err) {
      setError(budgetErrors.apply(err, 'Failed to create budget'))
    } finally {
      setSubmitting(false)
    }
  }

  async function handleSimulate() {
    setError(null)
    setSimulation(null)
    if (!limitUsd || Number(limitUsd) <= 0) {
      setError('Enter a limit to simulate')
      return
    }
    setSimulating(true)
    try {
      setSimulation(
        await simulateBudget(apiKey, {
          scope_type: scopeType,
          scope_id: scopeType !== 'workspace' ? scopeId || null : null,
          api_key_id: scopeType === 'model' ? keyFilter || null : null,
          period_type: periodType,
          limit_usd: parseFloat(limitUsd),
          action,
          days: 30,
        })
      )
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Simulation failed')
    } finally {
      setSimulating(false)
    }
  }

  const renderScopeIdInput = () => {
    if (scopeType === 'workspace') return null

    if (scopeType === 'model') {
      return (
        <div className="space-y-3">
          <div>
            <label htmlFor="budget-model-pattern" className={labelCls}>Model or pattern</label>
            <input
              id="budget-model-pattern"
              type="text"
              value={scopeId}
              onChange={(e) => setScopeId(e.target.value)}
              required
              placeholder="gpt-4o or gpt-4*"
              className={fieldCls}
            />
            <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">
              Exact model name, or a prefix ending in *. A route serving a model over this budget is
              skipped; with no route left the gateway returns 429.
            </p>
          </div>
          <div>
            <label htmlFor="budget-key-filter" className={labelCls}>Only for API key (optional)</label>
            <select
              id="budget-key-filter"
              value={keyFilter}
              onChange={(e) => setKeyFilter(e.target.value)}
              className={fieldCls}
            >
              <option value="">All keys</option>
              {apiKeys.map((k) => (
                <option key={k.id} value={k.id}>
                  {k.label}
                </option>
              ))}
            </select>
          </div>
        </div>
      )
    }

    if (scopeType === 'access_group') {
      return (
        <div>
          <label htmlFor="createbudgetmodal-access-group" className={labelCls}>Access group</label>
          {loadingEntities ? (
            <p className="text-sm text-gray-400">Loading access groups…</p>
          ) : accessGroups.length > 0 ? (
            <select id="createbudgetmodal-access-group"
              value={scopeId}
              onChange={(e) => setScopeId(e.target.value)}
              required
              className={fieldCls}
            >
              <option value="">Select an access group</option>
              {accessGroups.map((g) => (
                <option key={g.id} value={g.id}>
                  {g.label}
                </option>
              ))}
            </select>
          ) : (
            <label className="grid min-w-0 gap-1">
              <span className="text-[11px] font-medium text-slate-600 dark:text-slate-300">Access group UUID</span>
              <input
                type="text"
                value={scopeId}
                onChange={(e) => setScopeId(e.target.value)}
                required
                placeholder="Access group UUID"
                className={fieldCls}
              />
            </label>
          )}
          <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">
            This budget will apply to all traffic from members of this access group.
          </p>
        </div>
      )
    }

    if (scopeType === 'api_key') {
      return (
        <div>
          <label htmlFor="createbudgetmodal-api-key" className={labelCls}>API key</label>
          {loadingEntities ? (
            <p className="text-sm text-gray-400">Loading API keys…</p>
          ) : apiKeys.length > 0 ? (
            <select id="createbudgetmodal-api-key"
              value={scopeId}
              onChange={(e) => setScopeId(e.target.value)}
              required
              className={fieldCls}
            >
              <option value="">Select an API key</option>
              {apiKeys.map((k) => (
                <option key={k.id} value={k.id}>
                  {k.label}
                </option>
              ))}
            </select>
          ) : (
            <label className="grid min-w-0 gap-1">
              <span className="text-[11px] font-medium text-slate-600 dark:text-slate-300">API key UUID</span>
              <input
                type="text"
                value={scopeId}
                onChange={(e) => setScopeId(e.target.value)}
                required
                placeholder="API key UUID"
                className={fieldCls}
              />
            </label>
          )}
          <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">
            This budget will apply to all traffic authenticated by this API key.
          </p>
        </div>
      )
    }

    return (
      <div>
        <label className={labelCls}>
          {scopeType === 'end_user'
            ? 'End user ID'
            : scopeType === 'feature_tag'
              ? 'Feature tag'
              : scopeType === 'app'
                ? 'Application ID'
                : 'Provider profile ID'}
        </label>
        <label className="grid min-w-0 gap-1">
          <span className="text-[11px] font-medium text-slate-600 dark:text-slate-300">Scope ID</span>
          <input
            type="text"
            value={scopeId}
            onChange={(e) => setScopeId(e.target.value)}
            required
            placeholder={
              scopeType === 'end_user'
                ? 'u_12345'
                : scopeType === 'feature_tag'
                  ? 'support-chat'
                  : 'UUID'
            }
            className={fieldCls}
          />
        </label>
        {scopeType === 'provider_profile' && scopeId && (
          <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">
            This budget will be attached to the selected provider profile.
          </p>
        )}
      </div>
    )
  }

  return (
    <ModalFrame onClose={onClose} className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4">
      <div className="w-full max-w-md rounded-xl border border-gray-200 bg-white shadow-xl dark:border-gray-700 dark:bg-gray-900">
        <div className="flex items-center justify-between border-b border-gray-200 px-6 py-4 dark:border-gray-700">
          <h2 className="text-base font-semibold text-gray-900 dark:text-white">New Budget</h2>
          <button type="button" onClick={onClose} aria-label="Close" className="text-gray-400 hover:text-gray-600 dark:hover:text-gray-300">
            <X className="h-5 w-5" />
          </button>
        </div>

        <form onSubmit={handleSubmit} noValidate className="space-y-4 px-6 py-5">
          {error && (
            <p role="alert" className="rounded border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-600 dark:border-red-800 dark:bg-red-950 dark:text-red-400">
              {error}
            </p>
          )}

          <div>
            <label htmlFor="budget-scope-type" className={labelCls}>Scope type</label>
            <select
              id="budget-scope-type"
              value={scopeType}
              onChange={(e) => {
                setScopeType(e.target.value as Budget['scope_type'])
                setScopeId('')
              }}
              className={fieldCls}
            >
              <option value="workspace">Workspace (all traffic)</option>
              <option value="end_user">End user</option>
              <option value="feature_tag">Feature tag</option>
              <option value="app">App / workflow</option>
              <option value="access_group">Access group</option>
              <option value="api_key">API key</option>
              <option value="provider_profile">Provider profile</option>
              <option value="model">Model</option>
            </select>
          </div>

          {renderScopeIdInput()}

          <div>
            <label htmlFor="budget-period" className={labelCls}>Period</label>
            <select id="budget-period" value={periodType} onChange={(e) => setPeriodType(e.target.value)} className={fieldCls}>
              <option value="daily">Daily</option>
              <option value="weekly">Weekly</option>
              <option value="monthly">Monthly</option>
              <option value="total">Total (lifetime)</option>
            </select>
          </div>

          <div>
            <label htmlFor="budget-limit" className={labelCls}>Limit (USD)</label>
            <input {...budgetErrors.field('limit_usd')}
              id="budget-limit"
              type="number"
              step="0.01"
              min="0.01"
              value={limitUsd}
              onChange={(e) => setLimitUsd(e.target.value)}
              required
              placeholder="10.00"
              className={fieldCls}
            />
            <FieldError form={budgetErrors} name="limit_usd" />
          </div>

          <div>
            <label htmlFor="budget-action" className={labelCls}>Action on breach</label>
            <select id="budget-action" value={action} onChange={(e) => setAction(e.target.value)} className={fieldCls}>
              <option value="block">Block (gateway returns 429)</option>
              <option value="notify">Notify only (allow call)</option>
              <option value="downgrade">Downgrade model</option>
              <option value="throttle">Throttle traffic</option>
              <option value="fallback">Fallback to model</option>
            </select>
          </div>

          {(action === 'downgrade' || action === 'fallback') && (
            <div>
              <label className={labelCls}>
                {action === 'fallback' ? 'Fallback to model' : 'Downgrade to model'}
              </label>
              <div className="grid min-w-0 gap-1">
                <label htmlFor="budget-downgrade-model" className="text-[11px] font-medium text-slate-600 dark:text-slate-300">Model</label>
                <input id="budget-downgrade-model" autoComplete="off" {...budgetErrors.field('downgrade_to_model')}
                  type="text"
                  value={downgradeModel}
                  onChange={(e) => setDowngradeModel(e.target.value)}
                  required
                  placeholder="gpt-4o-mini"
                  className={fieldCls}
                />
                <FieldError form={budgetErrors} name="downgrade_to_model" />
              </div>
            </div>
          )}

          {simulation && (
            <div role="status" className="rounded-md border border-slate-200 bg-slate-50 px-3 py-2 text-xs text-slate-700 dark:border-slate-700 dark:bg-slate-800/60 dark:text-slate-200">
              <p className="font-medium">Last {simulation.days} days: {simulation.summary}</p>
              <p className="mt-1 text-slate-500 dark:text-slate-400">
                ${Number(simulation.total_spend_usd).toFixed(4)} over {simulation.total_calls} calls in scope
                {simulation.first_breach_at
                  ? `; first breach ${new Date(simulation.first_breach_at).toLocaleString()}`
                  : ''}
              </p>
            </div>
          )}

          <div className="flex justify-end gap-2 pt-2">
            <button
              type="button"
              onClick={handleSimulate}
              disabled={simulating}
              className="mr-auto rounded-md border border-indigo-200 px-3 py-2 text-sm text-indigo-700 hover:bg-indigo-50 disabled:opacity-60 dark:border-indigo-800 dark:text-indigo-300 dark:hover:bg-indigo-950/40"
            >
              {simulating ? 'Simulating…' : 'Simulate last 30 days'}
            </button>
            <button
              type="button"
              onClick={onClose}
              className="rounded-md border border-gray-300 bg-white px-4 py-2 text-sm text-gray-700 hover:bg-gray-50 dark:border-gray-600 dark:bg-gray-800 dark:text-gray-300 dark:hover:bg-gray-700"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={submitting}
              className="rounded-md bg-indigo-600 px-4 py-2 text-sm font-medium text-white hover:bg-indigo-700 disabled:opacity-60"
            >
              {submitting ? 'Creating...' : 'Create Budget'}
            </button>
          </div>
        </form>
      </div>
    </ModalFrame>
  )
}
