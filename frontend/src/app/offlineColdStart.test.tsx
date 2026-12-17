import 'fake-indexeddb/auto'
import { act, useEffect, useState } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { MemoryRouter, Route, Routes, useNavigate } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { TooltipProvider } from '@radix-ui/react-tooltip'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { AuthGate } from './AuthGate'
import { AppShell } from './shell/AppShell'
import { useShell } from './shell/shellStore'
import { OFFLINE_SESSION_SNAPSHOT_KEY, useAuthStore } from '../stores/authStore'
import { closeStudyDatabase, db, openStudyDatabase, studyDatabaseName } from '../db/studyDb'
import { getMe, isAuthUnreachableError, type UserInfo } from '../services/authApi'
import { purgeDeletedAccountLocalData } from '../services/accountDeletion'
import { setApiSessionUser } from '../services/sessionScope'

vi.mock('./shell/globalBehaviours', () => ({
  useCoachNudges: () => {},
  useOnboardingAutoShow: () => {},
  accountAgeDays: () => 10,
}))
vi.mock('./routePrefetch', () => ({ prefetchHighFrequencyRoutes: vi.fn() }))
vi.mock('./shell/Sidebar', () => ({ Sidebar: () => null }))
vi.mock('./shell/CommandPalette', () => ({ CommandPalette: () => null }))
vi.mock('../features/notifications/NotificationBell', () => ({ NotificationBell: () => null }))
vi.mock('../features/aiIssues/AIIssueIndicator', () => ({ AIIssueIndicator: () => null }))
vi.mock('../features/companion/CoachOrb', () => ({ CoachOrb: () => null }))
vi.mock('../features/today/DayCompletionFeedback', () => ({ DayCompletionFeedback: () => null }))
vi.mock('../services/desktopAuth', () => ({
  getSavedLogin: vi.fn().mockResolvedValue(null),
  saveLoginIfAvailable: vi.fn().mockResolvedValue(false),
  clearSavedLogin: vi.fn().mockResolvedValue(true),
}))

const USER_A: UserInfo = {
  id: 101,
  username: 'offline_alice',
  email: 'alice@example.com',
  is_active: true,
  created_at: '2026-08-15T00:00:00Z',
  locale: 'zh-CN',
  is_admin: false,
}

function OfflineNotesHarness() {
  const navigate = useNavigate()
  const userId = useAuthStore(st => st.user?.id)
  const [titles, setTitles] = useState<string[]>([])

  useEffect(() => {
    let active = true
    void db.notes.toArray().then(rows => {
      if (active) setTitles(rows.map(r => r.title))
    })
    return () => { active = false }
  }, [userId])

  return (
    <div data-testid="notes-page">
      <h1>离线笔记</h1>
      <ul>
        {titles.map(t => <li key={t}>{t}</li>)}
      </ul>
      <button type="button" onClick={() => navigate('/today')}>去今日</button>
      <button type="button" onClick={() => navigate('/graph')}>去图谱</button>
    </div>
  )
}

function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

let host: HTMLDivElement
let root: Root
let client: QueryClient

async function mountApp(initialPath: string) {
  await act(async () => {
    root.render(
      <MemoryRouter initialEntries={[initialPath]}>
        <QueryClientProvider client={client}>
          <TooltipProvider>
            <Routes>
              <Route path="/login" element={<div data-testid="login-page">登录页</div>} />
              <Route element={<AuthGate><AppShell /></AuthGate>}>
                <Route path="/notes" element={<OfflineNotesHarness />} />
                <Route path="/today" element={<div data-testid="today-page">今日页</div>} />
                <Route path="/graph" element={<div data-testid="graph-page">图谱页</div>} />
                <Route path="/materials" element={<div data-testid="materials-page">资料页</div>} />
              </Route>
            </Routes>
          </TooltipProvider>
        </QueryClientProvider>
      </MemoryRouter>,
    )
  })
}

