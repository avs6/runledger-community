/**
 * Build-time flags (NEXT_PUBLIC_* values are inlined when the web app is built).
 *
 * Internal surfaces default to off in production builds, so a customer image never
 * ships them by accident.
 */

/**
 * The `/design-system` reference (UI kit and tokens) is an internal tool (review
 * ui-fixes #10). Development builds show it to everyone; production builds show it
 * only when built with `NEXT_PUBLIC_ENABLE_DESIGN_SYSTEM=true`, and otherwise only to
 * platform admins (checked on the server, see design-system/layout.tsx).
 */
export const DESIGN_SYSTEM_PUBLIC =
  process.env.NODE_ENV !== 'production' || process.env.NEXT_PUBLIC_ENABLE_DESIGN_SYSTEM === 'true'

export function canSeeDesignSystem(isPlatformAdmin: boolean): boolean {
  return DESIGN_SYSTEM_PUBLIC || isPlatformAdmin
}
