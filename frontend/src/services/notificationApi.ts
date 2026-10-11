import { apiFetch } from './apiClient'
import { captureApiSession, type ApiSessionScope } from './sessionScope'

export type NotificationKind = 'coach' | 'progress' | 'app_update' | 'chatgpt_sync' | 'memory' | 'analysis'
export interface UserNotification {
  id: number
  kind: string
  priority: 'normal' | 'high'
  title: string
  body: string
  route: string | null
  action_label: string | null
  /** What the notification is about, e.g. `coach_nudge` + its id, so the bell can act on it. */
  source_type: string | null
  source_id: string | null
  created_at: string
  read: boolean
}
export interface NotificationPage {
  items: UserNotification[]
  has_more: boolean
  unread_count: number
}
export interface NotificationReadResult {
  ok: true
  unread_count: number
  marked?: number
}
export interface NotificationListOptions {
  limit?: number
  offset?: number
  unreadOnly?: boolean
}

function validCount(value: unknown): value is number {
  return Number.isSafeInteger(value) && Number(value) >= 0
}
function invalid(): never {
  throw new Error('通知数据暂不可用，请刷新后重试。')
}
const optionalText = (value: unknown) => value === null || value === undefined || typeof value === 'string'

function itemFrom(item: UserNotification): UserNotification {
  if (!item || !Number.isSafeInteger(item.id) || item.id < 1 || typeof item.kind !== 'string'
    || !['normal', 'high'].includes(item.priority) || typeof item.title !== 'string'
    || typeof item.body !== 'string' || typeof item.read !== 'boolean'
    || (item.route !== null && typeof item.route !== 'string')
    || (item.action_label !== null && typeof item.action_label !== 'string')
    || !optionalText(item.source_type) || !optionalText(item.source_id)
    || typeof item.created_at !== 'string' || !Number.isFinite(Date.parse(item.created_at))) invalid()
  return { ...item, source_type: item.source_type ?? null, source_id: item.source_id ?? null }
}

export async function listNotifications(
  options: NotificationListOptions = {},
  signal?: AbortSignal,
  session: ApiSessionScope = captureApiSession(),
): Promise<NotificationPage> {
  session.assertActive()
  const limit = options.limit ?? 20
  const offset = options.offset ?? 0
  if (!Number.isInteger(limit) || limit < 1 || limit > 50
    || !Number.isInteger(offset) || offset < 0 || offset > 1000) {
    throw new Error('通知分页参数无效。')
  }
  const params = new URLSearchParams({ limit: String(limit), offset: String(offset), unread_only: String(options.unreadOnly ?? false) })
  const value = await apiFetch<NotificationPage>(`/api/notifications?${params}`, { signal }, session)
  session.assertActive()
  if (!value || !Array.isArray(value.items) || typeof value.has_more !== 'boolean'
    || !validCount(value.unread_count)) invalid()
  return { ...value, items: value.items.map(itemFrom) }
}

export async function getNotificationUnreadCount(
  signal?: AbortSignal,
  session: ApiSessionScope = captureApiSession(),
): Promise<number> {
  session.assertActive()
  const value = await apiFetch<{ unread_count: number }>('/api/notifications/unread-count', { signal }, session)
  session.assertActive()
  if (!value || !validCount(value.unread_count)) invalid()
  return value.unread_count
}

async function readRequest(path: string, session: ApiSessionScope): Promise<NotificationReadResult> {
  session.assertActive()
  const value = await apiFetch<NotificationReadResult>(path, { method: 'POST' }, session)
  session.assertActive()
  if (!value || value.ok !== true || !validCount(value.unread_count)
    || (value.marked !== undefined && !validCount(value.marked))) invalid()
  return value
}

export function markNotificationRead(
  id: number,
  session: ApiSessionScope = captureApiSession(),
): Promise<NotificationReadResult> {
  if (!Number.isSafeInteger(id) || id < 1) return Promise.reject(new Error('通知编号无效。'))
  return readRequest(`/api/notifications/${id}/read`, session)
}

export function markAllNotificationsRead(
  session: ApiSessionScope = captureApiSession(),
): Promise<NotificationReadResult> {
  return readRequest('/api/notifications/read-all', session)
}
