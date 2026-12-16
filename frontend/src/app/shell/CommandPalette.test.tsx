import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { MemoryRouter } from 'react-router-dom'
import { QueryClient, QueryClientProvider, type InfiniteData } from '@tanstack/react-query'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { Conversation } from '../../services/conversationApi'
import { useLocaleStore } from '../../i18n'
import { qk } from '../queryClient'
import { CommandPalette } from './CommandPalette'
import { useShell } from './shellStore'

let host: HTMLDivElement
let root: Root
let client: QueryClient

function makeConv(id: number, overrides: Partial<Conversation> = {}): Conversation {
  return {
    id,
    title: `对话 ${id}`,
    project_id: null,
    is_pinned: false,
    is_archived: false,
    summary: null,
    created_at: '2026-11-15T10:00:00Z',
    updated_at: '2026-11-15T10:00:00Z',
    ...overrides,
  }
}

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} })
  Element.prototype.scrollIntoView = vi.fn()
  useLocaleStore.getState().setLocale('zh-CN')
  useShell.setState({ commandOpen: true })
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
})

afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
  client.clear()
  useShell.setState({ commandOpen: false })
  useLocaleStore.getState().setLocale('zh-CN')
  vi.unstubAllGlobals()
})

async function renderPalette() {
  await act(async () => {
    root.render(
      <MemoryRouter>
        <QueryClientProvider client={client}>
          <CommandPalette />
        </QueryClientProvider>
      </MemoryRouter>,
    )
  })
}

function setSearchInput(value: string) {
  const input = document.body.querySelector<HTMLInputElement>('input[role="combobox"]')!
  const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!
  setter.call(input, value)
  input.dispatchEvent(new Event('input', { bubbles: true }))
}

it('flattens, deduplicates, excludes archived, and caps InfiniteData recent conversations at 8', async () => {
  const pages: InfiniteData<Conversation[]> = {
    pages: [
      [
        makeConv(1, { title: '第一页对话 A' }),
        makeConv(2, { title: '已归档对话', is_archived: true }),
        makeConv(3, { title: '第一页对话 B' }),
        makeConv(4, { title: '第一页对话 C' }),
        makeConv(5, { title: '第一页对话 D' }),
      ],
      [
        makeConv(3, { title: '重复的对话 B' }),
        makeConv(6, { title: '第二页对话 E' }),
        makeConv(7, { title: '第二页对话 F' }),
        makeConv(8, { title: '第二页对话 G' }),
        makeConv(9, { title: '第二页对话 H' }),
        makeConv(10, { title: '超出上限的对话 I' }),
      ],
    ],
    pageParams: [0, 5],
  }
  client.setQueryData(qk.sidebarRecentConversations, pages)

  await renderPalette()

  const convOptions = [...document.body.querySelectorAll<HTMLButtonElement>('button[id^="cmd-c-"]')]
  expect(convOptions).toHaveLength(8)
  expect(convOptions.map(el => el.id)).toEqual([
    'cmd-c-1',
    'cmd-c-3',
    'cmd-c-4',
    'cmd-c-5',
    'cmd-c-6',
    'cmd-c-7',
    'cmd-c-8',
    'cmd-c-9',
  ])
  expect(document.body.textContent).not.toContain('已归档对话')
  expect(document.body.textContent).not.toContain('超出上限的对话 I')
})

it('supports plain Conversation[] arrays stored directly in the recent conversations cache', async () => {
  client.setQueryData(qk.sidebarRecentConversations, [
    makeConv(11, { title: '数组缓存对话' }),
  ])

  await renderPalette()

  const option = document.body.querySelector<HTMLButtonElement>('#cmd-c-11')
  expect(option).not.toBeNull()
  expect(option!.textContent).toContain('数组缓存对话')
})

it('prioritizes exact destinations, leaves IME keys alone and offers a tappable draft fallback', async () => {
  await renderPalette()
  const input = document.querySelector<HTMLInputElement>('[role="combobox"]')!
  await act(async () => setSearchInput('笔记'))
  expect(input.getAttribute('aria-activedescendant')).toBe('cmd-p-/notes')
  await act(async () => {
    for (const key of ['ArrowDown', 'Enter']) {
      input.dispatchEvent(new KeyboardEvent('keydown', { key, isComposing: true, bubbles: true }))
    }
  })
  expect(useShell.getState().commandOpen).toBe(true)
  expect(input.getAttribute('aria-activedescendant')).toBe('cmd-p-/notes')
  await act(async () => setSearchInput('割线为什么会变成切线？'))
  expect(input.getAttribute('aria-activedescendant')).toBe('cmd-draft')
  expect(document.querySelector('button[role="option"]')?.textContent).toContain('带到教练输入框')
  await act(async () => document.querySelector<HTMLButtonElement>('[aria-label="清除搜索"]')!.click())
  expect(input.value).toBe('')
  expect(document.activeElement).toBe(input)
})

it('matches English group names case-insensitively when searching', async () => {
  useLocaleStore.getState().setLocale('en-US')
  client.setQueryData<InfiniteData<Conversation[]>>(qk.sidebarRecentConversations, {
    pages: [[makeConv(21, { title: 'Kernel notes' })]],
    pageParams: [0],
  })

  await renderPalette()

  await act(async () => setSearchInput('recent chats'))
  const recentOptions = [...document.body.querySelectorAll<HTMLButtonElement>('button[role="option"]')]
  expect(recentOptions.some(el => el.id === 'cmd-c-21')).toBe(true)

  await act(async () => setSearchInput('ACTIONS'))
  const actionOptions = [...document.body.querySelectorAll<HTMLButtonElement>('button[role="option"]')]
  expect(actionOptions.some(el => el.id === 'cmd-a-ask')).toBe(true)
})
