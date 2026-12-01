/**
 * The dashboard's information architecture (review tr-gui IA, ui-nav, W2-A): six areas, each
 * with the pages it holds. The sidebar, the area tabs and the breadcrumbs all read this one
 * list, so a page added here is reachable from the nav, the tab strip and the crumbs at once.
 *
 * `scripts/check-routes.mjs` fails when a page in lib/routes.ts is neither an item `href` here
 * nor covered by an item's `match` prefixes (no orphan pages).
 */
import type { ComponentType } from 'react'
import {
  Activity,
  BarChart2,
  Bell,
  BookOpen,
  BookText,
  Bot,
  Building2,
  Code2,
  Cpu,
  Database,
  FileCheck,
  FileSpreadsheet,
  FlaskConical,
  GitBranch,
  HelpCircle,
  Key,
  Landmark,
  LayoutDashboard,
  LayoutGrid,
  LayoutList,
  Layers,
  Lightbulb,
  Network,
  Palette,
  PiggyBank,
  Play,
  Plug,
  Receipt,
  Rocket,
  Route,
  ScrollText,
  Settings,
  Shield,
  ShieldAlert,
  ShieldCheck,
  TrendingUp,
  UserCircle,
  Users,
  Wallet,
  Workflow,
  Wrench,
} from 'lucide-react'

/** Role facts the nav filters on (a subset of useRole()). */
export interface NavRoles {
  isPlatformAdmin: boolean
  isOrgElevated: boolean
  isWorkspaceAdmin: boolean
  canAccessSettings: boolean
  canAccessBilling: boolean
  canAccessAudit: boolean
}

export type AreaId = 'workflows' | 'runs' | 'gateway' | 'governance' | 'finops' | 'admin'

export interface NavItem {
  href: string
  label: string
  icon: ComponentType<{ className?: string }>
  /** Sub-pages (detail pages, focus views) that belong to this item, as path prefixes. */
  match?: string[]
  /** In-page tabs (`?tab=`), shown as the last breadcrumb. */
  tabs?: Record<string, string>
  /** Who sees the item; omitted means everyone signed in. */
  visible?: (r: NavRoles) => boolean
}

export interface NavArea {
  id: AreaId
  label: string
  icon: ComponentType<{ className?: string }>
  items: NavItem[]
}

const workspaceAdmin = (r: NavRoles) => r.isWorkspaceAdmin || r.isOrgElevated || r.isPlatformAdmin
const orgControl = (r: NavRoles) => r.isOrgElevated || r.isPlatformAdmin
const finance = (r: NavRoles) => workspaceAdmin(r) || r.canAccessBilling

