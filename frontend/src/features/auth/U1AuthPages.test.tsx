import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { TooltipProvider } from '../../ui'
import { useAuthStore } from '../../stores/authStore'
import { getPublicSystemConfig } from '../../services/systemApi'
import { checkPasswordReset } from '../../services/authApi'
import { LoginPage } from './LoginPage'
import { ResetPasswordPage } from './ResetPasswordPage'
import { RegisterRedirect } from '../../App'

vi.mock('../../services/systemApi', () => ({ getPublicSystemConfig: vi.fn() }))
vi.mock('../../services/authApi', async importOriginal => {
  const actual = await importOriginal<typeof import('../../services/authApi')>()
  return { ...actual, checkPasswordReset: vi.fn() }
})

let root: Root
let host: HTMLDivElement

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} })
  vi.mocked(getPublicSystemConfig).mockResolvedValue({
    app_name: '启问', source_code_url: '', license: 'MIT', registration_mode: 'open', first_user: false,
  })
  vi.mocked(checkPasswordReset).mockResolvedValue({ valid: true, username: 'learner' })
  useAuthStore.setState({ user: null, isAuthenticated: false, isLoading: false })
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
})

afterEach(() => {
  act(() => root.unmount())
  host.remove()
  useAuthStore.setState({ user: null, isAuthenticated: false })
  vi.unstubAllGlobals()
  vi.clearAllMocks()
  window.history.replaceState(null, '', '/')
})

function wrap(element: React.ReactNode, entry = '/login') {
  return (
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <TooltipProvider>
        <MemoryRouter initialEntries={[entry]}>{element}</MemoryRouter>
      </TooltipProvider>
    </QueryClientProvider>
  )
}

async function render(element: React.ReactNode, entry = '/login') {
  await act(async () => root.render(wrap(element, entry)))
  for (let i = 0; i < 4; i++) {
    await act(async () => { await new Promise(resolve => setTimeout(resolve, 15)) })
  }
}

it('hides registration when closed and displays the self-hosted reset fallback', async () => {
  vi.mocked(getPublicSystemConfig).mockResolvedValue({
    app_name: '启问', source_code_url: '', license: 'MIT', registration_mode: 'closed', first_user: false,
  })
  await render(<LoginPage />)
  expect(host.textContent).toContain('这个站点暂未开放注册')
  expect([...host.querySelectorAll('button')].some(b => b.textContent === '注册')).toBe(false)
  const forgot = [...host.querySelectorAll('button')].find(x => x.textContent?.includes('忘记密码？'))
  expect(forgot).toBeTruthy()
  await act(async () => forgot!.click())
  expect(host.textContent).toContain('python -m app.cli.accounts reset-link')
})

it('distinguishes a failed configuration fetch from closed signup and retries into registration', async () => {
  vi.mocked(getPublicSystemConfig).mockRejectedValueOnce(new Error('503'))
  await render(<LoginPage />, '/login?mode=register')
  expect(host.textContent).not.toContain('暂未开放注册')
  const retry = [...host.querySelectorAll('button')].find(b => b.textContent === '重试')!
  await act(async () => { retry.click(); await new Promise(resolve => setTimeout(resolve, 30)) })
  expect(host.querySelector('#register-email')).not.toBeNull()
})

it('shows first admin onboarding even in closed mode', async () => {
  vi.mocked(getPublicSystemConfig).mockResolvedValue({
    app_name: '启问', source_code_url: '', license: 'MIT', registration_mode: 'closed', first_user: true,
  })
  await render(<LoginPage />)
  const register = [...host.querySelectorAll('button')].find(x => x.textContent === '注册')
  expect(register).toBeTruthy()
  await act(async () => register!.click())
  expect(host.textContent).toContain('它会成为管理员')
})

it('fills invitation mode and displays the required invite field', async () => {
  vi.mocked(getPublicSystemConfig).mockResolvedValue({
    app_name: '启问', source_code_url: '', license: 'MIT', registration_mode: 'invite', first_user: false,
  })
  await render(<LoginPage />, '/login?invite=ABCD-EFGH-JKMN')
  expect(host.querySelector('input[name="invite"]')).not.toBeNull()
  expect((host.querySelector('input[name="invite"]') as HTMLInputElement).value).toBe('ABCD-EFGH-JKMN')
})

it('removes reset token from browser history without losing the request token', async () => {
  window.history.replaceState(null, '', '/reset-password?token=very-long-and-secret-reset-code')
  await render(<ResetPasswordPage />, '/reset-password')
  expect(window.location.href).not.toContain('very-long-and-secret-reset-code')
  expect(vi.mocked(checkPasswordReset)).toHaveBeenCalledWith('very-long-and-secret-reset-code')
  expect(host.textContent).toContain('设置新密码')
})

it('redirects /register directly to /login?mode=register and preserves invite query params', async () => {
  let finalLocation = ''
  function LocationEcho() {
    const loc = useLocation()
    finalLocation = `${loc.pathname}${loc.search}${loc.hash}`
    return <LoginPage />
  }
  await render(
    <Routes>
      <Route path="/register" element={<RegisterRedirect />} />
      <Route path="/login" element={<LocationEcho />} />
    </Routes>,
    '/register?invite=PROMO-2026#signup',
  )
  expect(finalLocation).toBe('/login?invite=PROMO-2026&mode=register#signup')
  expect(host.querySelector('#register-email')).not.toBeNull()
})
