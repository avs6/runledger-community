/** W2-D first run: onboarding checklist and the notification centre. */
import { apiFetch } from './client'

export interface ChecklistStep {
  key: 'connect_provider' | 'first_request' | 'set_budget' | 'add_policy'
  title: string
  description: string
  done: boolean
  /** Which records made the step done, or why it is not. */
  evidence: string
  href: string
  /** Path under docs/ (pass to docsUrl). */
  docs_path: string
  completed_at: string | null
  count: number
  meta: Record<string, unknown>
}

export interface OnboardingChecklist {
  steps: ChecklistStep[]
  completed: number
  total: number
  pct: number
  workflow: { defined: boolean; count: number; wizard_href: string }
}

export function getOnboardingChecklist(apiKey: string): Promise<OnboardingChecklist> {
  return apiFetch<OnboardingChecklist>('/onboarding/checklist', apiKey)
}

export interface NotificationItem {
  id: string
  kind: 'alert' | 'approval' | 'guardrail' | 'budget'
  source_id: string
  title: string
  body: string
  severity: 'critical' | 'warning' | 'resolved' | 'action'
  href: string
  created_at: string
  read: boolean
  read_at: string | null
}

export interface NotificationList {
  items: NotificationItem[]
  total: number
  unread: number
  /**
   * Sources this user's role can see: 'alert' (org admins), 'approval' (workspace admins),
   * 'guardrail' and 'budget' (every workspace member).
   */
  sources: string[]
}

export function listNotifications(apiKey: string, opts: { unreadOnly?: boolean; limit?: number } = {}): Promise<NotificationList> {
  const qs = new URLSearchParams()
  if (opts.unreadOnly) qs.set('unread_only', 'true')
  if (opts.limit) qs.set('limit', String(opts.limit))
  const q = qs.toString()
  return apiFetch<NotificationList>(`/notifications${q ? `?${q}` : ''}`, apiKey)
}

export function getUnreadNotificationCount(apiKey: string): Promise<{ unread: number; sources: string[] }> {
  return apiFetch('/notifications/unread-count', apiKey)
}

export function markNotificationsRead(
  apiKey: string,
  body: { ids?: string[]; all?: boolean },
): Promise<{ marked: number; ignored: string[]; unread: number }> {
  return apiFetch('/notifications/read', apiKey, { method: 'POST', body: JSON.stringify(body) })
}

export function markNotificationUnread(apiKey: string, id: string): Promise<void> {
  return apiFetch<void>(`/notifications/${encodeURIComponent(id)}/read`, apiKey, { method: 'DELETE' })
}
