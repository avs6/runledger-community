'use client'

import { useState } from 'react'
import { toast } from 'sonner'
import { exportLedgerTimestamp, timestampLedgerSnapshot } from '@/lib/api'
import type { LedgerSnapshotResponse } from '@/types/api'

/**
 * External anchor of a sealed snapshot (Wave 5.5 #17): an RFC 3161 trusted timestamp
 * from the Time-Stamping Authority in LEDGER_TSA_URL. Timestamped days can export the
 * payload and token for offline checks (`openssl ts -verify`).
 */
export function LedgerTimestampCell({
  apiKey,
  snapshot,
  onTimestamped,
}: {
  apiKey: string
  snapshot: LedgerSnapshotResponse
  onTimestamped: (snap: LedgerSnapshotResponse) => void
}) {
  const [busy, setBusy] = useState(false)
  if (snapshot.entry_count == null) return null

  async function handleExport() {
    try {
      const data = await exportLedgerTimestamp(apiKey, snapshot.snapshot_date)
      const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' })
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      a.download = `ledger-timestamp-${snapshot.snapshot_date}.json`
      a.click()
      URL.revokeObjectURL(url)
    } catch (err) {
      toast.error(err instanceof Error ? err.message : 'Export failed')
    }
  }

  if (snapshot.tsa_time) {
    return (
      <span className="inline-flex items-center gap-1">
        <span
          title={`${snapshot.tsa_signer ?? 'TSA'} · ${snapshot.tsa_url ?? ''}`}
          className="rounded bg-green-100 px-2 py-0.5 text-xs text-green-700 dark:bg-green-900 dark:text-green-300"
        >
          timestamped · {new Date(snapshot.tsa_time).toISOString().slice(0, 16).replace('T', ' ')} UTC
        </span>
        <button
          type="button"
          onClick={handleExport}
          aria-label={`Export the ${snapshot.snapshot_date} timestamp token`}
          className="text-xs text-stone-700 hover:underline dark:text-brass"
        >
          Export
        </button>
      </span>
    )
  }

  async function handleTimestamp() {
    setBusy(true)
    try {
      const updated = await timestampLedgerSnapshot(apiKey, snapshot.snapshot_date)
      onTimestamped(updated)
      toast.success('Timestamped by the TSA')
    } catch (err) {
      toast.error(err instanceof Error ? err.message : 'Timestamp failed')
    } finally {
      setBusy(false)
    }
  }
  return (
    <button
      type="button"
      onClick={handleTimestamp}
      disabled={busy}
      aria-label={`Get a trusted timestamp for the ${snapshot.snapshot_date} snapshot`}
      className="rounded border border-gray-300 px-2 py-0.5 text-xs hover:bg-gray-50 disabled:opacity-50 dark:border-gray-600 dark:hover:bg-gray-800"
    >
      {busy ? 'Timestamping…' : 'Timestamp'}
    </button>
  )
}
