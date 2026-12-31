import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { TooltipProvider } from '../../../ui'
import { setApiSessionUser } from '../../../services/sessionScope'
import { PersonalTokensSection } from './PersonalTokensSection'

const api = vi.hoisted(() => ({ listPersonalTokens: vi.fn(), createPersonalToken: vi.fn(), revokePersonalToken: vi.fn() }))
vi.mock('../../../services/personalTokensApi', () => api)

const token = { id: 42, name: 'My DSH', token_hint: 'mxp_prefix12', scopes: ['mnemox.read','mnemox.sync'],
  created_at: '2026-11-13T01:00:00Z', expires_at: '2027-02-13T01:00:00Z',
  last_used_at: null, revoked_at: null, status: 'active' }
let root: Root
let host: HTMLDivElement
let qc: QueryClient
const secret = 'mxp_private_one_time_value_never_listed'
const settle = () => act(async () => { await new Promise(resolve => setTimeout(resolve, 0)) })
const button = (text: string): HTMLButtonElement | undefined => [...document.body.querySelectorAll('button')].find(b => b.textContent?.trim() === text)

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} })
  api.listPersonalTokens.mockReset().mockResolvedValue({ tokens: [] })
  api.createPersonalToken.mockReset()
  api.revokePersonalToken.mockReset()
  setApiSessionUser(1)
  qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
  qc.clear()
  vi.unstubAllGlobals()
  setApiSessionUser(null)
})

async function render(key = 1) {
  await act(async () => root.render(
    <QueryClientProvider client={qc}><TooltipProvider><PersonalTokensSection key={key} /></TooltipProvider></QueryClientProvider>,
  ))
  await settle(); await settle()
}

it('creates a 90-day token with both permissions and only shows the secret until acknowledgement', async () => {
  api.createPersonalToken.mockResolvedValue({ ...token, token: secret })
  await render()
  expect(host.textContent).toContain('连接令牌（通用 MCP 客户端）')
  expect(button('创建连接令牌')).toBeTruthy()
  await act(async () => button('创建连接令牌')!.click())
  await settle()
  expect(api.createPersonalToken).toHaveBeenCalledWith('MCP Client', ['mnemox.read', 'mnemox.sync'], 90, expect.anything())
  expect(document.body.textContent).toContain(secret)
  expect(button('创建连接令牌')!.disabled).toBe(true)
  await act(async () => button('已保存')!.click())
  await settle()
  expect(document.body.textContent).not.toContain(secret)
  await act(async () => button('创建连接令牌')!.click())
  // A new explicit creation is required; GET/list never reproduces a previously shown secret.
  expect(api.createPersonalToken).toHaveBeenCalledTimes(2)
})

it('a saved token list displays hint only, then confirms and revokes with the current account', async () => {
  api.listPersonalTokens.mockResolvedValue({ tokens: [token] })
  api.revokePersonalToken.mockResolvedValue({ ok: true })
  await render()
  expect(host.textContent).toContain('mxp_prefix12')
  expect(host.textContent).not.toContain(secret)
  await act(async () => button('撤销')!.click())
  expect(api.revokePersonalToken).not.toHaveBeenCalled()
  await settle()
  await act(async () => button('撤销令牌')!.click())
  await settle()
  expect(api.revokePersonalToken).toHaveBeenCalledWith(42, expect.anything())
})

it('a copied secret cannot be re-copied via the copy-once button', async () => {
  const writeText = vi.fn().mockResolvedValue(undefined)
  Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText } })
  api.createPersonalToken.mockResolvedValue({ ...token, token: secret })
  await render()
  await act(async () => button('创建连接令牌')!.click())
  await settle()
  await act(async () => button('复制一次')!.click())
  await settle()
  expect(writeText).toHaveBeenCalledWith(secret)
  expect(button('已复制')!.disabled).toBe(true)
})

it('switching accounts does not reuse another accounts cached token rows', async () => {
  api.listPersonalTokens.mockResolvedValueOnce({ tokens: [token] }).mockResolvedValueOnce({ tokens: [] })
  await render()
  expect(host.textContent).toContain('mxp_prefix12')
  setApiSessionUser(2)
  await render(2)
  expect(host.textContent).not.toContain('mxp_prefix12')
})
