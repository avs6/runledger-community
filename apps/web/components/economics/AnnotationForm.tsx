'use client'

import { useState } from 'react'
import { createAnnotation } from '@/lib/api'
import { useRole } from '@/components/rbac/useRole'
import type { Annotation } from '@/types/api'
import { useFormErrors } from '@/lib/form-errors'
import { FieldError } from '@/components/ui/field-error'

const inputCls =
  'h-9 rounded-md border border-gray-300 bg-white px-3 text-sm text-gray-900 placeholder:text-gray-400 focus:outline-none focus:ring-2 focus:ring-indigo-500 dark:border-gray-600 dark:bg-gray-800 dark:text-gray-100 dark:placeholder:text-gray-500'

interface Props {
  apiKey: string
  onCreated: (annotation: Annotation) => void
}

export default function AnnotationForm({ apiKey, onCreated }: Props) {
  const [note, setNote] = useState('')
  const noteErrors = useFormErrors({ annotation_date: 'annotationform-date', note: 'annotationform-note' })
  const [annotationDate, setAnnotationDate] = useState(
    new Date().toISOString().slice(0, 10)
  )
  const [version, setVersion] = useState('')
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const { canWrite } = useRole()

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault()
    setError(null)
    if (!noteErrors.check({ note: !note.trim() && 'Enter a note' })) return
    setLoading(true)
    try {
      const annotation = await createAnnotation(apiKey, {
        note: note.trim(),
        annotation_date: annotationDate,
        version: version.trim() || null,
      })
      onCreated(annotation)
      setNote('')
      setVersion('')
    } catch (err) {
      setError(noteErrors.apply(err, 'Failed to save annotation'))
    } finally {
      setLoading(false)
    }
  }

  if (!canWrite) return null

  return (
    <form onSubmit={handleSubmit} noValidate className="space-y-3">
      <div className="flex flex-wrap gap-3">
        <div>
          <label htmlFor="annotationform-date" className="mb-1 block text-xs font-medium text-gray-600 dark:text-gray-400">Date</label>
          <input {...noteErrors.field('annotation_date')} id="annotationform-date"
            type="date"
            value={annotationDate}
            onChange={(e) => setAnnotationDate(e.target.value)}
            required
            className={inputCls}
          />
          <FieldError form={noteErrors} name="annotation_date" />
        </div>
        <div>
          <label htmlFor="annotationform-version-optional" className="mb-1 block text-xs font-medium text-gray-600 dark:text-gray-400">
            Version (optional)
          </label>
          <input id="annotationform-version-optional"
            type="text"
            value={version}
            onChange={(e) => setVersion(e.target.value)}
            placeholder="e.g. v2.1"
            className={inputCls}
          />
        </div>
      </div>
      <div>
        <label htmlFor="annotationform-note" className="mb-1 block text-xs font-medium text-gray-600 dark:text-gray-400">Note</label>
        <textarea {...noteErrors.field('note')} id="annotationform-note"
          value={note}
          onChange={(e) => setNote(e.target.value)}
          required
          rows={2}
          placeholder="e.g. switched gpt-4o → gpt-4o-mini"
          className="w-full rounded-md border border-gray-300 bg-white px-3 py-2 text-sm text-gray-900 placeholder:text-gray-400 focus:outline-none focus:ring-2 focus:ring-indigo-500 dark:border-gray-600 dark:bg-gray-800 dark:text-gray-100 dark:placeholder:text-gray-500"
        />
        <FieldError form={noteErrors} name="note" />
      </div>
      {error && <p className="text-xs text-red-600 dark:text-red-400">{error}</p>}
      <button
        type="submit"
        disabled={loading || !note.trim()}
        className="h-9 rounded-md bg-indigo-600 px-4 text-sm font-medium text-white hover:bg-indigo-700 disabled:opacity-50"
      >
        {loading ? 'Saving…' : 'Add annotation'}
      </button>
    </form>
  )
}
