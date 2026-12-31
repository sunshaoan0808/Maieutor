import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, useLocation } from 'react-router-dom'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { TooltipProvider, toast } from '../../ui'
import { useShell } from '../../app/shell/shellStore'
import { setApiSessionUser, type ApiSessionScope } from '../../services/sessionScope'
import type { NotificationListOptions, NotificationPage, NotificationReadResult, UserNotification } from '../../services/notificationApi'
import { NotificationBell } from './NotificationBell'

const api = vi.hoisted(() => ({
  listNotifications: vi.fn(),
  getNotificationUnreadCount: vi.fn(),
  markNotificationRead: vi.fn(),
  markAllNotificationsRead: vi.fn(),
}))
const coach = vi.hoisted(() => ({ startCoachNudgeAction: vi.fn() }))
const aiIssues = vi.hoisted(() => ({ listAIIssues: vi.fn() }))
const auth = vi.hoisted(() => ({ isAuthenticated: false, user: { id: 101 } as { id: number } | null }))
vi.mock('../../services/notificationApi', () => api)
vi.mock('../../services/coachApi', () => coach)
vi.mock('../../services/aiIssuesApi', () => aiIssues)
vi.mock('../../stores/authStore', () => ({
  useAuthStore: (selector: (state: typeof auth) => unknown) => selector(auth),
}))

let rows: UserNotification[]
let root: Root
let host: HTMLDivElement
let client: QueryClient

const makeItem = (id: number, patch: Partial<UserNotification> = {}): UserNotification => ({
  id, kind: 'memory', priority: 'normal', title: `Notification ${id}`, body: `Details ${id}`,
  route: '/memory', action_label: null, source_type: null, source_id: null,
  created_at: new Date(Date.now() - id * 1000).toISOString(), read: false, ...patch,
})
function deferred<T>() {
  let resolve!: (value: T) => void
  let reject!: (reason: unknown) => void
  const promise = new Promise<T>((done, fail) => { resolve = done; reject = fail })
  return { promise, resolve, reject }
}
const unreadCount = () => rows.filter(item => !item.read).length
function response(options: NotificationListOptions = {}): NotificationPage {
  const visible = rows.filter(item => !options.unreadOnly || !item.read)
  const offset = options.offset ?? 0
  const limit = options.limit ?? 20
  return { items: visible.slice(offset, offset + limit), has_more: visible.length > offset + limit, unread_count: unreadCount() }
}

function LocationProbe() {
  const location = useLocation()
  return <output data-location>{location.pathname}{location.search}{location.hash}</output>
}
async function render() {
  await act(async () => root.render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <TooltipProvider>
          <NotificationBell ready />
          <LocationProbe />
        </TooltipProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  ))
  await settle()
  await settle()
}
const settle = () => act(async () => { await new Promise(resolve => setTimeout(resolve, 0)) })
const dialog = () => document.querySelector<HTMLElement>('[role="dialog"]')!
const bellLabel = () => host.querySelector('button[aria-haspopup="dialog"]')?.getAttribute('aria-label')
const location = () => host.querySelector('[data-location]')?.textContent
function button(text: string, scope: ParentNode = document.body) {
  const found = [...scope.querySelectorAll<HTMLButtonElement>('button')].find(el => el.textContent?.trim() === text)
  expect(found, text).toBeDefined()
  return found!
}
async function click(text: string, scope: ParentNode = document.body) {
  await act(async () => button(text, scope).click())
  await settle()
  await settle()
}
async function openBell() {
  const bell = host.querySelector<HTMLButtonElement>('button[aria-haspopup="dialog"]')!
  expect(bell).not.toBeNull()
  await act(async () => bell.click())
  await settle()
  await settle()
}
function row(title: string) {
  return [...document.querySelectorAll<HTMLElement>('li')].find(el => el.querySelector('h3')?.textContent === title)!
}
async function switchAccount(id: number | null) {
  await act(async () => {
    auth.user = id ? { id } : null
    setApiSessionUser(id)
  })
  await render()
}

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} })
  auth.isAuthenticated = false
  auth.user = { id: 101 }
  setApiSessionUser(101)
  useShell.setState({ settingsOpen: false, onboardingOpen: false, commandOpen: false, conflictsOpen: false, mobileNavOpen: false })
  rows = [makeItem(1)]
  Object.values(api).forEach(fn => fn.mockReset())
  coach.startCoachNudgeAction.mockReset()
  aiIssues.listAIIssues.mockReset().mockResolvedValue({ items: [], retry_limit: 3 })
  api.listNotifications.mockImplementation(async (options: NotificationListOptions) => response(options))
  api.getNotificationUnreadCount.mockImplementation(async () => unreadCount())
  api.markNotificationRead.mockImplementation(async (id: number) => {
    rows = rows.map(item => item.id === id ? { ...item, read: true } : item)
    return { ok: true, unread_count: unreadCount() }
  })
  api.markAllNotificationsRead.mockImplementation(async () => {
    rows = rows.map(item => ({ ...item, read: true }))
    return { ok: true, unread_count: 0, marked: rows.length }
  })
  client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity } } })
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
  client.clear()
  setApiSessionUser(null)
  useShell.setState({ settingsOpen: false, onboardingOpen: false })
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

