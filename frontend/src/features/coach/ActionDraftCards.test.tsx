import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { TooltipProvider } from '../../ui'
import { useLocaleStore } from '../../i18n'
import { setAppNavigate } from '../../app/appNavigation'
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
  setAppNavigate(null)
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

  it('renders, edits, confirms import_material draft and displays offline image badge + material link', async () => {
    const navSpy = vi.fn()
    setAppNavigate(navSpy)
    const invalidateSpy = vi.spyOn(qc, 'invalidateQueries')

    const urlDraft: ChatActionDraft = {
      id: 61,
      conversation_id: 9,
      tool_call_id: 'tc-import-url',
      intent: 'import_material',
      payload: {
        mode: 'url',
        title: 'Raft 共识算法原理解析',
        url: 'https://example.com/raft-guide',
        folder_path: '分布式系统/共识',
      },
      status: 'pending',
    }
    const mdDraft: ChatActionDraft = {
      id: 62,
      conversation_id: 9,
      tool_call_id: 'tc-import-md',
      intent: 'import_material',
      payload: {
        mode: 'markdown',
        title: '线性代数特征值讲义',
        content: '# 特征值与特征向量\n若 Av = λv，则 λ 为矩阵 A 的特征值。',
      },
      status: 'pending',
    }

    mocks.apiFetch.mockResolvedValueOnce({
      ...urlDraft,
      status: 'confirmed',
      payload: {
        ...urlDraft.payload,
        title: 'Raft 精讲笔记',
        folder_path: '后端架构/分布式',
      },
      result: {
        status: 'created',
        intent: 'import_material',
        created: {
          material: {
            id: 88,
            title: 'Raft 精讲笔记',
            folder_path: '后端架构/分布式',
            localized_image_count: 3,
            failed_image_count: 0,
          },
        },
        route: '/materials/88',
      },
    })

    await renderCards([urlDraft, mdDraft])
    const text = host.textContent || ''
    expect(text).toContain('准备收入资料库')
    expect(text).toContain('网址图文离线剪藏')
    expect(text).toContain('讲义整理入库')
    expect(text).toContain('Raft 共识算法原理解析')
    expect(text).toContain('分布式系统/共识')
    expect(text).toContain('https://example.com/raft-guide')
    expect(text).toContain('线性代数特征值讲义')
    expect(text).toContain('特征值与特征向量')
    expect(findButtons('确认收入资料库')).toHaveLength(2)

    // Edit title & folder_path via ImportMaterialDraftDialog
    const editBtn = host.querySelector<HTMLButtonElement>('[data-draft-id="61"] button[aria-label="编辑后写入"]')
    expect(editBtn).not.toBeNull()
    await act(async () => {
      editBtn!.click()
    })

    const titleInput = document.getElementById('im-title') as HTMLInputElement | null
    const folderInput = document.getElementById('im-folder') as HTMLInputElement | null
    expect(titleInput).not.toBeNull()
    expect(folderInput).not.toBeNull()

    await act(async () => {
      setFieldValue(titleInput!, 'Raft 精讲笔记')
      setFieldValue(folderInput!, '后端架构/分布式')
    })

    await act(async () => {
      findButtons('确认写入修改稿')[0].click()
    })
    await flush()

    expect(mocks.apiFetch).toHaveBeenCalledWith('/api/chat/action-drafts/61/confirm', {
      method: 'POST',
      body: JSON.stringify({
        payload: {
          mode: 'url',
          title: 'Raft 精讲笔记',
          url: 'https://example.com/raft-guide',
          folder_path: '后端架构/分布式',
        },
      }),
    })
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: qk.materials })
    expect(host.textContent).toContain('已收入资料库')
    expect(host.textContent).toContain('已离线保存 3 张配图')

    const openBtn = findButtons('打开资料')[0]
    expect(openBtn).toBeDefined()
    act(() => {
      openBtn.click()
    })
    expect(navSpy).toHaveBeenCalledWith('/materials?id=88')
  })

  it('renders and confirms add_concept_links draft with localized relations and /graph link', async () => {
    const navSpy = vi.fn()
    setAppNavigate(navSpy)
    const invalidateSpy = vi.spyOn(qc, 'invalidateQueries')

    const draft: ChatActionDraft = {
      id: 71,
      conversation_id: 9,
      tool_call_id: 'tc-concepts',
      intent: 'add_concept_links',
      payload: {
        concepts: [
          { name: 'MVCC', summary: '多版本并发控制机制', domain: '数据库' },
          { name: 'Undo Log', summary: '记录行版本历史用于回滚与快照读' },
          { name: '间隙锁', summary: '防止幻读的范围锁定策略' },
        ],
        edges: [
          { source: 'Undo Log', target: 'MVCC', relation_type: 'prerequisite', note: 'MVCC 依赖 Undo Log 版本链' },
          { source: 'MVCC', target: '间隙锁', relation_type: 'contrasts' },
          { source: 'MVCC', target: '快照读', relation_type: 'causes' },
          { source: 'ReadView', target: 'MVCC', relation_type: 'part_of' },
          { source: 'MVCC', target: '乐观并发控制', relation_type: 'extends' },
          { source: 'MVCC', target: '事务隔离级别', relation_type: 'related' },
        ],
      },
      status: 'pending',
    }

    mocks.apiFetch.mockResolvedValueOnce({
      ...draft,
      status: 'confirmed',
      result: {
        status: 'created',
        intent: 'add_concept_links',
        created: {
          concepts: [{ id: 1, name: 'MVCC' }, { id: 2, name: 'Undo Log' }, { id: 3, name: '间隙锁' }],
          edges: [{ id: 10 }, { id: 11 }, { id: 12 }, { id: 13 }, { id: 14 }, { id: 15 }],
        },
        route: '/concepts',
      },
    })

    await renderCards([draft])
    const text = host.textContent || ''
    expect(text).toContain('准备写入知识星图')
    expect(text).toContain('MVCC')
    expect(text).toContain('多版本并发控制机制')
    expect(text).toContain('Undo Log')
    expect(text).toContain('→')
    expect(text).toContain('前置依赖')
    expect(text).toContain('对比区分')
    expect(text).toContain('因果驱动')
    expect(text).toContain('属于')
    expect(text).toContain('延伸拓展')
    expect(text).toContain('关联')

    await act(async () => {
      findButtons('确认写入知识星图')[0].click()
    })
    await flush()

    expect(mocks.apiFetch).toHaveBeenCalledWith('/api/chat/action-drafts/71/confirm', {
      method: 'POST',
      body: JSON.stringify({ payload: undefined }),
    })
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ['concepts'] })
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ['concept-graph'] })
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ['knowledge'] })
    expect(host.textContent).toContain('已写入知识星图：3 个概念 · 6 条关系')

    const graphBtn = findButtons('前往知识星图')[0]
    expect(graphBtn).toBeDefined()
    act(() => {
      graphBtn.click()
    })
    expect(navSpy).toHaveBeenCalledWith('/graph')
  })

  it('renders and confirms complete_task draft with query invalidation and /today link', async () => {
    const navSpy = vi.fn()
    setAppNavigate(navSpy)
    const invalidateSpy = vi.spyOn(qc, 'invalidateQueries')

    const draft: ChatActionDraft = {
      id: 81,
      conversation_id: 9,
      tool_call_id: 'tc-complete-task',
      intent: 'complete_task',
      payload: {
        task_id: 105,
        title: '精读 TCP 拥塞控制章节并画状态机',
        note: '重点区分了慢启动与拥塞避免的阈值切换',
      },
      status: 'pending',
    }

    mocks.apiFetch.mockResolvedValueOnce({
      ...draft,
      status: 'confirmed',
      result: {
        status: 'created',
        intent: 'complete_task',
        created: {
          task: { id: 105, title: '精读 TCP 拥塞控制章节并画状态机', goal_id: 4, status: 'completed' },
        },
        day_progress: { done: 3, total: 4, all_done_now: false },
        route: '/plans',
      },
    })

    await renderCards([draft])
    const text = host.textContent || ''
    expect(text).toContain('准备任务打卡完成')
    expect(text).toContain('精读 TCP 拥塞控制章节并画状态机')
    expect(text).toContain('重点区分了慢启动与拥塞避免的阈值切换')

    await act(async () => {
      findButtons('确认打卡完成')[0].click()
    })
    await flush()

    expect(mocks.apiFetch).toHaveBeenCalledWith('/api/chat/action-drafts/81/confirm', {
      method: 'POST',
      body: JSON.stringify({ payload: undefined }),
    })
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: qk.goals })
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ['plans'] })
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ['today'] })
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: qk.dashboard })
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: qk.dayProgress })
    expect(host.textContent).toContain('已标记完成')
    expect(host.textContent).toContain('今日进度 3/4')

    const todayBtn = findButtons('查看今日计划')[0]
    expect(todayBtn).toBeDefined()
    act(() => {
      todayBtn.click()
    })
    expect(navSpy).toHaveBeenCalledWith('/today')
  })

  it('renders and confirms create_learning_roadmap draft with stage preview and direct roadmap link', async () => {
    const navSpy = vi.fn()
    setAppNavigate(navSpy)
    const invalidateSpy = vi.spyOn(qc, 'invalidateQueries')

    const draft: ChatActionDraft = {
      id: 91,
      conversation_id: 9,
      tool_call_id: 'tc-roadmap',
      intent: 'create_learning_roadmap',
      payload: {
        goal_title: '从零系统掌握 Rust 编程',
        goal_description: '聚焦所有权模型、泛型 trait 与异步工程实践',
        stages: [
          {
            title: '核心语法与所有权',
            nodes: [
              { title: '所有权与移动语义' },
              { title: '借用检查与生命周期' },
            ],
          },
          {
            title: '类型系统与并发实战',
            nodes: [
              { title: 'Trait 与泛型约束' },
              { title: 'Tokio 异步任务调度' },
              { title: '小型 CLI 工具实战' },
            ],
          },
        ],
      },
      status: 'pending',
    }

    mocks.apiFetch.mockResolvedValueOnce({
      ...draft,
      status: 'confirmed',
      result: {
        status: 'created',
        intent: 'create_learning_roadmap',
        created: {
          goal: { id: 42, title: '从零系统掌握 Rust 编程' },
          roadmap_version_id: 7,
          stage_count: 2,
          node_count: 5,
          preview_path: '/roadmap?goal_id=42',
        },
        route: '/roadmap?goal_id=42',
      },
    })

    await renderCards([draft])
    const text = host.textContent || ''
    expect(text).toContain('准备新建学习路线')
    expect(text).toContain('从零系统掌握 Rust 编程')
    expect(text).toContain('聚焦所有权模型、泛型 trait 与异步工程实践')
    expect(text).toContain('阶段 1：核心语法与所有权（2 个节点）')
    expect(text).toContain('所有权与移动语义')
    expect(text).toContain('阶段 2：类型系统与并发实战（3 个节点）')
    expect(text).toContain('Tokio 异步任务调度')

    await act(async () => {
      findButtons('确认生成学习路线')[0].click()
    })
    await flush()

    expect(mocks.apiFetch).toHaveBeenCalledWith('/api/chat/action-drafts/91/confirm', {
      method: 'POST',
      body: JSON.stringify({ payload: undefined }),
    })
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: qk.goals })
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ['roadmap'] })
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ['today'] })
    expect(host.textContent).toContain('学习路线已创建')

    const roadmapBtn = findButtons('前往路线画布')[0]
    expect(roadmapBtn).toBeDefined()
    act(() => {
      roadmapBtn.click()
    })
    expect(navSpy).toHaveBeenCalledWith('/roadmap?goal_id=42')
  })

  it('renders and confirms manage_memories draft with op badges, before/after diff, invalidations, and /memory link', async () => {
    const navSpy = vi.fn()
    setAppNavigate(navSpy)
    const invalidateSpy = vi.spyOn(qc, 'invalidateQueries')

    const draft: ChatActionDraft = {
      id: 101,
      conversation_id: 9,
      tool_call_id: 'tc-manage-mem',
      intent: 'manage_memories',
      payload: {
        summary: '同步近期作息与去重冗余条目',
        operations: [
          {
            op: 'update',
            memory_id: 12,
            category: 'habit',
            current_value: '晚间 22:00 后复习',
            memory_value: '改为晨间 07:30 精读复习',
            reason: '用户主动调整了作息时间',
          },
          { op: 'delete', memory_id: 18, current_value: '过期的短期考试目标' },
          { op: 'lock', memory_id: 21, memory_value: '优先看源码再看抽象定义' },
          { op: 'unlock', memory_id: 22, memory_value: '每周日回顾错题' },
          { op: 'approve_compaction', proposal_id: 'cmp-1', memory_value: '合并两条相似笔记习惯' },
          { op: 'dismiss_compaction', proposal_id: 'cmp-2', memory_value: '保留原条目不合并' },
          { op: 'resolve_conflict', memory_id: 30, memory_value: '保留最新复习节奏' },
        ],
      },
      status: 'pending',
    }

    mocks.apiFetch.mockResolvedValueOnce({
      ...draft,
      status: 'confirmed',
      result: { status: 'updated', intent: 'manage_memories', applied_count: 7, route: '/memory' },
    })

    await renderCards([draft])
    const text = host.textContent || ''
    expect(text).toContain('准备整理长期记忆')
    expect(text).toContain('同步近期作息与去重冗余条目')
    expect(text).toContain('共 7 项操作')
    expect(text).toContain('修订')
    expect(text).toContain('原内容')
    expect(text).toContain('晚间 22:00 后复习')
    expect(text).toContain('新内容')
    expect(text).toContain('改为晨间 07:30 精读复习')
    expect(text).toContain('原因：用户主动调整了作息时间')
    expect(text).toContain('删除')
    expect(text).toContain('锁定')
    expect(text).toContain('解锁')
    expect(text).toContain('确认合并')
    expect(text).toContain('忽略合并')
    expect(text).toContain('另有 1 项操作')

    await act(async () => {
      findButtons('确认执行记忆操作')[0].click()
    })
    await flush()

    expect(mocks.apiFetch).toHaveBeenCalledWith('/api/chat/action-drafts/101/confirm', {
      method: 'POST',
      body: JSON.stringify({ payload: undefined }),
    })
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: qk.memories })
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: qk.memoryConflicts })
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: qk.memoryCompaction })
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: qk.memoryCandidates })
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: qk.coreProfile })
    expect(host.textContent).toContain('已完成 7 项记忆操作')

    const memBtn = findButtons('前往长期记忆')[0]
    expect(memBtn).toBeDefined()
    act(() => {
      memBtn.click()
    })
    expect(navSpy).toHaveBeenCalledWith('/memory')
  })

  it('renders update_learner_dna patch with human-readable Chinese labels (no raw JSON) and refresh mode with /dna link', async () => {
    const navSpy = vi.fn()
    setAppNavigate(navSpy)
    const invalidateSpy = vi.spyOn(qc, 'invalidateQueries')

    const patchDraft: ChatActionDraft = {
      id: 102,
      conversation_id: 9,
      tool_call_id: 'tc-dna-patch',
      intent: 'update_learner_dna',
      payload: {
        mode: 'patch',
        reason: '根据用户偏好精修表达方式与盲区提醒',
        patch: {
          identity_summary: '偏工程实践导向的系统学习者',
          thinking_style: '先拆反例与边界，再归纳抽象定理',
          learning_preferences: ['对比表', '最小可复现示例'],
          transfer_rules: '将操作系统并发模型类比到数据库事务隔离',
          pitfalls_and_blindspots: '容易在复杂状态机里漏掉边界回退条件',
          voice_and_boundaries: {
            preferred_tone: '直接利落',
            avoid: ['空洞夸奖', '长篇大论'],
          },
        },
      },
      status: 'pending',
    }

    const refreshDraft: ChatActionDraft = {
      id: 103,
      conversation_id: 9,
      tool_call_id: 'tc-dna-refresh',
      intent: 'update_learner_dna',
      payload: {
        mode: 'refresh',
        reason: '近期新增大量系统设计对话，建议重算完整画像',
      },
      status: 'pending',
    }

    mocks.apiFetch.mockResolvedValueOnce({
      ...patchDraft,
      status: 'confirmed',
      result: { status: 'updated', intent: 'update_learner_dna', version: 4, route: '/dna' },
    })
    mocks.apiFetch.mockResolvedValueOnce({
      ...refreshDraft,
      status: 'confirmed',
      result: { status: 'queued', intent: 'update_learner_dna', queued: true, route: '/dna' },
    })

    await renderCards([patchDraft, refreshDraft])
    const text = host.textContent || ''
    expect(text).toContain('准备更新学习 DNA')
    expect(text).toContain('学习者画像摘要')
    expect(text).toContain('偏工程实践导向的系统学习者')
    expect(text).toContain('思维方式')
    expect(text).toContain('学习偏好')
    expect(text).toContain('跨章迁移习惯')
    expect(text).toContain('易踩坑点')
    expect(text).toContain('表达与边界')
    expect(text).toContain('偏好语气')
    expect(text).toContain('直接利落')
    expect(text).toContain('避免方式')
    expect(text).toContain('空洞夸奖、长篇大论')
    expect(text).toContain('重新提纯学习 DNA（保留历史版本可随时回退）')
    expect(text).toContain('近期新增大量系统设计对话，建议重算完整画像')
    // Must never dump raw JSON keys or braces
    expect(text).not.toContain('identity_summary')
    expect(text).not.toContain('voice_and_boundaries')
    expect(text).not.toContain('preferred_tone')
    expect(text).not.toContain('{')

    const confirmBtns = findButtons('确认更新学习 DNA')
    expect(confirmBtns).toHaveLength(2)
    await act(async () => {
      confirmBtns[0].click()
    })
    await flush()

    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ['memory', 'learner-dna'] })
    expect(host.textContent).toContain('学习 DNA 已更新')
    expect(host.textContent).toContain('v4')

    await act(async () => {
      findButtons('确认更新学习 DNA')[0].click()
    })
    await flush()
    expect(host.textContent).toContain('已加入后台重新提纯队列')

    const dnaBtn = findButtons('查看学习 DNA')[0]
    expect(dnaBtn).toBeDefined()
    act(() => {
      dnaBtn.click()
    })
    expect(navSpy).toHaveBeenCalledWith('/dna')
  })

  it('renders, inline-edits, and confirms update_note draft with /notes?noteId link', async () => {
    const navSpy = vi.fn()
    setAppNavigate(navSpy)
    const invalidateSpy = vi.spyOn(qc, 'invalidateQueries')

    const draft: ChatActionDraft = {
      id: 104,
      conversation_id: 9,
      tool_call_id: 'tc-update-note',
      intent: 'update_note',
      payload: {
        note_id: 42,
        title: 'MVCC 快照读原理解析',
        content: '补充 ReadView 在 RC 与 RR 隔离级别下的生成时机差异。',
        mode: 'append',
        tags: ['数据库', 'InnoDB'],
        reason: '补充刚才讨论的隔离级别差异',
      },
      status: 'pending',
    }

    mocks.apiFetch.mockResolvedValueOnce({
      ...draft,
      status: 'confirmed',
      payload: {
        ...draft.payload,
        title: 'MVCC 与 ReadView 精讲',
        content: '补充 RC 每次查询新建 ReadView、RR 首次查询复用的差异。',
      },
      result: {
        status: 'updated',
        intent: 'update_note',
        created: { note: { id: 42 } },
        route: '/notes/42',
      },
    })

    await renderCards([draft])
    const text = host.textContent || ''
    expect(text).toContain('准备修订笔记')
    expect(text).toContain('MVCC 快照读原理解析')
    expect(text).toContain('末尾追加')
    expect(text).toContain('#数据库')
    expect(text).toContain('补充刚才讨论的隔离级别差异')

    const editBtn = host.querySelector<HTMLButtonElement>('[data-draft-id="104"] button[aria-label="编辑后写入"]')
    expect(editBtn).not.toBeNull()
    await act(async () => {
      editBtn!.click()
    })

    const titleInput = document.getElementById('un-title') as HTMLInputElement | null
    const contentInput = document.getElementById('un-content') as HTMLTextAreaElement | null
    expect(titleInput).not.toBeNull()
    expect(contentInput).not.toBeNull()

    await act(async () => {
      setFieldValue(titleInput!, 'MVCC 与 ReadView 精讲')
      setFieldValue(contentInput!, '补充 RC 每次查询新建 ReadView、RR 首次查询复用的差异。')
    })
    await act(async () => {
      findButtons('确认写入修改稿')[0].click()
    })
    await flush()

    expect(mocks.apiFetch).toHaveBeenCalledWith('/api/chat/action-drafts/104/confirm', {
      method: 'POST',
      body: JSON.stringify({
        payload: {
          note_id: 42,
          title: 'MVCC 与 ReadView 精讲',
          content: '补充 RC 每次查询新建 ReadView、RR 首次查询复用的差异。',
          mode: 'append',
          tags: ['数据库', 'InnoDB'],
          reason: '补充刚才讨论的隔离级别差异',
        },
      }),
    })
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ['notes'] })
    expect(host.textContent).toContain('笔记已更新')

    const noteBtn = findButtons('打开笔记')[0]
    expect(noteBtn).toBeDefined()
    act(() => {
      noteBtn.click()
    })
    expect(navSpy).toHaveBeenCalledWith('/notes?noteId=42')
  })

  it('renders and confirms organize_materials draft with move rows, non-destructive reassurance, and /materials link', async () => {
    const navSpy = vi.fn()
    setAppNavigate(navSpy)
    const invalidateSpy = vi.spyOn(qc, 'invalidateQueries')

    const draft: ChatActionDraft = {
      id: 105,
      conversation_id: 9,
      tool_call_id: 'tc-org-mat',
      intent: 'organize_materials',
      payload: {
        summary: '按课程模块归类分布式系统资料',
        moves: [
          {
            material_id: 11,
            current_title: 'raft-notes.md',
            target_folder: '分布式系统/共识算法',
            new_name: 'Raft 共识协议精读',
          },
          {
            material_id: 12,
            current_title: 'paxos.pdf',
            target_folder: '分布式系统/共识算法',
          },
        ],
      },
      status: 'pending',
    }

    mocks.apiFetch.mockResolvedValueOnce({
      ...draft,
      status: 'confirmed',
      result: { status: 'updated', intent: 'organize_materials', moved_count: 2, route: '/materials' },
    })

    await renderCards([draft])
    const text = host.textContent || ''
    expect(text).toContain('准备整理资料目录')
    expect(text).toContain('raft-notes.md')
    expect(text).toContain('分布式系统/共识算法')
    expect(text).toContain('/ Raft 共识协议精读')
    expect(text).toContain('paxos.pdf')
    expect(text).toContain('仅调整资料目录与名称，原始内容与学习记录完整保留')

    await act(async () => {
      findButtons('确认归类整理')[0].click()
    })
    await flush()

    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: qk.materials })
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: qk.materialSortPreferences })
    expect(host.textContent).toContain('已整理 2 份资料目录')

    const matBtn = findButtons('前往资料库')[0]
    expect(matBtn).toBeDefined()
    act(() => {
      matBtn.click()
    })
    expect(navSpy).toHaveBeenCalledWith('/materials')
  })

  it('renders, inline-edits, and confirms update_review_card draft with non-destructive note and /review link', async () => {
    const navSpy = vi.fn()
    setAppNavigate(navSpy)
    const invalidateSpy = vi.spyOn(qc, 'invalidateQueries')

    const draft: ChatActionDraft = {
      id: 106,
      conversation_id: 9,
      tool_call_id: 'tc-update-card',
      intent: 'update_review_card',
      payload: {
        card_id: 77,
        deck: '数据库系统',
        front: '什么情况下二级索引会触发回表？',
        back: '查询列未被索引覆盖时，需要通过主键值回到聚簇索引查整行',
        hint: '对比覆盖索引',
        reason: '把题干改得更聚焦，减少记忆歧义',
      },
      status: 'pending',
    }

    mocks.apiFetch.mockResolvedValueOnce({
      ...draft,
      status: 'confirmed',
      payload: {
        ...draft.payload,
        front: 'InnoDB 二级索引何时触发回表？',
      },
      result: { status: 'updated', intent: 'update_review_card', route: '/review' },
    })

    await renderCards([draft])
    const text = host.textContent || ''
    expect(text).toContain('准备精修复习卡')
    expect(text).toContain('数据库系统')
    expect(text).toContain('什么情况下二级索引会触发回表？')
    expect(text).toContain('对比覆盖索引')
    expect(text).toContain('仅修订卡片内容，保留原有复习进度与记录')

    const editBtn = host.querySelector<HTMLButtonElement>('[data-draft-id="106"] button[aria-label="编辑后写入"]')
    expect(editBtn).not.toBeNull()
    await act(async () => {
      editBtn!.click()
    })

    const frontInput = document.getElementById('urc-front') as HTMLTextAreaElement | null
    expect(frontInput).not.toBeNull()
    await act(async () => {
      setFieldValue(frontInput!, 'InnoDB 二级索引何时触发回表？')
    })
    await act(async () => {
      findButtons('确认写入修改稿')[0].click()
    })
    await flush()

    expect(mocks.apiFetch).toHaveBeenCalledWith('/api/chat/action-drafts/106/confirm', {
      method: 'POST',
      body: JSON.stringify({
        payload: {
          card_id: 77,
          deck: '数据库系统',
          front: 'InnoDB 二级索引何时触发回表？',
          back: '查询列未被索引覆盖时，需要通过主键值回到聚簇索引查整行',
          hint: '对比覆盖索引',
          reason: '把题干改得更聚焦，减少记忆歧义',
        },
      }),
    })
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ['anki'] })
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: qk.reviewDue })
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ['review'] })
    expect(host.textContent).toContain('复习卡内容已修订')

    const reviewBtn = findButtons('前往复习')[0]
    expect(reviewBtn).toBeDefined()
    act(() => {
      reviewBtn.click()
    })
    expect(navSpy).toHaveBeenCalledWith('/review')
  })

  it('renders and confirms update_wrong_question draft with non-destructive note and /wrong-questions link', async () => {
    const navSpy = vi.fn()
    setAppNavigate(navSpy)
    const invalidateSpy = vi.spyOn(qc, 'invalidateQueries')

    const draft: ChatActionDraft = {
      id: 107,
      conversation_id: 9,
      tool_call_id: 'tc-update-wq',
      intent: 'update_wrong_question',
      payload: {
        wrong_question_id: 53,
        error_reason: '混淆了最左前缀与索引下推（ICP）',
        analysis: '范围查询右侧列无法利用索引排序，但可在存储引擎层做下推过滤。',
        notes: '下次画 B+ 树叶子节点顺序辅助核对',
        tags: ['索引', 'B+树'],
        mastery_status: 'improving',
      },
      status: 'pending',
    }

    mocks.apiFetch.mockResolvedValueOnce({
      ...draft,
      status: 'confirmed',
      result: { status: 'updated', intent: 'update_wrong_question', route: '/wrong-questions' },
    })

    await renderCards([draft])
    const text = host.textContent || ''
    expect(text).toContain('准备补充错题复盘')
    expect(text).toContain('巩固中')
    expect(text).toContain('混淆了最左前缀与索引下推（ICP）')
    expect(text).toContain('范围查询右侧列无法利用索引排序')
    expect(text).toContain('下次画 B+ 树叶子节点顺序辅助核对')
    expect(text).toContain('#索引')
    expect(text).toContain('仅补充复盘分析，不改动历史测验成绩')

    await act(async () => {
      findButtons('确认补充复盘')[0].click()
    })
    await flush()

    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: qk.wrongQuestions })
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: qk.reviewDue })
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ['review'] })
    expect(host.textContent).toContain('错题复盘已补充')

    const wqBtn = findButtons('查看错题本')[0]
    expect(wqBtn).toBeDefined()
    act(() => {
      wqBtn.click()
    })
    expect(navSpy).toHaveBeenCalledWith('/wrong-questions')
  })

  it('renders and confirms update_task draft with adjusted metadata, invalidations, and /today link', async () => {
    const navSpy = vi.fn()
    setAppNavigate(navSpy)
    const invalidateSpy = vi.spyOn(qc, 'invalidateQueries')

    const draft: ChatActionDraft = {
      id: 108,
      conversation_id: 9,
      tool_call_id: 'tc-update-task',
      intent: 'update_task',
      payload: {
        task_id: 204,
        title: '手写并压测 Raft 日志复制最小原型',
        due_date: '2026-12-30',
        priority: 'high',
        estimated_minutes: 45,
        description: '聚焦 AppendEntries 一致性检查与冲突回退索引逻辑',
        reason: '拆小颗粒度以便今晚能完整收尾',
      },
      status: 'pending',
    }

    mocks.apiFetch.mockResolvedValueOnce({
      ...draft,
      status: 'confirmed',
      result: { status: 'updated', intent: 'update_task', route: '/today' },
    })

    await renderCards([draft])
    const text = host.textContent || ''
    expect(text).toContain('准备调整学习任务')
    expect(text).toContain('手写并压测 Raft 日志复制最小原型')
    expect(text).toContain('高优先级')
    expect(text).toContain('截止 2026-12-30')
    expect(text).toContain('预计 45 分钟')
    expect(text).toContain('聚焦 AppendEntries 一致性检查')
    expect(text).toContain('拆小颗粒度以便今晚能完整收尾')

    await act(async () => {
      findButtons('确认调整任务')[0].click()
    })
    await flush()

    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: qk.goals })
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ['plans'] })
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ['today'] })
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ['agent', 'goal-context'] })
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ['coach', 'focus'] })
    expect(host.textContent).toContain('学习任务已调整')

    const todayBtn = findButtons('查看今日计划')[0]
    expect(todayBtn).toBeDefined()
    act(() => {
      todayBtn.click()
    })
    expect(navSpy).toHaveBeenCalledWith('/today')
  })

  it('renders and confirms batch update_task draft with date arrows and /plans link', async () => {
    const navSpy = vi.fn()
    setAppNavigate(navSpy)
    const invalidateSpy = vi.spyOn(qc, 'invalidateQueries')

    const draft: ChatActionDraft = {
      id: 109,
      conversation_id: 9,
      tool_call_id: 'tc-batch-update-task',
      intent: 'update_task',
      payload: {
        tasks: [
          {
            task_id: 305,
            current_title: '第3章清单⑤：RAG与文档分块',
            from_date: '2026-12-31',
            planned_date: '2027-01-01',
          },
          {
            task_id: 308,
            current_title: '第3章清单⑧：知识组织与目录导航',
            from_date: '2026-12-31',
            planned_date: '2027-01-02',
          },
        ],
        reason: '将第3章清单拆分为三天推进',
      },
      status: 'pending',
    }

    mocks.apiFetch.mockResolvedValueOnce({
      ...draft,
      status: 'confirmed',
      result: { status: 'updated', intent: 'update_task', updated_count: 2, route: '/plans' },
    })

    await renderCards([draft])
    const text = host.textContent || ''
    expect(text).toContain('批量调整 2 项学习任务')
    expect(text).toContain('第3章清单⑤：RAG与文档分块')
    expect(text).toContain('2026-12-31 → 2027-01-01')
    expect(text).toContain('2026-12-31 → 2027-01-02')
    expect(text).toContain('将第3章清单拆分为三天推进')

    await act(async () => {
      findButtons('确认调整任务')[0].click()
    })
    await flush()

    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ['plans'] })
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ['today'] })
    expect(host.textContent).toContain('已调整 2 项学习任务并同步计划')

    const plansBtn = findButtons('查看学习计划')[0]
    expect(plansBtn).toBeDefined()
    act(() => {
      plansBtn.click()
    })
    expect(navSpy).toHaveBeenCalledWith('/plans')
  })

  it('renders and confirms update_material_distillation, report_question_dispute, and update_goal drafts', async () => {
    const navSpy = vi.fn()
    setAppNavigate(navSpy)
    const invalidateSpy = vi.spyOn(qc, 'invalidateQueries')

    const drafts: ChatActionDraft[] = [
      {
        id: 901,
        conversation_id: 1,
        tool_call_id: 'tc-update-distill',
        intent: 'update_material_distillation',
        payload: {
          action: 'edit',
          material_id: 42,
          chapter_id: 7,
          summary_index: '人工补充端点连续性边界条件',
          concept_updates: [{ title: '罗尔定理' }],
          reason: '修正自动蒸馏遗漏的前提说明',
        },
        status: 'pending',
      },
      {
        id: 902,
        conversation_id: 1,
        tool_call_id: 'tc-dispute-q',
        intent: 'report_question_dispute',
        payload: {
          question_source_id: 88,
          reason_code: 'wrong_answer',
          note: '原解析漏了端点分类',
          alternative_solution: '构造辅助函数一步证出',
        },
        status: 'pending',
      },
      {
        id: 903,
        conversation_id: 1,
        tool_call_id: 'tc-update-goal',
        intent: 'update_goal',
        payload: {
          goal_id: 12,
          title: '高数冲刺复盘',
          deadline: '2027-01-15',
          status: 'active',
        },
        status: 'pending',
      },
    ]

    mocks.apiFetch
      .mockResolvedValueOnce({ ...drafts[0], status: 'confirmed', result: { material_id: 42 } })
      .mockResolvedValueOnce({ ...drafts[1], status: 'confirmed', result: { question_source_id: 88 } })
      .mockResolvedValueOnce({ ...drafts[2], status: 'confirmed', result: { id: 12 } })

    await renderCards(drafts)
    const text = host.textContent || ''
    expect(text).toContain('准备修订资料蒸馏')
    expect(text).toContain('人工补充端点连续性边界条件')
    expect(text).toContain('准备标记争议题纠错')
    expect(text).toContain('答案有误')
    expect(text).toContain('准备调整学习目标')
    expect(text).toContain('截止 2027-01-15')

    await act(async () => {
      findButtons('确认更新蒸馏')[0].click()
      findButtons('确认标记纠错')[0].click()
      findButtons('确认调整目标')[0].click()
    })
    await flush()

    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: qk.materials })
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ['distillation'] })
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: qk.wrongQuestions })
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ['question-distillation'] })
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: qk.goals })
    expect(host.textContent).toContain('资料蒸馏已更新并锁定保护')
    expect(host.textContent).toContain('已记录争议题纠错并隔离污染')
    expect(host.textContent).toContain('学习目标已调整')
  })
})
