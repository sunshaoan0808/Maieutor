import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { AuthGate } from './AuthGate'
import { OFFLINE_SESSION_SNAPSHOT_KEY, readValidOfflineUserSnapshot, useAuthStore } from '../stores/authStore'
import type { UserInfo } from '../services/authApi'

const USER: UserInfo = {
  id: 31,
  username: 'cached_learner',
  email: 'cached@example.com',
  is_active: true,
  created_at: '2026-08-01T00:00:00Z',
  locale: 'zh-CN',
  is_admin: false,
}

const originalCheckAuth = useAuthStore.getState().checkAuth
let host: HTMLDivElement
let root: Root

async function mountGate() {
  await act(async () => {
    root.render(
      <MemoryRouter initialEntries={['/today']}>
        <Routes>
          <Route path="/login" element={<div data-testid="login-page">登录页</div>} />
          <Route
            element={(
              <AuthGate>
                <div data-testid="app-content">应用内容</div>
              </AuthGate>
            )}
          >
            <Route path="/today" element={<div data-testid="today-child">今日</div>} />
          </Route>
        </Routes>
      </MemoryRouter>,
    )
  })
}

describe('AuthGate startup snapshot', () => {
  beforeEach(() => {
    Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
    localStorage.clear()
    delete window.mnemoxDesktop
    useAuthStore.setState({
      user: null,
      isAuthenticated: false,
      isLoading: true,
      offlineSession: false,
    })
    host = document.createElement('div')
    document.body.append(host)
    root = createRoot(host)
  })

  afterEach(async () => {
    await act(async () => root.unmount())
    host.remove()
    useAuthStore.setState({
      checkAuth: originalCheckAuth,
      user: null,
      isAuthenticated: false,
      isLoading: true,
      offlineSession: false,
    })
  })

  it('renders children immediately from a valid snapshot while checkAuth runs in the background', async () => {
    localStorage.setItem(OFFLINE_SESSION_SNAPSHOT_KEY, JSON.stringify(USER))
    expect(readValidOfflineUserSnapshot()).toEqual(USER)
    const checkAuth = vi.fn(() => new Promise<boolean>(() => {}))
    useAuthStore.setState({ checkAuth })

    await mountGate()

    expect(host.querySelector('[data-testid="app-content"]')).not.toBeNull()
    expect(host.querySelector('[role="status"][aria-label="正在恢复登录状态"]')).toBeNull()
    expect(checkAuth).toHaveBeenCalledOnce()

    await act(async () => {
      useAuthStore.setState({ isLoading: false, isAuthenticated: false, user: null })
    })
    expect(host.querySelector('[data-testid="login-page"]')).not.toBeNull()
    expect(host.querySelector('[data-testid="app-content"]')).toBeNull()
  })

  it('keeps the restore screen when no valid snapshot exists', async () => {
    const checkAuth = vi.fn(() => new Promise<boolean>(() => {}))
    useAuthStore.setState({ checkAuth })

    await mountGate()

    expect(host.querySelector('[role="status"][aria-label="正在恢复登录状态"]')).not.toBeNull()
    expect(host.querySelector('[data-testid="app-content"]')).toBeNull()
    expect(checkAuth).toHaveBeenCalledOnce()
  })

  it('does not mutate storage when reading an invalid snapshot', () => {
    localStorage.setItem(OFFLINE_SESSION_SNAPSHOT_KEY, JSON.stringify({ ...USER, id: 0 }))
    expect(readValidOfflineUserSnapshot()).toBeNull()
    expect(localStorage.getItem(OFFLINE_SESSION_SNAPSHOT_KEY)).not.toBeNull()
  })
})
