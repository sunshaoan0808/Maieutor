import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { TooltipProvider } from '../../ui'
import { useAuthStore } from '../../stores/authStore'
import type { UserInfo } from '../../services/authApi'
import { LoginPage } from './LoginPage'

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
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
    <TooltipProvider>
      <MemoryRouter initialEntries={[entry]}>
        <Routes>
          <Route path="/login" element={<LoginPage />} />
          <Route path="/oauth/consent" element={<p>consent page</p>} />
          <Route path="/today" element={<p>today page</p>} />
        </Routes>
      </MemoryRouter>
    </TooltipProvider>
    </QueryClientProvider>,
  ))
  return host.textContent
}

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
