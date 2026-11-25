import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { ModelConnection } from './ModelConnection'
import { TooltipProvider } from '../../../ui'
import type { AIProvider } from '../../../services/aiSettingsApi'

const api = vi.hoisted(() => ({
  testProvider: vi.fn(),
  updateProvider: vi.fn(),
  searchProviderModels: vi.fn(),
  probeProviderModels: vi.fn(),
  probeProviderConnection: vi.fn(),
  createProvider: vi.fn(),
  getModelLimits: vi.fn(),
  updateModelLimits: vi.fn(),
}))

vi.mock('../../../services/aiSettingsApi', async importOriginal => {
  const actual = await importOriginal<typeof import('../../../services/aiSettingsApi')>()
  return {
    ...actual,
    ...api,
  }
})

function provider(): AIProvider {
  return {
    provider_name: 'deepseek',
    display_name: 'DeepSeek',
    api_protocol: 'chat_completions',
    api_key_masked: '',
    base_url: 'https://api.deepseek.com/v1',
    model: 'deepseek-v4.1-flash',
    available_models: ['deepseek-v4.1-flash'],
    max_context_tokens: null,
    max_output_tokens: null,
    input_price_per_million: null,
    output_price_per_million: null,
    is_active: false,
    enabled: true,
  }
}

let host: HTMLDivElement
let root: Root

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  vi.resetAllMocks()
  api.getModelLimits.mockImplementation(async (_provider: string, model: string) => ({
    model, max_context_tokens: model === 'deepseek-v4.1-flash' ? 32000 : null,
    max_output_tokens: null, detected_context_tokens: 64000, detected_output_tokens: 32000,
    context_source: 'catalog', output_source: 'catalog',
  }))
  api.updateModelLimits.mockImplementation(async (_provider: string, model: string, data: Record<string, number | null>) => ({
    model, ...data, detected_context_tokens: 64000, detected_output_tokens: 32000,
    context_source: 'catalog', output_source: 'catalog',
  }))
  vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} })
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
})

afterEach(() => {
  act(() => root.unmount())
  host.remove()
  vi.unstubAllGlobals()
  document.querySelectorAll('[data-radix-portal]').forEach(node => node.remove())
})

async function setInput(id: string, value: string) {
  const input = document.getElementById(id) as HTMLInputElement
  expect(input).toBeTruthy()
  await act(async () => {
    const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')?.set
    setter?.call(input, value)
    input.dispatchEvent(new Event('input', { bubbles: true }))
    input.dispatchEvent(new Event('change', { bubbles: true }))
  })
}

async function clickButton(label: string) {
  const button = [...document.body.querySelectorAll('button')].find(
    item => item.textContent?.includes(label),
  ) as HTMLButtonElement | undefined
  expect(button, 'missing button ' + label).toBeTruthy()
  await act(async () => {
    button!.click()
    await Promise.resolve()
    await Promise.resolve()
  })
}

async function render(provider?: AIProvider, onSaved = vi.fn()) {
  await act(async () => root.render(
    <TooltipProvider>
      <ModelConnection provider={provider} locked={false} onLock={vi.fn()} onDeleted={vi.fn()} onSaved={onSaved} />
    </TooltipProvider>,
  ))
}

it('persists the exact provider config after a successful connection test', async () => {
  const current = provider()
  const saved = { ...current, api_key_masked: 'sk-****1234' }
  api.testProvider.mockResolvedValue({
    success: true,
    message: 'chat_completions 连接成功！模型回复：ok',
    capability: 'chat',
    provider_name: 'deepseek',
    model: 'deepseek-v4.1-flash',
  })
  api.updateProvider.mockResolvedValue(saved)
  const onSaved = vi.fn().mockResolvedValue(undefined)

  await render(current, onSaved)
  await setInput('ai-api-key', 'sk-user-owned-test-key')
  await clickButton('测试并保存')

  expect(api.testProvider).toHaveBeenCalledWith('deepseek', expect.objectContaining({
    api_key: 'sk-user-owned-test-key',
    api_protocol: 'chat_completions',
    base_url: 'https://api.deepseek.com/v1',
    model: 'deepseek-v4.1-flash',
  }))
  expect(api.updateProvider).toHaveBeenCalledWith('deepseek', expect.objectContaining({
    api_key: 'sk-user-owned-test-key',
    api_protocol: 'chat_completions',
    base_url: 'https://api.deepseek.com/v1',
    model: 'deepseek-v4.1-flash',
    available_models: ['deepseek-v4.1-flash'],
  }))
  expect(api.testProvider.mock.invocationCallOrder[0]).toBeLessThan(
    api.updateProvider.mock.invocationCallOrder[0],
  )
  expect(onSaved).toHaveBeenCalledWith(expect.objectContaining({
    provider_name: 'deepseek',
    model: 'deepseek-v4.1-flash',
  }))
  expect(document.body.textContent).toContain('测试通过，连接配置已保存。')
})

