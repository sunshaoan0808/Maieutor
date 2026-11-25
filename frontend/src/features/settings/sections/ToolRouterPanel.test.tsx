import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { TooltipProvider } from '../../../ui'
import { ToolRouterPanel } from './ToolRouterPanel'
import type { AIProvider } from '../../../services/aiSettingsApi'

const api = vi.hoisted(() => ({
  getToolRouterSettings: vi.fn(),
  updateToolRouterSettings: vi.fn(),
}))
vi.mock('../../../services/aiSettingsApi', async importOriginal => ({
  ...await importOriginal<typeof import('../../../services/aiSettingsApi')>(),
  ...api,
}))

const configured: AIProvider = {
  provider_name: 'jev', display_name: 'JEV 服务', api_protocol: 'chat_completions',
  api_key_masked: '••••1234', base_url: 'https://jev.example/v1', model: 'jev-latest',
  available_models: ['jev-latest'], is_active: false, enabled: true,
}
let root: Root
let host: HTMLDivElement
let client: QueryClient
beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  vi.resetAllMocks()
  api.getToolRouterSettings.mockResolvedValue({ enabled: false, provider_name: null, model: null, retries: 2 })
  api.updateToolRouterSettings.mockImplementation(async (data: object) => ({ ...data, retries: 2 }))
  vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} })
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
  client.clear()
  vi.unstubAllGlobals()
  document.querySelectorAll('[data-radix-portal]').forEach(node => node.remove())
})
async function render(providers: AIProvider[] = [configured]) {
  await act(async () => {
    root.render(<QueryClientProvider client={client}><TooltipProvider><ToolRouterPanel providers={providers}/></TooltipProvider></QueryClientProvider>)
    await Promise.resolve()
    await Promise.resolve()
  })
}

it('defaults JEV off, and never performs writes merely by opening settings', async () => {
  await render()
  expect(host.textContent).toContain('默认关闭')
  expect(host.textContent).toContain('重试 2 次')
  expect(host.textContent).toContain('自动检索')
  expect(host.textContent).toContain('未启用')
  expect(api.updateToolRouterSettings).not.toHaveBeenCalled()
})

it('saves configured JEV without changing the primary connection', async () => {
  api.getToolRouterSettings.mockResolvedValue({ enabled: true, provider_name: 'jev', model: 'jev-latest', retries: 2 })
  await render()
  await vi.waitFor(() => expect(host.textContent).toContain('已启用'))
  const model = host.querySelector<HTMLInputElement>('#jev-model-id')!
  expect(model.value).toBe('jev-latest')
  const save = [...host.querySelectorAll('button')].find(el => el.textContent?.includes('保存 JEV 路由设置'))!
  await act(async () => { save.click(); await Promise.resolve(); await Promise.resolve() })
  expect(api.updateToolRouterSettings).toHaveBeenCalledWith({ enabled: true, provider_name: 'jev', model: 'jev-latest' })
})
