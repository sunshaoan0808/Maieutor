import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { MemoryRouter } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { TooltipProvider } from '../../ui'
import { useAuthStore } from '../../stores/authStore'
import { getPublicSystemConfig } from '../../services/systemApi'
import { confirmVerificationEmail } from '../../services/authApi'
import { LoginPage } from './LoginPage'
import { VerifyEmailPage } from './VerifyEmailPage'

vi.mock('../../services/systemApi', () => ({ getPublicSystemConfig: vi.fn() }))
vi.mock('../../services/authApi', async importOriginal => {
  const actual = await importOriginal<typeof import('../../services/authApi')>()
  return {
    ...actual,
    confirmVerificationEmail: vi.fn(),
    getMe: vi.fn(),
    requestPasswordResetEmail: vi.fn(),
  }
})

let root: Root
let host: HTMLDivElement

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} })
  vi.mocked(getPublicSystemConfig).mockResolvedValue({
    app_name: '启问', source_code_url: '', license: 'MIT',
    registration_mode: 'open', first_user: false, email_enabled: true, email_reset_minutes: 30,
  })
  vi.mocked(confirmVerificationEmail).mockResolvedValue({ status: 'verified' })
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

async function render(element: React.ReactNode, route: string) {
  await act(async () => root.render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <TooltipProvider>
        <MemoryRouter initialEntries={[route]}>{element}</MemoryRouter>
      </TooltipProvider>
    </QueryClientProvider>,
  ))
  for (let i = 0; i < 4; i++) {
    await act(async () => { await new Promise(resolve => setTimeout(resolve, 15)) })
  }
}

it('email-enabled login recovery offers a reset form instead of CLI-only instructions', async () => {
  await render(<LoginPage />, '/login')
  const forgot = [...host.querySelectorAll('button')].find(button => button.textContent?.includes('忘记密码？'))
  expect(forgot).toBeTruthy()
  await act(async () => forgot!.click())
  expect(host.querySelector('#recover-login')).not.toBeNull()
  expect(host.textContent).toContain('发送重置邮件')
  expect(host.textContent).toContain('收不到邮件')
  expect(host.textContent).not.toContain('python -m app.cli.accounts reset-link')
})

it('verified email link is single-use and wiped from the browser address bar', async () => {
  window.history.replaceState(null, '', '/verify-email?token=private-email-token-value')
  await render(<VerifyEmailPage />, '/verify-email')
  expect(vi.mocked(confirmVerificationEmail)).toHaveBeenCalledWith('private-email-token-value')
  expect(window.location.href).not.toContain('private-email-token-value')
  expect(host.textContent).toContain('邮箱已验证')
})

it('failed email confirmation shows a recoverable failure message', async () => {
  vi.mocked(confirmVerificationEmail).mockRejectedValue(new Error('expired'))
  window.history.replaceState(null, '', '/verify-email?token=expired-email-token-value')
  await render(<VerifyEmailPage />, '/verify-email')
  expect(host.textContent).toContain('链接无效或已过期')
  expect(window.location.href).not.toContain('expired-email-token-value')
})

it('changed email confirmation gives a distinct completion result', async () => {
  vi.mocked(confirmVerificationEmail).mockResolvedValue({ status: 'changed' })
  window.history.replaceState(null, '', '/verify-email?token=change-email-token-value')
  await render(<VerifyEmailPage />, '/verify-email')
  expect(host.textContent).toContain('新邮箱已生效')
})
