'use client'

import { useSession, signOut } from 'next-auth/react'
import { Moon, Sun, LogOut, User, ChevronDown, Shield, LayoutGrid, Check, Building2, Search, Keyboard, Clock, Rows3, Menu } from 'lucide-react'
import { useTheme } from 'next-themes'
import { useState, useEffect, useRef, useCallback } from 'react'
import { createPortal } from 'react-dom'
import { usePathname, useSearchParams } from 'next/navigation'
import { toast } from 'sonner'
import Link from 'next/link'
import { useRole } from '@/components/rbac/useRole'
import { apiRequest } from '@/lib/api'
import { CommandCenter, openCommandPalette, openShortcutsHelp } from '@/components/command/CommandCenter'
import { setPreferenceSettings, usePreferenceSettings } from '@/components/command/preferences-store'
import { NotificationBell } from '@/components/notifications/NotificationBell'
import { NAV_DRAWER_ID, setNavDrawerOpen, useNavDrawerOpen } from './nav-drawer'

interface Workspace {
  id: string
  name: string
}

function roleBadge(role: string | null, isPlatformAdmin: boolean) {
  if (isPlatformAdmin) return { label: 'Platform Admin', cls: 'bg-blue-100 text-blue-800 dark:bg-blue-500/15 dark:text-blue-300' }
  if (role === 'org_admin') return { label: 'Org Admin', cls: 'bg-blue-100 text-blue-800 dark:bg-blue-500/15 dark:text-blue-300' }
  if (role === 'workspace_admin') return { label: 'WS Admin', cls: 'bg-blue-100 text-blue-700 dark:bg-blue-500/15 dark:text-blue-300' }
  if (role === 'member') return { label: 'Member', cls: 'bg-slate-100 text-slate-600 dark:bg-slate-700/40 dark:text-slate-300' }
  if (role === 'viewer') return { label: 'Viewer', cls: 'bg-slate-100 text-slate-500 dark:bg-slate-700/40 dark:text-slate-400' }
  return null
}

