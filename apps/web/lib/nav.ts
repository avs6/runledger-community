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
  /**
   * Who can open the page, in words, shown on the 403 page when `visible` is false
   * (components/rbac/PageAccessGate.tsx). Set together with `visible` by the gates below.
   */
  requires?: string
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

// Each gate pairs the role check with the words the 403 page shows. These mirror the API's
// role dependencies (workspace admin, org admin, billing access, audit access, platform
// admin), so the sidebar, the 403 page and the API agree on who can open what.
const WS_ADMIN = { visible: workspaceAdmin, requires: 'a workspace admin, or an org admin or manager' }
const ORG_CONTROL = { visible: orgControl, requires: 'an org admin or org manager' }
const FINANCE = { visible: finance, requires: 'a workspace admin or an org billing admin (or an org admin or manager)' }
const AUDIT = { visible: (r: NavRoles) => r.canAccessAudit, requires: 'a workspace admin or an org auditor (or an org admin or manager)' }
const LEDGER = { visible: (r: NavRoles) => finance(r) || r.canAccessAudit, requires: 'a workspace admin, or an org billing admin or auditor (or an org admin or manager)' }
const CHARGEBACK = {
  visible: (r: NavRoles) => orgControl(r) || r.canAccessBilling,
  requires: 'an org admin or manager, a workspace admin, or an org billing admin',
}
const PLATFORM = { visible: (r: NavRoles) => r.isPlatformAdmin, requires: 'a platform admin' }
const SETTINGS = { visible: (r: NavRoles) => r.canAccessSettings, requires: 'a platform admin' }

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
        ...WS_ADMIN,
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
      { href: '/guardrails', label: 'Guardrails', icon: ShieldAlert, match: ['/guardrails/'], ...WS_ADMIN },
      { href: '/api-keys', label: 'API Keys', icon: Key, match: ['/api-keys/'], ...WS_ADMIN },
    ],
  },
  {
    id: 'governance',
    label: 'Governance',
    icon: Shield,
    items: [
      { href: '/tool-registry', label: 'Tool Governance', icon: Wrench, ...WS_ADMIN },
      { href: '/mcp-registry', label: 'MCP Registry', icon: Plug, ...WS_ADMIN },
      { href: '/data-capture', label: 'Data Capture', icon: Shield, ...WS_ADMIN },
      { href: '/security', label: 'Security', icon: ShieldAlert, ...WS_ADMIN },
      { href: '/approvals', label: 'Approvals', icon: ShieldCheck, ...WS_ADMIN },
      { href: '/audit', label: 'Audit Log', icon: ScrollText, ...AUDIT },
      { href: '/governance-pack', label: 'Audit Pack', icon: FileCheck, ...AUDIT },
      { href: '/alert-rules', label: 'Alert Rules', icon: Bell, ...ORG_CONTROL },
      { href: '/tags', label: 'Tags', icon: BookOpen, ...WS_ADMIN },
    ],
  },
  {
    id: 'finops',
    label: 'FinOps',
    icon: PiggyBank,
    items: [
      { href: '/cost-savings', label: 'Cost & Savings', icon: PiggyBank, ...FINANCE },
      { href: '/budgets', label: 'Budgets', icon: Wallet, match: ['/budgets/'], ...FINANCE },
      { href: '/billing', label: 'Billing', icon: FileSpreadsheet, match: ['/billing/'], ...FINANCE },
      { href: '/chargeback', label: 'Chargeback', icon: Receipt, ...CHARGEBACK },
      { href: '/analytics/economics', label: 'Economics', icon: BarChart2, ...FINANCE },
      // Tenant-scoped ledger (review ui-fixes #11, Wave 3.5 #12): the same audience the API's ledger scope allows.
      { href: '/ledger', label: 'Ledger', icon: ScrollText, ...LEDGER },
    ],
  },
  {
    id: 'admin',
    label: 'Admin',
    icon: Building2,
    items: [
      { href: '/organization', label: 'Organization', icon: Building2, ...ORG_CONTROL },
      { href: '/users', label: 'Users', icon: Users, match: ['/users/'], ...ORG_CONTROL },
      { href: '/workspace', label: 'Workspaces', icon: LayoutGrid, ...ORG_CONTROL },
      { href: '/access-groups', label: 'Access Groups', icon: Layers, ...ORG_CONTROL },
      { href: '/onboarding', label: 'Onboarding', icon: Rocket, ...WS_ADMIN },
      { href: '/organizations', label: 'All Organizations', icon: Landmark, ...PLATFORM },
      { href: '/system-status', label: 'System Status', icon: Activity, ...PLATFORM },
      { href: '/settings', label: 'Platform Settings', icon: Settings, ...SETTINGS },
      { href: '/design-system', label: 'Design System', icon: Palette, ...PLATFORM },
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

/**
 * Whether these roles may open the page at `pathname`: false only for a page whose nav item
 * is hidden from them (the same rule the sidebar uses). Pages outside the nav are allowed;
 * the API still enforces its own roles there.
 */
export function pageAccess(
  pathname: string,
  roles: NavRoles,
): { allowed: true } | { allowed: false; match: NavMatch } {
  const hit = findNavItem(pathname)
  if (!hit || !hit.item.visible || hit.item.visible(roles)) return { allowed: true }
  return { allowed: false, match: hit }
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