export const NAV_AREAS: NavArea[] = [
  {
    id: 'workflows',
    label: 'Workflows',
    icon: Workflow,
    items: [
      { href: '/workflows', label: 'Workflows', icon: GitBranch, match: ['/workflows/'] },
      { href: '/agents', label: 'Agents', icon: Bot, match: ['/agents/'] },
      { href: '/prompts', label: 'Prompts', icon: BookText, match: ['/prompts/'] },
      { href: '/playground', label: 'Playground', icon: Play },
      {
        href: '/evaluation',
        label: 'Evaluation',
        icon: FlaskConical,
        match: ['/experiments/'],
        tabs: { scores: 'Scores', experiments: 'Experiments', datasets: 'Datasets', prompts: 'Prompts', evaluators: 'Evaluators' },
      },
      {
        href: '/optimization-opportunities',
        label: 'Optimization',
        icon: Lightbulb,
        tabs: { opportunities: 'Opportunities', simulator: 'Simulator' },
      },
      { href: '/pipeline', label: 'Pipeline Designer', icon: Cpu },
      { href: '/vector-stores', label: 'Vector Stores', icon: Database, match: ['/vector-stores/'] },
    ],
  },
  {
    id: 'runs',
    label: 'Runs',
    icon: LayoutList,
    items: [
      { href: '/analytics', label: 'Overview', icon: LayoutDashboard },
      {
        href: '/runs',
        label: 'Runs',
        icon: LayoutList,
        match: ['/runs/', '/sessions/'],
        tabs: { overview: 'Overview', runs: 'Runs', sessions: 'Sessions', requests: 'Requests' },
      },
      { href: '/request-flow', label: 'Request Flow', icon: Route, match: ['/request-flow/'] },
      {
        href: '/model-usage',
        label: 'Model Usage',
        icon: Cpu,
        tabs: { usage: 'Usage', scorecards: 'Scorecards', engineering: 'Engineering' },
      },
      { href: '/monitoring', label: 'Monitoring', icon: Activity, match: ['/monitoring/'] },
      { href: '/outcomes', label: 'Outcomes & ROI', icon: TrendingUp },
      { href: '/analytics/users', label: 'End Users', icon: Users, match: ['/analytics/users/'] },
      { href: '/runbooks', label: 'Runbooks', icon: BookOpen },
    ],
  },
  {
    id: 'gateway',
    label: 'Gateway',
    icon: Network,
    items: [
      {
        href: '/gateway',
        label: 'Model Gateway',
        icon: Network,
        visible: workspaceAdmin,
        tabs: {
          overview: 'Overview',
          routes: 'Routes',
          policies: 'Policies',
          cache: 'Cache',
          'rate-limits': 'Rate Limits',
          providers: 'Providers & Pricing',
          catalog: 'Model Catalog',
          advanced: 'Advanced',
        },
      },
      { href: '/guardrails', label: 'Guardrails', icon: ShieldAlert, match: ['/guardrails/'], visible: workspaceAdmin },
      { href: '/api-keys', label: 'API Keys', icon: Key, match: ['/api-keys/'], visible: workspaceAdmin },
    ],
  },
  {
    id: 'governance',
    label: 'Governance',
    icon: Shield,
    items: [
      { href: '/tool-registry', label: 'Tool Governance', icon: Wrench, visible: workspaceAdmin },
      { href: '/mcp-registry', label: 'MCP Registry', icon: Plug, visible: workspaceAdmin },
      { href: '/data-capture', label: 'Data Capture', icon: Shield, visible: workspaceAdmin },
      { href: '/security', label: 'Security', icon: ShieldAlert, visible: workspaceAdmin },
      { href: '/approvals', label: 'Approvals', icon: ShieldCheck, visible: workspaceAdmin },
      { href: '/audit', label: 'Audit Log', icon: ScrollText, visible: (r) => r.canAccessAudit },
      { href: '/governance-pack', label: 'Audit Pack', icon: FileCheck, visible: (r) => r.canAccessAudit },
      { href: '/alert-rules', label: 'Alert Rules', icon: Bell, visible: workspaceAdmin },
      { href: '/tags', label: 'Tags', icon: BookOpen, visible: workspaceAdmin },
    ],
  },
  {
    id: 'finops',
    label: 'FinOps',
    icon: PiggyBank,
    items: [
      { href: '/cost-savings', label: 'Cost & Savings', icon: PiggyBank, visible: finance },
      { href: '/budgets', label: 'Budgets', icon: Wallet, match: ['/budgets/'], visible: finance },
      { href: '/billing', label: 'Billing', icon: FileSpreadsheet, match: ['/billing/'], visible: finance },
      { href: '/chargeback', label: 'Chargeback', icon: Receipt, visible: (r) => orgControl(r) || r.canAccessBilling },
      { href: '/analytics/economics', label: 'Economics', icon: BarChart2, visible: finance },
      // Tenant-scoped ledger (review ui-fixes #11, Wave 3.5 #12): the same audience the API's ledger scope allows.
      { href: '/ledger', label: 'Ledger', icon: ScrollText, visible: (r) => finance(r) || r.canAccessAudit },
    ],
  },
  {
    id: 'admin',
    label: 'Admin',
    icon: Building2,
    items: [
      { href: '/organization', label: 'Organization', icon: Building2, visible: orgControl },
      { href: '/users', label: 'Users', icon: Users, match: ['/users/'], visible: orgControl },
      { href: '/workspace', label: 'Workspaces', icon: LayoutGrid, visible: orgControl },
      { href: '/access-groups', label: 'Access Groups', icon: Layers, visible: orgControl },
      { href: '/onboarding', label: 'Onboarding', icon: Rocket, visible: workspaceAdmin },
      { href: '/organizations', label: 'All Organizations', icon: Landmark, visible: (r) => r.isPlatformAdmin },
      { href: '/system-status', label: 'System Status', icon: Activity, visible: (r) => r.isPlatformAdmin },
      { href: '/settings', label: 'Platform Settings', icon: Settings, visible: (r) => r.canAccessSettings },
      { href: '/design-system', label: 'Design System', icon: Palette, visible: (r) => r.isPlatformAdmin },
      { href: '/api-docs', label: 'API Explorer', icon: Code2 },
      { href: '/help', label: 'Help', icon: HelpCircle },
      { href: '/account', label: 'Account', icon: UserCircle },
    ],
  },
]

