import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { TooltipProvider } from '../../ui'

const api = vi.hoisted(() => ({
  askSideThread: vi.fn(),
  askSideThreadStream: vi.fn(),
  settleSideThread: vi.fn(),
  patchSideThread: vi.fn(),
  convertSideThreadToAnki: vi.fn(),
  deleteSideThread: vi.fn(),
}))
vi.mock('../../services/sideThreadsApi', () => api)

const stuckApi = vi.hoisted(() => ({
  fetchStuckHints: vi.fn(),
}))
vi.mock('../../services/stuckHintsApi', () => stuckApi)

import { SideThreadDrawer } from './SideThreadDrawer'
import type { AskSideThreadStreamCallbacks, SideThreadItem } from '../../services/sideThreadsApi'

const baseThread: SideThreadItem = {
  id: 9,
  conversation_id: 2,
  material_id: null,
  term: 'KV Cache',
  source_excerpt: '解码阶段使用 KV Cache 避免重复计算',
  messages: [
    { role: 'user', content: 'KV Cache 存了啥？' },
    { role: 'assistant', content: '缓存历史 token 的 Key 和 Value 矩阵。' },
  ],
  confusion_point: null,
  resolution_summary: null,
  review_prompt: null,
  review_answer: null,
  distill_model: null,
  status: 'open',
  inject_main_context: true,
  anki_card_id: null,
  anki_dismissed: false,
  created_at: '2026-11-25T00:00:00Z',
  updated_at: '2026-11-25T00:00:00Z',
}

let host: HTMLDivElement
let root: Root

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  api.settleSideThread.mockReset().mockResolvedValue({
    ...baseThread,
    status: 'needs_review',
    confusion_point: '不清楚缓存张量',
    resolution_summary: '缓存历史 token 的 K/V 矩阵避免重复计算',
    review_prompt: 'KV Cache 缓存了哪两个矩阵？',
    review_answer: 'Key 和 Value 矩阵',
  })
  api.convertSideThreadToAnki.mockReset().mockResolvedValue({
    created: true,
    card: { id: 88, front: 'KV Cache 缓存了哪两个矩阵？', back: 'Key 和 Value 矩阵', tags: '概念盲点', note: '' },
    thread: { ...baseThread, status: 'needs_review', resolution_summary: '缓存 K/V 矩阵', anki_card_id: 88 },
  })
  stuckApi.fetchStuckHints.mockReset()
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
})

afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
})

it('settles side thread into summary and converts to an Anki card on click', async () => {
  let current = baseThread
  const onUpdated = vi.fn((next: SideThreadItem) => { current = next })
  const render = async () => {
    await act(async () => {
      root.render(
        <TooltipProvider>
          <SideThreadDrawer
            open
            active={current}
            threads={[current]}
            onSelect={vi.fn()}
            onUpdated={onUpdated}
            onDeleted={vi.fn()}
            onClose={vi.fn()}
          />
        </TooltipProvider>,
      )
    })
  }

  await render()
  expect(host.textContent).toContain('KV Cache')
  expect(host.textContent).toContain('懂了，整理沉淀')
  expect(host.textContent).toContain('加入复习盲点')
  const reviewBtn = [...host.querySelectorAll<HTMLButtonElement>('button')]
    .find(b => b.textContent?.includes('加入复习盲点'))!
  await act(async () => { reviewBtn.click(); await new Promise(r => setTimeout(r, 20)) })
  expect(api.settleSideThread).toHaveBeenCalledWith(9, { status: 'needs_review', inject_main_context: true })

  await render()
  expect(host.textContent).toContain('已沉淀摘要')
  expect(host.textContent).toContain('参考答案与原因：')
  expect(host.textContent).toContain('Key 和 Value 矩阵')
  expect(host.textContent).not.toContain('懂了，整理沉淀')
  expect(host.textContent).not.toContain('加入复习盲点')
  const ankiBtn = [...host.querySelectorAll<HTMLButtonElement>('button')]
    .find(b => b.textContent?.includes('一键制成记忆卡'))!
  await act(async () => { ankiBtn.click(); await new Promise(r => setTimeout(r, 20)) })
  expect(api.convertSideThreadToAnki).toHaveBeenCalledWith(9)
})

