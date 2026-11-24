/** Navigation targets and actions offered by the ⌘K palette and the `g` shortcuts. */
import type { StaticRoute } from '@/lib/routes'

export interface NavTarget {
  label: string
  /** A page, optionally with a query that selects a tab (e.g. `/runs?tab=sessions`). */
  href: StaticRoute | `${StaticRoute}?${string}`
  /** Second key after `g` (e.g. `g r` → Runs). */
  key?: string
  keywords?: string
}

export const NAV_TARGETS: NavTarget[] = [
  { label: 'Dashboard', href: '/analytics?scope=workspace&view=overview', key: 'd', keywords: 'home overview' },
  { label: 'Workflows', href: '/workflows', key: 'w', keywords: 'feature tag' },
  { label: 'Runs', href: '/runs', key: 'r', keywords: 'traces executions' },
  { label: 'Sessions', href: '/runs?tab=sessions', key: 's', keywords: 'conversations' },
  { label: 'Request explorer', href: '/runs?tab=requests', key: 'e', keywords: 'calls requests' },
  { label: 'Gateway', href: '/gateway', key: 'y', keywords: 'routes routing providers' },
  { label: 'API keys', href: '/api-keys', key: 'k', keywords: 'tokens credentials' },
  { label: 'Budgets', href: '/budgets', key: 'b', keywords: 'finops spend limits' },
  { label: 'Analytics', href: '/analytics', key: 'a', keywords: 'spend cost charts' },
  { label: 'Approvals', href: '/approvals', key: 'p', keywords: 'human review holds' },
  { label: 'Guardrails', href: '/guardrails', keywords: 'policy safety' },
  { label: 'Tool policies', href: '/tool-registry?tab=policies', keywords: 'governance mcp' },
  { label: 'Prompts', href: '/prompts', keywords: 'templates versions' },
  { label: 'Evaluations', href: '/evaluation?tab=scores', keywords: 'quality evals' },
  { label: 'Audit log', href: '/audit', keywords: 'security events' },
  { label: 'Settings', href: '/settings', key: ',', keywords: 'workspace configuration' },
  { label: 'Account & sessions', href: '/account', keywords: 'profile password' },
  { label: 'Help', href: '/help', keywords: 'docs support' },
]

export interface Shortcut {
  keys: string[]
  description: string
}

export const SHORTCUTS: { group: string; items: Shortcut[] }[] = [
  {
    group: 'General',
    items: [
      { keys: ['⌘/Ctrl', 'K'], description: 'Open the command palette (search and actions)' },
      { keys: ['/'], description: 'Open the command palette' },
      { keys: ['?'], description: 'Show keyboard shortcuts' },
      { keys: ['t'], description: 'Toggle relative / absolute times' },
      { keys: ['Shift', 'D'], description: 'Toggle compact / comfortable density' },
      { keys: ['Esc'], description: 'Close a dialog or menu' },
    ],
  },
  {
    group: 'Go to (press g, then)',
    items: NAV_TARGETS.filter((t) => t.key).map((t) => ({ keys: ['g', t.key as string], description: t.label })),
  },
]
