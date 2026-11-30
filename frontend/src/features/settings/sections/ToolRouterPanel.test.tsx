import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { TooltipProvider } from '../../../ui'
import { ToolRouterPanel } from './ToolRouterPanel'

const api = vi.hoisted(() => ({
  getToolRouterSettings: vi.fn(),
  updateToolRouterSettings: vi.fn(),
  testToolRouterSettings: vi.fn(),
}))
vi.mock('../../../services/aiSettingsApi', async importOriginal => ({
  ...await importOriginal<typeof import('../../../services/aiSettingsApi')>(),
  ...api,
}))

let root: Root
let host: HTMLDivElement
let client: QueryClient

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  vi.resetAllMocks()
  api.getToolRouterSettings.mockResolvedValue({
    enabled: false,
    base_url: null,
    api_key_masked: '',
    has_api_key: false,
    model: null,
    protocol: 'systemone',
    retries: 2,
  })
  api.updateToolRouterSettings.mockImplementation(async (data: Record<string, unknown>) => ({
    enabled: Boolean(data.enabled),
    base_url: (data.base_url as string | null) ?? null,
    api_key_masked: data.api_key ? 'sk-****1234' : 'sk-****1234',
    has_api_key: true,
    model: (data.model as string | null) ?? null,
    protocol: 'systemone',
    retries: 2,
  }))
  api.testToolRouterSettings.mockResolvedValue({
    success: true,
    message: 'JEV 连接测试通过（typesafe/jev-1.14）',
    model: 'typesafe/jev-1.14',
  })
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

async function render() {
  await act(async () => {
    root.render(
      <QueryClientProvider client={client}>
        <TooltipProvider>
          <ToolRouterPanel />
        </TooltipProvider>
      </QueryClientProvider>,
    )
    await Promise.resolve()
    await Promise.resolve()
  })
}

function setInputValue(input: HTMLInputElement, value: string) {
  const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!
  setter.call(input, value)
  input.dispatchEvent(new Event('input', { bubbles: true }))
}

it('defaults JEV off, never writes on open, and does not render a provider dropdown', async () => {
  await render()
  expect(host.textContent).toContain('默认关闭')
  expect(host.textContent).toContain('重试 2 次')
  expect(host.textContent).toContain('自动检索')
  expect(host.textContent).toContain('未启用')
  expect(host.textContent).not.toContain('JEV 所用连接')
  expect(host.querySelector('[role="combobox"]')).toBeNull()
  expect(api.updateToolRouterSettings).not.toHaveBeenCalled()
})

it('lets the user enter JEV Base URL, API Key, and Model ID directly and test/save', async () => {
  await render()
  const toggle = host.querySelector<HTMLButtonElement>('[role="switch"]')!
  await vi.waitFor(() => expect(toggle.disabled).toBe(false))
  await act(async () => {
    toggle.click()
    await Promise.resolve()
  })

  expect(host.textContent).toContain('TypeSafe System One / Decisions API')
  expect(host.textContent).not.toContain('JEV 所用连接')

  const baseUrl = host.querySelector<HTMLInputElement>('#jev-base-url')!
  const apiKey = host.querySelector<HTMLInputElement>('#jev-api-key')!
  const model = host.querySelector<HTMLInputElement>('#jev-model-id')!
  expect(baseUrl.value).toBe('https://openrouter.ai/api/v1')
  expect(model.value).toBe('jev-latest')

  // Clicking TypeSafe preset updates Base URL
  const typesafeChip = [...host.querySelectorAll('button')].find(el => el.textContent?.includes('TypeSafe 官方'))!
  await act(async () => {
    typesafeChip.click()
    await Promise.resolve()
  })
  expect(baseUrl.value).toBe('https://api.typesafe.ai/v1')

  await act(async () => {
    setInputValue(apiKey, 'ts-secret-123456')
    await Promise.resolve()
  })

  const testBtn = [...host.querySelectorAll('button')].find(el => el.textContent?.includes('测试 JEV 连接'))!
  await act(async () => {
    testBtn.click()
    await Promise.resolve()
    await Promise.resolve()
  })
  expect(api.testToolRouterSettings).toHaveBeenCalledWith({
    base_url: 'https://api.typesafe.ai/v1',
    api_key: 'ts-secret-123456',
    model: 'jev-latest',
  })
  expect(host.textContent).toContain('JEV 连接测试通过')

  const saveBtn = [...host.querySelectorAll('button')].find(el => el.textContent?.includes('保存 JEV 路由设置'))!
  await act(async () => {
    saveBtn.click()
    await Promise.resolve()
    await Promise.resolve()
  })
  expect(api.updateToolRouterSettings).toHaveBeenCalledWith({
    enabled: true,
    base_url: 'https://api.typesafe.ai/v1',
    api_key: 'ts-secret-123456',
    model: 'jev-latest',
  })
})

it('reuses saved API key on the same origin and requires a new key if the Base URL origin changes', async () => {
  api.getToolRouterSettings.mockResolvedValue({
    enabled: true,
    base_url: 'https://openrouter.ai/api/v1',
    api_key_masked: 'sk-****9999',
    has_api_key: true,
    model: 'jev-latest',
    protocol: 'systemone',
    retries: 2,
  })
  await render()
  await vi.waitFor(() => expect(host.textContent).toContain('已启用'))

  const saveBtn = [...host.querySelectorAll('button')].find(el => el.textContent?.includes('保存 JEV 路由设置'))!
  await act(async () => {
    saveBtn.click()
    await Promise.resolve()
    await Promise.resolve()
  })
  expect(api.updateToolRouterSettings).toHaveBeenCalledWith({
    enabled: true,
    base_url: 'https://openrouter.ai/api/v1',
    model: 'jev-latest',
  })

  // Switching to a different origin without entering a new key blocks save cleanly
  const typesafeChip = [...host.querySelectorAll('button')].find(el => el.textContent?.includes('TypeSafe 官方'))!
  await act(async () => {
    typesafeChip.click()
    await Promise.resolve()
  })
  expect(host.textContent).toContain('服务地址已更换，请输入该地址对应的 API Key')
  api.updateToolRouterSettings.mockClear()
  await act(async () => {
    saveBtn.click()
    await Promise.resolve()
  })
  expect(api.updateToolRouterSettings).not.toHaveBeenCalled()
})
