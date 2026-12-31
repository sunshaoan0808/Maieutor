import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { toast } from '../../ui'
import { PendingActionsBanner } from './PendingActionsBanner'

const apiFetch = vi.hoisted(() => vi.fn())

vi.mock('../../services/apiClient', () => ({
  apiFetch,
  getApiErrorMessage: (cause: unknown, fallback: string) =>
    cause instanceof Error && cause.message ? cause.message : fallback,
}))

const action = {
  id: 7,
  tool: 'record_practice_result',
  summary: '记录本次练习结果：正确 3 / 错误 1',
  created_at: '2026-12-12T08:00:00Z',
  conversation_id: 9,
  turn_id: 'turn-1',
}

let root: Root
let host: HTMLDivElement

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  vi.resetAllMocks()
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
})

afterEach(() => {
  act(() => {
    toast.dismiss()
    root.unmount()
  })
  host.remove()
  document.querySelectorAll('[data-radix-portal]').forEach(node => node.remove())
})

async function render(conversationId = 9, refreshKey?: number) {
  await act(async () => {
    root.render(<PendingActionsBanner conversationId={conversationId} refreshKey={refreshKey} />)
    await Promise.resolve()
    await Promise.resolve()
  })
}

async function waitFor(check: () => boolean, label: string) {
  for (let i = 0; i < 60; i += 1) {
    if (check()) return
    await act(async () => {
      await new Promise(resolve => setTimeout(resolve, 10))
    })
  }
  throw new Error(`timeout: ${label}`)
}

function button(label: string) {
  return Array.from(host.querySelectorAll<HTMLButtonElement>('button'))
    .find(item => item.textContent?.trim() === label)
}

async function click(element: HTMLElement) {
  await act(async () => {
    element.click()
    await Promise.resolve()
    await Promise.resolve()
  })
}

function mockPendingAction() {
  apiFetch.mockImplementation(async (url: string) => {
    if (url.startsWith('/api/ai/actions?')) return [action]
    if (url.endsWith('/approve')) return { status: 'approved', result: {} }
    if (url.endsWith('/reject')) return { status: 'rejected' }
    throw new Error(`unexpected url: ${url}`)
  })
}

it('有动作时渲染摘要和批准/拒绝按钮', async () => {
  mockPendingAction()
  await render()
  await waitFor(() => (host.textContent || '').includes(action.summary), '动作摘要')
  expect(button('批准')).toBeTruthy()
  expect(button('拒绝')).toBeTruthy()
  expect(apiFetch).toHaveBeenCalledWith(
    '/api/ai/actions?status=pending&conversation_id=9&limit=20',
  )
})

it('空列表不渲染任何内容', async () => {
  apiFetch.mockResolvedValue([])
  await render()
  await waitFor(() => apiFetch.mock.calls.length > 0, '请求发出')
  await act(async () => {
    await Promise.resolve()
  })
  expect(host.textContent).toBe('')
  expect(host.querySelector('section')).toBeNull()
})

it('批准调用正确 URL 并移除该行', async () => {
  mockPendingAction()
  await render()
  await waitFor(() => Boolean(button('批准')), '批准按钮')
  await click(button('批准')!)
  await waitFor(
    () => apiFetch.mock.calls.some(([url]) => url === '/api/ai/actions/7/approve'),
    '批准 URL',
  )
  expect(apiFetch).toHaveBeenCalledWith('/api/ai/actions/7/approve', { method: 'POST' })
  await waitFor(() => !(host.textContent || '').includes(action.summary), '行已移除')
})

it('执行失败时也把行收掉，并提示失败原因', async () => {
  apiFetch.mockImplementation(async (url: string) => {
    if (url.startsWith('/api/ai/actions?')) return [action]
    if (url.endsWith('/approve')) return { status: 'failed', error: '缺少参数 result' }
    throw new Error(`unexpected url: ${url}`)
  })
  const errorSpy = vi.spyOn(toast, 'error')
  await render()
  await waitFor(() => Boolean(button('批准')), '批准按钮')
  await click(button('批准')!)
  await waitFor(() => !(host.textContent || '').includes(action.summary), '失败行也移除')
  expect(errorSpy).toHaveBeenCalledWith('缺少参数 result')
})

it('拒绝调用正确 URL 并移除该行', async () => {
  mockPendingAction()
  await render()
  await waitFor(() => Boolean(button('拒绝')), '拒绝按钮')
  await click(button('拒绝')!)
  await waitFor(
    () => apiFetch.mock.calls.some(([url]) => url === '/api/ai/actions/7/reject'),
    '拒绝 URL',
  )
  expect(apiFetch).toHaveBeenCalledWith('/api/ai/actions/7/reject', { method: 'POST' })
  await waitFor(() => !(host.textContent || '').includes(action.summary), '行已移除')
})

it('refreshKey 变化时重新拉取待确认动作', async () => {
  mockPendingAction()
  await render(9, 3)
  await waitFor(() => apiFetch.mock.calls.length === 1, '首次请求')
  await render(9, 4)
  await waitFor(
    () =>
      apiFetch.mock.calls.filter(([url]) => String(url).startsWith('/api/ai/actions?')).length === 2,
    '再次请求',
  )
})

it('加载失败时静默渲染为空且不崩溃', async () => {
  apiFetch.mockRejectedValue(new Error('network down'))
  await render()
  await waitFor(() => apiFetch.mock.calls.length > 0, '请求发出')
  await act(async () => {
    await Promise.resolve()
  })
  expect(host.textContent).toBe('')
  expect(host.querySelector('section')).toBeNull()
})