describe('offline cold start and recovery revalidation', () => {
  beforeEach(() => {
    Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
    vi.stubGlobal('matchMedia', () => ({
      matches: false,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
    }))
    localStorage.clear()
    sessionStorage.clear()
    delete window.mnemoxDesktop
    setApiSessionUser(null)
    closeStudyDatabase()
    useAuthStore.setState({
      user: null,
      isAuthenticated: false,
      isLoading: true,
      offlineSession: false,
    })
    useShell.setState({
      sidebarCollapsed: true,
      coachChatOpen: true,
      mobileNavOpen: false,
      immersive: false,
      asideOpen: false,
      settingsOpen: false,
      onboardingOpen: false,
      conflictsOpen: false,
    })
    host = document.createElement('div')
    document.body.append(host)
    root = createRoot(host)
    client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  })

  afterEach(async () => {
    await act(async () => root.unmount())
    host.remove()
    client.clear()
    delete window.mnemoxDesktop
    closeStudyDatabase()
    setApiSessionUser(null)
    vi.unstubAllGlobals()
    vi.restoreAllMocks()
  })

  it('distinguishes 401/403 from network and 5xx errors in getMe', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => jsonResponse(401, { detail: '未认证' })))
    await expect(getMe()).resolves.toBeNull()

    vi.stubGlobal('fetch', vi.fn(async () => jsonResponse(403, { detail: '已禁用' })))
    await expect(getMe()).resolves.toBeNull()

    vi.stubGlobal('fetch', vi.fn(async () => { throw new TypeError('Failed to fetch') }))
    await expect(getMe()).rejects.toSatisfy((err: unknown) => isAuthUnreachableError(err))

    for (const status of [502, 503, 504]) {
      vi.stubGlobal('fetch', vi.fn(async () => jsonResponse(status, { detail: 'unavailable' })))
      await expect(getMe()).rejects.toSatisfy((err: unknown) => isAuthUnreachableError(err))
    }
  })

  it('opens /notes directly from scoped IndexedDB on offline cold start and skips BackendWaiting on Web routes', async () => {
    // Seed local IndexedDB for USER_A before simulating cold start
    await openStudyDatabase(USER_A)
    await db.notes.put({
      _localId: 'note-offline-1',
      _serverId: 1,
      _syncStatus: 'synced',
      _updatedAt: '2026-10-01T10:00:00Z',
      _lastSyncedAt: '2026-10-01T10:00:00Z',
      _conflictAt: null,
      _conflictServerData: null,
      title: '断网也能打开的离线笔记',
      content: '本地 IndexedDB 内容',
      note_type: null,
      material_id: null,
      chapter_id: null,
      tags: '[]',
      links: '[]',
      created_at: '2026-10-01T10:00:00Z',
    })
    closeStudyDatabase()
    localStorage.setItem(OFFLINE_SESSION_SNAPSHOT_KEY, JSON.stringify(USER_A))

    vi.stubGlobal('fetch', vi.fn(async () => {
      throw new TypeError('Failed to fetch')
    }))

    await mountApp('/notes')

    await vi.waitFor(() => {
      expect(host.querySelector('[data-testid="notes-page"]')).not.toBeNull()
      expect(host.textContent).toContain('断网也能打开的离线笔记')
    })
    expect(host.querySelector('[data-testid="login-page"]')).toBeNull()
    expect(host.textContent).toContain('离线模式')
    expect(useAuthStore.getState().offlineSession).toBe(true)
    expect(db.name).toBe(studyDatabaseName(USER_A))

    // Web skips the local-service gate for backend-dependent routes too
    const goToday = [...host.querySelectorAll('button')].find(b => b.textContent === '去今日')!
    await act(async () => { goToday.click() })
    expect(host.querySelector('[data-testid="today-page"]')).not.toBeNull()
    expect(host.textContent).not.toContain('正在连接本地学习服务…')
  })

  it('never uses offline fallback on 401 and immediately redirects to /login while clearing snapshot', async () => {
    localStorage.setItem(OFFLINE_SESSION_SNAPSHOT_KEY, JSON.stringify(USER_A))

    vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input)
      if (url === '/api/auth/me') return jsonResponse(401, { detail: '登录状态已失效' })
      return jsonResponse(200, { status: 'ok' })
    }))

    await mountApp('/notes')

    await vi.waitFor(() => {
      expect(host.querySelector('[data-testid="login-page"]')).not.toBeNull()
    })
    expect(host.querySelector('[data-testid="notes-page"]')).toBeNull()
    expect(useAuthStore.getState().isAuthenticated).toBe(false)
    expect(useAuthStore.getState().offlineSession).toBe(false)
    expect(localStorage.getItem(OFFLINE_SESSION_SNAPSHOT_KEY)).toBeNull()
    expect(db.name).toBe('StudyAssistantDB:locked')
  })

  it('silently revalidates when network/backend recovers and kicks out to /login on 401', async () => {
    localStorage.setItem(OFFLINE_SESSION_SNAPSHOT_KEY, JSON.stringify(USER_A))
    let backendRecovered = false

    vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input)
      if (!backendRecovered) {
        if (url === '/api/auth/me') return jsonResponse(503, { detail: 'backend starting' })
        if (url === '/health') return jsonResponse(503, { status: 'starting' })
      }
      if (url === '/health') return jsonResponse(200, { status: 'ok' })
      if (url === '/api/auth/me') return jsonResponse(401, { detail: '会话已过期' })
      return jsonResponse(404, {})
    }))

    await mountApp('/notes')

    await vi.waitFor(() => {
      expect(host.querySelector('[data-testid="notes-page"]')).not.toBeNull()
      expect(useAuthStore.getState().offlineSession).toBe(true)
    })

    // Network/backend recovers, but server reports 401 -> must kick out immediately
    backendRecovered = true
    await act(async () => {
      window.dispatchEvent(new Event('online'))
    })

    await vi.waitFor(() => {
      expect(host.querySelector('[data-testid="login-page"]')).not.toBeNull()
    })
    expect(useAuthStore.getState().isAuthenticated).toBe(false)
    expect(useAuthStore.getState().offlineSession).toBe(false)
    expect(localStorage.getItem(OFFLINE_SESSION_SNAPSHOT_KEY)).toBeNull()
    expect(db.name).toBe('StudyAssistantDB:locked')
  })

  it('desktop shell kicks out to /login when /health recovers and silent revalidation detects a different user account', async () => {
    window.mnemoxDesktop = {}
    localStorage.setItem(OFFLINE_SESSION_SNAPSHOT_KEY, JSON.stringify(USER_A))
    let healthCalls = 0

    vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input)
      if (url === '/health') {
        healthCalls += 1
        return healthCalls === 1 ? jsonResponse(503, {}) : jsonResponse(200, { status: 'ok' })
      }
      if (url === '/api/auth/me') {
        if (healthCalls < 2) return jsonResponse(503, { detail: 'unavailable' })
        // Cookie belongs to another user (multi-tenant isolation check)
        return jsonResponse(200, { ...USER_A, id: 202, username: 'other_user' })
      }
      return jsonResponse(200, {})
    }))

    await mountApp('/notes')

    await vi.waitFor(() => {
      expect(host.querySelector('[data-testid="notes-page"]')).not.toBeNull()
      expect(useAuthStore.getState().offlineSession).toBe(true)
    })

    // Trigger /health recovery without browser online event (e.g. local backend came up)
    await vi.waitFor(() => {
      expect(host.querySelector('[data-testid="login-page"]')).not.toBeNull()
    }, { timeout: 3000 })

    expect(useAuthStore.getState().isAuthenticated).toBe(false)
    expect(localStorage.getItem(OFFLINE_SESSION_SNAPSHOT_KEY)).toBeNull()
    expect(db.name).toBe('StudyAssistantDB:locked')
  })

  it('seamlessly transitions out of offlineSession when backend recovers for the same user', async () => {
    localStorage.setItem(OFFLINE_SESSION_SNAPSHOT_KEY, JSON.stringify(USER_A))
    let recovered = false

    vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input)
      if (!recovered) throw new TypeError('Failed to fetch')
      if (url === '/health') return jsonResponse(200, { status: 'ok' })
      if (url === '/api/auth/me') return jsonResponse(200, { ...USER_A, email: 'fresh@example.com' })
      return jsonResponse(200, {})
    }))

    await mountApp('/notes')

    await vi.waitFor(() => {
      expect(host.querySelector('[data-testid="notes-page"]')).not.toBeNull()
      expect(useAuthStore.getState().offlineSession).toBe(true)
    })

    recovered = true
    await act(async () => {
      window.dispatchEvent(new Event('online'))
    })

    await vi.waitFor(() => {
      expect(useAuthStore.getState().offlineSession).toBe(false)
    })
    expect(host.querySelector('[data-testid="notes-page"]')).not.toBeNull()
    expect(useAuthStore.getState().user?.email).toBe('fresh@example.com')
  })

  it('clears the offline session snapshot during purgeDeletedAccountLocalData', async () => {
    localStorage.setItem(OFFLINE_SESSION_SNAPSHOT_KEY, JSON.stringify(USER_A))
    await purgeDeletedAccountLocalData(USER_A)
    expect(localStorage.getItem(OFFLINE_SESSION_SNAPSHOT_KEY)).toBeNull()
  })
})