it('shows the unread count from the cheap count endpoint and loads the list only when opened', async () => {
  rows = [makeItem(1), makeItem(2), makeItem(3, { read: true })]
  await render()
  expect(bellLabel()).toBe('通知（2 条未读）')
  expect(api.listNotifications).not.toHaveBeenCalled()
  await openBell()
  expect(api.listNotifications).toHaveBeenCalledTimes(1)
  expect(row('Notification 3')).toBeDefined()
})

it('refreshes the open bell for a pending export and stops when its notification arrives', async () => {
  rows = []
  client.setQueryData(['account', 'exports', 101], [{ id: 28, status: 'pending' }])
  await render()
  vi.useFakeTimers()
  try {
    await act(async () => host.querySelector<HTMLButtonElement>('button[aria-haspopup="dialog"]')!.click())
    await act(async () => { await vi.advanceTimersByTimeAsync(50) })
    rows = [makeItem(2, { source_type: 'account_export', source_id: '28', action_label: '去下载' })]
    await act(async () => { await vi.advanceTimersByTimeAsync(2600) })
    expect(row('Notification 2')).toBeDefined()
    await act(async () => { await vi.advanceTimersByTimeAsync(5000) })
    expect(api.listNotifications).toHaveBeenCalledTimes(2)
  } finally {
    vi.useRealTimers()
  }
})

it('never pops anything up, not even a high-priority entry', async () => {
  const info = vi.spyOn(toast, 'info')
  const warning = vi.spyOn(toast, 'warning')
  rows = [makeItem(1, { priority: 'high', kind: 'coach' })]
  await render()
  await openBell()
  expect(info).not.toHaveBeenCalled()
  expect(warning).not.toHaveBeenCalled()
  expect(row('Notification 1').textContent).toContain('重要')
})

it('opens stored history without marking anything read and paginates without losing the unread filter', async () => {
  rows = Array.from({ length: 23 }, (_, index) => makeItem(index + 1, { read: index === 22 }))
  await render()
  expect(bellLabel()).toContain('22')
  await openBell()
  expect(row('Notification 1')).toBeDefined()
  expect(row('Notification 21')).toBeUndefined()
  expect(api.markNotificationRead).not.toHaveBeenCalled()
  await click('下一页')
  expect(row('Notification 21')).toBeDefined()
  expect(api.listNotifications).toHaveBeenCalledWith(
    expect.objectContaining({ offset: 20, unreadOnly: false }), expect.anything(), expect.objectContaining({ userId: 101 }),
  )
  await click('未读')
  expect(row('Notification 1')).toBeDefined()
  expect(api.listNotifications).toHaveBeenCalledWith(
    expect.objectContaining({ offset: 0, unreadOnly: true }), expect.anything(), expect.objectContaining({ userId: 101 }),
  )
})

