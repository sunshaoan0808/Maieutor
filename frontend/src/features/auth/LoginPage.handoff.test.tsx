import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import { afterEach, expect, it, vi } from 'vitest'
import { LoginPage } from './LoginPage'
import { useAuthStore } from '../../stores/authStore'
import { requestDesktopCode } from '../../services/desktopLoginApi'

vi.mock('../../app/useSourceCodeUrl', () => ({
  useSourceCodeUrl: () => null,
  usePublicConfig: () => ({ isSuccess: true, data: { registration_mode: 'open' } }),
}))
vi.mock('../../services/desktopAuth', () => ({
  isDesktopAuthAvailable: () => false,
  getSavedLogin: vi.fn().mockResolvedValue(null),
  clearSavedLogin: vi.fn(),
  saveLogin: vi.fn(),
}))
vi.mock('../../services/desktopLoginApi', () => ({ requestDesktopCode: vi.fn() }))

let seen = ''

function Spy() {
  const loc = useLocation()
  seen = `${loc.pathname}${loc.search}`
  return null
}

afterEach(() => {
  vi.unstubAllGlobals()
  document.body.innerHTML = ''
})

it('android shell logs in inside the webview instead of bouncing to /auth/desktop', async () => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} })
  // 瘦壳特征：有 MaieutorNative 桥，但没有 Electron 桌面桥。
  vi.stubGlobal('MaieutorNative', { postMessage: () => {} })

  const login = vi.fn().mockResolvedValue(undefined)
  useAuthStore.setState({ login: login as never, user: null, isAuthenticated: false, isLoading: false })

  const host = document.createElement('div')
  document.body.append(host)
  const root = createRoot(host)

  await act(async () => {
    root.render(
      <MemoryRouter initialEntries={['/login']}>
        <Spy />
        <Routes>
          <Route path="/login" element={<LoginPage />} />
          <Route path="*" element={<div>dest</div>} />
        </Routes>
      </MemoryRouter>,
    )
  })

  const setValue = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!
  await act(async () => {
    const username = host.querySelector<HTMLInputElement>('input[name="username"]')!
    const password = host.querySelector<HTMLInputElement>('input[name="password"]')!
    setValue.call(username, 'learner')
    username.dispatchEvent(new Event('input', { bubbles: true }))
    setValue.call(password, 'secret-pass')
    password.dispatchEvent(new Event('input', { bubbles: true }))
  })
  await act(async () => {
    host.querySelector('form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }))
  })
  await act(async () => { await Promise.resolve() })

  expect(login).toHaveBeenCalled()
  expect(requestDesktopCode).not.toHaveBeenCalled()
  expect(seen.startsWith('/auth/desktop')).toBe(false)
  expect(host.textContent).not.toContain('完成登录')
})
