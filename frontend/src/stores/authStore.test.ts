import 'fake-indexeddb/auto'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const authApiMock = vi.hoisted(() => ({
  login: vi.fn(),
  getMe: vi.fn(),
  updateUserLocale: vi.fn().mockResolvedValue({ locale: 'zh-CN' }),
  logoutSession: vi.fn().mockResolvedValue(undefined),
}))

const apiClientMock = vi.hoisted(() => ({
  clearToken: vi.fn(),
  isNetworkOnline: vi.fn(() => true),
}))

const desktopAuthMock = vi.hoisted(() => ({
  getSavedLogin: vi.fn(),
  saveLoginIfAvailable: vi.fn(),
  clearSavedLogin: vi.fn(),
}))

vi.mock('../services/authApi', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../services/authApi')>()
  return { ...actual, ...authApiMock }
})
vi.mock('../services/apiClient', () => apiClientMock)
vi.mock('../services/desktopAuth', () => desktopAuthMock)

import { OFFLINE_SESSION_SNAPSHOT_KEY, useAuthStore } from './authStore'
import { db, studyDatabaseName } from '../db/studyDb'
import { SESSION_INVALIDATED_EVENT } from '../services/sessionScope'
import { useChrome, useShell } from '../app/shell/shellStore'
import { queryClient } from '../app/queryClient'