it('prevents duplicate reads, keeps the unread item on failure, and retries the same action', async () => {
  const pending = deferred<NotificationReadResult>()
  api.markNotificationRead.mockReturnValueOnce(pending.promise)
  await render()
  await openBell()
  const read = button('标为已读', row('Notification 1'))
  await act(async () => { read.click(); read.click() })
  await settle()
  expect(api.markNotificationRead).toHaveBeenCalledTimes(1)
  expect(read.disabled).toBe(true)

  await act(async () => { pending.reject(new Error('Temporary failure')); await Promise.resolve() })
  await settle()
  expect(row('Notification 1').getAttribute('data-unread')).toBe('true')
  expect(document.querySelector('[role="alert"]')?.textContent).toContain('Temporary failure')
  await click('重试', document.querySelector('[role="alert"]')!)
  expect(api.markNotificationRead).toHaveBeenCalledTimes(2)
  expect(row('Notification 1').getAttribute('data-unread')).toBeNull()
  expect(bellLabel()).toBe('通知')
})

it('marks all read and refetches so a concurrently arriving notification stays unread', async () => {
  rows = [makeItem(1), makeItem(2)]
  api.markAllNotificationsRead.mockImplementation(async () => {
    rows = [...rows.map(item => ({ ...item, read: true })), makeItem(8, { title: 'Concurrent arrival' })]
    return { ok: true, unread_count: 0, marked: 2 }
  })
  await render()
  await openBell()
  await click('全部已读')
  expect(api.markAllNotificationsRead).toHaveBeenCalledTimes(1)
  expect(bellLabel()).toBe('通知（1 条未读）')
  expect(row('Concurrent arrival').getAttribute('data-unread')).toBe('true')
  expect(row('Notification 1').getAttribute('data-unread')).toBeNull()
})

it('shows a retryable list error and recovers without marking notifications read', async () => {
  api.listNotifications.mockRejectedValueOnce(new Error('Offline'))
  await render()
  await openBell()
  expect(dialog().textContent).toContain('通知加载失败')
  await click('重试', document.querySelector('[role="alert"]')!)
  expect(row('Notification 1')).toBeDefined()
  expect(api.markNotificationRead).not.toHaveBeenCalled()
})

it('follows an in-app route with the notification’s own action label and marks it read', async () => {
  rows = [makeItem(1, { kind: 'chatgpt_sync', route: '/conversations/7', action_label: '查看对话' })]
  await render()
  await openBell()
  await click('查看对话', row('Notification 1'))
  expect(location()).toBe('/conversations/7')
  expect(api.markNotificationRead).toHaveBeenCalledWith(1, expect.objectContaining({ userId: 101 }))
})

it('starts a coach nudge’s suggested action, carrying the attempt into the target page', async () => {
  rows = [makeItem(1, { kind: 'coach', route: '/pomodoro', action_label: '开始专注', source_type: 'coach_nudge', source_id: 'cn_9' })]
  coach.startCoachNudgeAction.mockResolvedValue({ nudge: { id: 'cn_9', route: '/pomodoro' }, attempt: { id: 'att_1' } })
  await render()
  await openBell()
  await click('开始专注', row('Notification 1'))
  expect(coach.startCoachNudgeAction).toHaveBeenCalledWith('cn_9')
  expect(location()).toBe('/pomodoro?coach_attempt=att_1&coach_nudge=cn_9')
})

it('falls back to the nudge’s page when the suggestion has already ended', async () => {
  rows = [makeItem(1, { kind: 'coach', route: '/review', action_label: '开始复习', source_type: 'coach_nudge', source_id: 'cn_old' })]
  coach.startCoachNudgeAction.mockResolvedValue(null)
  await render()
  await openBell()
  await click('开始复习', row('Notification 1'))
  expect(location()).toBe('/review')
})

it('opens system settings for an app update even when its route is null', async () => {
  rows = [makeItem(1, { kind: 'app_update', route: null, action_label: '查看' })]
  await render()
  await openBell()
  await click('查看', row('Notification 1'))
  expect(useShell.getState().settingsOpen).toBe(true)
  expect(useShell.getState().settingsSection).toBe('system')
  expect(location()).toBe('/')
})

it.each(['//outside.example/path', '/\\outside.example/path', 'https://outside.example/'])(
  'does not offer navigation for an unsafe route %s', async route => {
    rows = [makeItem(1, { route })]
    await render()
    await openBell()
    expect([...row('Notification 1').querySelectorAll('button')].some(el => el.textContent?.trim() === '查看')).toBe(false)
    expect(location()).toBe('/')
  })

