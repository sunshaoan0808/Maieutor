import { create, type StoreApi, type UseBoundStore } from 'zustand'
import { getMe, isAuthUnreachableError, login as apiLogin, register, logoutSession, updateUserLocale, type UserInfo } from '../services/authApi'
import { getLocale, type Locale } from '../i18n'
import { clearToken } from '../services/apiClient'
import { clearSavedLogin, getSavedLogin, saveLoginIfAvailable } from '../services/desktopAuth'
import { closeStudyDatabaseLazy, openStudyDatabaseLazy } from '../db/studyDbLoader'
import { requestSyncAll, requestSyncStop } from '../sync/syncBridge'
import { announceSessionChange, SESSION_INVALIDATED_EVENT, setApiSessionUser } from '../services/sessionScope'
import { clearChatSessionSelections } from '../services/chatSession'
import { switchPomodoroAccount } from './pomodoroStore'
import { syncBrowserTimeZone } from '../services/browserTimeZone'
import { queryClient } from '../app/queryClient'
import { resetShellSession } from '../app/shell/shellStore'

export const OFFLINE_SESSION_SNAPSHOT_KEY = 'mnemox.offline-session-user'

interface LoginOptions {
  signup?: { email: string; invite: string; onCreated: () => void }
  rememberPassword?: boolean
  autoLogin?: boolean
}

interface LogoutOptions {
  clearSavedPassword?: boolean
  allDevices?: boolean
}

interface AuthState {
  user: UserInfo | null
  isAuthenticated: boolean
  isLoading: boolean
  offlineSession: boolean
  login: (username: string, password: string, options?: LoginOptions) => Promise<void>
  logout: (options?: LogoutOptions) => void
  checkAuth: () => Promise<boolean>
  revalidateOfflineSession: () => Promise<boolean>
}

function isValidLocale(value: unknown): value is Locale {
  return value === 'zh-CN' || value === 'en-US'
}

function saveOfflineUserSnapshot(user: UserInfo): void {
  if (!Number.isSafeInteger(user.id) || user.id <= 0 || typeof user.created_at !== 'string' || !user.created_at) {
    return
  }
  if (user.is_active === false || typeof user.username !== 'string' || !user.username) {
    return
  }
  // Persist only minimal non-sensitive identity metadata; never store tokens or passwords.
  const snapshot: Pick<UserInfo, 'id' | 'username' | 'email' | 'is_active' | 'created_at' | 'locale' | 'is_admin'> = {
    id: user.id,
    username: user.username,
    email: typeof user.email === 'string' ? user.email : '',
    is_active: true,
    created_at: user.created_at,
    ...(isValidLocale(user.locale) ? { locale: user.locale } : {}),
    ...(typeof user.is_admin === 'boolean' ? { is_admin: user.is_admin } : {}),
  }
  try {
    localStorage.setItem(OFFLINE_SESSION_SNAPSHOT_KEY, JSON.stringify(snapshot))
  } catch {
    /* storage may be unavailable */
  }
}

export function clearOfflineUserSnapshot(): void {
  try {
    localStorage.removeItem(OFFLINE_SESSION_SNAPSHOT_KEY)
  } catch {
    /* storage may be unavailable */
  }
}

function parseOfflineUserSnapshot(raw: string): UserInfo | null {
  let parsed: Record<string, unknown> | null
  try {
    parsed = JSON.parse(raw) as Record<string, unknown> | null
  } catch {
    return null
  }
  if (!parsed || typeof parsed !== 'object') return null
  const { id, username, email, created_at, is_active, locale, is_admin } = parsed
  if (
    typeof id !== 'number'
    || !Number.isSafeInteger(id)
    || id <= 0
    || typeof username !== 'string'
    || !username
    || typeof email !== 'string'
    || typeof created_at !== 'string'
    || !created_at
    || is_active === false
  ) {
    return null
  }
  return {
    id,
    username,
    email,
    is_active: true,
    created_at,
    ...(isValidLocale(locale) ? { locale } : {}),
    ...(typeof is_admin === 'boolean' ? { is_admin } : {}),
  }
}

/** Read-only, validated snapshot lookup for startup gates; never mutates storage. */
export function readValidOfflineUserSnapshot(): UserInfo | null {
  let raw: string | null = null
  try {
    raw = localStorage.getItem(OFFLINE_SESSION_SNAPSHOT_KEY)
  } catch {
    return null
  }
  if (!raw) return null
  return parseOfflineUserSnapshot(raw)
}

