'use client'

import { useState } from 'react'
import { useSession } from 'next-auth/react'
import { Star, CheckCircle } from 'lucide-react'
import { toast } from 'sonner'
import { submitScore } from '@/lib/api'
import { useFormErrors } from '@/lib/form-errors'
import { FieldError } from '@/components/ui/field-error'

interface Props {
  runId: string
}

const inputCls =
  'rounded border border-gray-300 dark:border-gray-600 bg-white dark:bg-gray-800 text-gray-900 dark:text-gray-100 px-3 py-1.5 text-sm focus:outline-none focus:ring-2 focus:ring-indigo-500 dark:focus:ring-indigo-400'

export default function RunScorePanel({ runId }: Props) {
  const { data: session } = useSession()
  const apiKey = (session as { apiKey?: string })?.apiKey ?? ''

  const [scoreName, setScoreName] = useState('quality')
  const [scoreValue, setScoreValue] = useState<string>('1.0')
  const [scoreLabel, setScoreLabel] = useState('')
  const [scoreConfidence, setScoreConfidence] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const scoreErrors = useFormErrors({ value: 'runscorepanel-value-0-1', confidence: 'runscorepanel-confidence' })
  const [submitted, setSubmitted] = useState(false)

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault()
    if (!apiKey) return
    const val = parseFloat(scoreValue)
    const conf = scoreConfidence.trim() === '' ? null : Number(scoreConfidence)
    if (!scoreErrors.check({
      value: (Number.isNaN(val) || val < 0 || val > 1) && 'Enter a value between 0 and 1',
      confidence: conf !== null && !(conf >= 0 && conf <= 1) && 'Enter a confidence between 0 and 1',
    })) return
    setSubmitting(true)
    try {
      await submitScore(apiKey, {
        name: scoreName.trim(),
        value: val,
        run_id: runId,
        label: scoreLabel.trim() || null,
        source: 'human',
        confidence: scoreConfidence ? parseFloat(scoreConfidence) : null,
      })
      setSubmitted(true)
      toast.success('Score submitted')
    } catch (err) {
      scoreErrors.fail(err, 'Failed to submit score')
    } finally {
      setSubmitting(false)
    }
  }

  if (submitted) {
    return (
      <div className="flex items-center gap-2 rounded-xl border border-emerald-200 bg-emerald-50 p-4 dark:border-emerald-800/50 dark:bg-emerald-950/30">
        <CheckCircle className="h-4 w-4 text-emerald-500" />
        <span className="text-sm text-emerald-700 dark:text-emerald-300">Score recorded.</span>
        <button
          onClick={() => { setSubmitted(false); setScoreValue('1.0'); setScoreLabel(''); setScoreConfidence('') }}
          className="ml-auto text-xs text-emerald-600 hover:underline dark:text-emerald-400"
        >
          Add another
        </button>
      </div>
    )
  }

  return (
    <div className="rounded-xl border border-slate-200/80 bg-white p-4 dark:border-slate-700/60 dark:bg-slate-900">
      <div className="mb-3 flex items-center gap-2 border-b border-slate-200/80 pb-2 dark:border-slate-700/60">
        <Star className="h-4 w-4 text-amber-400" />
        <h2 className="text-sm font-semibold text-slate-800 dark:text-slate-200">Evaluate this Run</h2>
      </div>

      <form onSubmit={handleSubmit} noValidate className="flex flex-wrap items-end gap-3">
        <div>
          <label htmlFor="runscorepanel-score-name" className="mb-1 block text-xs text-gray-500 dark:text-gray-400">Score name</label>
          <select id="runscorepanel-score-name" value={scoreName} onChange={(e) => setScoreName(e.target.value)} className={inputCls}>
            <option value="quality">quality</option>
            <option value="accuracy">accuracy</option>
            <option value="helpfulness">helpfulness</option>
            <option value="safety">safety</option>
            <option value="coherence">coherence</option>
            <option value="custom">custom…</option>
          </select>
        </div>
        {scoreName === 'custom' && (
          <div>
            <label htmlFor="runscorepanel-custom-name" className="mb-1 block text-xs text-gray-500 dark:text-gray-400">Custom name</label>
            <input id="runscorepanel-custom-name"
              type="text"
              placeholder="my_score"
              className={inputCls}
              onChange={(e) => setScoreName(e.target.value === 'custom' ? 'custom' : e.target.value)}
            />
          </div>
        )}
        <div>
          <label htmlFor="runscorepanel-value-0-1" className="mb-1 block text-xs text-gray-500 dark:text-gray-400">Value (0–1)</label>
          <input {...scoreErrors.field('value')} id="runscorepanel-value-0-1"
            type="number"
            step="0.01"
            min="0"
            max="1"
            value={scoreValue}
            onChange={(e) => setScoreValue(e.target.value)}
            className={`w-24 ${inputCls}`}
            required
          />
          <FieldError form={scoreErrors} name="value" />
        </div>
        <div>
          <label htmlFor="runscorepanel-label-optional" className="mb-1 block text-xs text-gray-500 dark:text-gray-400">Label (optional)</label>
          <input id="runscorepanel-label-optional"
            type="text"
            placeholder="e.g. thumbs_up"
            value={scoreLabel}
            onChange={(e) => setScoreLabel(e.target.value)}
            className={inputCls}
          />
        </div>
        <div>
          <label htmlFor="runscorepanel-confidence" className="mb-1 block text-xs text-gray-500 dark:text-gray-400">Confidence</label>
          <input {...scoreErrors.field('confidence')} id="runscorepanel-confidence"
            type="number"
            step="0.1"
            min="0"
            max="1"
            placeholder="1.0"
            value={scoreConfidence}
            onChange={(e) => setScoreConfidence(e.target.value)}
            className={`w-24 ${inputCls}`}
          />
          <FieldError form={scoreErrors} name="confidence" />
        </div>
        <button
          type="submit"
          disabled={submitting || !apiKey}
          className="rounded-md bg-indigo-600 px-4 py-1.5 text-sm font-medium text-white hover:bg-indigo-700 disabled:opacity-50"
        >
          {submitting ? 'Submitting…' : 'Submit Score'}
        </button>
      </form>
    </div>
  )
}
