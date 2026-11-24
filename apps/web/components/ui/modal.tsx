'use client'

import type { ReactNode } from 'react'
import * as DialogPrimitive from '@radix-ui/react-dialog'
import { X } from 'lucide-react'
import { cn } from '@/lib/utils'
import { focusMarkedOnOpen } from '@/lib/focus'

const SIZES = {
  sm: 'max-w-md',
  md: 'max-w-lg',
  lg: 'max-w-2xl',
  xl: 'max-w-4xl',
} as const

/**
 * Accessible modal dialog on Radix Dialog: focus is trapped inside while open, Escape and a click
 * on the backdrop close it, and focus returns to the control that opened it. The title labels the
 * dialog for screen readers. To focus a specific field on open (instead of the first focusable
 * element), mark it with `data-autofocus`.
 *
 *   <Modal open={show} onClose={() => setShow(false)} title="Add model card">…</Modal>
 */
export function Modal({
  open = true,
  onClose,
  title,
  description,
  size = 'sm',
  className,
  hideClose = false,
  children,
}: {
  open?: boolean
  onClose: () => void
  title: ReactNode
  /** Optional description read after the title; otherwise the dialog is described by its content. */
  description?: ReactNode
  size?: keyof typeof SIZES
  className?: string
  hideClose?: boolean
  children: ReactNode
}) {
  return (
    <DialogPrimitive.Root open={open} onOpenChange={(o) => { if (!o) onClose() }}>
      <DialogPrimitive.Portal>
        <DialogPrimitive.Overlay className="fixed inset-0 z-50 bg-black/40 data-[state=open]:animate-in data-[state=closed]:animate-out data-[state=closed]:fade-out-0 data-[state=open]:fade-in-0" />
        <DialogPrimitive.Content
          {...(description ? {} : { 'aria-describedby': undefined })}
          onOpenAutoFocus={focusMarkedOnOpen}
          className={cn(
            'fixed left-1/2 top-1/2 z-50 max-h-[90vh] w-[calc(100%-2rem)] -translate-x-1/2 -translate-y-1/2 overflow-y-auto rounded-xl border border-slate-200 bg-white p-5 shadow-xl focus:outline-none dark:border-slate-700 dark:bg-slate-900',
            SIZES[size],
            className,
          )}
        >
          <div className="mb-4 flex items-start justify-between gap-3">
            <DialogPrimitive.Title className="text-lg font-semibold text-slate-900 dark:text-white">{title}</DialogPrimitive.Title>
            {!hideClose && (
              <DialogPrimitive.Close
                aria-label="Close"
                className="rounded-md p-1 text-slate-500 hover:bg-slate-100 hover:text-slate-700 dark:text-slate-400 dark:hover:bg-slate-800 dark:hover:text-white"
              >
                <X className="h-5 w-5" aria-hidden="true" />
              </DialogPrimitive.Close>
            )}
          </div>
          {description ? (
            <DialogPrimitive.Description className="-mt-2 mb-4 text-sm text-slate-600 dark:text-slate-300">{description}</DialogPrimitive.Description>
          ) : null}
          {children}
        </DialogPrimitive.Content>
      </DialogPrimitive.Portal>
    </DialogPrimitive.Root>
  )
}