function readOfflineUserSnapshot(): UserInfo | null {
  let raw: string | null = null
  try {
    raw = localStorage.getItem(OFFLINE_SESSION_SNAPSHOT_KEY)
  } catch {
    return null
  }
  if (!raw) return null
  const snapshot = parseOfflineUserSnapshot(raw)
  if (!snapshot) clearOfflineUserSnapshot()
  return snapshot
}

let generation = 0
let authCheck: Promise<boolean> | null = null
let offlineRevalidation: Promise<boolean> | null = null
function checkAuthOnce(action: () => Promise<boolean>): Promise<boolean> {
  if (authCheck) return authCheck
  const result = action().finally(() => { if (authCheck === result) authCheck = null })
  authCheck = result
  return result
}
function revalidateOfflineOnce(action: () => Promise<boolean>): Promise<boolean> {
  if (offlineRevalidation) return offlineRevalidation
  const result = action().finally(() => { if (offlineRevalidation === result) offlineRevalidation = null })
  offlineRevalidation = result
  return result
}
// Serialize cookie-changing requests: an old logout response must not erase a new login.
let cookieMutation: Promise<unknown> = Promise.resolve()
function mutateCookie<T>(action: () => Promise<T>): Promise<T> {
  const result = cookieMutation.then(action)
  cookieMutation = result.catch(() => undefined)
  return result
}

function syncSavedUserLocale(user: UserInfo): void {
  const preferred = getLocale()
  if (user.locale === preferred) return
  // A browser's explicit language choice wins; old deployments may lack this endpoint.
  void updateUserLocale(preferred).catch(() => {})
}

function suspendAccount(): number {
  ++generation
  authCheck = null
  offlineRevalidation = null
  clearOfflineUserSnapshot()
  setApiSessionUser(null)
  clearChatSessionSelections()
  resetShellSession()
  queryClient.removeQueries({ predicate: query => !(query.queryKey[0] === 'system' && query.queryKey[1] === 'public-config') })
  queryClient.getMutationCache().clear()
  void switchPomodoroAccount(null)
  requestSyncStop()
  closeStudyDatabaseLazy()
  return generation
}

function assertGeneration(expected: number): void {
  if (generation !== expected) throw new DOMException('登录操作已取消', 'AbortError')
}

