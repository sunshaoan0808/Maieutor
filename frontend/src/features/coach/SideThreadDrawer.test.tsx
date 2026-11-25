import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { TooltipProvider } from '../../ui'

const api = vi.hoisted(() => ({
  askSideThread: vi.fn(),
  settleSideThread: vi.fn(),
  patchSideThread: vi.fn(),
  convertSideThreadToAnki: vi.fn(),
  deleteSideThread: vi.fn(),
}))
vi.mock('../../services/sideThreadsApi', () => api)

import { SideThreadDrawer } from './SideThreadDrawer'
import type { SideThreadItem } from '../../services/sideThreadsApi'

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
  const reviewBtn = [...host.querySelectorAll<HTMLButtonElement>('button')]
    .find(b => b.textContent?.includes('加入复习盲点'))!
  await act(async () => { reviewBtn.click(); await new Promise(r => setTimeout(r, 20)) })
  expect(api.settleSideThread).toHaveBeenCalledWith(9, { status: 'needs_review', inject_main_context: true })

  await render()
  expect(host.textContent).toContain('已沉淀摘要')
  const ankiBtn = [...host.querySelectorAll<HTMLButtonElement>('button')]
    .find(b => b.textContent?.includes('一键制成记忆卡'))!
  await act(async () => { ankiBtn.click(); await new Promise(r => setTimeout(r, 20)) })
  expect(api.convertSideThreadToAnki).toHaveBeenCalledWith(9)
})
