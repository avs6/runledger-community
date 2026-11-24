'use client'

/**
 * Client store for the signed-in user's UI settings (density, time format), backed by
 * `GET/PUT /preferences/settings`. A module-level store (useSyncExternalStore) rather
 * than a context, so any component can read it without a provider in the layout.
 *
 * The last values are mirrored to localStorage only so the first paint uses them; the
 * API is the source of truth and wins once loaded.
 */
import { useSyncExternalStore } from 'react'
import { BFF_SESSION_KEY } from '@/lib/api/client'
import {
  getPreferenceSettings,
  updatePreferenceSettings,
  type PreferenceSettings,
} from '@/lib/api/preferences'

const STORAGE_KEY = 'rl.preferences.settings'
const DEFAULTS: PreferenceSettings = { density: 'comfortable', time_format: 'relative' }

let state: PreferenceSettings = DEFAULTS
let loaded = false
const listeners = new Set<() => void>()

function readCache(): PreferenceSettings | null {
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY)
    return raw ? { ...DEFAULTS, ...(JSON.parse(raw) as Partial<PreferenceSettings>) } : null
  } catch {
    return null
  }
}

function apply(next: PreferenceSettings) {
  state = next
  if (typeof document !== 'undefined') document.documentElement.dataset.density = next.density
  try {
    window.localStorage.setItem(STORAGE_KEY, JSON.stringify(next))
  } catch {
    /* storage unavailable: settings still apply for this page view */
  }
  listeners.forEach((l) => l())
}

if (typeof window !== 'undefined') {
  const cached = readCache()
  if (cached) apply(cached)
}

function subscribe(listener: () => void) {
  listeners.add(listener)
  return () => listeners.delete(listener)
}

/** Load the settings from the API once per page load. */
export async function loadPreferenceSettings(apiKey = BFF_SESSION_KEY): Promise<void> {
  if (loaded) return
  loaded = true
  try {
    apply(await getPreferenceSettings(apiKey))
  } catch {
    loaded = false
  }
}

/** Change settings: applied at once, then saved; rolled back if the save fails. */
export async function setPreferenceSettings(patch: Partial<PreferenceSettings>, apiKey = BFF_SESSION_KEY): Promise<void> {
  const before = state
  apply({ ...state, ...patch })
  try {
    apply(await updatePreferenceSettings(apiKey, patch))
  } catch (err) {
    apply(before)
    throw err
  }
}

export function usePreferenceSettings(): PreferenceSettings {
  return useSyncExternalStore(subscribe, () => state, () => DEFAULTS)
}
