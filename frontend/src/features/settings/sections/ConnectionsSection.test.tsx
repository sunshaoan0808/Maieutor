import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { TooltipProvider } from '../../../ui'
import { ApiRequestError } from '../../../services/apiClient'
import { ConnectionsSection } from './ConnectionsSection'
import { setApiSessionUser } from '../../../services/sessionScope'

const externalApi = vi.hoisted(() => ({ getExternalChatSettings: vi.fn(), setExternalChatMemorySource: vi.fn() }))
const auth = vi.hoisted(() => ({ user: { id: 1 } as { id: number } | null }))
vi.mock('../../../services/externalChatApi', () => externalApi)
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
  Object.values(externalApi).forEach(fn => fn.mockReset())
  auth.user = { id: 1 }
  setApiSessionUser(1)
  externalApi.getExternalChatSettings.mockResolvedValue({ memory_source: 'internal' })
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
  setApiSessionUser(null)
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

it('says so when nothing is connected yet', async () => {
  api.listConnectedApps.mockResolvedValue({ grants: [], lifetime_days_options: [7, 30, 90] })
  await render()
  expect(host.textContent).toContain('还没有连接任何应用')
})

it('explains when the server has app connections switched off', async () => {
  api.listConnectedApps.mockRejectedValue(new ApiRequestError('Not Found', { status: 404 }))
  await render()
  expect(host.textContent).toContain('这台 Mnemox 还没开启应用连接')
  expect(host.textContent).not.toContain('连接一个新应用')
})

const memoryChoice = (source: 'internal' | 'mcp') => {
  const group = host.querySelector('[role="radiogroup"][aria-label="同步聊天的记忆来源"]')
  const title = source === 'internal' ? '由 Mnemox 提炼' : '由 ChatGPT 提供'
  return [...(group?.querySelectorAll<HTMLButtonElement>('[role="radio"]') ?? [])]
    .find(el => el.textContent?.startsWith(title))
}

function emptyConnections() {
  api.listConnectedApps.mockResolvedValue({ grants: [], lifetime_days_options: [7, 30, 90] })
}

it('loads the saved MCP choice without resetting it or touching chat history', async () => {
  emptyConnections()
  externalApi.getExternalChatSettings.mockResolvedValue({ memory_source: 'mcp' })
  await render()
  expect(memoryChoice('mcp')!.getAttribute('aria-checked')).toBe('true')
  expect(externalApi.setExternalChatMemorySource).not.toHaveBeenCalled()
  expect(host.textContent).toContain('未提交摘要时不会自动回退到内部提炼')
  expect(host.textContent).toContain('聊天原文仍正常同步')
  expect(host.textContent).toContain('切换不会自动重提炼或迁移历史聊天')
  expect(host.textContent).toContain('可能产生模型费用')
})

it('does not guess a default while the saved setting is loading', async () => {
  emptyConnections()
  let resolve!: (value: unknown) => void
  externalApi.getExternalChatSettings.mockReturnValue(new Promise(r => { resolve = r }))
  await render()
  expect(memoryChoice('internal')).toBeUndefined()
  expect(memoryChoice('mcp')).toBeUndefined()
  resolve({ memory_source: 'mcp' })
  await settle()
  await settle()
  expect(memoryChoice('mcp')!.getAttribute('aria-checked')).toBe('true')
})

it.each(['mcp', 'internal'] as const)('saves a change to %s and displays the confirmed response', async target => {
  emptyConnections()
  const original = target === 'internal' ? 'mcp' : 'internal'
  externalApi.getExternalChatSettings.mockResolvedValue({ memory_source: original })
  let resolve!: (value: unknown) => void
  externalApi.setExternalChatMemorySource.mockReturnValue(new Promise(r => { resolve = r }))
  await render()
  await act(async () => memoryChoice(target)!.click())
  await settle()
  expect(externalApi.setExternalChatMemorySource).toHaveBeenCalledTimes(1)
  expect(externalApi.setExternalChatMemorySource).toHaveBeenCalledWith(target, expect.objectContaining({ userId: 1 }))
  expect(memoryChoice(original)!.getAttribute('aria-checked')).toBe('true')
  expect(memoryChoice(target)!.disabled).toBe(true)
  await act(async () => memoryChoice(original)!.click())
  expect(externalApi.setExternalChatMemorySource).toHaveBeenCalledTimes(1)
  resolve({ memory_source: target })
  await settle()
  await settle()
  expect(memoryChoice(target)!.getAttribute('aria-checked')).toBe('true')
  expect(memoryChoice(target)!.disabled).toBe(false)
  expect(client.getQueryData(['external-chat', 'settings', 1])).toEqual({ memory_source: target })
})

