'use client'

import { useCallback, useEffect, useState } from 'react'
import { usePathname, useRouter } from 'next/navigation'
import { toast } from 'sonner'
import { CommandPalette } from './CommandPalette'
import { ShortcutsHelp } from './ShortcutsHelp'
import { loadPreferenceSettings, setPreferenceSettings, usePreferenceSettings } from './preferences-store'
import { trackVisit } from './recent'
import { useShortcuts } from './useShortcuts'

const OPEN_EVENT = 'rl:command-palette'

/** Open the ⌘K palette from anywhere (e.g. the TopBar search button). */
export function openCommandPalette() {
  window.dispatchEvent(new Event(OPEN_EVENT))
}

const HELP_EVENT = 'rl:shortcuts-help'

/** Open the keyboard-shortcuts cheat sheet from anywhere. */
export function openShortcutsHelp() {
  window.dispatchEvent(new Event(HELP_EVENT))
}

/**
 * The power-user layer, mounted once by TopBar: loads the user's settings, registers the
 * keyboard shortcuts, records recent items on navigation, and owns the palette and the
 * shortcuts cheat sheet.
 */
export function CommandCenter() {
  const router = useRouter()
  const pathname = usePathname()
  const settings = usePreferenceSettings()
  const [paletteOpen, setPaletteOpen] = useState(false)
  const [helpOpen, setHelpOpen] = useState(false)

  useEffect(() => { void loadPreferenceSettings() }, [])
  useEffect(() => { if (pathname) trackVisit(pathname) }, [pathname])
  useEffect(() => {
    const open = () => setPaletteOpen(true)
    const help = () => setHelpOpen(true)
    window.addEventListener(OPEN_EVENT, open)
    window.addEventListener(HELP_EVENT, help)
    return () => {
      window.removeEventListener(OPEN_EVENT, open)
      window.removeEventListener(HELP_EVENT, help)
    }
  }, [])

  const save = useCallback((patch: Parameters<typeof setPreferenceSettings>[0], message: string) => {
    setPreferenceSettings(patch).then(() => toast.success(message)).catch(() => toast.error('Could not save the setting'))
  }, [])

  useShortcuts({
    openPalette: () => { setHelpOpen(false); setPaletteOpen(true) },
    openHelp: () => setHelpOpen(true),
    navigate: (href) => router.push(href),
    toggleTime: () => {
      const next = settings.time_format === 'relative' ? 'absolute' : 'relative'
      save({ time_format: next }, `Showing ${next} times`)
    },
    toggleDensity: () => {
      const next = settings.density === 'compact' ? 'comfortable' : 'compact'
      save({ density: next }, `${next === 'compact' ? 'Compact' : 'Comfortable'} density`)
    },
  })

  return (
    <>
      <CommandPalette open={paletteOpen} onOpenChange={setPaletteOpen} onShowShortcuts={() => setHelpOpen(true)} />
      <ShortcutsHelp open={helpOpen} onOpenChange={setHelpOpen} />
    </>
  )
}
