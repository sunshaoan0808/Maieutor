import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { Simulate } from 'react-dom/test-utils'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { ConnectAIPanel } from './ConnectAIPanel'

const aiApi = vi.hoisted(() => ({
  quickConnectAI: vi.fn(),
  updateProvider: vi.fn(),
  notifyAIProvidersUpdated: vi.fn(),
}))

vi.mock('../../services/aiSettingsApi', () => aiApi)
vi.mock('../../services/systemApi', () => ({
  getPublicSystemConfig: vi.fn().mockResolvedValue({}),
}))

let host: HTMLDivElement
let root: Root
let client: QueryClient

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  vi.useFakeTimers()
  vi.clearAllMocks()
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
})

afterEach(() => {
  act(() => root.unmount())
  host.remove()
  client.clear()
  vi.useRealTimers()
})

it('uses Mnemox UI inputs/selects without raw browser select or undefined CSS tokens and connects cleanly', async () => {
  const onConnected = vi.fn()
  aiApi.quickConnectAI.mockResolvedValue({
    provider_name: 'openai',
    display_name: 'OpenAI',
    model: 'gpt-5',
    models: ['gpt-5', 'gpt-5-mini'],
  })

  await act(async () => {
    root.render(
      <QueryClientProvider client={client}>
        <ConnectAIPanel onConnected={onConnected} />
      </QueryClientProvider>,
    )
  })

  const keyInput = host.querySelector<HTMLInputElement>('input[aria-label="粘贴 API Key"]')!
  expect(keyInput).not.toBeNull()
  expect(keyInput.getAttribute('style')).toBeNull()

  const advancedBtn = [...host.querySelectorAll('button')].find(b => b.textContent?.includes('高级：中转 Base URL'))!
  await act(async () => { advancedBtn.click() })
  expect(host.querySelector('select')).toBeNull()
  expect(host.querySelector('[aria-label="自定义 Base URL"]')).not.toBeNull()
  expect(host.querySelector('[aria-label="供应商"]')).not.toBeNull()

  await act(async () => {
    keyInput.value = 'sk-test-1234567890abcdef'
    Simulate.change(keyInput)
  })
  const connectBtn = [...host.querySelectorAll('button')].find(b => b.textContent?.trim() === '手动连接')!
  await act(async () => { connectBtn.click() })
  await act(async () => { await vi.advanceTimersByTimeAsync(650) })

  expect(aiApi.quickConnectAI).toHaveBeenCalledWith({
    api_key: 'sk-test-1234567890abcdef',
    base_url: undefined,
    provider_hint: undefined,
    model: undefined,
    client_session_id: expect.any(String),
    attempt: 1,
  }, expect.any(AbortSignal))
  expect(host.textContent).toContain('已识别为 OpenAI')
  expect(host.textContent).toContain('找到 2 个模型')
  expect(host.querySelector('select')).toBeNull()
  expect(host.querySelector('[aria-label="默认聊天模型"]')).not.toBeNull()

  const doneBtn = [...host.querySelectorAll('button')].find(b => b.textContent?.trim() === '完成，问教练第一个问题')!
  await act(async () => { doneBtn.click() })
  expect(onConnected).toHaveBeenCalledWith(expect.objectContaining({ provider_name: 'openai', model: 'gpt-5' }))
})

it('retries the same key after a temporary error and cancels an invalidated attempt', async () => {
  aiApi.quickConnectAI.mockRejectedValueOnce(new Error('temporary')).mockImplementationOnce(() => new Promise(() => {}))
  await act(async () => root.render(<QueryClientProvider client={client}><ConnectAIPanel /></QueryClientProvider>))
  const key = host.querySelector<HTMLInputElement>('#connect-ai-api-key')!
  const connect = () => [...host.querySelectorAll('button')].find(b => b.textContent === '手动连接')!
  const type = async (value: string) => act(async () => { key.value = value; Simulate.change(key) })
  await type('synthetic-key-123456')
  for (const count of [1, 2]) {
    await act(async () => connect().click())
    await act(async () => { await vi.advanceTimersByTimeAsync(650) })
    expect(aiApi.quickConnectAI).toHaveBeenCalledTimes(count)
  }
  await type('short')
  expect(aiApi.quickConnectAI.mock.calls[1][1].aborted).toBe(true)
  expect(host.textContent).toContain('Key 太短')
  expect(host.textContent).not.toContain('连接中…')
})
