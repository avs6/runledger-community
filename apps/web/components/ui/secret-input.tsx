'use client'

import { useMemo, useState } from 'react'
import { KeyRound, Undo2 } from 'lucide-react'
import { SECRET_MASK } from '@/lib/api'

/**
 * Write-only secret field (review S-03, shared kit since W2-B). A stored secret is shown masked
 * with a "Replace" button; the value only goes back to the API when the user typed a new one.
 * `onChange(undefined)` means "keep the stored value". `stored` is the API's mask, or `true`
 * for endpoints that only report whether a secret is set (e.g. `has_secret_access_key`).
 */
export function SecretInput({
  id,
  label,
  stored,
  value,
  onChange,
  placeholder,
  required,
}: {
  id: string
  label: string
  /** The API's masked value ('••••••••') or `true` when a secret is stored, else null/false. */
  stored: string | boolean | null | undefined
  value: string | undefined
  onChange: (value: string | undefined) => void
  placeholder?: string
  required?: boolean
}) {
  const hasStored = Boolean(stored)
  const [replacing, setReplacing] = useState(!hasStored)
  const inputCls =
    'w-full rounded border border-slate-300 bg-white px-3 py-1.5 text-sm text-slate-900 placeholder:text-slate-500 focus:outline-none focus:ring-2 focus:ring-indigo-500 dark:border-slate-600 dark:bg-slate-800 dark:text-slate-100'

  return (
    <div className="space-y-1">
      <label htmlFor={id} className="block text-xs text-slate-600 dark:text-slate-400">{label}</label>
      {hasStored && !replacing ? (
        <div className="flex items-center gap-2">
          <span id={id} className="flex flex-1 items-center gap-2 rounded border border-slate-200 bg-slate-50 px-3 py-1.5 font-mono text-sm text-slate-600 dark:border-slate-700 dark:bg-slate-800/60 dark:text-slate-300">
            <KeyRound className="h-3.5 w-3.5" aria-hidden="true" />
            {SECRET_MASK}
            <span className="sr-only">(stored; not shown)</span>
          </span>
          <button
            type="button"
            onClick={() => setReplacing(true)}
            aria-label={`Replace ${label}`}
            className="rounded-lg border border-slate-200 px-2.5 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50 dark:border-slate-700 dark:text-slate-200 dark:hover:bg-slate-700"
          >
            Replace
          </button>
        </div>
      ) : (
        <div className="flex items-center gap-2">
          <input
            id={id}
            type="password"
            autoComplete="new-password"
            value={value ?? ''}
            onChange={(e) => onChange(e.target.value || undefined)}
            placeholder={placeholder ?? (hasStored ? 'New value' : '')}
            required={required && !hasStored}
            className={inputCls}
          />
          {hasStored && (
            <button
              type="button"
              onClick={() => { setReplacing(false); onChange(undefined) }}
              aria-label={`Keep the stored ${label}`}
              className="rounded-lg border border-slate-200 p-2 text-slate-500 hover:bg-slate-50 dark:border-slate-700 dark:text-slate-300 dark:hover:bg-slate-700"
            >
              <Undo2 className="h-3.5 w-3.5" aria-hidden="true" />
            </button>
          )}
        </div>
      )}
    </div>
  )
}

/** Keys of a JSON object whose value is the API's secret mask. */
function maskedKeys(json: string): string[] {
  try {
    const parsed = JSON.parse(json || '{}') as unknown
    if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) return []
    return Object.entries(parsed as Record<string, unknown>).filter(([, v]) => v === SECRET_MASK).map(([k]) => k)
  } catch {
    return []
  }
}

/**
 * "Replace" actions for secrets inside a JSON config editor (pass-through auth config and the
 * like). The API masks secret keys as '••••••••' and keeps the stored value when the mask is sent
 * back; this lists those keys with a Replace button that takes a new value in a password field and
 * writes it into the JSON, so nobody has to hand-edit the mask (review W2-B, carry-over S-03).
 */
export function MaskedConfigSecrets({ json, onChange, idPrefix }: { json: string; onChange: (json: string) => void; idPrefix: string }) {
  const keys = useMemo(() => maskedKeys(json), [json])
  const [editing, setEditing] = useState<string | null>(null)
  const [draft, setDraft] = useState('')
  if (keys.length === 0 && editing === null) return null

  function apply(key: string) {
    try {
      const parsed = JSON.parse(json || '{}') as Record<string, unknown>
      parsed[key] = draft
      onChange(JSON.stringify(parsed, null, 2))
    } catch {
      /* invalid JSON: the editor's own validation reports it */
    }
    setEditing(null)
    setDraft('')
  }

  return (
    <div className="space-y-1.5 rounded-lg border border-slate-200 bg-slate-50 p-2 text-xs dark:border-slate-700 dark:bg-slate-800/60">
      <p className="text-slate-600 dark:text-slate-300">Stored secrets are masked and kept unless you replace them.</p>
      <ul className="space-y-1">
        {keys.map((key) => (
          <li key={key} className="flex flex-wrap items-center gap-2">
            <KeyRound className="h-3.5 w-3.5 text-slate-500 dark:text-slate-400" aria-hidden="true" />
            <code className="font-mono text-slate-800 dark:text-slate-200">{key}</code>
            {editing === key ? (
              <>
                <label htmlFor={`${idPrefix}-${key}`} className="sr-only">New value for {key}</label>
                <input
                  id={`${idPrefix}-${key}`}
                  type="password"
                  autoComplete="new-password"
                  value={draft}
                  onChange={(e) => setDraft(e.target.value)}
                  className="min-w-0 flex-1 rounded border border-slate-300 bg-white px-2 py-1 text-xs text-slate-900 dark:border-slate-600 dark:bg-slate-900 dark:text-slate-100"
                />
                <button type="button" disabled={!draft} onClick={() => apply(key)}
                  className="rounded-md bg-blue-700 px-2 py-1 font-medium text-white hover:bg-blue-800 disabled:opacity-50">
                  Use new value
                </button>
                <button type="button" onClick={() => { setEditing(null); setDraft('') }}
                  className="rounded-md border border-slate-200 px-2 py-1 text-slate-700 hover:bg-white dark:border-slate-600 dark:text-slate-200 dark:hover:bg-slate-700">
                  Keep stored
                </button>
              </>
            ) : (
              <button type="button" onClick={() => { setEditing(key); setDraft('') }} aria-label={`Replace ${key}`}
                className="rounded-md border border-slate-200 px-2 py-0.5 font-medium text-slate-700 hover:bg-white dark:border-slate-600 dark:text-slate-200 dark:hover:bg-slate-700">
                Replace
              </button>
            )}
          </li>
        ))}
      </ul>
    </div>
  )
}
