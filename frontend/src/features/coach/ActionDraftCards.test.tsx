import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { TooltipProvider } from '../../ui'
import { useLocaleStore } from '../../i18n'
import { qk } from '../../app/queryClient'
import type { ChatActionDraft } from '../../services/chatApi'
import { ActionDraftCards } from './ActionDraftCards'

const mocks = vi.hoisted(() => ({
  apiFetch: vi.fn(),
  syncAll: vi.fn(),
}))

vi.mock('../../services/apiClient', () => ({
  apiFetch: mocks.apiFetch,
}))

vi.mock('../../sync/SyncEngine', () => ({
  syncEngine: { syncAll: mocks.syncAll },
}))

let root: Root
let host: HTMLDivElement
let qc: QueryClient

function flush() {
  return act(async () => {
    await new Promise(resolve => setTimeout(resolve, 0))
  })
}

async function renderCards(drafts: ChatActionDraft[]) {
  await act(async () => {
    root.render(
      <QueryClientProvider client={qc}>
        <TooltipProvider>
          <ActionDraftCards drafts={drafts} />
        </TooltipProvider>
      </QueryClientProvider>,
    )
  })
}

function findButtons(label: string) {
  return [...document.querySelectorAll('button')].filter(btn => btn.textContent?.includes(label))
}

function setFieldValue(el: HTMLInputElement | HTMLTextAreaElement, value: string) {
  const proto = el instanceof HTMLTextAreaElement ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype
  const setter = Object.getOwnPropertyDescriptor(proto, 'value')?.set
  setter?.call(el, value)
  el.dispatchEvent(new Event('input', { bubbles: true }))
}

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  useLocaleStore.getState().setLocale('zh-CN')
  mocks.apiFetch.mockReset()
  mocks.syncAll.mockReset().mockResolvedValue(undefined)
  qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
})

afterEach(() => {
  act(() => root.unmount())
  host.remove()
  qc.clear()
  useLocaleStore.getState().setLocale('zh-CN')
})

