/** @type {import('next').NextConfig} */

// Old, merged and retired paths (review ui-nav, fc-legacy, W2-A). Each maps to the page and tab
// that holds it now, so bookmarks and external links keep working. Next.js passes the request's
// query string through, so filters survive; a tab in the destination wins over the old one.
// Keep docs/review/ia-url-map.md in step with this list.
const LEGACY_ROUTES = {
  // Never-built or renamed paths from earlier builds and docs.
  '/telemetry': '/monitoring/telemetry',
  '/admin/organizations': '/organizations',
  '/admin/settings': '/settings',
  '/alerts': '/alert-rules',
  '/analytics/engineering': '/model-usage?tab=engineering',
  '/analytics/model-usage': '/model-usage',
  '/analytics/monitoring': '/monitoring',
  '/analytics/outcomes': '/outcomes',
  '/analytics/runs': '/runs?tab=runs',
  '/audit-log': '/audit',
  '/billing-periods': '/billing',
  '/budget-notifications': '/budgets',
  '/cache-config': '/gateway?tab=cache',
  '/governance': '/governance-pack',
  '/model-gateway': '/gateway',
  '/monitoring/sessions': '/runs?tab=sessions',
  '/optimization': '/optimization-opportunities',
  '/providers': '/gateway?tab=providers',
  '/retention': '/settings?tab=retention',
  '/routes': '/gateway?tab=routes',
  '/scorecards': '/model-usage?tab=scorecards',
  '/tools': '/tool-registry',
  '/workspaces': '/workspace',

  // Runs: Sessions and Request Explorer are tabs of Runs (W2-A).
  '/sessions': '/runs?tab=sessions',
  '/request-explorer': '/runs?tab=requests',
  // Model Usage: Scorecards and Engineering are tabs (W2-A).
  '/model-scorecards': '/model-usage?tab=scorecards',
  '/engineering': '/model-usage?tab=engineering',
  // Overview: the Breakdown page duplicated it (W2-A).
  '/analytics/breakdown': '/analytics',
  '/dashboard': '/analytics?scope=workspace&view=overview',
  '/organization/dashboard': '/analytics?scope=org&view=overview',
  '/global-dashboard': '/analytics?scope=platform&view=overview',
  // Gateway: routes, provider pricing (Provider Profiles) and the model catalog (AI Hub) are tabs.
  '/provider-profiles': '/gateway?tab=providers',
  '/team-models': '/gateway?tab=providers',
  '/ai-hub': '/gateway?tab=catalog',
  '/rate-limits': '/gateway?tab=rate-limits',
  '/response-cache': '/gateway?tab=cache',
  '/budget-tiers': '/gateway?tab=advanced',
  // Governance.
  '/mcp': '/mcp-registry?tab=setup',
  '/search-tools': '/tool-registry?tab=search',
  '/policy-dry-run': '/tool-registry?tab=dry-run',
  '/tool-policies': '/tool-registry?tab=policies',
  // Evaluation: datasets, experiments and replay are tabs of Evaluation (W2-A, B-07).
  '/datasets': '/evaluation?tab=datasets',
  '/experiments': '/evaluation?tab=experiments',
  '/evaluations': '/evaluation?tab=scores',
  '/replay': '/evaluation?tab=experiments&mode=replay',
  '/replay/:experiment_id': '/experiments/:experiment_id',
  '/optimization-simulator': '/optimization-opportunities?tab=simulator',
  '/pipeline-studio': '/pipeline',
  '/workflows/:workflow_id/runs/:run_id': '/runs/:run_id',
  // FinOps.
  '/billing-summary': '/billing?tab=summary&months=6',
  '/budget-overrides': '/budgets?tab=overrides',
  '/model-budgets': '/budgets?scope_type=model',
  // The ledger is platform-wide; its snapshots live in Platform Settings › Compliance.
  '/ledger': '/settings?tab=compliance',
  // Legacy teams/projects/plugins surfaces (fc-legacy).
  '/projects': '/workspace',
  '/org-settings': '/organization',
  '/plugins': '/onboarding?section=connections',
  '/integrations': '/onboarding?section=connections',
  '/otlp': '/monitoring/telemetry',
}

// Security headers for every dashboard page (review P-16).
const SECURITY_HEADERS = [
  { key: 'X-Content-Type-Options', value: 'nosniff' },
  { key: 'X-Frame-Options', value: 'DENY' },
  { key: 'Referrer-Policy', value: 'strict-origin-when-cross-origin' },
  { key: 'Permissions-Policy', value: 'camera=(), microphone=(), geolocation=(), payment=()' },
  { key: 'Cross-Origin-Opener-Policy', value: 'same-origin' },
  {
    key: 'Content-Security-Policy',
    value: [
      "default-src 'self'",
      "script-src 'self' 'unsafe-inline' 'unsafe-eval'",
      "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com",
      "font-src 'self' data: https://fonts.gstatic.com",
      "img-src 'self' data: blob: https:",
      "connect-src 'self' http: https: ws: wss:",
      // Redoc (vendored for /api-docs) runs its search index in a blob: worker.
      "worker-src 'self' blob:",
      "frame-ancestors 'none'",
      "base-uri 'self'",
      "form-action 'self'",
    ].join('; '),
  },
]

const nextConfig = {
  output: 'standalone',
  async headers() {
    return [{ source: '/:path*', headers: SECURITY_HEADERS }]
  },
  async redirects() {
    return [
      ...Object.entries(LEGACY_ROUTES).map(([source, destination]) => ({
        source,
        destination,
        permanent: true,
      })),
      // Evaluation's inline Prompts tab duplicated /prompts and was removed (review W3.5 #22).
      {
        source: '/evaluation',
        has: [{ type: 'query', key: 'tab', value: 'prompts' }],
        destination: '/prompts',
        permanent: true,
      },
    ]
  },
}

export default nextConfig
