import type { FormErrors } from '@/lib/form-errors'

/**
 * The inline message for one field (WCAG 3.3.1). Its id is what `form.field(name)` puts in the
 * control's aria-describedby, so a screen reader reads it with the field when focus moves there.
 * Renders nothing when the field is valid.
 */
export function FieldError<F extends string>({ form, name, className = '' }: { form: FormErrors<F>; name: F; className?: string }) {
  const message = form.errors[name]
  if (!message) return null
  return (
    <p id={form.errorId(name)} className={`mt-1 text-xs font-medium text-rose-700 dark:text-rose-300 ${className}`}>
      {message}
    </p>
  )
}