describe('authStore desktop saved login', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    localStorage.clear()
    useAuthStore.setState({
      user: null,
      isAuthenticated: false,
      isLoading: true,
      offlineSession: false,
    })
  })

  it('saves desktop credentials when remember password is enabled', async () => {
    authApiMock.login.mockResolvedValue('token')
    authApiMock.getMe.mockResolvedValue({
      id: 1,
      username: 'alice',
      email: 'alice@example.com',
      is_active: true,
      created_at: '2026-05-23',
    })

    await useAuthStore.getState().login('alice', 'secret', {
      rememberPassword: true,
      autoLogin: true,
    })

    expect(desktopAuthMock.saveLoginIfAvailable).toHaveBeenCalledWith({
      username: 'alice',
      password: 'secret',
      autoLogin: true,
    })
    expect(useAuthStore.getState().isAuthenticated).toBe(true)
  })

  it('uses auto-login credentials when token auth is absent', async () => {
    authApiMock.getMe.mockResolvedValueOnce(null).mockResolvedValueOnce({
      id: 2,
      username: 'bob',
      email: 'bob@example.com',
      is_active: true,
      created_at: '2026-05-23',
    })
    authApiMock.login.mockResolvedValue('token')
    desktopAuthMock.getSavedLogin.mockResolvedValue({
      username: 'bob',
      password: 'secret',
      autoLogin: true,
    })

    await expect(useAuthStore.getState().checkAuth()).resolves.toBe(true)

    expect(authApiMock.login).toHaveBeenCalledWith('bob', 'secret')
    expect(useAuthStore.getState().user?.username).toBe('bob')
  })

  it('keeps saved credentials on plain logout', async () => {
    useAuthStore.getState().logout()

    expect(apiClientMock.clearToken).toHaveBeenCalled()
    await vi.waitFor(() => expect(authApiMock.logoutSession).toHaveBeenCalled())
    expect(desktopAuthMock.clearSavedLogin).not.toHaveBeenCalled()
  })

  it('can clear saved credentials on explicit logout', async () => {
    useAuthStore.getState().logout({ clearSavedPassword: true })

    expect(apiClientMock.clearToken).toHaveBeenCalled()
    await vi.waitFor(() => expect(authApiMock.logoutSession).toHaveBeenCalled())
    expect(desktopAuthMock.clearSavedLogin).toHaveBeenCalled()
  })

  it('coalesces concurrent auth checks before opening the account database', async () => {
    authApiMock.getMe.mockResolvedValue({ id: 3, username: 'carol', created_at: '2026-09-12' })
    const [first, second] = await Promise.all([
      useAuthStore.getState().checkAuth(), useAuthStore.getState().checkAuth(),
    ])
    expect(first && second).toBe(true)
    expect(authApiMock.getMe).toHaveBeenCalledOnce()
  })

  it('does not resurrect a login after logout while getMe is pending', async () => {
    let finish!: (user: unknown) => void
    authApiMock.getMe.mockImplementationOnce(() => new Promise((resolve) => { finish = resolve }))
    const login = useAuthStore.getState().login('alice', 'secret')
    const rejected = expect(login).rejects.toMatchObject({ name: 'AbortError' })
    await vi.waitFor(() => expect(finish).toBeDefined())
    useAuthStore.getState().logout()
    finish({ id: 1, username: 'alice', created_at: '2026-09-12' })
    await rejected
    expect(useAuthStore.getState().isAuthenticated).toBe(false)
  })

  it('waits for the old cookie logout before sending the next login', async () => {
    let finish!: () => void
    authApiMock.logoutSession.mockImplementationOnce(() => new Promise<void>((resolve) => { finish = resolve }))
    useAuthStore.getState().logout()
    await vi.waitFor(() => expect(finish).toBeDefined())
    authApiMock.getMe.mockResolvedValue({ id: 2, username: 'bob', created_at: '2026-09-12' })
    const login = useAuthStore.getState().login('bob', 'secret')
    await Promise.resolve()
    expect(authApiMock.login).not.toHaveBeenCalled()
    finish(); await login
    expect(useAuthStore.getState().user?.id).toBe(2)
  })

  it('resets shell dialogs, chrome, chat selections, and React Query cache synchronously on logout', () => {
    useShell.setState({
      settingsOpen: true,
      settingsSection: 'ai',
      settingsArg: 'provider-1',
      settingsFocus: { providerName: 'openai', nonce: 1 },
      commandOpen: true,
      onboardingOpen: true,
      conflictsOpen: true,
      asideOpen: true,
      mobileNavOpen: true,
    })
    useChrome.setState({ title: '旧账号页面', bare: true }, true)
    queryClient.setQueryData(['memory', 'list'], [{ id: 1 }])
    localStorage.setItem('chat_activeProjectId', '12')
    localStorage.setItem('chat_activeConversationId', '34')

    useAuthStore.getState().logout()

    expect(useShell.getState()).toMatchObject({
      settingsOpen: false,
      settingsSection: 'appearance',
      settingsArg: null,
      settingsFocus: null,
      commandOpen: false,
      onboardingOpen: false,
      conflictsOpen: false,
      asideOpen: false,
      mobileNavOpen: false,
    })
    expect(useChrome.getState()).toEqual({})
    expect(queryClient.getQueryData(['memory', 'list'])).toBeUndefined()
    expect(localStorage.getItem('chat_activeProjectId')).toBeNull()
    expect(localStorage.getItem('chat_activeConversationId')).toBeNull()
  })

  it('persists only minimal non-sensitive account snapshot on login and clears it on logout/invalidation', async () => {
    authApiMock.login.mockResolvedValue('secret-token')
    authApiMock.getMe.mockResolvedValue({
      id: 7,
      username: 'dora',
      email: 'dora@example.com',
      is_active: true,
      created_at: '2026-08-01T00:00:00Z',
      locale: 'zh-CN',
      is_admin: false,
      pending_email: 'pending@example.com',
      access_token: 'must-not-be-saved',
      password: 'must-not-be-saved',
    })

    await useAuthStore.getState().login('dora', 'secret')

    const raw = localStorage.getItem(OFFLINE_SESSION_SNAPSHOT_KEY)
    expect(raw).not.toBeNull()
    const parsed = JSON.parse(raw!)
    expect(parsed).toEqual({
      id: 7,
      username: 'dora',
      email: 'dora@example.com',
      is_active: true,
      created_at: '2026-08-01T00:00:00Z',
      locale: 'zh-CN',
      is_admin: false,
    })
    expect(raw).not.toContain('secret-token')
    expect(raw).not.toContain('must-not-be-saved')
    expect(raw).not.toContain('pending@example.com')

    useAuthStore.getState().logout()
    expect(localStorage.getItem(OFFLINE_SESSION_SNAPSHOT_KEY)).toBeNull()

    // Re-seed and confirm SESSION_INVALIDATED_EVENT also purges snapshot immediately
    localStorage.setItem(OFFLINE_SESSION_SNAPSHOT_KEY, raw!)
    window.dispatchEvent(new Event(SESSION_INVALIDATED_EVENT))
    expect(localStorage.getItem(OFFLINE_SESSION_SNAPSHOT_KEY)).toBeNull()
    expect(useAuthStore.getState().offlineSession).toBe(false)
  })

  it('enters offlineSession and opens scoped IndexedDB on network or 5xx error with cached snapshot', async () => {
    const cachedUser = {
      id: 11,
      username: 'offline-learner',
      email: 'offline@example.com',
      is_active: true,
      created_at: '2026-06-01T00:00:00Z',
      locale: 'zh-CN',
    }
    localStorage.setItem(OFFLINE_SESSION_SNAPSHOT_KEY, JSON.stringify(cachedUser))
    authApiMock.getMe.mockRejectedValueOnce(Object.assign(new Error('暂时连不上服务器'), { code: 'NETWORK_ERROR' }))

    await expect(useAuthStore.getState().checkAuth()).resolves.toBe(true)

    expect(useAuthStore.getState()).toMatchObject({
      isAuthenticated: true,
      isLoading: false,
      offlineSession: true,
      user: cachedUser,
    })
    expect(db.name).toBe(studyDatabaseName(cachedUser))
    expect(db.isOpen()).toBe(true)

    // Also supports 503 service unavailable during cold start
    useAuthStore.setState({ user: null, isAuthenticated: false, isLoading: true, offlineSession: false })
    authApiMock.getMe.mockRejectedValueOnce(Object.assign(new Error('Service Unavailable'), { status: 503 }))
    await expect(useAuthStore.getState().checkAuth()).resolves.toBe(true)
    expect(useAuthStore.getState().offlineSession).toBe(true)
  })

  it('never falls back to offline snapshot on explicit 401/403 (getMe returns null) and purges snapshot', async () => {
    localStorage.setItem(OFFLINE_SESSION_SNAPSHOT_KEY, JSON.stringify({
      id: 12,
      username: 'expired-user',
      email: 'expired@example.com',
      is_active: true,
      created_at: '2026-06-01T00:00:00Z',
    }))
    authApiMock.getMe.mockResolvedValueOnce(null)
    desktopAuthMock.getSavedLogin.mockResolvedValueOnce(null)

    await expect(useAuthStore.getState().checkAuth()).resolves.toBe(false)

    expect(useAuthStore.getState()).toMatchObject({
      user: null,
      isAuthenticated: false,
      isLoading: false,
      offlineSession: false,
    })
    expect(localStorage.getItem(OFFLINE_SESSION_SNAPSHOT_KEY)).toBeNull()
    expect(db.name).toBe('StudyAssistantDB:locked')
  })

  it('does not fall back to offline snapshot when checkAuth fails without a snapshot or on active logout abort', async () => {
    authApiMock.getMe.mockRejectedValueOnce(new TypeError('Failed to fetch'))
    await expect(useAuthStore.getState().checkAuth()).resolves.toBe(false)
    expect(useAuthStore.getState().isAuthenticated).toBe(false)

    // Active logout during pending getMe must never enter offline mode even with a cached snapshot
    localStorage.setItem(OFFLINE_SESSION_SNAPSHOT_KEY, JSON.stringify({
      id: 13,
      username: 'switching-user',
      email: 'switch@example.com',
      is_active: true,
      created_at: '2026-06-01T00:00:00Z',
    }))
    let rejectPending!: (err: unknown) => void
    authApiMock.getMe.mockImplementationOnce(() => new Promise((_, reject) => { rejectPending = reject }))
    const pending = useAuthStore.getState().checkAuth()
    await vi.waitFor(() => expect(rejectPending).toBeDefined())
    useAuthStore.getState().logout()
    rejectPending(new DOMException('登录会话已变化，请重试', 'AbortError'))
    await expect(pending).resolves.toBe(false)
    expect(useAuthStore.getState().isAuthenticated).toBe(false)
    expect(useAuthStore.getState().offlineSession).toBe(false)
  })

  it('silently revalidates on online event and kicks out on 401 or mismatched user identity', async () => {
    const cachedUser = {
      id: 21,
      username: 'alice',
      email: 'alice@example.com',
      is_active: true,
      created_at: '2026-07-01T00:00:00Z',
    }
    localStorage.setItem(OFFLINE_SESSION_SNAPSHOT_KEY, JSON.stringify(cachedUser))
    authApiMock.getMe.mockRejectedValueOnce(new TypeError('Failed to fetch'))
    await expect(useAuthStore.getState().checkAuth()).resolves.toBe(true)
    expect(useAuthStore.getState().offlineSession).toBe(true)

    // 1. Online event triggers silent revalidation -> 200 matching user promotes to online
    authApiMock.getMe.mockResolvedValueOnce({ ...cachedUser, email: 'alice-new@example.com' })
    window.dispatchEvent(new Event('online'))
    await vi.waitFor(() => expect(useAuthStore.getState().offlineSession).toBe(false))
    expect(useAuthStore.getState().isAuthenticated).toBe(true)
    expect(useAuthStore.getState().user?.email).toBe('alice-new@example.com')

    // 2. Re-enter offline session, then online revalidation receives 401 (null) -> immediate suspend
    useAuthStore.setState({ user: null, isAuthenticated: false, isLoading: true, offlineSession: false })
    authApiMock.getMe.mockRejectedValueOnce(Object.assign(new Error('Bad Gateway'), { status: 502 }))
    await expect(useAuthStore.getState().checkAuth()).resolves.toBe(true)
    expect(useAuthStore.getState().offlineSession).toBe(true)

    authApiMock.getMe.mockResolvedValueOnce(null)
    window.dispatchEvent(new Event('online'))
    await vi.waitFor(() => expect(useAuthStore.getState().isAuthenticated).toBe(false))
    expect(useAuthStore.getState().offlineSession).toBe(false)
    expect(localStorage.getItem(OFFLINE_SESSION_SNAPSHOT_KEY)).toBeNull()
    expect(db.name).toBe('StudyAssistantDB:locked')

    // 3. Re-enter offline session, then online revalidation sees another user ID -> immediate suspend
    localStorage.setItem(OFFLINE_SESSION_SNAPSHOT_KEY, JSON.stringify(cachedUser))
    useAuthStore.setState({ user: null, isAuthenticated: false, isLoading: true, offlineSession: false })
    authApiMock.getMe.mockRejectedValueOnce(Object.assign(new Error('Gateway Timeout'), { status: 504 }))
    await expect(useAuthStore.getState().checkAuth()).resolves.toBe(true)

    authApiMock.getMe.mockResolvedValueOnce({ ...cachedUser, id: 999, username: 'mallory' })
    await expect(useAuthStore.getState().revalidateOfflineSession()).resolves.toBe(false)
    expect(useAuthStore.getState().isAuthenticated).toBe(false)
    expect(useAuthStore.getState().user).toBeNull()
    expect(localStorage.getItem(OFFLINE_SESSION_SNAPSHOT_KEY)).toBeNull()
    expect(db.name).toBe('StudyAssistantDB:locked')
  })
})
