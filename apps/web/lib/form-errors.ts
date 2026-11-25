'use client'

import { useCallback, useMemo, useRef, useState } from 'react'
import { toast } from 'sonner'
import { apiErrorMessage } from '@/lib/api/client'

/**
 * Inline field errors, the same way in every form (WCAG 3.3.1, review W2-B3).
 *
 *   const form = useFormErrors({ alias: 'route-alias', model: 'route-model' })   // field → input id
 *
 *   async function onSubmit(e) {
 *     e.preventDefault()
 *     if (!form.check({ alias: !alias.trim() && 'Enter an alias' })) return    // focuses the first bad field
 *     try { await save() } catch (err) { form.fail(err, 'Could not save route') } // 422 → inline, rest → toast
 *   }
 *
 *   <input id="route-alias" {...form.field('alias')} />
 *   <FieldError form={form} name="alias" />
 *
 * - `field(name)` gives `aria-invalid` and an `aria-describedby` that points at the message
 *   (merged with any hint id you pass).
 * - `check(rules)` sets one message per failing field and moves focus to the first one, in the
 *   order the rules are written.
 * - `apply(err)` maps a FastAPI 422 (`detail[].loc`) or a `{detail: {field: msg}}` body onto known
 *   fields and returns a message for anything it could not place (for a toast), or null.
 * - `fail(err, fallback)` is `apply` plus `toast.error` for the non-field remainder.
 *
 * Keep the toast only for errors that don't belong to a field (network, permission, conflict).
 */
export interface FormErrors<F extends string> {
  errors: Partial<Record<F, string>>
  /** Props for the control: aria-invalid + aria-describedby. */
  field: (name: F, describedBy?: string) => { 'aria-invalid'?: true; 'aria-describedby'?: string }
  /** id of the message element for `name`. */
  errorId: (name: F) => string
  /** Validate; returns true when every rule passes. A rule is an error message or a falsy value. */
  check: (rules: Partial<Record<F, string | false | null | undefined | 0 | ''>>) => boolean
  /** Put API field errors inline. Returns the message that could not be placed, or null. */
  apply: (err: unknown, fallback?: string) => string | null
  /** apply() and toast the remainder. */
  fail: (err: unknown, fallback?: string) => void
  set: (name: F, message: string | null) => void
  clear: (name?: F) => void
  focusFirst: (names?: F[]) => void
}

const FOCUSABLE = 'input:not([type=hidden]):not([disabled]),select:not([disabled]),textarea:not([disabled]),button:not([disabled]),[tabindex]:not([tabindex="-1"])'

export function useFormErrors<F extends string>(ids: Record<F, string>): FormErrors<F> {
  const [errors, setErrors] = useState<Partial<Record<F, string>>>({})
  const idsRef = useRef(ids)
  idsRef.current = ids

  const focusFirst = useCallback((names?: F[]) => {
    const order = names ?? (Object.keys(idsRef.current) as F[])
    // Wait one frame so the message (and aria-invalid) are rendered before focus lands.
    requestAnimationFrame(() => {
      for (const n of order) {
        const el = document.getElementById(idsRef.current[n])
        // A fieldset or group id focuses its first control.
        const target = el && (el.matches(FOCUSABLE) ? el : el.querySelector<HTMLElement>(FOCUSABLE))
        if (target) { target.focus(); return }
      }
    })
  }, [])

  const check = useCallback((rules: Partial<Record<F, string | false | null | undefined | 0 | ''>>) => {
    const next: Partial<Record<F, string>> = {}
    const bad: F[] = []
    for (const [k, v] of Object.entries(rules) as [F, unknown][]) {
      if (typeof v === 'string' && v) { next[k] = v; bad.push(k) }
    }
    setErrors(next)
    if (bad.length) focusFirst(bad)
    return bad.length === 0
  }, [focusFirst])

  const apply = useCallback((err: unknown, fallback = 'Request failed') => {
    const known = Object.keys(idsRef.current) as F[]
    const placed: Partial<Record<F, string>> = {}
    const loose: string[] = []
    const body = parseErrorBody(err)
    const detail = body?.detail
    if (Array.isArray(detail)) {
      for (const d of detail) {
        const loc: unknown[] = Array.isArray(d?.loc) ? d.loc : []
        const name = [...loc].reverse().find((p) => typeof p === 'string' && known.includes(p as F)) as F | undefined
        const msg = humanize(String(d?.msg ?? 'Invalid value'))
        if (name && !placed[name]) placed[name] = msg
        else if (!name) loose.push(msg)
      }
    } else if (detail && typeof detail === 'object') {
      for (const [k, v] of Object.entries(detail as Record<string, unknown>)) {
        if (known.includes(k as F) && typeof v === 'string') placed[k as F] = v
      }
    }
    const names = Object.keys(placed) as F[]
    setErrors(placed)
    if (names.length) {
      focusFirst(known.filter((k) => names.includes(k)))
      return loose.length ? loose.join('; ') : null
    }
    return apiErrorMessage(err, fallback)
  }, [focusFirst])

  const fail = useCallback((err: unknown, fallback?: string) => {
    const rest = apply(err, fallback)
    if (rest) toast.error(rest)
  }, [apply])

  const set = useCallback((name: F, message: string | null) => {
    setErrors((prev) => {
      const next = { ...prev }
      if (message) next[name] = message
      else delete next[name]
      return next
    })
  }, [])

  const clear = useCallback((name?: F) => {
    if (name === undefined) setErrors({})
    else set(name, null)
  }, [set])

  const errorId = useCallback((name: F) => `${idsRef.current[name]}-error`, [])

  const field = useCallback((name: F, describedBy?: string) => {
    const has = Boolean(errors[name])
    const ids = [describedBy, has ? `${idsRef.current[name]}-error` : undefined].filter(Boolean).join(' ')
    return {
      ...(has ? { 'aria-invalid': true as const } : {}),
      ...(ids ? { 'aria-describedby': ids } : {}),
    }
  }, [errors])

  return useMemo(
    () => ({ errors, field, errorId, check, apply, fail, set, clear, focusFirst }),
    [errors, field, errorId, check, apply, fail, set, clear, focusFirst],
  )
}

function parseErrorBody(err: unknown): { detail?: unknown } | null {
  if (!(err instanceof Error)) return null
  const match = err.message.match(/^API \d+: ([\s\S]*)$/)
  if (!match) return null
  try { return JSON.parse(match[1]) } catch { return null }
}

/** Pydantic messages read better without the "Value error, " prefix. */
function humanize(msg: string): string {
  return msg.replace(/^Value error, /, '').replace(/^\w/, (c) => c.toUpperCase())
}