it('keeps the last confirmed setting after save failure and allows retry', async () => {
  emptyConnections()
  externalApi.setExternalChatMemorySource.mockRejectedValueOnce(new Error('保存请求失败'))
  await render()
  await act(async () => memoryChoice('mcp')!.click())
  await settle()
  expect(host.textContent).toContain('保存记忆来源失败')
  expect(memoryChoice('internal')!.getAttribute('aria-checked')).toBe('true')
  externalApi.setExternalChatMemorySource.mockResolvedValueOnce({ memory_source: 'mcp' })
  await act(async () => memoryChoice('mcp')!.click())
  await settle()
  expect(externalApi.setExternalChatMemorySource).toHaveBeenCalledTimes(2)
  expect(memoryChoice('mcp')!.getAttribute('aria-checked')).toBe('true')
  expect(host.textContent).not.toContain('保存记忆来源失败')
})

it('shows load failure without an editable assumed default, then reloads on retry', async () => {
  emptyConnections()
  externalApi.getExternalChatSettings.mockRejectedValueOnce(new Error('读取请求失败'))
  await render()
  expect(host.textContent).toContain('读取记忆来源失败')
  expect(memoryChoice('internal')).toBeUndefined()
  externalApi.getExternalChatSettings.mockResolvedValueOnce({ memory_source: 'mcp' })
  await act(async () => within(host, '重试')!.click())
  await settle()
  await settle()
  expect(memoryChoice('mcp')!.getAttribute('aria-checked')).toBe('true')
})

it('does not show or overwrite another account with the previous account save response', async () => {
  emptyConnections()
  let resolve!: (value: unknown) => void
  externalApi.setExternalChatMemorySource.mockReturnValue(new Promise(r => { resolve = r }))
  await render()
  await act(async () => memoryChoice('mcp')!.click())
  await settle()
  setApiSessionUser(2)
  auth.user = { id: 2 }
  await render()
  expect(memoryChoice('internal')!.getAttribute('aria-checked')).toBe('true')
  resolve({ memory_source: 'mcp' })
  await settle()
  await settle()
  expect(memoryChoice('internal')!.getAttribute('aria-checked')).toBe('true')
  expect(client.getQueryData(['external-chat', 'settings', 2])).toEqual({ memory_source: 'internal' })
  expect(client.getQueryData(['external-chat', 'settings', 1])).toEqual({ memory_source: 'internal' })
})

it('loads account-specific settings without displaying the previous account cached value', async () => {
  emptyConnections()
  externalApi.getExternalChatSettings.mockResolvedValueOnce({ memory_source: 'mcp' })
  await render()
  expect(memoryChoice('mcp')!.getAttribute('aria-checked')).toBe('true')
  let resolve!: (value: unknown) => void
  externalApi.getExternalChatSettings.mockReturnValueOnce(new Promise(r => { resolve = r }))
  setApiSessionUser(2)
  auth.user = { id: 2 }
  await render()
  expect(memoryChoice('mcp')).toBeUndefined()
  resolve({ memory_source: 'internal' })
  await settle()
  await settle()
  expect(memoryChoice('internal')!.getAttribute('aria-checked')).toBe('true')
})

it('rejects a click from the old account UI before the next render after a session change', async () => {
  emptyConnections()
  await render()
  setApiSessionUser(2)
  await act(async () => memoryChoice('mcp')!.click())
  await settle()
  expect(externalApi.setExternalChatMemorySource).not.toHaveBeenCalled()
})