/** Pages outside the dashboard chrome (sign-in, first run, SSO callbacks). Not nav items. */
export const PUBLIC_ROUTES = [
  '/',
  '/login',
  '/setup',
  '/verify-email',
  '/forgot-password',
  '/reset-password',
  '/auth/oidc/callback',
  '/auth/oauth2/callback',
]

export interface NavMatch {
  area: NavArea
  item: NavItem
}

function matches(item: NavItem, pathname: string): number {
  if (pathname === item.href) return item.href.length + 1000
  let best = 0
  for (const prefix of item.match ?? []) {
    if (pathname.startsWith(prefix)) best = Math.max(best, prefix.length)
  }
  return best
}

/** The nav item (and its area) a pathname belongs to; the longest match wins. */
export function findNavItem(pathname: string): NavMatch | null {
  let found: NavMatch | null = null
  let score = 0
  for (const area of NAV_AREAS) {
    for (const item of area.items) {
      const s = matches(item, pathname)
      if (s > score) {
        score = s
        found = { area, item }
      }
    }
  }
  return found
}

export function visibleItems(area: NavArea, roles: NavRoles): NavItem[] {
  return area.items.filter((item) => !item.visible || item.visible(roles))
}

export interface Crumb {
  label: string
  href?: string
}

/** Readable label for a dynamic path segment (an id or a slug). */
function segmentLabel(segment: string): string {
  const decoded = decodeURIComponent(segment)
  if (/^[0-9a-f-]{20,}$/i.test(decoded)) return decoded.slice(0, 8)
  return decoded.length > 32 ? `${decoded.slice(0, 30)}…` : decoded
}

const SUBPAGE_LABELS: Record<string, string> = {
  '/runs/compare': 'Compare',
  '/request-flow/live': 'Live Pipeline',
  '/request-flow/focus': 'Focus',
  '/monitoring/telemetry': 'Telemetry',
  '/guardrails/violations': 'Violations',
  '/workflows/new': 'New workflow',
}

/** Area › Page › (tab | sub-page | entity id › …). */
export function breadcrumbsFor(pathname: string, tab: string | null): Crumb[] {
  const hit = findNavItem(pathname)
  if (!hit) return []
  const { area, item } = hit
  const crumbs: Crumb[] = [{ label: area.label, href: area.items[0].href }]
  if (pathname === item.href) {
    const tabLabel = tab ? item.tabs?.[tab] : undefined
    crumbs.push(tabLabel ? { label: item.label, href: item.href } : { label: item.label })
    if (tabLabel) crumbs.push({ label: tabLabel })
    return crumbs
  }
  crumbs.push({ label: item.label, href: item.href })
  if (SUBPAGE_LABELS[pathname]) {
    crumbs.push({ label: SUBPAGE_LABELS[pathname] })
    return crumbs
  }
  if (pathname.startsWith('/sessions/')) crumbs.push({ label: 'Sessions', href: '/runs?tab=sessions' })
  if (pathname.startsWith('/experiments/')) crumbs.push({ label: 'Experiments', href: '/evaluation?tab=experiments' })
  // Remaining segments after the item's own path, e.g. /agents/<id>/memory.
  const base = item.match?.find((p) => pathname.startsWith(p)) ?? `${item.href}/`
  const rest = pathname.slice(base.length).split('/').filter(Boolean)
  let href = base.replace(/\/$/, '')
  rest.forEach((seg, i) => {
    href += `/${seg}`
    const last = i === rest.length - 1
    const label = SUBPAGE_LABELS[href] ?? (i === 0 ? segmentLabel(seg) : seg.charAt(0).toUpperCase() + seg.slice(1))
    crumbs.push(last ? { label } : { label, href })
  })
  return crumbs
}
