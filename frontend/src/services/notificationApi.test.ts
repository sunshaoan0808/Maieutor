import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { getNotificationUnreadCount, listNotifications, markAllNotificationsRead, markNotificationRead } from './notificationApi'
import { captureApiSession, setApiSessionUser } from './sessionScope'

const api = vi.hoisted(() => ({ apiFetch: vi.fn() }))
vi.mock('./apiClient', () => api)

const PAGE = {
  items: [{ id: 9, kind: 'memory', priority: 'normal', title: 'New memory', body: 'Please review',
    route: '/memory', action_label: 'Review', created_at: '2026-10-07T10:00:00Z', read: false }],
  has_more: false, unread_count: 1,
}

beforeEach(() => { vi.resetAllMocks(); setApiSessionUser(101) })
afterEach(() => setApiSessionUser(null))

describe('notification API account boundaries', () => {
  it('requests the specified page and unread filter using the captured session and signal', async () => {
    api.apiFetch.mockResolvedValue(PAGE)
    const abort = new AbortController()
    await expect(listNotifications({ limit: 20, offset: 40, unreadOnly: true }, abort.signal)).resolves.toEqual({
      ...PAGE, items: [{ ...PAGE.items[0], source_type: null, source_id: null }],
    })
    expect(api.apiFetch).toHaveBeenCalledWith('/api/notifications?limit=20&offset=40&unread_only=true',
      { signal: abort.signal }, expect.objectContaining({ userId: 101 }))
  })

  it('keeps what a notification is about, and rejects a malformed source', async () => {
    const coach = { ...PAGE.items[0], kind: 'coach', source_type: 'coach_nudge', source_id: 'cn_1' }
    api.apiFetch.mockResolvedValue({ ...PAGE, items: [coach] })
    expect((await listNotifications()).items[0]).toMatchObject({ source_type: 'coach_nudge', source_id: 'cn_1' })
    api.apiFetch.mockResolvedValue({ ...PAGE, items: [{ ...coach, source_id: 7 }] })
    await expect(listNotifications()).rejects.toThrow('通知数据')
  })

  it('uses the read-only count endpoint for unread count', async () => {
    api.apiFetch.mockResolvedValue({ unread_count: 3 })
    await expect(getNotificationUnreadCount()).resolves.toBe(3)
    expect(api.apiFetch).toHaveBeenCalledWith('/api/notifications/unread-count',
      { signal: undefined }, expect.objectContaining({ userId: 101 }))
  })

  it('marks only the requested notification, and keeps read-all separate', async () => {
    api.apiFetch.mockResolvedValue({ ok: true, unread_count: 0 })
    await markNotificationRead(9)
    await markAllNotificationsRead()
    expect(api.apiFetch.mock.calls.map(([url]) => url)).toEqual([
      '/api/notifications/9/read', '/api/notifications/read-all',
    ])
    for (const [, options, scope] of api.apiFetch.mock.calls) {
      expect(options).toEqual({ method: 'POST' })
      expect(scope.userId).toBe(101)
    }
  })

  it.each(['list', 'count', 'one', 'all'])('rejects a late %s response after switching accounts', async method => {
    let resolve!: (value: unknown) => void
    api.apiFetch.mockReturnValue(new Promise(done => { resolve = done }))
    const scope = captureApiSession()
    const pending = method === 'list' ? listNotifications({}, undefined, scope)
      : method === 'count' ? getNotificationUnreadCount(undefined, scope)
        : method === 'one' ? markNotificationRead(9, scope) : markAllNotificationsRead(scope)
    setApiSessionUser(202)
    resolve(method === 'list' ? PAGE : { ok: true, unread_count: 0 })
    await expect(pending).rejects.toMatchObject({ name: 'AbortError' })
  })

  it('refuses an old scope before it can send a write with a new account cookie', async () => {
    const old = captureApiSession()
    setApiSessionUser(202)
    await expect(markNotificationRead(9, old)).rejects.toMatchObject({ name: 'AbortError' })
    await expect(markAllNotificationsRead(old)).rejects.toMatchObject({ name: 'AbortError' })
    expect(api.apiFetch).not.toHaveBeenCalled()
  })

  it('rejects malformed response data instead of showing a false zero count', async () => {
    api.apiFetch.mockResolvedValue({ ...PAGE, unread_count: -1 })
    await expect(listNotifications()).rejects.toThrow('通知数据')
    api.apiFetch.mockResolvedValue({ ...PAGE, items: [{ ...PAGE.items[0], created_at: 'invalid' }] })
    await expect(listNotifications()).rejects.toThrow('通知数据')
    api.apiFetch.mockResolvedValue({ ok: false, unread_count: 0 })
    await expect(markAllNotificationsRead()).rejects.toThrow('通知数据')
  })

  it('rejects invalid pagination and IDs without making an HTTP request', async () => {
    await expect(listNotifications({ offset: 1001 })).rejects.toThrow()
    await expect(listNotifications({ limit: 0 })).rejects.toThrow()
    await expect(markNotificationRead(-1)).rejects.toThrow()
    expect(api.apiFetch).not.toHaveBeenCalled()
  })
})
