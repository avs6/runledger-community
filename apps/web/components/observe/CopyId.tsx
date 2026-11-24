'use client'

import { CopyId as SharedCopyId } from '@/components/ui/copy-id'

/** Icon-only copy button for run, span and trace ids; the shared `components/ui/copy-id`. */
export default function CopyId({ value, label }: { value: string; label?: string }) {
  return <SharedCopyId value={value} ariaLabel={label} iconOnly className="ml-1 px-0.5 align-middle" />
}