export const useAuthStore: UseBoundStore<StoreApi<AuthState>> = create<AuthState>((set) => ({
  user: null,
  isAuthenticated: false,
  isLoading: true,
  offlineSession: false,

  login: async (username: string, password: string, options: LoginOptions = {}) => {
    const current = suspendAccount()
    announceSessionChange()
    set({ user: null, isAuthenticated: false, isLoading: true, offlineSession: false })
    try {
      const created = await mutateCookie(async () => {
        assertGeneration(current)
        if (options.signup) {
          const result = await register(username, options.signup.email, password, options.signup.invite)
          assertGeneration(current)
          options.signup.onCreated()
          void queryClient.invalidateQueries({ queryKey: ['system', 'public-config'] })
          return result
        }
        await apiLogin(username, password)
      })
      assertGeneration(current)
      const user = await getMe()
      assertGeneration(current)
      if (!user || (created && created.id !== user.id)) throw new Error('登录成功但获取用户信息失败，请重试')
      if (options.rememberPassword) {
        await saveLoginIfAvailable({ username, password, autoLogin: options.autoLogin === true })
      } else if (options.rememberPassword === false) {
        await clearSavedLogin()
      }
      assertGeneration(current)
      await openStudyDatabaseLazy(user)
      assertGeneration(current)
      setApiSessionUser(user.id)
      await switchPomodoroAccount(user.id, user.created_at)
      assertGeneration(current)
      saveOfflineUserSnapshot(user)
      set({ user, isAuthenticated: true, isLoading: false, offlineSession: false })
      void syncBrowserTimeZone(user.id)
      syncSavedUserLocale(user)
    } catch (e) {
      if (generation === current) {
        suspendAccount()
        set({ user: null, isAuthenticated: false, isLoading: false, offlineSession: false })
      }
      throw e
    }
  },

  logout: (options: LogoutOptions = {}) => {
    // Capture the old identity before suspending, to reject cross-tab cookie skew.
    const previousUserId = useAuthStore.getState().user?.id
    const revoke = () => logoutSession(previousUserId, options.allDevices === true)
    const current = suspendAccount()
    announceSessionChange()
    clearToken()
    void mutateCookie(revoke)
    if (options.clearSavedPassword) void clearSavedLogin()
    if (generation === current) set({ user: null, isAuthenticated: false, isLoading: false, offlineSession: false })
  },

  checkAuth: () => checkAuthOnce(async () => {
    const state = useAuthStore.getState()
    if (state.isAuthenticated && state.user) {
      set({ isLoading: false })
      return true
    }
    const current = generation
    set({ isLoading: true })
    try {
      await cookieMutation
      assertGeneration(current)
      const user = await getMe()
      assertGeneration(current)
      if (user) {
        await openStudyDatabaseLazy(user)
        assertGeneration(current)
        setApiSessionUser(user.id)
        await switchPomodoroAccount(user.id, user.created_at)
        assertGeneration(current)
        saveOfflineUserSnapshot(user)
        set({ user, isAuthenticated: true, isLoading: false, offlineSession: false })
        void syncBrowserTimeZone(user.id)
        syncSavedUserLocale(user)
        return true
      }
      // Explicit 401/403 from server: immediately purge offline snapshot, never fall back.
      clearOfflineUserSnapshot()
      const savedLogin = await getSavedLogin()
      assertGeneration(current)
      if (savedLogin?.autoLogin) {
        await useAuthStore.getState().login(savedLogin.username, savedLogin.password)
        return true
      }
      suspendAccount()
      set({ user: null, isAuthenticated: false, isLoading: false, offlineSession: false })
      return false
    } catch (error) {
      if (generation !== current) return false
      if ((error as { status?: number })?.status === 429) {
        // A busy server must not revoke the current browser session.
        set({ isLoading: false })
        return state.isAuthenticated
      }
      if (isAuthUnreachableError(error)) {
        const cachedUser = readOfflineUserSnapshot()
        if (cachedUser) {
          try {
            await openStudyDatabaseLazy(cachedUser)
            assertGeneration(current)
            setApiSessionUser(cachedUser.id)
            await switchPomodoroAccount(cachedUser.id, cachedUser.created_at)
            assertGeneration(current)
            set({ user: cachedUser, isAuthenticated: true, isLoading: false, offlineSession: true })
            return true
          } catch {
            if (generation !== current) return false
          }
        }
      }
      suspendAccount()
      set({ user: null, isAuthenticated: false, isLoading: false, offlineSession: false })
      return false
    }
  }),

  revalidateOfflineSession: () => revalidateOfflineOnce(async () => {
    const state = useAuthStore.getState()
    if (!state.isAuthenticated || !state.user || !state.offlineSession) {
      return state.isAuthenticated
    }
    const current = generation
    const expectedUser = state.user
    try {
      await cookieMutation
      assertGeneration(current)
      const fresh = await getMe()
      assertGeneration(current)
      if (!fresh || fresh.id !== expectedUser.id || fresh.created_at !== expectedUser.created_at) {
        // Server rejected the cookie (401/403) or cookie belongs to a different account.
        suspendAccount()
        set({ user: null, isAuthenticated: false, isLoading: false, offlineSession: false })
        return false
      }
      saveOfflineUserSnapshot(fresh)
      set({ user: fresh, isAuthenticated: true, isLoading: false, offlineSession: false })
      void syncBrowserTimeZone(fresh.id)
      syncSavedUserLocale(fresh)
      requestSyncAll()
      return true
    } catch (error) {
      if (generation !== current) return false
      if ((error as { status?: number })?.status === 429 || isAuthUnreachableError(error)) {
        // Backend is still unreachable or busy; stay in offline session.
        return true
      }
      return true
    }
  }),
}))

window.addEventListener(SESSION_INVALIDATED_EVENT, () => {
  suspendAccount()
  // Another tab owns the cookie now. Never call the server logout on its behalf.
  useAuthStore.setState({ user: null, isAuthenticated: false, isLoading: false, offlineSession: false })
})

window.addEventListener('online', () => {
  if (useAuthStore.getState().offlineSession) {
    void useAuthStore.getState().revalidateOfflineSession()
  }
})
