import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { TooltipProvider } from '../../../ui'
import { useLocaleStore } from '../../../i18n'
import { ApiRequestError } from '../../../services/apiClient'
import { setApiSessionUser } from '../../../services/sessionScope'
import type { ExternalMcpServerItem } from '../../../services/externalMcpApi'
import { ExternalMcpServersSection } from './ExternalMcpServersSection'

const api = vi.hoisted(() => ({
  listExternalMcpServers: vi.fn(),
  createExternalMcpServer: vi.fn(),
  updateExternalMcpServer: vi.fn(),
  deleteExternalMcpServer: vi.fn(),
  syncExternalMcpServer: vi.fn(),
}))

vi.mock('../../../services/externalMcpApi', () => api)

const CONNECTED_SERVER: ExternalMcpServerItem = {
  id: 11,
  name: 'Obsidian 笔记库',
  slug: 'obsidian',
  transport: 'streamable_http',
  url: 'https://notes.example.com/mcp',
  auth_header_name: 'Authorization',
  has_auth_token: true,
  enabled: true,
  tool_policy: 'read_only',
  tools: [
    { name: 'search_notes', description: 'Search markdown notes', read_only: true },
    { name: 'read_note', description: 'Read a single note', read_only: true },
  ],
  tool_count: 2,
  last_status: 'ok',
  last_error: null,
  last_synced_at: '2026-12-29T02:00:00Z',
}

const PENDING_SERVER: ExternalMcpServerItem = {
  id: 12,
  name: 'GitHub Docs',
  slug: 'github-docs',
  transport: 'sse',
  url: 'https://docs.example.com/sse',
  auth_header_name: 'Authorization',
  has_auth_token: false,
  enabled: false,
  tool_policy: 'allow_all',
  tools: [],
  tool_count: 0,
  last_status: null,
  last_error: null,
  last_synced_at: null,
}

const FAILED_SERVER: ExternalMcpServerItem = {
  id: 13,
  name: 'Broken MCP',
  slug: 'broken-mcp',
  transport: 'streamable_http',
  url: 'https://broken.example.com/mcp',
  auth_header_name: 'X-API-Key',
  has_auth_token: true,
  enabled: true,
  tool_policy: 'read_only',
  tools: [],
  tool_count: 0,
  last_status: 'error',
  last_error: '401 Unauthorized',
  last_synced_at: '2026-12-29T01:30:00Z',
}

let root: Root
let host: HTMLDivElement
let qc: QueryClient

const settle = () => act(async () => { await new Promise(resolve => setTimeout(resolve, 0)) })

const within = (scope: ParentNode, text: string, selector = 'button') =>
  [...scope.querySelectorAll<HTMLElement>(selector)].find(el => el.textContent?.trim() === text)

function setInputValue(input: HTMLInputElement, value: string) {
  const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!
  setter.call(input, value)
  input.dispatchEvent(new Event('input', { bubbles: true }))
}

async function chooseSelectOption(ariaLabel: string, optionLabel: string) {
  const trigger = host.querySelector<HTMLButtonElement>(`[aria-label="${ariaLabel}"]`)!
  expect(trigger, `missing select ${ariaLabel}`).toBeTruthy()
  await act(async () => {
    trigger.focus()
    trigger.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowDown', bubbles: true }))
    await Promise.resolve()
    await Promise.resolve()
  })
  const option = [...document.body.querySelectorAll<HTMLElement>('[role="option"]')].find(
    el => el.textContent?.includes(optionLabel),
  )
  expect(option, `missing option ${optionLabel}`).toBeTruthy()
  await act(async () => {
    option!.click()
    await Promise.resolve()
    await Promise.resolve()
  })
}

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} })
  Object.defineProperty(HTMLElement.prototype, 'scrollIntoView', { configurable: true, value: vi.fn() })
  Object.values(api).forEach(fn => fn.mockReset())
  api.listExternalMcpServers.mockResolvedValue([])
  useLocaleStore.getState().setLocale('zh-CN')
  setApiSessionUser(1)
  qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
})

afterEach(() => {
  act(() => root.unmount())
  host.remove()
  document.querySelectorAll('[data-radix-portal]').forEach(node => node.remove())
  qc.clear()
  vi.unstubAllGlobals()
  setApiSessionUser(null)
  useLocaleStore.getState().setLocale('zh-CN')
})

async function render(key = 1) {
  await act(async () => root.render(
    <QueryClientProvider client={qc}>
      <TooltipProvider>
        <ExternalMcpServersSection key={key} />
      </TooltipProvider>
    </QueryClientProvider>,
  ))
  await settle()
  await settle()
}