it('shows optimistic question, waiting state, streaming reply, stop control, and re-shows settle buttons', async () => {
  let current: SideThreadItem = {
    ...baseThread,
    status: 'resolved',
    resolution_summary: '已理清 KV Cache 的核心作用',
  }
  const onUpdated = vi.fn((next: SideThreadItem) => { current = next })
  let capturedCallbacks!: AskSideThreadStreamCallbacks
  api.askSideThreadStream.mockReset().mockImplementation(async (_id: number, _body: unknown, cbs: AskSideThreadStreamCallbacks) => {
    capturedCallbacks = cbs
  })

  const render = async () => {
    await act(async () => {
      root.render(
        <TooltipProvider>
          <SideThreadDrawer
            open
            active={current}
            threads={[current]}
            onSelect={vi.fn()}
            onUpdated={onUpdated}
            onDeleted={vi.fn()}
            onClose={vi.fn()}
          />
        </TooltipProvider>,
      )
    })
  }

  await render()
  expect(host.textContent).not.toContain('懂了，整理沉淀')

  const textarea = host.querySelector<HTMLTextAreaElement>('textarea')!
  expect(textarea).toBeTruthy()
  const setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')!.set!
  await act(async () => {
    setter.call(textarea, '那 GQA 怎么省显存？')
    textarea.dispatchEvent(new Event('input', { bubbles: true }))
  })
  await act(async () => {
    textarea.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true }))
  })

  expect(api.askSideThreadStream).toHaveBeenCalledWith(
    9,
    { question: '那 GQA 怎么省显存？', prefer_fast: true },
    expect.objectContaining({ onChunk: expect.any(Function), onThread: expect.any(Function), onDone: expect.any(Function) }),
  )
  // Optimistic user question & waiting status appear immediately before first token
  expect(host.textContent).toContain('那 GQA 怎么省显存？')
  expect(host.textContent).toContain('正在思考并生成回答…')
  expect(host.querySelector('button[aria-label="停止生成"]')).not.toBeNull()

  // Stream chunks arrive
  await act(async () => {
    capturedCallbacks.onChunk('多个 Query 头共享同一组 Key/Value 头。')
  })
  expect(host.textContent).toContain('多个 Query 头共享同一组 Key/Value 头。')
  expect(host.textContent).not.toContain('正在思考并生成回答…')

  await act(async () => {
    capturedCallbacks.onThread({
      ...current,
      status: 'open',
      messages: [
        ...current.messages,
        { role: 'user', content: '那 GQA 怎么省显存？' },
        { role: 'assistant', content: '多个 Query 头共享同一组 Key/Value 头。' },
      ],
    })
    capturedCallbacks.onDone()
  })

  await render()
  expect(host.textContent).toContain('懂了，整理沉淀')
  expect(host.textContent).toContain('加入复习盲点')
})

it('uses an auto-growing textarea up to 3 lines and respects Enter / Shift+Enter / IME', async () => {
  api.askSideThreadStream.mockReset()

  await act(async () => {
    root.render(
      <TooltipProvider>
        <SideThreadDrawer
          open
          active={baseThread}
          threads={[baseThread]}
          onSelect={vi.fn()}
          onUpdated={vi.fn()}
          onDeleted={vi.fn()}
          onClose={vi.fn()}
        />
      </TooltipProvider>,
    )
  })

  const textarea = host.querySelector<HTMLTextAreaElement>('textarea')!
  expect(textarea).toBeTruthy()
  expect(textarea.getAttribute('rows')).toBe('1')
  expect(host.querySelector('form input[type="text"]')).toBeNull()

  const valueSetter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')!.set!
  Object.defineProperty(textarea, 'scrollHeight', { configurable: true, get: () => 140 })

  await act(async () => {
    valueSetter.call(textarea, '第一行\n第二行\n第三行\n第四行')
    textarea.dispatchEvent(new Event('input', { bubbles: true }))
  })
  expect(textarea.style.overflowY).toBe('auto')
  expect(parseFloat(textarea.style.height)).toBeGreaterThan(0)
  expect(parseFloat(textarea.style.height)).toBeLessThan(140)

  // Shift+Enter does not submit
  await act(async () => {
    textarea.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', shiftKey: true, bubbles: true, cancelable: true }))
  })
  expect(api.askSideThreadStream).not.toHaveBeenCalled()

  // IME composing Enter does not submit
  await act(async () => {
    textarea.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', isComposing: true, bubbles: true, cancelable: true }))
  })
  expect(api.askSideThreadStream).not.toHaveBeenCalled()
})

it('shows stuck hints entry only when chapterId is provided, loads three hints, and fills starter into textarea', async () => {
  const hints = [
    { title: '理解偏了', why: '你把注意力权重和值向量混在一起了。', starter: '我理解是：' },
    { title: '还缺一块', why: '还没讲到缩放点积里的缩放因子。', starter: '这里是不是还缺：' },
    { title: '考考它', why: '试着用自己的话讲清 softmax 在做什么。', starter: '如果让我讲 softmax，我会说：' },
  ]
  stuckApi.fetchStuckHints.mockResolvedValue({ chapter_id: 42, hints })

  const render = async (chapterId?: number) => {
    await act(async () => {
      root.render(
        <TooltipProvider>
          <SideThreadDrawer
            open
            active={baseThread}
            chapterId={chapterId}
            threads={[baseThread]}
            onSelect={vi.fn()}
            onUpdated={vi.fn()}
            onDeleted={vi.fn()}
            onClose={vi.fn()}
          />
        </TooltipProvider>,
      )
    })
  }

  await render()
  expect(host.textContent).not.toContain('卡住了')
  expect(host.querySelector('button[aria-expanded]')).toBeNull()

  await render(42)
  const toggle = [...host.querySelectorAll<HTMLButtonElement>('button')]
    .find(b => b.textContent?.includes('卡住了'))!
  expect(toggle).toBeTruthy()

  await act(async () => {
    toggle.click()
    await Promise.resolve()
    await new Promise(r => setTimeout(r, 20))
  })
  expect(stuckApi.fetchStuckHints).toHaveBeenCalledWith(42)
  expect(host.textContent).toContain('理解偏了')
  expect(host.textContent).toContain('你把注意力权重和值向量混在一起了。')
  expect(host.textContent).toContain('「我理解是：」')
  expect(host.textContent).toContain('还缺一块')
  expect(host.textContent).toContain('考考它')

  const hintCard = [...host.querySelectorAll<HTMLButtonElement>('button')]
    .find(b => b.textContent?.includes('还缺一块'))!
  await act(async () => {
    hintCard.click()
    await new Promise(r => setTimeout(r, 20))
  })
  const textarea = host.querySelector<HTMLTextAreaElement>('textarea')!
  expect(textarea.value).toBe('这里是不是还缺：')
  expect(api.askSideThreadStream).not.toHaveBeenCalled()
})
