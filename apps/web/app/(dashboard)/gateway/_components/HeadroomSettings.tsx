'use client'

import type { HeadroomConfig } from '@/types/api'
import type { FormErrors } from '@/lib/form-errors'
import { FieldError } from '@/components/ui/field-error'
import { HEADROOM_MODES, type HeadroomField } from '@/components/gateway/headroom'
import { inputCls } from './shared'
import { RouteTestPanel } from './RouteTestPanel'

/**
 * Headroom section of a route's context-compiler settings (Wave 4). Writes
 * `context_compiler_config.headroom`; the compiler stage itself runs in the gateway's
 * preflight. Used by both the create and the edit route forms.
 */
export function HeadroomSettings<F extends string>({
  idPrefix,
  value,
  onChange,
  form,
  alias,
}: {
  idPrefix: string
  value: HeadroomConfig
  onChange: (next: HeadroomConfig) => void
  form: FormErrors<F | HeadroomField>
  /** Alias to preview against; the preview needs a saved route to resolve. */
  alias?: string
}) {
  const set = (patch: Partial<HeadroomConfig>) => onChange({ ...value, ...patch })
  const id = (s: string) => `${idPrefix}-headroom-${s}`
  const check = 'h-4 w-4 rounded border-slate-300 text-indigo-600 focus:ring-indigo-500'
  const mode = HEADROOM_MODES.find((m) => m.value === value.mode) ?? HEADROOM_MODES[0]
  return (
    <fieldset className="flex flex-col gap-2 rounded-lg border border-emerald-200 p-2 dark:border-emerald-900" aria-labelledby={id('legend')}>
      <legend id={id('legend')} className="px-1 text-[11px] font-semibold text-emerald-800 dark:text-emerald-300">Headroom token saving</legend>
      <div className="flex items-center gap-2">
        <input id={id('enabled')} type="checkbox" checked={value.enabled} onChange={(e) => set({ enabled: e.target.checked })} className={check} />
        <label htmlFor={id('enabled')} className="cursor-pointer text-[11px] text-slate-700 dark:text-slate-200">
          Compress what goes into the model (tool output, logs, diffs, prose)
        </label>
      </div>
      {value.enabled && (
        <>
          <div className="flex flex-col gap-1">
            <label htmlFor={id('mode')} className="text-[11px] text-slate-500 dark:text-slate-400">Mode</label>
            <select id={id('mode')} value={value.mode} onChange={(e) => set({ mode: e.target.value as HeadroomConfig['mode'] })} className={inputCls} aria-describedby={id('mode-help')}>
              {HEADROOM_MODES.map((m) => <option key={m.value} value={m.value}>{m.label}</option>)}
            </select>
            <p id={id('mode-help')} className="text-[10px] text-slate-500 dark:text-slate-400">{mode.help}</p>
          </div>
          <div className="flex items-center gap-2">
            <input id={id('kompress')} type="checkbox" checked={value.kompress} onChange={(e) => set({ kompress: e.target.checked })} className={check} aria-describedby={id('kompress-help')} />
            <label htmlFor={id('kompress')} className="cursor-pointer text-[11px] text-slate-700 dark:text-slate-200">Kompress (prose model)</label>
            <span id={id('kompress-help')} className="text-[10px] text-slate-500">Local ModernBERT model for prose; off saves memory but loses quality on prose.</span>
          </div>
          <div className="grid grid-cols-2 gap-2">
            <div className="flex flex-col gap-1">
              <label htmlFor={id('protect')} className="text-[11px] text-slate-500 dark:text-slate-400">Protect recent turns</label>
              <input
                id={id('protect')}
                {...form.field('protect_recent_turns')}
                type="number"
                min={0}
                max={100}
                step={1}
                value={Number.isNaN(value.protect_recent_turns) ? '' : value.protect_recent_turns}
                onChange={(e) => { set({ protect_recent_turns: e.target.value === '' ? NaN : Number(e.target.value) }); form.clear('protect_recent_turns') }}
                className={inputCls}
              />
              <FieldError form={form} name="protect_recent_turns" />
            </div>
            <div className="flex flex-col gap-1">
              <label htmlFor={id('min-tokens')} className="text-[11px] text-slate-500 dark:text-slate-400">Min tokens to compress</label>
              <input
                id={id('min-tokens')}
                {...form.field('min_tokens')}
                type="number"
                min={0}
                step={1}
                value={Number.isNaN(value.min_tokens) ? '' : value.min_tokens}
                onChange={(e) => { set({ min_tokens: e.target.value === '' ? NaN : Number(e.target.value) }); form.clear('min_tokens') }}
                className={inputCls}
              />
              <FieldError form={form} name="min_tokens" />
            </div>
          </div>
          <div className="flex items-center gap-2">
            <input id={id('lossless')} type="checkbox" checked={value.lossless_only} onChange={(e) => set({ lossless_only: e.target.checked })} className={check} />
            <label htmlFor={id('lossless')} className="cursor-pointer text-[11px] text-slate-700 dark:text-slate-200">Lossless only (skip any transform that drops content)</label>
          </div>
          <div className="flex items-start gap-2 rounded-md bg-amber-50 p-1.5 dark:bg-amber-950/30">
            <input id={id('verbosity')} type="checkbox" checked={value.verbosity_steering} onChange={(e) => set({ verbosity_steering: e.target.checked })} className={`${check} mt-0.5`} aria-describedby={id('verbosity-help')} />
            <div>
              <label htmlFor={id('verbosity')} className="cursor-pointer text-[11px] font-medium text-slate-700 dark:text-slate-200">Verbosity steering</label>
              <p id={id('verbosity-help')} className="text-[10px] text-amber-800 dark:text-amber-300">Changes model behaviour: asks the model for shorter answers. Off by default.</p>
            </div>
          </div>
        </>
      )}
      <details className="rounded-md border border-slate-200 p-1.5 dark:border-slate-700">
        <summary className="cursor-pointer text-[11px] font-medium text-slate-700 dark:text-slate-200">Preview on a sample request</summary>
        <div className="mt-2">
          <RouteTestPanel fixedAlias={alias} headroom={value} compact />
        </div>
      </details>
    </fieldset>
  )
}
