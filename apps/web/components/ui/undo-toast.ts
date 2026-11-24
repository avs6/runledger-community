'use client'

import { toast } from 'sonner'

/**
 * Do a reversible action at once and offer Undo, instead of asking first (review W2-C).
 *
 * Only for actions with a real inverse API call (archive → restore, delete a saved view
 * → save it again). Irreversible actions (hard deletes, revocations) keep `useConfirm`.
 */
export async function withUndo({
  run,
  undo,
  message,
  undoneMessage = 'Undone',
  onChange,
}: {
  run: () => Promise<unknown>
  undo: () => Promise<unknown>
  message: string
  undoneMessage?: string
  /** Called after the action and after an undo, to refresh the view. */
  onChange?: () => void
}): Promise<boolean> {
  try {
    await run()
  } catch (err) {
    toast.error(err instanceof Error ? err.message : 'Action failed')
    return false
  }
  onChange?.()
  toast.success(message, {
    duration: 8000,
    action: {
      label: 'Undo',
      onClick: () => {
        undo()
          .then(() => {
            toast.success(undoneMessage)
            onChange?.()
          })
          .catch((err: unknown) => toast.error(err instanceof Error ? `Undo failed: ${err.message}` : 'Undo failed'))
      },
    },
  })
  return true
}
