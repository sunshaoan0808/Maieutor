import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { TooltipProvider } from '../../../ui'
import { ApiRequestError } from '../../../services/apiClient'
import { ConnectionsSection } from './ConnectionsSection'

const auth = vi.hoisted(() => ({ user: { id: 1 } as { id: number } | null }))
vi.mock('../../../stores/authStore', () => ({
  useAuthStore: (selector: (state: typeof auth) => unknown) => selector(auth),
}))

const api = vi.hoisted(() => ({ listConnectedApps: vi.fn(), setConnectionLifetime: vi.fn(), disconnectApp: vi.fn() }))
vi.mock('../../../services/oauthApi', async importOriginal => ({
  ...(await importOriginal<typeof import('../../../services/oauthApi')>()),
  ...api,
}))

const CHATGPT = {
  id: 5,
  client: { id: 'https://chatgpt.com/oauth/client.json', name: 'ChatGPT', host: 'chatgpt.com' },
  scopes: [{ scope: 'mnemox.read', description: 'x' }, { scope: 'mnemox.sync', description: 'y' }],
  lifetime_days: 30,
  created_at: '2026-10-04T06:00:00Z',
  last_used_at: '2026-10-04T07:00:00Z',
  expires_at: '2026-11-03T07:00:00Z',
}

let root: Root
let host: HTMLDivElement
let client: QueryClient

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} })
  Object.values(api).forEach(fn => fn.mockReset())
  auth.user = { id: 1 }
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
})

afterEach(() => {
  act(() => root.unmount())
  host.remove()
  client.clear()
  vi.unstubAllGlobals()
})

const settle = () => act(async () => { await new Promise(resolve => setTimeout(resolve, 0)) })

async function render() {
  await act(async () => root.render(
    <QueryClientProvider client={client}>
      <TooltipProvider>
        <ConnectionsSection />
      </TooltipProvider>
    </QueryClientProvider>,
  ))
  await settle()
  await settle()
}

const within = (scope: ParentNode, text: string, selector = 'button') =>
  [...scope.querySelectorAll<HTMLElement>(selector)].find(el => el.textContent?.trim() === text)

it('lists a connection with its host, permissions, lifetime and the address to connect more', async () => {
  api.listConnectedApps.mockResolvedValue({ grants: [CHATGPT], lifetime_days_options: [7, 30, 90] })
  await render()
  const text = host.textContent ?? ''
  expect(text).toContain('ChatGPT')
  expect(text).toContain('chatgpt.com')
  expect(text).toContain('读取学习数据')
  expect(text).toContain('同步聊天')
  expect(text).toContain('前不用就会自动断开')
  expect(text).toContain(`${window.location.origin}/api/mcp`)
  expect(within(host, '30 天', '[role="radio"]')!.getAttribute('aria-checked')).toBe('true')
})

it('changing how long a connection may sit unused saves it', async () => {
  api.listConnectedApps.mockResolvedValue({ grants: [CHATGPT], lifetime_days_options: [7, 30, 90] })
  api.setConnectionLifetime.mockResolvedValue({ ...CHATGPT, lifetime_days: 7 })
  await render()
  await act(async () => within(host, '7 天', '[role="radio"]')!.click())
  await settle()
  expect(api.setConnectionLifetime).toHaveBeenCalledWith(5, 7)
  expect(api.listConnectedApps).toHaveBeenCalledTimes(2)
})

it('disconnecting asks first and only then revokes the connection', async () => {
  api.listConnectedApps.mockResolvedValue({ grants: [CHATGPT], lifetime_days_options: [7, 30, 90] })
  api.disconnectApp.mockResolvedValue({ ok: true })
  await render()
  await act(async () => within(host, '断开')!.click())
  await settle()
  expect(api.disconnectApp).not.toHaveBeenCalled()
  const dialog = document.body.querySelector('[role="alertdialog"]')!
  expect(dialog.textContent).toContain('断开 ChatGPT？')
  await act(async () => within(dialog, '断开')!.click())
  await settle()
  expect(api.disconnectApp).toHaveBeenCalledWith(5)
  expect(api.listConnectedApps).toHaveBeenCalledTimes(2)
})

it('says so when nothing is connected yet and omits manual memory source mode switching', async () => {
  api.listConnectedApps.mockResolvedValue({ grants: [], lifetime_days_options: [7, 30, 90] })
  await render()
  expect(host.textContent).toContain('还没有连接任何应用')
  expect(host.textContent).not.toContain('同步聊天的记忆来源')
  expect(host.querySelector('[role="radiogroup"][aria-label="同步聊天的记忆来源"]')).toBeNull()
})

it('explains when the server has app connections switched off', async () => {
  api.listConnectedApps.mockRejectedValue(new ApiRequestError('Not Found', { status: 404 }))
  await render()
  expect(host.textContent).toContain('这个启问部署还没开启应用连接')
  expect(host.textContent).not.toContain('连接一个新应用')
})
