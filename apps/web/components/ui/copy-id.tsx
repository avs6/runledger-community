'use client'

import { useState } from 'react'
import { Check, Copy } from 'lucide-react'
import { toast } from 'sonner'
import { cn } from '@/lib/utils'

/**
 * Copy an id (run, workflow, key, route…) to the clipboard. Shows the shortened id by
 * default; `label` replaces it, `iconOnly` hides it.
 */
export function CopyId({
  value,
  label,
  iconOnly = false,
  className,
  chars = 8,
  ariaLabel,
}: {
  value: string
  label?: string
  /** Accessible name; defaults to "Copy ID <value>". */
  ariaLabel?: string
  iconOnly?: boolean
  className?: string
  chars?: number
}) {
  const [copied, setCopied] = useState(false)

  async function copy(e: React.MouseEvent) {
    e.stopPropagation()
    e.preventDefault()
    try {
      await navigator.clipboard.writeText(value)
      setCopied(true)
      window.setTimeout(() => setCopied(false), 1500)
    } catch {
      toast.error('Could not copy to the clipboard')
    }
  }

  const text = label ?? (value.length > chars ? `${value.slice(0, chars)}…` : value)
  return (
    <button
      type="button"
      onClick={copy}
      title={`Copy ${value}`}
      aria-label={copied ? 'Copied' : (ariaLabel ?? `Copy ID ${value}`)}
      className={cn(
        'inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 font-mono text-[11px] text-slate-500 hover:bg-slate-100 hover:text-slate-800 dark:text-slate-400 dark:hover:bg-slate-800 dark:hover:text-slate-200',
        className,
      )}
    >
      {!iconOnly && <span>{text}</span>}
      {copied ? <Check className="h-3 w-3 text-status-success" aria-hidden /> : <Copy className="h-3 w-3" aria-hidden />}
    </button>
  )
}
