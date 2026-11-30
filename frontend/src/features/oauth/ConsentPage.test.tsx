import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { TooltipProvider, toast } from '../../ui'
import { ApiRequestError } from '../../services/apiClient'
import { safeRedirectTarget } from '../../services/oauthApi'
import { useAuthStore } from '../../stores/authStore'
import { ConsentPage } from './ConsentPage'

const api = vi.hoisted(() => ({ getConsentRequest: vi.fn(), decideConsent: vi.fn(), leaveFor: vi.fn() }))
vi.mock('../../services/oauthApi', async importOriginal => ({
  ...(await importOriginal<typeof import('../../services/oauthApi')>()),
  ...api,
}))

const REQUEST = {
  client: { id: 'https://chatgpt.com/oauth/client.json', name: 'ChatGPT', host: 'chatgpt.com' },
  redirect_host: 'chatgpt.com',
  scopes: [{ scope: 'mnemox.read', description: 'server text' }, { scope: 'mnemox.sync', description: 'server text' }],
  account: { id: 7, username: 'alice' },
  expires_at: '2099-10-04T08:00:00Z',
  lifetime_days_options: [7, 30, 90],
  default_lifetime_days: 30,
}
const BACK_TO_CHATGPT = 'https://chatgpt.com/connector_platform_oauth_redirect?code=c1&state=s1&iss=https%3A%2F%2Fmnemox.test'

let root: Root
let host: HTMLDivElement
let client: QueryClient
const logout = vi.fn()

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} })
  Object.values(api).forEach(fn => fn.mockReset())
  logout.mockReset()
  useAuthStore.setState({ logout })
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
})

