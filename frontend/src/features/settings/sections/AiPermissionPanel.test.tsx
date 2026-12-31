import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { TooltipProvider, toast } from '../../../ui'
import { AiPermissionPanel } from './AiPermissionPanel'

const api = vi.hoisted(() => ({
  getAiPermission: vi.fn(),
  setAiPermission: vi.fn(),
  listPendingAiActions: vi.fn(),
  approveAiAction: vi.fn(),
  rejectAiAction: vi.fn(),
}))
vi.mock('../../../services/aiPermissionApi', () => api)

let root: Root
let host: HTMLDivElement
let client: QueryClient

const pendingAction = {
  id: 7,
  tool: 'record_practice_result',
  summary: '记录本次练习结果：正确 3 / 错误 1',
  created_at: '2026-12-12T08:00:00Z',
}

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  vi.resetAllMocks()
  api.getAiPermission.mockResolvedValue({ mode: 'readonly', updated_at: '2026-12-12T08:00:00Z' })
  api.setAiPermission.mockImplementation(async (mode: string) => ({ mode, updated_at: '2026-12-12T08:00:01Z' }))
  api.listPendingAiActions.mockResolvedValue([])
  api.approveAiAction.mockResolvedValue({ status: 'approved', result: {} })
  api.rejectAiAction.mockResolvedValue({ status: 'rejected' })
  vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} })
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
})

afterEach(() => {
  act(() => {
    toast.dismiss()
    root.unmount()
  })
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
          <AiPermissionPanel />
        </TooltipProvider>
      </QueryClientProvider>,
    )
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

function radios() {
  return Array.from(host.querySelectorAll<HTMLButtonElement>('[role="radio"]'))
}

function radio(label: string) {
  return radios().find(item => item.textContent?.includes(label))!
}

function button(label: string) {
  return Array.from(host.querySelectorAll<HTMLButtonElement>('button')).find(item => item.textContent?.trim() === label)!
}

async function click(element: HTMLElement) {
  await act(async () => {
    element.click()
    await Promise.resolve()
    await Promise.resolve()
  })
}

it('首屏渲染三档，默认只读被选中', async () => {
  await render()
  await waitFor(() => radios().length === 3, '三档权限')
  expect(radios().map(item => item.textContent?.slice(0, 2))).toEqual(['只读', '需确', '可管'])
  expect(radio('只读').getAttribute('aria-checked')).toBe('true')
  expect(radio('需确认').getAttribute('aria-checked')).toBe('false')
  expect(radio('可管理').getAttribute('aria-checked')).toBe('false')
})

it('点击需确认会调用 setAiPermission 并切换选中态', async () => {
  await render()
  await waitFor(() => radios().length === 3, '三档权限')
  await click(radio('需确认'))
  await waitFor(() => api.setAiPermission.mock.calls.length > 0, '保存权限')
  expect(api.setAiPermission).toHaveBeenCalledWith('confirm')
  await waitFor(() => radio('需确认').getAttribute('aria-checked') === 'true', '选中需确认')
  expect(radio('只读').getAttribute('aria-checked')).toBe('false')
})

it('渲染待确认动作的摘要和工具名', async () => {
  api.listPendingAiActions.mockResolvedValue([pendingAction])
  await render()
  await waitFor(() => (host.textContent || '').includes(pendingAction.summary), '动作摘要')
  expect(host.textContent).toContain('record_practice_result')
})

it('批准后调用接口并从列表移除该行', async () => {
  api.listPendingAiActions.mockResolvedValue([pendingAction])
  await render()
  await waitFor(() => (host.textContent || '').includes(pendingAction.summary), '动作摘要')
  await click(button('批准'))
  await waitFor(() => api.approveAiAction.mock.calls.length > 0, '批准接口')
  expect(api.approveAiAction).toHaveBeenCalledWith(pendingAction.id)
  await waitFor(() => !(host.textContent || '').includes(pendingAction.summary), '行已移除')
})

it('批准遇到 409 时提示这条已被处理并刷新列表', async () => {
  api.listPendingAiActions.mockResolvedValue([pendingAction])
  api.approveAiAction.mockRejectedValue(Object.assign(new Error('conflict'), { status: 409 }))
  await render()
  await waitFor(() => (host.textContent || '').includes(pendingAction.summary), '动作摘要')
  await click(button('批准'))
  await waitFor(() => (host.textContent || '').includes('这条已被处理'), '409 提示')
  expect(api.listPendingAiActions.mock.calls.length).toBeGreaterThanOrEqual(2)
})

it('列表加载失败显示重试按钮，点击后重新请求', async () => {
  api.listPendingAiActions
    .mockRejectedValueOnce(new Error('network down'))
    .mockResolvedValueOnce([])
  await render()
  await waitFor(() => (host.textContent || '').includes('待确认动作暂时无法读取'), '加载失败提示')
  const retry = button('重试')
  expect(retry).toBeTruthy()
  await click(retry)
  await waitFor(() => (host.textContent || '').includes('暂无待确认动作'), '重试后空态')
  expect(api.listPendingAiActions.mock.calls.length).toBeGreaterThanOrEqual(2)
})

it('空列表显示暂无待确认动作', async () => {
  await render()
  await waitFor(() => (host.textContent || '').includes('暂无待确认动作'), '空态文案')
})
