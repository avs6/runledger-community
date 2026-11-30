'use client'

import { useState } from 'react'
import { X } from 'lucide-react'
import type { BillingPeriod } from '@/types/api'
import { createBillingPeriod } from '@/lib/api'
import { ModalFrame } from '@/components/ui/modal-frame'
import { useFormErrors } from '@/lib/form-errors'
import { FieldError } from '@/components/ui/field-error'

function lastDayOfMonth(year: number, month: number): number {
  return new Date(year, month, 0).getDate()
}

function defaultDates() {
  const now = new Date()
  const year = now.getFullYear()
  const month = now.getMonth() + 1
  const start = `${year}-${String(month).padStart(2, '0')}-01`
  const end = `${year}-${String(month).padStart(2, '0')}-${lastDayOfMonth(year, month)}`
  return { start, end }
}

interface Props {
  apiKey: string
  onCreated: (period: BillingPeriod) => void
  onClose: () => void
}

export default function CreatePeriodModal({ apiKey, onCreated, onClose }: Props) {
  const { start: defaultStart, end: defaultEnd } = defaultDates()
  const [periodStart, setPeriodStart] = useState(defaultStart)
  const [periodEnd, setPeriodEnd] = useState(defaultEnd)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const periodErrors = useFormErrors({ period_start: 'period-start', period_end: 'period-end' })

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault()
    setError(null)
    if (!periodErrors.check({
      period_start: !periodStart && 'Choose a start date',
      period_end: (!periodEnd && 'Choose an end date') || (periodStart && periodEnd <= periodStart && 'The end date must be after the start date'),
    })) return
    setSaving(true)
    try {
      const period = await createBillingPeriod(apiKey, {
        period_start: periodStart,
        period_end: periodEnd,
      })
      onCreated(period)
      onClose()
    } catch (err) {
      setError(periodErrors.apply(err, 'Failed to create period'))
    } finally {
      setSaving(false)
    }
  }

  return (
    <ModalFrame onClose={onClose} className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4">
      <div className="w-full max-w-md rounded-2xl bg-white p-6 shadow-xl dark:bg-slate-900">
        <div className="mb-4 flex items-center justify-between">
          <h2 className="text-lg font-semibold text-slate-950 dark:text-white">New Billing Period</h2>
          <button aria-label="Close" onClick={onClose} className="text-gray-400 hover:text-gray-600 dark:hover:text-gray-200">
            <X aria-hidden="true" className="h-5 w-5" />
          </button>
        </div>

        <form onSubmit={handleSubmit} noValidate className="space-y-4">
          <div className="block text-sm">
            <label htmlFor="period-start" className="font-medium text-slate-700 dark:text-slate-300">Period Start</label>
            <input id="period-start" {...periodErrors.field('period_start')}
              type="date"
              value={periodStart}
              onChange={(e) => setPeriodStart(e.target.value)}
              required
              className="mt-1 w-full rounded-xl border border-slate-300 px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-indigo-500 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
            />
            <FieldError form={periodErrors} name="period_start" />
          </div>

          <div className="block text-sm">
            <label htmlFor="period-end" className="font-medium text-slate-700 dark:text-slate-300">Period End</label>
            <input id="period-end" {...periodErrors.field('period_end')}
              type="date"
              value={periodEnd}
              onChange={(e) => setPeriodEnd(e.target.value)}
              required
              className="mt-1 w-full rounded-xl border border-slate-300 px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-indigo-500 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
            />
            <FieldError form={periodErrors} name="period_end" />
          </div>

          {error ? <p role="alert" className="text-sm text-red-600">{error}</p> : null}

          <div className="flex justify-end gap-2 pt-2">
            <button
              type="button"
              onClick={onClose}
              className="rounded-xl border border-slate-300 px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50 dark:border-slate-700 dark:text-slate-200 dark:hover:bg-slate-800"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={saving}
              className="rounded-xl bg-indigo-600 px-4 py-2 text-sm font-medium text-white hover:bg-indigo-700 disabled:opacity-50"
            >
              {saving ? 'Creating...' : 'Create'}
            </button>
          </div>
        </form>
      </div>
    </ModalFrame>
  )
}