export default function TopBar() {
  const { data: session, update } = useSession()
  const { resolvedTheme, setTheme } = useTheme()
  const pathname = usePathname()
  const searchParams = useSearchParams()
  const [userMenuOpen, setUserMenuOpen] = useState(false)
  const [wsMenuOpen, setWsMenuOpen] = useState(false)
  const [workspaces, setWorkspaces] = useState<Workspace[]>([])
  const [switching, setSwitching] = useState(false)
  const [dropdownPos, setDropdownPos] = useState<{ top: number; left: number } | null>(null)
  const [mounted, setMounted] = useState(false)
  const wsButtonRef = useRef<HTMLButtonElement>(null)
  const dropdownRef = useRef<HTMLDivElement>(null)
  const userButtonRef = useRef<HTMLButtonElement>(null)
  const userMenuRef = useRef<HTMLDivElement>(null)
  const drawerOpen = useNavDrawerOpen()
  const { isPlatformAdmin, isOrgAdmin, tenantRole, workspaceRole } = useRole()
  const prefs = usePreferenceSettings()
  const [isMac, setIsMac] = useState(false)
  useEffect(() => { setIsMac(/Mac|iPhone|iPad/.test(navigator.platform)) }, [])

  function savePref(patch: Parameters<typeof setPreferenceSettings>[0]) {
    setPreferenceSettings(patch).catch(() => toast.error('Could not save the setting'))
  }

  const s = session as Record<string, unknown> | null
  const displayName = (s?.fullName as string) || (s?.email as string) || 'User'
  const workspaceName = (s?.workspaceName as string) || 'Workspace'
  const orgName = (s?.tenantName as string) || (s?.orgName as string) || ''
  const email = (s?.email as string) || ''
  const apiKey = (s?.apiKey as string) || ''
  const currentWorkspaceId = (s?.workspaceId as string) || ''

  const badge = roleBadge(workspaceRole || tenantRole, isPlatformAdmin)
  // The old per-scope dashboards were merged into /analytics?scope=… (W2-A); only that page shows a scope chip.
  const analyticsScope = pathname === '/analytics' ? searchParams.get('scope') : null
  const dashboardScope = pathname !== '/analytics'
    ? null
    : analyticsScope === 'platform'
      ? 'Platform'
      : analyticsScope === 'org'
        ? 'Org'
        : 'Workspace'

  // Mount flag for portal (SSR-safe)
  useEffect(() => { setMounted(true) }, [])

  // Close both menus when navigating to a different page
  useEffect(() => {
    setWsMenuOpen(false)
    setUserMenuOpen(false)
  }, [pathname])

  // Recalculate dropdown position from the button (not the container div)
  const openWsMenu = useCallback(() => {
    if (switching || !wsButtonRef.current) return
    const rect = wsButtonRef.current.getBoundingClientRect()
    // Clamp left so dropdown doesn't run off screen
    const left = Math.min(rect.left, window.innerWidth - 264)
    setDropdownPos({ top: rect.bottom + 4, left: Math.max(8, left) })
    setWsMenuOpen(true)
  }, [switching])

  // Close workspace menu on outside click (checks both button ref and dropdown ref)
  useEffect(() => {
    if (!wsMenuOpen) return
    function handleClick(e: MouseEvent) {
      const target = e.target as Node
      if (
        wsButtonRef.current?.contains(target) ||
        dropdownRef.current?.contains(target)
      ) return
      setWsMenuOpen(false)
    }
    document.addEventListener('mousedown', handleClick)
    return () => document.removeEventListener('mousedown', handleClick)
  }, [wsMenuOpen])

  // Re-position dropdown on scroll/resize while open
  useEffect(() => {
    if (!wsMenuOpen) return
    function reposition() {
      if (!wsButtonRef.current) return
      const rect = wsButtonRef.current.getBoundingClientRect()
      const left = Math.min(rect.left, window.innerWidth - 264)
      setDropdownPos({ top: rect.bottom + 4, left: Math.max(8, left) })
    }
    window.addEventListener('scroll', reposition, true)
    window.addEventListener('resize', reposition)
    return () => {
      window.removeEventListener('scroll', reposition, true)
      window.removeEventListener('resize', reposition)
    }
  }, [wsMenuOpen])

  // User menu: close on outside click; Escape closes either menu and returns focus to its button.
  useEffect(() => {
    if (!userMenuOpen) return
    function handleClick(e: MouseEvent) {
      const target = e.target as Node
      if (userButtonRef.current?.contains(target) || userMenuRef.current?.contains(target)) return
      setUserMenuOpen(false)
    }
    document.addEventListener('mousedown', handleClick)
    return () => document.removeEventListener('mousedown', handleClick)
  }, [userMenuOpen])

  useEffect(() => {
    if (!userMenuOpen && !wsMenuOpen) return
    function onKey(e: KeyboardEvent) {
      if (e.key !== 'Escape') return
      if (userMenuOpen) { setUserMenuOpen(false); userButtonRef.current?.focus() }
      if (wsMenuOpen) { setWsMenuOpen(false); wsButtonRef.current?.focus() }
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [userMenuOpen, wsMenuOpen])

  // Fetch workspaces when workspace menu opens
  useEffect(() => {
    if (!wsMenuOpen || !apiKey || workspaces.length > 0) return
    apiRequest('/org/workspaces/my', apiKey)
      .then((r) => r.ok ? r.json() : [])
      .then((data: Workspace[]) => setWorkspaces(data))
      .catch(() => {})
  }, [wsMenuOpen, apiKey, workspaces.length])

  function handleSignOut() {
    // The NextAuth signOut event revokes the session key server-side (review P-06).
    signOut({ callbackUrl: '/login' })
  }

  async function handleSwitchWorkspace(ws: Workspace) {
    if (ws.id === currentWorkspaceId) { setWsMenuOpen(false); return }
    setSwitching(true)
    setWsMenuOpen(false)
    try {
      // The switch runs server-side in the NextAuth jwt callback: the new key goes
      // straight into the httpOnly session cookie and never reaches the browser.
      const next = await update({ switchWorkspaceId: ws.id })
      if (next?.switchError === 'session_expired') {
        signOut({ callbackUrl: '/login' })
        return
      }
      if (!next || next.switchError || next.workspaceId !== ws.id) {
        throw new Error(next?.switchError || 'Could not switch workspace')
      }
      window.location.reload()
    } catch (err) {
      toast.error(err instanceof Error ? err.message : 'Could not switch workspace')
    } finally {
      setSwitching(false)
    }
  }

  // Portal dropdown — rendered at document.body root so it escapes ALL stacking contexts
  const wsDropdown = mounted && wsMenuOpen && dropdownPos ? createPortal(
    <div
      ref={dropdownRef}
      id="workspace-menu"
      role="group"
      aria-labelledby="workspace-menu-title"
      className="fixed w-64 rounded-xl border border-shell-border bg-shell-raised py-1.5 shadow-xl"
      style={{ top: dropdownPos.top, left: dropdownPos.left, zIndex: 99999 }}
    >
      <div className="px-3 py-1.5 border-b border-slate-100 dark:border-slate-800">
        <p id="workspace-menu-title" className="text-[10px] font-semibold uppercase tracking-widest text-slate-500 dark:text-slate-400">Switch Workspace</p>
      </div>
      {workspaces.length === 0 ? (
        <div role="status" className="px-3 py-3 text-xs text-slate-500 dark:text-slate-400">Loading workspaces…</div>
      ) : (
        workspaces.map((ws) => {
          const isCurrent = ws.id === currentWorkspaceId
          return (
            <button
              key={ws.id}
              type="button"
              aria-current={isCurrent ? 'true' : undefined}
              onClick={() => handleSwitchWorkspace(ws)}
              className={`flex w-full items-center gap-2.5 px-3 py-2.5 text-sm transition-colors ${
                isCurrent
                  ? 'bg-blue-50 text-blue-800 dark:bg-blue-900/40 dark:text-blue-300'
                  : 'text-slate-700 hover:bg-slate-50 dark:text-slate-200 dark:hover:bg-slate-800/40'
              }`}
            >
              <div aria-hidden="true" className={`flex h-7 w-7 shrink-0 items-center justify-center rounded-lg text-xs font-bold text-white ${
                isCurrent ? 'bg-blue-600' : 'bg-gradient-to-br from-slate-500 to-slate-600'
              }`}>
                {ws.name.charAt(0).toUpperCase()}
              </div>
              <span className="flex-1 text-left font-medium truncate">{ws.name}</span>
              {isCurrent && <Check className="h-4 w-4 shrink-0 text-blue-600 dark:text-blue-300" aria-label="Current workspace" />}
            </button>
          )
        })
      )}
      <div className="mx-3 border-t border-slate-100 dark:border-slate-800 mt-1 pt-1">
        {(isOrgAdmin || isPlatformAdmin) && (
          <a href="/workspace" className="flex w-full items-center gap-2 px-0 py-1.5 text-xs text-slate-500 transition-colors hover:text-blue-700 dark:text-slate-400 dark:hover:text-blue-400">
            <LayoutGrid className="h-3.5 w-3.5" aria-hidden="true" /> Manage workspaces
          </a>
        )}
      </div>
    </div>,
    document.body
  ) : null

  return (
    <header className="relative z-30 flex h-14 items-center justify-between gap-2 border-b border-shell-border bg-shell/95 px-2 sm:px-4">
      {/* Left: menu (small screens), org > workspace breadcrumb + switcher */}
      <div className="flex min-w-0 items-center gap-1.5">
        <button
          type="button"
          onClick={() => setNavDrawerOpen(!drawerOpen)}
          aria-label="Open navigation"
          aria-expanded={drawerOpen}
          aria-controls={NAV_DRAWER_ID}
          className="rounded-lg p-2 text-slate-600 hover:bg-blue-50 hover:text-slate-900 lg:hidden dark:text-slate-300 dark:hover:bg-slate-800/50 dark:hover:text-white"
        >
          <Menu className="h-5 w-5" aria-hidden="true" />
        </button>
        {orgName && (
          <>
            <div className="hidden items-center gap-1.5 md:flex">
              <Building2 className="h-3.5 w-3.5 text-slate-500 dark:text-slate-400" aria-hidden="true" />
              <span className="text-xs font-medium tracking-[-0.01em] text-slate-600 dark:text-slate-400">{orgName}</span>
            </div>
            <span className="hidden text-slate-400 md:inline dark:text-slate-500" aria-hidden="true">/</span>
          </>
        )}

        {/* Workspace switcher button — ref is ONLY on the button itself */}
        <button
          ref={wsButtonRef}
          type="button"
          onClick={() => wsMenuOpen ? setWsMenuOpen(false) : openWsMenu()}
          disabled={switching}
          aria-expanded={wsMenuOpen}
          aria-controls="workspace-menu"
          aria-label={`Workspace: ${workspaceName}. Switch workspace`}
          className="flex min-w-0 items-center gap-1.5 rounded-lg px-2 py-1 text-sm font-semibold tracking-[-0.015em] text-slate-700 transition-colors hover:bg-blue-50 dark:text-slate-200 dark:hover:bg-slate-800/50 disabled:opacity-60"
        >
          <LayoutGrid aria-hidden="true" className={`h-3.5 w-3.5 shrink-0 ${switching ? 'animate-spin text-blue-500' : 'text-blue-700 dark:text-blue-300'}`} />
          <span className="truncate">{workspaceName}</span>
          {!switching && <ChevronDown aria-hidden="true" className={`h-3.5 w-3.5 shrink-0 text-slate-500 transition-transform dark:text-slate-400 ${wsMenuOpen ? 'rotate-180' : ''}`} />}
        </button>

        {badge && (
          <span className={`hidden rounded-full px-2 py-0.5 text-[10px] font-semibold sm:inline ${badge.cls}`}>
            {badge.label}
          </span>
        )}
        {dashboardScope && (
          <span className="hidden rounded-full bg-slate-100 px-2 py-0.5 text-[10px] font-semibold text-slate-600 sm:inline-flex dark:bg-slate-700/40 dark:text-slate-300">
            {dashboardScope} Scope
          </span>
        )}
      </div>

      {/* Workspace dropdown portal */}
      {wsDropdown}

      {/* Power-user layer: ⌘K palette, shortcuts, recent items, display settings (W2-C) */}
      <CommandCenter />

      {/* Right: controls */}
      <div className="flex shrink-0 items-center gap-1 sm:gap-2">
        <button
          type="button"
          onClick={openCommandPalette}
          aria-label="Search and commands"
          aria-keyshortcuts="Meta+K Control+K"
          className="hidden items-center gap-2 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs text-slate-600 transition-colors hover:border-slate-300 hover:text-slate-800 md:flex dark:border-slate-700 dark:bg-slate-900 dark:text-slate-300 dark:hover:text-white"
        >
          <Search className="h-3.5 w-3.5" aria-hidden />
          <span className="w-40 text-left lg:w-56">Search runs, workflows, keys…</span>
          <kbd className="rounded border border-slate-200 px-1 font-mono text-[10px] dark:border-slate-600">{isMac ? '⌘' : 'Ctrl'} K</kbd>
        </button>
        <button
          type="button"
          onClick={openCommandPalette}
          aria-label="Search and commands"
          className="rounded-lg p-2 text-slate-600 hover:bg-blue-50 md:hidden dark:text-slate-300 dark:hover:bg-slate-800/50"
        >
          <Search className="h-4 w-4" aria-hidden="true" />
        </button>

        {/* Notification centre (W2-D) */}
        <NotificationBell />

        {/* Theme toggle */}
        <button
          type="button"
          onClick={() => setTheme(resolvedTheme === 'dark' ? 'light' : 'dark')}
          className="rounded-lg p-2 text-slate-600 transition-colors hover:bg-blue-50 hover:text-slate-800 dark:text-slate-300 dark:hover:bg-slate-800/50 dark:hover:text-white"
          aria-label={resolvedTheme === 'dark' ? 'Switch to light theme' : 'Switch to dark theme'}
        >
          {resolvedTheme === 'dark' ? <Sun className="h-4 w-4" aria-hidden="true" /> : <Moon className="h-4 w-4" aria-hidden="true" />}
        </button>

        {/* User menu */}
        <div className="relative">
          <button
            ref={userButtonRef}
            type="button"
            onClick={() => setUserMenuOpen(!userMenuOpen)}
            aria-expanded={userMenuOpen}
            aria-controls="user-menu"
            aria-label={`Account menu for ${displayName}`}
            className="flex items-center gap-2 rounded-lg px-1.5 py-1.5 text-sm text-slate-700 transition-colors hover:bg-blue-50 sm:px-2.5 dark:text-slate-200 dark:hover:bg-slate-800/50"
          >
            <div className="flex h-7 w-7 items-center justify-center rounded-full bg-blue-100 dark:bg-blue-500/15" aria-hidden="true">
              {isPlatformAdmin
                ? <Shield className="h-3.5 w-3.5 text-blue-700 dark:text-blue-300" />
                : <User className="h-3.5 w-3.5 text-blue-700 dark:text-blue-300" />
              }
            </div>
            <span className="hidden max-w-[120px] truncate font-semibold tracking-[-0.015em] sm:inline">{displayName}</span>
            <ChevronDown className="h-3.5 w-3.5 text-slate-500 dark:text-slate-400" aria-hidden="true" />
          </button>

          {userMenuOpen && (
            <>
              <div ref={userMenuRef} id="user-menu" className="absolute right-0 top-full z-50 mt-1 w-56 rounded-xl border border-shell-border bg-shell-raised py-1.5 shadow-lg">
                <div className="px-3 py-2 border-b border-slate-100 dark:border-slate-800">
                  <p className="text-xs font-semibold text-slate-900 dark:text-white truncate">{displayName}</p>
                  <p className="text-xs text-slate-500 dark:text-slate-400 truncate">{email}</p>
                  {badge && (
                    <span className={`mt-1 inline-block rounded-full px-2 py-0.5 text-[10px] font-semibold ${badge.cls}`}>
                      {badge.label}
                    </span>
                  )}
                </div>
                <div className="border-b border-slate-100 px-3 py-2 dark:border-slate-800">
                  <p className="text-[10px] font-semibold uppercase tracking-widest text-slate-500 dark:text-slate-400">Display</p>
                  <button
                    type="button"
                    role="switch"
                    aria-checked={prefs.time_format === 'absolute'}
                    onClick={() => savePref({ time_format: prefs.time_format === 'relative' ? 'absolute' : 'relative' })}
                    className="mt-1 flex w-full items-center justify-between gap-2 rounded-md py-1 text-sm text-slate-700 hover:text-slate-900 dark:text-slate-300 dark:hover:text-white"
                  >
                    <span className="flex items-center gap-2"><Clock className="h-4 w-4" aria-hidden /> Times</span>
                    <span className="text-xs text-slate-600 dark:text-slate-400">{prefs.time_format === 'relative' ? 'Relative' : 'Absolute'}</span>
                  </button>
                  <button
                    type="button"
                    role="switch"
                    aria-checked={prefs.density === 'compact'}
                    onClick={() => savePref({ density: prefs.density === 'compact' ? 'comfortable' : 'compact' })}
                    className="flex w-full items-center justify-between gap-2 rounded-md py-1 text-sm text-slate-700 hover:text-slate-900 dark:text-slate-300 dark:hover:text-white"
                  >
                    <span className="flex items-center gap-2"><Rows3 className="h-4 w-4" aria-hidden /> Density</span>
                    <span className="text-xs text-slate-600 dark:text-slate-400">{prefs.density === 'compact' ? 'Compact' : 'Comfortable'}</span>
                  </button>
                </div>
                <button
                  type="button"
                  onClick={() => { setUserMenuOpen(false); openShortcutsHelp() }}
                  className="flex w-full items-center gap-2 px-3 py-2 text-sm text-slate-700 hover:bg-slate-50 dark:text-slate-300 dark:hover:bg-slate-800/60 transition-colors"
                >
                  <Keyboard className="h-4 w-4" aria-hidden="true" />
                  Keyboard shortcuts
                </button>
                <Link
                  href="/account"
                  className="flex w-full items-center gap-2 px-3 py-2 text-sm text-slate-700 hover:bg-slate-50 dark:text-slate-300 dark:hover:bg-slate-800/60 transition-colors"
                >
                  <User className="h-4 w-4" aria-hidden="true" />
                  Account &amp; sessions
                </Link>
                <button
                  type="button"
                  onClick={handleSignOut}
                  className="flex w-full items-center gap-2 px-3 py-2 text-sm text-red-700 hover:bg-red-50 dark:text-red-300 dark:hover:bg-red-900/20 transition-colors"
                >
                  <LogOut className="h-4 w-4" aria-hidden="true" />
                  Sign out
                </button>
              </div>
            </>
          )}
        </div>
      </div>
    </header>
  )
}