afterEach(() => {
  vi.useRealTimers()
  act(() => root.unmount())
  host.remove()
  client.clear()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

const settle = () => act(async () => { await new Promise(resolve => setTimeout(resolve, 0)) })

async function render(path = '/oauth/consent?request=req-1') {
  await act(async () => root.render(
    <QueryClientProvider client={client}>
      <TooltipProvider>
        <MemoryRouter initialEntries={[path]}>
          <Routes>
            <Route path="/oauth/consent" element={<ConsentPage />} />
            <Route path="/today" element={<p>today page</p>} />
          </Routes>
        </MemoryRouter>
      </TooltipProvider>
    </QueryClientProvider>,
  ))
  await settle()
}

const button = (text: string) => [...host.querySelectorAll('button')].find(b => b.textContent?.trim() === text)
const option = (text: string) => [...host.querySelectorAll('[role="radio"]')].find(b => b.textContent?.trim() === text) as HTMLElement

it('shows who asks, for which account and what it may do, without approving anything', async () => {
  api.getConsentRequest.mockResolvedValue(REQUEST)
  await render()
  const text = host.textContent ?? ''
  expect(text).toContain('ChatGPT 想连接你的启问')
  expect(text).toContain('来自 chatgpt.com')
  expect(text).toContain('alice')
  expect(text).toContain('读取你的学习资料、笔记、记忆和学习状态')
  expect(text).toContain('把聊天同步到启问')
  expect(text).toContain('允许后会回到 chatgpt.com')
  expect(option('30 天').getAttribute('aria-checked')).toBe('true')
  expect(api.getConsentRequest).toHaveBeenCalledWith('req-1')
  expect(api.decideConsent).not.toHaveBeenCalled()
  expect(api.leaveFor).not.toHaveBeenCalled()
})

it('allowing sends the chosen lifetime and hands the browser back to the app', async () => {
  api.getConsentRequest.mockResolvedValue(REQUEST)
  api.decideConsent.mockResolvedValue({ redirect_to: BACK_TO_CHATGPT })
  await render()
  await act(async () => option('90 天').click())
  await act(async () => button('允许连接')!.click())
  await settle()
  expect(api.decideConsent).toHaveBeenCalledWith('req-1', true, 90)
  expect(api.leaveFor).toHaveBeenCalledWith(BACK_TO_CHATGPT)
  expect(host.textContent).toContain('正在回到 chatgpt.com…')
})

it('refusing reports the refusal back to the app', async () => {
  const refused = 'https://chatgpt.com/connector_platform_oauth_redirect?error=access_denied&state=s1'
  api.getConsentRequest.mockResolvedValue(REQUEST)
  api.decideConsent.mockResolvedValue({ redirect_to: refused })
  await render()
  await act(async () => button('拒绝')!.click())
  await settle()
  expect(api.decideConsent).toHaveBeenCalledWith('req-1', false, 30)
  expect(api.leaveFor).toHaveBeenCalledWith(refused)
})

it('never follows a return address that is not https', async () => {
  const error = vi.spyOn(toast, 'error')
  api.getConsentRequest.mockResolvedValue(REQUEST)
  api.decideConsent.mockResolvedValue({ redirect_to: 'javascript:alert(1)' })
  await render()
  await act(async () => button('允许连接')!.click())
  await settle()
  expect(api.leaveFor).not.toHaveBeenCalled()
  expect(error).toHaveBeenCalledWith('授权结果的跳转地址无效')
  expect(button('允许连接')!.disabled).toBe(false)
})

it('an expired request, or a link opened in another browser, explains how to start again', async () => {
  api.getConsentRequest.mockRejectedValue(new ApiRequestError('gone', { status: 404 }))
  await render()
  expect(host.textContent).toContain('这个授权请求已经失效')
  expect(host.textContent).toContain('只能在发起它的浏览器里打开')
  expect(button('允许连接')).toBeUndefined()
})

it('a link without a request id never asks the server', async () => {
  await render('/oauth/consent')
  expect(api.getConsentRequest).not.toHaveBeenCalled()
  expect(host.textContent).toContain('这个授权请求已经失效')
})

it('a request that disappears while the page is open is shown as expired', async () => {
  api.getConsentRequest.mockResolvedValueOnce(REQUEST).mockRejectedValue(new ApiRequestError('gone', { status: 404 }))
  api.decideConsent.mockRejectedValue(new ApiRequestError('gone', { status: 404 }))
  await render()
  await act(async () => button('允许连接')!.click())
  await settle()
  expect(api.leaveFor).not.toHaveBeenCalled()
  expect(host.textContent).toContain('这个授权请求已经失效')
})

it('switching accounts logs out instead of approving for the wrong person', async () => {
  api.getConsentRequest.mockResolvedValue(REQUEST)
  await render()
  await act(async () => button('换个账号')!.click())
  expect(logout).toHaveBeenCalled()
  expect(api.decideConsent).not.toHaveBeenCalled()
})

it('accepts IPv6 loopback http://[::1] redirect targets while rejecting non-local http', () => {
  expect(safeRedirectTarget('http://[::1]:8765/callback?code=1')).toBe('http://[::1]:8765/callback?code=1')
  expect(safeRedirectTarget('http://[::1]/cb')).toBe('http://[::1]/cb')
  expect(safeRedirectTarget('http://[::2]/cb')).toBeNull()
  expect(safeRedirectTarget('http://example.com/cb')).toBeNull()
})

it('automatically switches to expired state when expires_at elapses', async () => {
  vi.useFakeTimers()
  const now = new Date('2026-11-29T10:00:00Z')
  vi.setSystemTime(now)
  api.getConsentRequest.mockResolvedValue({
    ...REQUEST,
    expires_at: new Date(now.getTime() + 5000).toISOString(),
  })
  await act(async () => root.render(
    <QueryClientProvider client={client}>
      <TooltipProvider>
        <MemoryRouter initialEntries={['/oauth/consent?request=req-1']}>
          <Routes>
            <Route path="/oauth/consent" element={<ConsentPage />} />
          </Routes>
        </MemoryRouter>
      </TooltipProvider>
    </QueryClientProvider>,
  ))
  await act(async () => {
    await vi.advanceTimersByTimeAsync(10)
  })
  expect(button('允许连接')).toBeDefined()

  await act(async () => {
    await vi.advanceTimersByTimeAsync(5100)
  })
  expect(host.textContent).toContain('这个授权请求已经失效')
  expect(button('允许连接')).toBeUndefined()
})

it('guards decide() against rapid double invocation with a re-entrancy ref lock', async () => {
  let resolveDecision!: (v: { redirect_to: string }) => void
  api.getConsentRequest.mockResolvedValue(REQUEST)
  api.decideConsent.mockImplementation(() => new Promise(resolve => { resolveDecision = resolve }))
  await render()
  const allowBtn = button('允许连接')!
  const denyBtn = button('拒绝')!
  await act(async () => {
    allowBtn.click()
    denyBtn.click()
  })
  expect(api.decideConsent).toHaveBeenCalledTimes(1)
  await act(async () => {
    resolveDecision({ redirect_to: BACK_TO_CHATGPT })
    await Promise.resolve()
  })
})

it('resets leaving state and refetches when restored from BFCache via pageshow', async () => {
  api.getConsentRequest
    .mockResolvedValueOnce(REQUEST)
    .mockRejectedValueOnce(new ApiRequestError('gone', { status: 404 }))
  api.decideConsent.mockResolvedValue({ redirect_to: BACK_TO_CHATGPT })
  await render()
  await act(async () => button('允许连接')!.click())
  await settle()
  expect(host.textContent).toContain('正在回到 chatgpt.com…')

  const event = new Event('pageshow') as PageTransitionEvent
  Object.defineProperty(event, 'persisted', { value: true })
  await act(async () => {
    window.dispatchEvent(event)
  })
  await settle()
  expect(api.getConsentRequest).toHaveBeenCalledTimes(2)
  expect(host.textContent).toContain('这个授权请求已经失效')
})