it('shows empty state and lets users add a new external MCP server via compact inline form', async () => {
  api.listExternalMcpServers
    .mockResolvedValueOnce([])
    .mockResolvedValueOnce([CONNECTED_SERVER])
  api.createExternalMcpServer.mockResolvedValue(CONNECTED_SERVER)

  await render()
  expect(host.textContent).toContain('主教练连接的外部工具 (MCP)')
  expect(host.textContent).toContain('还没有连接外部 MCP 工具')

  await act(async () => within(host, '添加外部 MCP')!.click())
  await settle()

  const nameInput = host.querySelector<HTMLInputElement>('#mx-ext-mcp-name')!
  const urlInput = host.querySelector<HTMLInputElement>('#mx-ext-mcp-url')!
  const tokenInput = host.querySelector<HTMLInputElement>('#mx-ext-mcp-token')!
  const headerInput = host.querySelector<HTMLInputElement>('#mx-ext-mcp-header')!

  await act(async () => {
    setInputValue(nameInput, 'Notion 知识库')
    setInputValue(urlInput, 'https://mcp.notion.so/sse')
    setInputValue(tokenInput, 'secret_tok_123')
    setInputValue(headerInput, 'X-Notion-Auth')
  })
  await chooseSelectOption('传输协议', 'SSE')
  await chooseSelectOption('工具权限', '允许读写工具')

  await act(async () => {
    host.querySelector('form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }))
  })
  await settle()
  await settle()

  expect(api.createExternalMcpServer).toHaveBeenCalledWith(
    {
      name: 'Notion 知识库',
      url: 'https://mcp.notion.so/sse',
      transport: 'sse',
      tool_policy: 'allow_all',
      auth_token: 'secret_tok_123',
      auth_header_name: 'X-Notion-Auth',
    },
    expect.anything(),
  )
  expect(host.querySelector('#mx-ext-mcp-name')).toBeNull()
  expect(host.textContent).toContain('Obsidian 笔记库')
})

it('displays connected, pending, and failed status badges and expands discovered tools', async () => {
  api.listExternalMcpServers.mockResolvedValue([CONNECTED_SERVER, PENDING_SERVER, FAILED_SERVER])
  await render()

  const text = host.textContent ?? ''
  expect(text).toContain('已连接 · 2 个工具')
  expect(text).toContain('待测试')
  expect(text).toContain('连接失败')
  expect(text).toContain('401 Unauthorized')
  expect(host.querySelector('[data-mcp-tools="11"]')).toBeNull()

  await act(async () => within(host, '查看工具 (2)')!.click())
  await settle()

  const toolsEl = host.querySelector('[data-mcp-tools="11"]')!
  expect(toolsEl).toBeTruthy()
  expect(toolsEl.textContent).toContain('search_notes')
  expect(toolsEl.textContent).toContain('read_note')

  await act(async () => within(host, '收起工具')!.click())
  await settle()
  expect(host.querySelector('[data-mcp-tools="11"]')).toBeNull()
})

it('toggles enabled switch, syncs tools, and confirms before deleting a server', async () => {
  api.listExternalMcpServers.mockResolvedValue([CONNECTED_SERVER])
  api.updateExternalMcpServer.mockResolvedValue({ ...CONNECTED_SERVER, enabled: false })
  api.syncExternalMcpServer.mockResolvedValue(CONNECTED_SERVER)
  api.deleteExternalMcpServer.mockResolvedValue({ ok: true })

  await render()

  const toggle = host.querySelector<HTMLButtonElement>('[role="switch"][aria-label="启用 Obsidian 笔记库"]')!
  expect(toggle.getAttribute('aria-checked')).toBe('true')
  await act(async () => toggle.click())
  await settle()
  expect(api.updateExternalMcpServer).toHaveBeenCalledWith(11, { enabled: false }, expect.anything())

  await act(async () => within(host, '同步工具')!.click())
  await settle()
  expect(api.syncExternalMcpServer).toHaveBeenCalledWith(11, expect.anything())

  await act(async () => within(host, '删除')!.click())
  await settle()
  expect(api.deleteExternalMcpServer).not.toHaveBeenCalled()

  const dialog = document.body.querySelector('[role="alertdialog"]')!
  expect(dialog.textContent).toContain('删除外部工具「Obsidian 笔记库」？')
  await act(async () => within(dialog, '删除')!.click())
  await settle()
  expect(api.deleteExternalMcpServer).toHaveBeenCalledWith(11, expect.anything())
})

it('fails gracefully when the backend returns 404 or a network error', async () => {
  api.listExternalMcpServers.mockRejectedValueOnce(new ApiRequestError('Not Found', { status: 404 }))
  await render(1)
  expect(host.textContent?.trim()).toBe('')

  api.listExternalMcpServers
    .mockRejectedValueOnce(new ApiRequestError('暂时连不上服务器，请稍后重试', { code: 'NETWORK_ERROR' }))
    .mockResolvedValueOnce([CONNECTED_SERVER])
  await render(2)
  expect(host.textContent).toContain('暂时无法读取外部 MCP 工具')

  await act(async () => within(host, '重试')!.click())
  await settle()
  await settle()
  expect(host.textContent).toContain('Obsidian 笔记库')
})

it('isolates cached server lists across account switches and supports English locale', async () => {
  useLocaleStore.getState().setLocale('en-US')
  api.listExternalMcpServers
    .mockResolvedValueOnce([CONNECTED_SERVER])
    .mockResolvedValueOnce([])
  await render(1)
  expect(host.textContent).toContain('External tools for Coach (MCP)')
  expect(host.textContent).toContain('Connected · 2 tools')

  setApiSessionUser(2)
  await render(2)
  expect(host.textContent).not.toContain('Obsidian 笔记库')
  expect(host.textContent).toContain('No external MCP tools yet')
})