describe('ActionDraftCards', () => {
  it('renders human-readable structured previews instead of raw JSON for all write intents', async () => {
    const drafts: ChatActionDraft[] = [
      {
        id: 1,
        conversation_id: 9,
        tool_call_id: 'tc-note',
        intent: 'create_note',
        payload: { title: '换元积分法', content: '换元后同步更新积分上下限。', note_type: 'method', tags: ['高数', '微积分'] },
        status: 'pending',
      },
      {
        id: 2,
        conversation_id: 9,
        tool_call_id: 'tc-goal',
        intent: 'create_goal_tasks',
        payload: {
          goal_title: '两周掌握数据库索引',
          tasks: [{ title: '手画 B+ 树分裂过程', task_type: 'practice', planned_date: '2026-11-30' }],
        },
        status: 'pending',
      },
      {
        id: 3,
        conversation_id: 9,
        tool_call_id: 'tc-plan',
        intent: 'add_daily_plan_items',
        payload: {
          date: '2026-11-29',
          items: [{ title: '复盘聚簇索引', task_type: 'review' }],
        },
        status: 'pending',
      },
      {
        id: 4,
        conversation_id: 9,
        tool_call_id: 'tc-cards',
        intent: 'create_review_cards',
        payload: {
          cards: [{ front: '什么是回表？', back: '通过二级索引查主键后再查聚簇索引', tags: 'MySQL' }],
        },
        status: 'pending',
      },
      {
        id: 5,
        conversation_id: 9,
        tool_call_id: 'auto_wrong:1',
        intent: 'add_wrong_question',
        payload: {
          content: '为什么最左前缀遇到范围查询后会停止？',
          knowledge_point: '联合索引',
          answer: '范围列右侧的值在 B+ 树中不再全局有序',
          explanation: '上次把等值查询和范围查询混为一谈',
        },
        status: 'pending',
      },
    ]

    await renderCards(drafts)

    const text = host.textContent || ''
    expect(text).toContain('换元积分法')
    expect(text).toContain('换元后同步更新积分上下限')
    expect(text).toContain('#高数')
    expect(text).toContain('两周掌握数据库索引')
    expect(text).toContain('手画 B+ 树分裂过程')
    expect(text).toContain('计划日期：2026-11-29')
    expect(text).toContain('复盘聚簇索引')
    expect(text).toContain('共 1 张复习卡')
    expect(text).toContain('什么是回表？')
    expect(text).toContain('通过二级索引查主键后再查聚簇索引')
    expect(text).toContain('联合索引')
    expect(text).toContain('为什么最左前缀遇到范围查询后会停止？')
    expect(text).toContain('对话后自动发现')
    // Must never leak raw JSON payload strings
    expect(text).not.toContain('"content":')
    expect(text).not.toContain('"cards":')
    expect(text).not.toContain('"knowledge_point":')
  })

  it('invalidates matching React Query keys and triggers syncEngine.syncAll() after confirmation', async () => {
    const invalidateSpy = vi.spyOn(qc, 'invalidateQueries')
    const wrongDraft: ChatActionDraft = {
      id: 21,
      conversation_id: 9,
      tool_call_id: 'tc-wq',
      intent: 'add_wrong_question',
      payload: { content: 'TCP 为什么需要三次握手？', knowledge_point: '网络基础' },
      status: 'pending',
    }
    mocks.apiFetch.mockResolvedValueOnce({ ...wrongDraft, status: 'confirmed' })

    await renderCards([wrongDraft])
    await act(async () => {
      findButtons('确认写入')[0].click()
    })
    await flush()

    expect(mocks.apiFetch).toHaveBeenCalledWith(
      '/api/chat/action-drafts/21/confirm',
      expect.objectContaining({ method: 'POST' }),
    )
    expect(mocks.syncAll).toHaveBeenCalledTimes(1)
    const keys = invalidateSpy.mock.calls.map(call => call[0]?.queryKey)
    expect(keys).toContainEqual(qk.wrongQuestions)
    expect(keys).toContainEqual(qk.reviewDue)
    expect(keys).toContainEqual(qk.dashboard)
    expect(keys).toContainEqual(qk.dayProgress)
    expect(host.textContent).toContain('已写入')
  })

  it('prevents duplicate POSTs on rapid double-click via per-draft concurrency lock without blocking sibling drafts', async () => {
    let resolveFirst!: (val: ChatActionDraft) => void
    const d1: ChatActionDraft = {
      id: 31,
      conversation_id: 9,
      tool_call_id: 'tc-1',
      intent: 'create_note',
      payload: { title: '笔记一', content: '内容一' },
      status: 'pending',
    }
    const d2: ChatActionDraft = {
      id: 32,
      conversation_id: 9,
      tool_call_id: 'tc-2',
      intent: 'create_review_cards',
      payload: { cards: [{ front: 'Q', back: 'A' }] },
      status: 'pending',
    }
    mocks.apiFetch.mockImplementationOnce(() => new Promise(r => { resolveFirst = r }))
    mocks.apiFetch.mockResolvedValueOnce({ ...d2, status: 'confirmed' })

    await renderCards([d1, d2])
    const confirmBtns = findButtons('确认写入')
    expect(confirmBtns).toHaveLength(2)

    // Double-click draft #1 synchronously before React re-renders
    act(() => {
      confirmBtns[0].click()
      confirmBtns[0].click()
    })
    expect(mocks.apiFetch).toHaveBeenCalledTimes(1)
    expect(mocks.apiFetch).toHaveBeenCalledWith('/api/chat/action-drafts/31/confirm', expect.any(Object))

    // Draft #1 soft-locks via aria-busy + aria-disabled (keeping focus), while draft #2 stays enabled
    const updatedConfirmBtns = findButtons('确认写入')
    expect(updatedConfirmBtns[0].getAttribute('aria-busy')).toBe('true')
    expect(updatedConfirmBtns[0].getAttribute('aria-disabled')).toBe('true')
    expect(updatedConfirmBtns[1].getAttribute('aria-busy')).not.toBe('true')
    expect(updatedConfirmBtns[1].disabled).toBe(false)

    // Clicking soft-locked draft #1 again must still never fire a duplicate POST
    await act(async () => {
      updatedConfirmBtns[0].click()
    })
    expect(mocks.apiFetch).toHaveBeenCalledTimes(1)

    await act(async () => {
      updatedConfirmBtns[1].click()
    })
    expect(mocks.apiFetch).toHaveBeenCalledTimes(2)

    await act(async () => {
      resolveFirst({ ...d1, status: 'confirmed' })
    })
    await flush()
    expect(mocks.syncAll).toHaveBeenCalledTimes(2)
  })

  it('opens structured form edit dialogs for review cards and wrong questions instead of raw JSON editors', async () => {
    const cardsDraft: ChatActionDraft = {
      id: 41,
      conversation_id: 9,
      tool_call_id: 'tc-cards-edit',
      intent: 'create_review_cards',
      payload: { cards: [{ front: '旧正面', back: '旧背面', tags: '算法' }] },
      status: 'pending',
    }
    mocks.apiFetch.mockResolvedValueOnce({ ...cardsDraft, status: 'confirmed' })

    await renderCards([cardsDraft])
    const editBtn = host.querySelector<HTMLButtonElement>('button[aria-label="编辑后写入"]')
    expect(editBtn).not.toBeNull()
    await act(async () => {
      editBtn!.click()
    })

    const frontInput = document.getElementById('rc-front-0') as HTMLTextAreaElement | null
    const backInput = document.getElementById('rc-back-0') as HTMLTextAreaElement | null
    expect(frontInput).not.toBeNull()
    expect(backInput).not.toBeNull()
    expect(document.querySelector('[aria-label="草案 JSON 内容"]')).toBeNull()

    await act(async () => {
      setFieldValue(frontInput!, '新正面问题')
      setFieldValue(backInput!, '新背面答案')
    })

    await act(async () => {
      findButtons('确认写入修改稿')[0].click()
    })
    await flush()

    expect(mocks.apiFetch).toHaveBeenCalledWith('/api/chat/action-drafts/41/confirm', {
      method: 'POST',
      body: JSON.stringify({
        payload: {
          cards: [{ front: '新正面问题', back: '新背面答案', tags: '算法' }],
        },
      }),
    })
  })

  it('supports editorial dismiss and sticky GlassCapsule batch confirmation across multiple drafts', async () => {
    const d1: ChatActionDraft = {
      id: 51,
      conversation_id: 9,
      tool_call_id: 'tc-batch-1',
      intent: 'create_note',
      payload: { title: '草案 A', content: '内容 A' },
      status: 'pending',
    }
    const d2: ChatActionDraft = {
      id: 52,
      conversation_id: 9,
      tool_call_id: 'tc-batch-2',
      intent: 'create_note',
      payload: { title: '草案 B', content: '内容 B' },
      status: 'pending',
    }
    mocks.apiFetch.mockResolvedValueOnce({ ...d1, status: 'dismissed' })

    await renderCards([d1, d2])
    const batchRegion = host.querySelector('[role="region"][aria-label="批量确认草案"]')
    expect(batchRegion).not.toBeNull()
    expect(batchRegion?.textContent).toContain('全部确认（2 项）')

    const dismissBtns = findButtons('略过')
    expect(dismissBtns).toHaveLength(2)
    await act(async () => {
      dismissBtns[0].click()
    })
    await flush()

    expect(mocks.apiFetch).toHaveBeenCalledWith('/api/chat/action-drafts/51/dismiss', { method: 'POST' })
    expect(host.textContent).toContain('已放弃')
    // Batch bar disappears once fewer than 2 pending drafts remain
    expect(host.querySelector('[role="region"][aria-label="批量确认草案"]')).toBeNull()
  })
})
