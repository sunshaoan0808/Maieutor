import { act } from 'react'
import { afterEach, beforeEach, expect, it } from 'vitest'
import { createRoot, type Root } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { useLocaleStore } from '../../i18n'
import { TurnProcess } from './TurnProcess'
import { MemoryChips } from './MemoryChips'
import { ActionDraftCards } from './ActionDraftCards'

let root: Root
let host: HTMLDivElement
let client: QueryClient

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
})

afterEach(() => {
  act(() => root.unmount())
  host.remove()
  client.clear()
  useLocaleStore.getState().setLocale('zh-CN')
})

it('shows user-facing tool progress and limit reasons in English', async () => {
  act(() => useLocaleStore.getState().setLocale('en-US'))
  await act(async () => {
    root.render(<TurnProcess
      steps={[{ call_id: 'a', tool: 'search_notes', label: '查笔记', round: 2 }]}
      stopReason="max_rounds" active />)
  })
  expect(host.textContent).toContain('Searching Notes')
  expect(host.textContent).toContain('0/1 steps')
  expect(host.textContent).toContain('Tool step limit reached')
  expect(host.textContent).not.toContain('正在查笔记')
})

it('shows confirmation and dismissal in English without translating user memory text', async () => {
  act(() => useLocaleStore.getState().setLocale('en-US'))
  await act(async () => {
    root.render(
      <QueryClientProvider client={client}>
        <MemoryChips events={[{
          id: 1, memory_id: 2, value: '我喜欢举例',
          action: 'needs_confirmation', status: 'staged', review_status: 'staged',
        }]} />
      </QueryClientProvider>,
    )
  })
  expect(host.textContent).toContain('Memory awaiting confirmation')
  expect(host.textContent).toContain('Confirm')
  expect(host.textContent).toContain('Incorrect')
  expect(host.textContent).toContain('我喜欢举例')
})

it('shows draft review actions in English and Chinese when switching locale', async () => {
  const draft = {
    id: 13, conversation_id: 7, tool_call_id: 'c1',
    intent: 'create_note' as const,
    payload: { title: '概率', content: '基础知识' },
    status: 'pending' as const,
  }
  act(() => useLocaleStore.getState().setLocale('en-US'))
  await act(async () => {
    root.render(<ActionDraftCards drafts={[draft]} />)
  })
  expect(host.textContent).toContain('Create a note')
  expect(host.textContent).toContain('Confirm & save')
  expect(host.textContent).toContain('Dismiss')
  act(() => useLocaleStore.getState().setLocale('zh-CN'))
  expect(host.textContent).toContain('准备创建笔记')
  expect(host.textContent).toContain('确认写入')
})