it('rejects an old account response and removes its content on account change', async () => {
  const oldResponse = deferred<NotificationPage>()
  api.listNotifications.mockImplementation(async (options: NotificationListOptions, _signal: AbortSignal, scope: ApiSessionScope) => {
    if (scope.userId === 101) return oldResponse.promise
    return response(options)
  })
  await render()
  await openBell()
  rows = [makeItem(2, { title: 'Second account' })]
  await switchAccount(202)
  await act(async () => oldResponse.resolve({
    items: [makeItem(1, { title: 'Private old account' })], unread_count: 1, has_more: false,
  }))
  await settle()
  await openBell()
  expect(dialog().textContent).toContain('Second account')
  expect(document.body.textContent).not.toContain('Private old account')
  await switchAccount(null)
  expect(host.querySelector('button[aria-haspopup="dialog"]')).toBeNull()
})

it('does not navigate or apply a late read confirmation to a new account', async () => {
  const oldRead = deferred<NotificationReadResult>()
  api.markNotificationRead.mockReturnValueOnce(oldRead.promise)
  await render()
  await openBell()
  await click('查看', row('Notification 1'))
  expect(api.markNotificationRead).toHaveBeenCalledTimes(1)
  rows = [makeItem(2, { title: 'Second account' })]
  await switchAccount(202)
  await act(async () => oldRead.resolve({ ok: true, unread_count: 0 }))
  await settle()
  expect(location()).toBe('/')
  expect(bellLabel()).toContain('1')
  await openBell()
  expect(row('Second account').getAttribute('data-unread')).toBe('true')
})

it('uses a fresher list response for the unread badge before the next background poll', async () => {
  rows = []
  await render()
  expect(bellLabel()).toBe('通知')
  rows = [makeItem(7)]
  await openBell()
  expect(bellLabel()).toContain('1')
  expect(button('全部已读').disabled).toBe(false)
})

it('shows active model alerts on the notification bell badge and opens AI issue settings from the dialog', async () => {
  auth.isAuthenticated = true
  rows = []
  aiIssues.listAIIssues.mockResolvedValue({
    items: [
      {
        id: 12,
        operation: 'material_embedding',
        title: '资料索引异常',
        code: 'quota_exceeded',
        message: 'quota exceeded',
        action: 'Check API settings',
        status: 'paused',
        attempts: 3,
        max_attempts: 3,
        retryable: false,
        next_retry_at: null,
        upstream_status: 429,
        provider_name: 'openai',
        created_at: new Date().toISOString(),
        updated_at: new Date().toISOString(),
      },
    ],
    retry_limit: 3,
  })
  await render()
  expect(bellLabel()).toBe('通知（1 项模型问题）')
  await openBell()
  expect(dialog().textContent).toContain('模型异常提醒')
  expect(dialog().textContent).toContain('资料索引异常')
  await click('查看模型设置')
  expect(useShell.getState().settingsOpen).toBe(true)
  expect(useShell.getState().settingsSection).toBe('ai')
  expect(useShell.getState().settingsArg).toBe('issues')
})

it('opens account settings modal for both ready and failed account export notifications without navigating to /settings', async () => {
  auth.isAuthenticated = true
  rows = [
    {
      ...makeItem(21),
      kind: 'account',
      title: '数据导出已完成',
      body: '24 小时内可以在 设置 → 账号 里下载。',
      route: '/settings?section=account',
      action_label: '去下载',
      source_type: 'account_export',
      source_id: '21',
    },
    {
      ...makeItem(22),
      kind: 'account',
      title: '数据导出失败，请稍后重试。',
      body: '',
      route: '/settings?section=account',
      action_label: '',
      source_type: 'account_export',
      source_id: '22',
    },
  ]
  await render()
  await openBell()
  await click('去下载')
  expect(useShell.getState().settingsOpen).toBe(true)
  expect(useShell.getState().settingsSection).toBe('account')
  expect(host.querySelector('[data-testid="route"]')?.textContent ?? '/').not.toContain('/settings')

  useShell.setState({ settingsOpen: false, settingsSection: 'ai', settingsArg: undefined })
  await openBell()
  await click('查看')
  expect(useShell.getState().settingsOpen).toBe(true)
  expect(useShell.getState().settingsSection).toBe('account')
})