it('does not save an invalid configuration when the connection test fails', async () => {
  api.testProvider.mockResolvedValue({
    success: false,
    message: 'Chat 连接失败：unauthorized — key sk-test-secret123',
    capability: 'chat',
    provider_name: 'deepseek',
    model: 'deepseek-v4.1-flash',
  })
  const onSaved = vi.fn()

  await render(provider(), onSaved)
  await setInput('ai-api-key', 'sk-invalid')
  await clickButton('测试并保存')

  expect(api.updateProvider).not.toHaveBeenCalled()
  expect(onSaved).not.toHaveBeenCalled()
  expect(document.body.textContent).toContain('模型服务拒绝了 API Key 或模型权限')
  expect(document.body.textContent).not.toContain('sk-test-secret123')
})

it('keeps older selected models across a filtered catalog and tests a candidate without saving it', async () => {
  const current = { ...provider(), api_key_masked: '••••1234', is_active: true }
  api.searchProviderModels.mockResolvedValue({ models: ['model-a', 'model-b'] })
  api.testProvider.mockResolvedValue({ success: true, message: 'ok' })
  api.updateProvider.mockResolvedValue(current)
  await render(current)
  await clickButton('获取模型')
  await setInput('ai-model-filter', 'model-b')
  const checkbox = host.querySelector<HTMLButtonElement>('[role="checkbox"]')!
  await act(async () => checkbox.click())
  await act(async () => host.querySelector<HTMLButtonElement>('[aria-label="测试 model-b"]')!.click())
  expect(api.testProvider).toHaveBeenCalledWith('deepseek', { api_protocol: 'chat_completions', base_url: current.base_url, model: 'model-b' })
  expect(api.updateProvider).not.toHaveBeenCalled()
  await clickButton('仅保存')
  expect(api.updateProvider).toHaveBeenCalledWith('deepseek', {
    api_protocol: 'chat_completions', base_url: current.base_url, model: current.model,
    available_models: [current.model, 'model-b'],
  })
})

it('lets a first connection use a manual ID without a catalog or a separate activation request', async () => {
  api.probeProviderModels.mockRejectedValue(new Error('model listing unavailable'))
  api.probeProviderConnection.mockResolvedValue({ success: true, message: 'ok' })
  api.createProvider.mockResolvedValue({ ...provider(), is_active: true })
  await render()
  await setInput('ai-base-url', 'https://relay.example/v1')
  await setInput('ai-api-key', 'test-fixture')
  await clickButton('获取模型')
  expect(document.body.textContent).toContain('模型请求未完成')
  expect(document.body.textContent).not.toContain('model listing unavailable')
  await setInput('ai-model-filter', 'manual-model')
  await clickButton('添加此 ID')
  await clickButton('测试并保存')
  expect(api.probeProviderConnection).toHaveBeenCalledWith({
    api_protocol: 'chat_completions', api_key: 'test-fixture', base_url: 'https://relay.example/v1', model: 'manual-model',
  })
  expect(api.createProvider).toHaveBeenCalledTimes(1)
  expect(api.createProvider).toHaveBeenCalledWith(expect.objectContaining({
    display_name: 'relay.example', model: 'manual-model', available_models: ['manual-model'], make_active: true,
  }))
})

it('requires the new service key before querying a different origin and keeps advanced values off the main screen', async () => {
  const current = { ...provider(), api_key_masked: '••••1234', max_context_tokens: 32000 }
  await render(current)
  expect(host.textContent).not.toContain('上下文上限')
  await setInput('ai-base-url', 'https://alternate.example/v1')
  await clickButton('获取模型')
  await clickButton('测试并保存')
  expect(api.searchProviderModels).not.toHaveBeenCalled()
  expect(api.testProvider).not.toHaveBeenCalled()
  await clickButton('高级设置')
  expect((host.querySelector('#model-context-limit') as HTMLInputElement)?.value).toBe('32000')
  expect(host.textContent).not.toContain('输入价格（美元')
  expect(host.textContent).toContain('允许使用此连接（所有模型）')
})


it('saves context/output settings against one exact model ID, never the whole connection', async () => {
  const current = { ...provider(), api_key_masked: '••••1234' }
  await render(current)
  await clickButton('高级设置')
  expect(api.getModelLimits).toHaveBeenCalledWith('deepseek', 'deepseek-v4.1-flash')
  await setInput('model-context-limit', '48000')
  await clickButton('保存当前模型参数')
  expect(api.updateModelLimits).toHaveBeenCalledWith('deepseek', 'deepseek-v4.1-flash', {
    max_context_tokens: 48000, max_output_tokens: null,
  })
  expect(api.updateProvider).not.toHaveBeenCalled()
})
