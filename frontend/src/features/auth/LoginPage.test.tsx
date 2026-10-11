import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { TooltipProvider } from '../../ui'
import { useAuthStore } from '../../stores/authStore'
import type { UserInfo } from '../../services/authApi'
import { LoginPage } from './LoginPage'
import { useLocaleStore } from '../../i18n'

let root: Root
let host: HTMLDivElement

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} })
  useAuthStore.setState({ user: { id: 1 } as UserInfo, isAuthenticated: true, isLoading: false })
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
})

afterEach(() => {
  act(() => root.unmount())
  host.remove()
  vi.unstubAllGlobals()
  useAuthStore.setState({ user: null, isAuthenticated: false })
})

async function landAfterLogin(entry: string | { pathname: string; search?: string; state?: unknown }) {
  await act(async () => root.render(
    <TooltipProvider>
      <MemoryRouter initialEntries={[entry]}>
        <Routes>
          <Route path="/login" element={<LoginPage />} />
          <Route path="/oauth/consent" element={<p>consent page</p>} />
          <Route path="/today" element={<p>today page</p>} />
        </Routes>
      </MemoryRouter>
    </TooltipProvider>,
  ))
  return host.textContent
}

it('shows the new Maieutor brand and learning slogan on login in both languages', async () => {
  useAuthStore.setState({ user: null, isAuthenticated: false, isLoading: false })
  useLocaleStore.getState().setLocale('zh-CN')
  try {
    await act(async () => root.render(
      <TooltipProvider>
        <MemoryRouter initialEntries={['/login']}>
          <Routes><Route path="/login" element={<LoginPage />} /></Routes>
        </MemoryRouter>
      </TooltipProvider>,
    ))
    expect(host.textContent).toContain('启问')
    expect(host.textContent).toContain('不替你学')
    expect(host.textContent).not.toContain('Mnemox')
    await act(async () => useLocaleStore.getState().setLocale('en-US'))
    expect(host.textContent).toContain('Maieutor')
    expect(host.textContent).toContain('Learn how to learn')
  } finally {
    useLocaleStore.getState().setLocale('zh-CN')
  }
})

it('returns to the page in ?next= after a full-page redirect to login', async () => {
  expect(await landAfterLogin(`/login?next=${encodeURIComponent('/oauth/consent?request=abc')}`)).toBe('consent page')
})

it('still prefers the in-app return path', async () => {
  expect(await landAfterLogin({ pathname: '/login', search: '?next=%2Ftoday', state: { from: '/oauth/consent?request=abc' } }))
    .toBe('consent page')
})

it('never leaves the site for a crafted ?next=', async () => {
  for (const next of ['//evil.test/x', '/\\evil.test', 'https://evil.test', 'javascript:alert(1)']) {
    expect(await landAfterLogin(`/login?next=${encodeURIComponent(next)}`)).toBe('today page')
  }
})
