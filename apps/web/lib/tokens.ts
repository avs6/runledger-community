/**
 * Design tokens for places that need literal colour values (chart libraries set SVG
 * attributes, where CSS variables aren't resolved). Everywhere else, use the Tailwind
 * tokens (`text-status-error`, `bg-severity-high`, `text-scope-workspace`, …) backed by the
 * CSS variables in app/globals.css. This is the only file where raw hex is allowed
 * (eslint: no-restricted-syntax).
 */

/** Categorical series colours for charts, in order. */
export const CHART_SERIES = [
  '#6366f1', // indigo
  '#0ea5e9', // sky
  '#10b981', // emerald
  '#f59e0b', // amber
  '#f43f5e', // rose
  '#8b5cf6', // violet
  '#14b8a6', // teal
  '#64748b', // slate
] as const

/** Chart chrome: axes, grid lines and muted labels. */
export const CHART_UI = {
  axis: '#94a3b8',
  grid: '#e2e8f0',
  gridDark: '#334155',
  label: '#64748b',
} as const

/** Status colours matching the --status-* CSS variables (light theme). */
export const STATUS_HEX = {
  success: '#0f8a5f',
  warning: '#f59e0b',
  error: '#ef4444',
  info: '#2563eb',
  neutral: '#64748b',
} as const

/** Series colour for index `i`, cycling through CHART_SERIES. */
export function seriesColor(i: number): string {
  return CHART_SERIES[((i % CHART_SERIES.length) + CHART_SERIES.length) % CHART_SERIES.length]
}

/** Primary colour handed to Redoc's theme on /api-docs (Redoc needs a literal colour). */
export const REDOC_PRIMARY = '#4f46e5'

/**
 * Named colour values for SVG/canvas attributes and inline styles that can't take a Tailwind
 * class (chart fills and strokes, gradient stops, React Flow nodes, PDF export). Tailwind palette
 * names where the value is a Tailwind colour; brand surface names otherwise. Categorical series
 * should use CHART_SERIES / seriesColor; axes and grids CHART_UI. Raw hex anywhere else in TSX
 * fails lint (no-restricted-syntax), so a new colour is added here first (review W2-B).
 */
export const PALETTE = {
  amber100: '#fef3c7',
  amber300: '#fcd34d',
  amber400: '#fbbf24',
  amber500: '#f59e0b',
  amber700: '#b45309',
  amber800: '#92400e',
  amber950: '#451a03',
  blue100: '#dbeafe',
  blue200: '#bfdbfe',
  blue300: '#93c5fd',
  blue400: '#60a5fa',
  blue500: '#3b82f6',
  blue600: '#2563eb',
  blue800: '#1e40af',
  cyan100: '#cffafe',
  cyan300: '#67e8f9',
  cyan500: '#06b6d4',
  cyan600: '#0891b2',
  cyan800: '#155e75',
  cyan900: '#164e63',
  emerald100: '#d1fae5',
  emerald300: '#6ee7b7',
  emerald500: '#10b981',
  emerald600: '#059669',
  emerald800: '#065f46',
  emerald900: '#064e3b',
  gray100: '#f3f4f6',
  gray200: '#e5e7eb',
  gray300: '#d1d5db',
  gray400: '#9ca3af',
  gray500: '#6b7280',
  gray700: '#374151',
  gray800: '#1f2937',
  gray900: '#111827',
  green100: '#dcfce7',
  green300: '#86efac',
  green500: '#22c55e',
  green600: '#16a34a',
  green900: '#14532d',
  indigo300: '#a5b4fc',
  indigo400: '#818cf8',
  indigo500: '#6366f1',
  indigo600: '#4f46e5',
  ink950: '#050a12',
  mist200: '#dbe3ee',
  mist300: '#d7e1ec',
  navy: '#1e3a5f',
  navy500: '#1e5a94',
  orange100: '#ffedd5',
  orange300: '#fdba74',
  orange500: '#f97316',
  orange600: '#ea580c',
  orange800: '#9a3412',
  orange950: '#431407',
  pink500: '#ec4899',
  pink600: '#db2777',
  red500: '#ef4444',
  slate100: '#f1f5f9',
  slate200: '#e2e8f0',
  slate400: '#94a3b8',
  slate50: '#f8fafc',
  slate500: '#64748b',
  slate600: '#475569',
  slate700: '#334155',
  slate800: '#1e293b',
  slate900: '#0f172a',
  snow: '#f8fbff',
  steel: '#2f6fa7',
  teal400: '#2dd4bf',
  teal500: '#14b8a6',
  teal600: '#0d9488',
  teal700: '#0f766e',
  violet100: '#ede9fe',
  violet300: '#c4b5fd',
  violet400: '#a78bfa',
  violet500: '#8b5cf6',
  violet600: '#7c3aed',
  violet700: '#6d28d9',
  violet800: '#5b21b6',
  violet950: '#2e1065',
  white: '#ffffff',
} as const
