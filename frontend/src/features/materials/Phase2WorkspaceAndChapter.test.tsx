import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { MemoryRouter } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { MaterialWorkspacePanel } from './MaterialWorkspacePanel'
import { ChapterFocusHero } from '../coach/ChapterFocusHero'
import { RichVisualBlock } from '../../ui/RichVisualBlock'
import { toast } from '../../ui'

const mocks = vi.hoisted(() => ({
  getMaterialWorkspace: vi.fn(),
  prepareMaterialWorkspace: vi.fn(),
  saveChapterMindmap: vi.fn(),
  exportMaterialMindmapToNote: vi.fn(),
  getMaterialDistillation: vi.fn(),
  triggerMaterialDistillation: vi.fn(),
  listConversations: vi.fn(),
}))

vi.mock('../../services/materialApi', async importOriginal => {
  const actual = await importOriginal<typeof import('../../services/materialApi')>()
  return {
    ...actual,
    getMaterialWorkspace: (...args: unknown[]) => mocks.getMaterialWorkspace(...args),
    prepareMaterialWorkspace: (...args: unknown[]) => mocks.prepareMaterialWorkspace(...args),
    saveChapterMindmap: (...args: unknown[]) => mocks.saveChapterMindmap(...args),
    exportMaterialMindmapToNote: (...args: unknown[]) => mocks.exportMaterialMindmapToNote(...args),
    getMaterialDistillation: (...args: unknown[]) => mocks.getMaterialDistillation(...args),
    triggerMaterialDistillation: (...args: unknown[]) => mocks.triggerMaterialDistillation(...args),
  }
})

vi.mock('../../services/conversationApi', async importOriginal => {
  const actual = await importOriginal<typeof import('../../services/conversationApi')>()
  return {
    ...actual,
    listConversations: (...args: unknown[]) => mocks.listConversations(...args),
  }
})

vi.mock('../../services/noteApi', () => ({
  createNote: vi.fn(async () => ({ id: 91, title: '思维导图' })),
  getNote: vi.fn(async () => null),
}))

vi.mock('../../sync/SyncEngine', () => ({ syncEngine: { syncAll: vi.fn() } }))

const sampleWorkspace = {
  material_id: 12,
  title: '深度学习精要',
  file_type: 'pdf',
  page_count: 120,
  outline_status: 'ready',
  is_scanned: false,
  goal_id: 7,
  book_mindmap_source: 'mindmap\n  root((深度学习精要))\n    前言与导论\n    第一章 梯度下降\n    第二章 反向传播',
  merged_mindmap_source:
    'mindmap\n  root((深度学习精要))\n    前言与导论\n    第一章 梯度下降\n    第二章 反向传播\n      链式法则相乘',
  chapters_with_mindmap: 1,
  dynamic_roadmap: {
    generated_by: 'ai' as const,
    reordered: true,
    summary: '已跳过导论，优先从核心主干梯度下降切入。',
    steps: [
      {
        order: 1,
        chapter_id: 102,
        title: '第一章 梯度下降',
        stage: '核心主干',
        priority: 'core' as const,
        skippable: false,
        skip_reason: null,
        reason: '核心概念起点，先建直觉再学反向传播。',
        prerequisites: [],
        estimated_minutes: 25,
      },
      {
        order: 2,
        chapter_id: 101,
        title: '前言与导论',
        stage: '背景速览',
        priority: 'optional' as const,
        skippable: true,
        skip_reason: '已有基础可直接跳过。',
        reason: '偏背景介绍。',
        prerequisites: [],
        estimated_minutes: 10,
      },
    ],
  },
  chapters: [
    { id: 101, title: '前言与导论', parent_id: null, order_index: 0, page_start: 1, page_end: 8, content_status: 'pending', has_content: false, has_mindmap: false, mindmap_source: null },
    { id: 102, title: '第一章 梯度下降', parent_id: null, order_index: 1, page_start: 9, page_end: 40, content_status: 'pending', has_content: false, has_mindmap: false, mindmap_source: null },
    { id: 103, title: '第二章 反向传播', parent_id: null, order_index: 2, page_start: 41, page_end: 82, content_status: 'ready', has_content: true, has_mindmap: true, mindmap_source: 'mindmap\n  root((反向传播))\n    链式法则相乘' },
  ],
}

let host: HTMLDivElement
let root: Root
let qc: QueryClient

async function settle() {
  await act(async () => {
    await new Promise(resolve => setTimeout(resolve, 20))
  })
}

beforeEach(() => {
  Object.assign(globalThis, {
    IS_REACT_ACT_ENVIRONMENT: true,
    ResizeObserver: class ResizeObserver {
      observe() {}
      unobserve() {}
      disconnect() {}
    },
  })
  mocks.getMaterialWorkspace.mockReset().mockResolvedValue(sampleWorkspace)
  mocks.prepareMaterialWorkspace.mockReset().mockResolvedValue(sampleWorkspace)
  mocks.saveChapterMindmap.mockReset().mockResolvedValue({
    material_id: 12,
    chapter_id: 103,
    title: '第二章 反向传播',
    mindmap_source: 'mindmap\n  root((反向传播))\n    链式法则新节点',
    merged_mindmap_source: 'mindmap\n  root((深度学习精要))\n    第二章 反向传播\n      链式法则新节点',
    chapters_with_mindmap: 1,
    total_chapters: 3,
  })
  mocks.exportMaterialMindmapToNote.mockReset().mockResolvedValue({
    note_id: 55,
    title: '全书总导图：深度学习精要',
    material_id: 12,
    scope: 'merged',
  })
  mocks.getMaterialDistillation.mockReset().mockResolvedValue({
    material_id: 12,
    title: '深度学习精要',
    ready: true,
    book: null,
    exam: null,
    chapters: [],
    progress: {
      doc_role: 'textbook',
      is_active: false,
      book: {
        status: 'partial',
        percent: 33,
        distilled_chapters: 1,
        total_chapters: 3,
        scanned_chapters: 0,
        running_chapters: 0,
        queued_chapters: 0,
        failed_chapters: 0,
        needs_review_chapters: 0,
        book_synthesis_status: 'pending_chapters',
        label: '已蒸馏 1/3 章',
        detail: '再完成 2 章将自动合成全书总纲',
        can_trigger: true,
      },
      chapters: [],
      chapters_by_id: {
        '101': {
          chapter_id: 101,
          title: '前言与导论',
          parent_id: null,
          status: 'idle',
          percent: 0,
          concepts_count: 0,
          label: '待蒸馏',
          priority: null,
          updated_at: null,
          can_trigger: true,
        },
        '102': {
          chapter_id: 102,
          title: '第一章 梯度下降',
          parent_id: null,
          status: 'running',
          percent: 65,
          concepts_count: 0,
          label: '正在蒸馏本章…',
          priority: 0,
          updated_at: null,
          can_trigger: false,
        },
        '103': {
          chapter_id: 103,
          title: '第二章 反向传播',
          parent_id: null,
          status: 'completed',
          percent: 100,
          concepts_count: 4,
          label: '已完成 · 4 个核心知识卡',
          priority: 0,
          updated_at: null,
          can_trigger: false,
        },
      },
    },
  })
  mocks.triggerMaterialDistillation.mockReset().mockImplementation(async (mid: number, cid?: number) => ({
    material_id: mid,
    title: '深度学习精要',
    ready: true,
    book: null,
    exam: null,
    chapters: [],
    queued_count: cid ? 1 : 2,
    progress: {
      doc_role: 'textbook',
      is_active: true,
      book: {
        status: 'queued',
        percent: 33,
        distilled_chapters: 1,
        total_chapters: 3,
        scanned_chapters: 0,
        running_chapters: 0,
        queued_chapters: 2,
        failed_chapters: 0,
        needs_review_chapters: 0,
        book_synthesis_status: 'pending_chapters',
        label: '后台蒸馏排队中（已完成 1/3 章 · 队列 2 章）',
        detail: '再完成 2 章将自动合成全书总纲',
        can_trigger: false,
      },
      chapters: [],
      chapters_by_id: {},
    },
  }))
  mocks.listConversations.mockReset().mockResolvedValue([])
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
  qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
})

afterEach(async () => {
  await act(async () => root.unmount())
  vi.restoreAllMocks()
  host.remove()
  qc.clear()
})

it('keeps uncertain sources usable without labelling them as personal notes', async () => {
  mocks.getMaterialWorkspace.mockResolvedValue({
    ...sampleWorkspace, doc_role: 'textbook', is_ground_truth_material: false,
    ground_truth_warning: '暂缺独立核对依据',
  })
  await act(async () => {
    root.render(<MemoryRouter><QueryClientProvider client={qc}>
      <MaterialWorkspacePanel materialId={12} view="mindmap" />
    </QueryClientProvider></MemoryRouter>)
  })
  await settle()
  expect(host.textContent).toContain('暂缺独立核对依据')
  expect(host.textContent).not.toContain('个人笔记与权威资料隔离提示')
  expect(host.textContent).toContain('全书知识导图')
})

it('renders merged full-book mindmap view and exports merged mindmap to note', async () => {
  await act(async () => {
    root.render(
      <MemoryRouter>
        <QueryClientProvider client={qc}>
          <MaterialWorkspacePanel materialId={12} view="mindmap" />
        </QueryClientProvider>
      </MemoryRouter>,
    )
  })
  await settle()

  expect(host.textContent).toContain('全书知识导图')
  expect(host.textContent).not.toContain('导出总导图到笔记')
  await act(async () => [...host.querySelectorAll('button')].find(b => b.textContent === '导图工具')!.click())
  expect(host.textContent).toContain('全书合并总导图')
  expect(host.textContent).toContain('P.9–40')

  const exportBtn = [...host.querySelectorAll<HTMLButtonElement>('button')].find(b =>
    b.textContent?.includes('导出总导图到笔记'),
  )!
  await act(async () => { exportBtn.click() })
  await settle()
  expect(mocks.exportMaterialMindmapToNote).toHaveBeenCalledWith(12, { scope: 'merged' })

  mocks.exportMaterialMindmapToNote.mockResolvedValueOnce({ material_id: 12, scope: 'merged' })
  const success = vi.spyOn(toast, 'success')
  const warning = vi.spyOn(toast, 'warning')
  await act(async () => { exportBtn.click() })
  expect(warning).toHaveBeenCalled()
  expect(success).not.toHaveBeenCalled()
})

it('renders AI reordered dynamic roadmap with skippable badges and zero approval wall', async () => {
  const onSchedule = vi.fn().mockResolvedValue({ status: 'already_planned', proposal_id: null })
  await act(async () => {
    root.render(
      <MemoryRouter>
        <QueryClientProvider client={qc}>
          <MaterialWorkspacePanel materialId={12} view="roadmap" onSchedule={onSchedule} />
        </QueryClientProvider>
      </MemoryRouter>,
    )
  })
  await settle()

  expect(host.textContent).toContain('已按知识依赖重排')
  expect(host.textContent).toContain('核心概念起点')
  expect(host.textContent).toContain('可跳过')
  expect([...host.querySelectorAll('section')].map(el => el.getAttribute('aria-label'))).toEqual(['全书知识导图', '本书章节导读'])
  expect(host.textContent).toContain('对比全局路线')
  expect(onSchedule).not.toHaveBeenCalled()
  await act(async () => [...host.querySelectorAll('button')].find(b => b.textContent?.includes('按路线排期'))!.click())
  expect(onSchedule).toHaveBeenCalledWith([102])
  expect(host.textContent).toContain('查看学习任务')
})

it('offers existing study highlights only inside the corresponding reordered route step', async () => {
  const analyzed = [
    { ...sampleWorkspace.chapters[0], ai_summary: { source: 'ai_unverified' as const, key_points: [], question_types: ['short_answer'] } },
    { ...sampleWorkspace.chapters[1], ai_summary: { source: 'ai_unverified' as const, key_points: ['梯度决定更新方向'], question_types: ['场景应用'] } },
  ]
  await act(async () => {
    root.render(<MemoryRouter><QueryClientProvider client={qc}>
      <MaterialWorkspacePanel materialId={12} view="mindmap" analyzedChapters={analyzed} />
    </QueryClientProvider></MemoryRouter>)
  })
  await settle()
  const [first, second] = host.querySelectorAll('ol > li')
  expect(first.querySelector('details')?.open).toBe(false)
  expect(first.querySelector('summary')?.textContent).toBe('本章要点')
  await act(async () => first.querySelector('summary')!.click())
  expect(first.textContent).toContain('梯度决定更新方向')
  expect(first.textContent).toContain('可以练习：场景应用')
  expect(first.textContent).toContain('AI 整理，请以原文为准。')
  expect(second.querySelector('summary')?.textContent).toBe('练习方向')
  expect(second.textContent).toContain('简答题')
  expect(second.textContent).not.toContain('梯度决定更新方向')
})

it('keeps the goal form and existing route when the refresh produced no replacement', async () => {
  mocks.prepareMaterialWorkspace.mockResolvedValue({ ...sampleWorkspace, roadmap_status: 'retained' })
  const success = vi.spyOn(toast, 'success')
  await act(async () => {
    root.render(
      <MemoryRouter>
        <QueryClientProvider client={qc}>
          <MaterialWorkspacePanel materialId={12} view="roadmap" />
        </QueryClientProvider>
      </MemoryRouter>,
    )
  })
  await settle()
  const button = (text: string) => [...host.querySelectorAll('button')].find(b => b.textContent?.includes(text))!
  await act(async () => { button('调整路线').click() })
  await act(async () => { button('按目标重排').click() })
  await settle()
  expect(host.textContent).toContain('已保留原路线')
  expect(host.textContent).toContain('第一章 梯度下降')
  expect(host.querySelector('input')).not.toBeNull()
  expect(success).not.toHaveBeenCalled()
})

it('does not render or export a placeholder-only map after preparation', async () => {
  const empty = {
    ...sampleWorkspace, chapters: [], chapters_with_mindmap: 0,
    book_mindmap_source: 'mindmap\n  root((教材))\n    待拆解章节',
    merged_mindmap_source: 'mindmap\n  root((教材))\n    待拆解章节',
    dynamic_roadmap: { generated_by: 'rules', reordered: false, steps: [], summary: '' },
  }
  mocks.getMaterialWorkspace.mockResolvedValue(empty)
  mocks.prepareMaterialWorkspace.mockResolvedValue({ ...empty, roadmap_status: 'empty' })
  await act(async () => {
    root.render(
      <MemoryRouter>
        <QueryClientProvider client={qc}>
          <MaterialWorkspacePanel materialId={12} view="mindmap" />
        </QueryClientProvider>
      </MemoryRouter>,
    )
  })
  await settle()
  expect(mocks.prepareMaterialWorkspace).toHaveBeenCalledTimes(1)
  expect(host.textContent).toContain('暂无可用的导图分支')
  expect(host.textContent).not.toContain('待拆解章节')
  expect(host.textContent).not.toContain('导出总导图到笔记')
})

it('does not re-trigger prepareMaterialWorkspace when goal_id is null on a ready workspace', async () => {
  const onSchedule = vi.fn().mockResolvedValue({ status: 'already_planned', proposal_id: null })
  mocks.getMaterialWorkspace.mockResolvedValue({
    ...sampleWorkspace,
    goal_id: null,
    outline_status: 'ready',
  })
  await act(async () => {
    root.render(
      <MemoryRouter>
        <QueryClientProvider client={qc}>
          <MaterialWorkspacePanel materialId={12} view="roadmap" onSchedule={onSchedule} />
        </QueryClientProvider>
      </MemoryRouter>,
    )
  })
  await settle()

  expect(mocks.prepareMaterialWorkspace).not.toHaveBeenCalled()
  expect(host.textContent).toContain('全书知识导图')
  expect(host.textContent).toContain('本书章节导读')
  expect(host.textContent).toContain('第一章 梯度下降')
  expect(host.textContent).toContain('按路线排期')
})

it('renders ChapterFocusHero dual entry buttons (guided vs diagnostic) and triggers chosen study mode', async () => {
  const onStartMode = vi.fn()
  await act(async () => {
    root.render(
      <MemoryRouter>
        <QueryClientProvider client={qc}>
          <ChapterFocusHero
            materialId={12}
            chapterId={103}
            busy={false}
            onStartMode={onStartMode}
            onExit={vi.fn()}
          />
        </QueryClientProvider>
      </MemoryRouter>,
    )
  })
  await settle()

  expect(host.textContent).toContain('第二章 反向传播')
  expect(host.textContent).toContain('P.41–82')

  const diagBtn = [...host.querySelectorAll<HTMLButtonElement>('button')].find(b =>
    b.textContent?.includes('我学过，直接测漏'),
  )!
  await act(async () => { diagBtn.click() })
  expect(onStartMode).toHaveBeenCalledWith('diagnostic', {
    materialTitle: '深度学习精要',
    chapterTitle: '第二章 反向传播',
  })
})

it('supports online editing of a mindmap in RichVisualBlock and saves back via onSaveMindmap', async () => {
  const onSaveMindmap = vi.fn(async () => undefined)
  await act(async () => {
    root.render(
      <RichVisualBlock
        lang="mindmap"
        kind="mermaid"
        autoPreview
        code={'mindmap\n  root((反向传播))\n    局部梯度'}
        onSaveMindmap={onSaveMindmap}
      >
        <pre>mindmap</pre>
      </RichVisualBlock>,
    )
  })
  await settle()

  const editBtn = [...host.querySelectorAll<HTMLButtonElement>('button')].find(b =>
    b.textContent?.includes('编辑导图'),
  )!
  await act(async () => { editBtn.click() })

  expect(host.textContent).not.toContain('源码')
  await act(async () => {
    host.querySelector('[data-node-id="n1"]')!.dispatchEvent(new MouseEvent('dblclick', { bubbles: true }))
  })
  const area = host.querySelector<HTMLTextAreaElement>('textarea[aria-label="编辑节点文字"]')!
  expect(area).not.toBeNull()
  const setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')?.set
  await act(async () => {
    setter?.call(area, '链式法则新节点')
    area.dispatchEvent(new Event('input', { bubbles: true }))
  })
  await act(async () => {
    area.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }))
  })

  const saveBtn = [...host.querySelectorAll<HTMLButtonElement>('button')].find(b =>
    b.textContent?.includes('保存回本章导图'),
  )!
  await act(async () => { saveBtn.click() })
  await settle()

  expect(onSaveMindmap).toHaveBeenCalledWith('mindmap\n  root((反向传播))\n    链式法则新节点')
})

it('renders both whole-book and per-chapter distillation progress bars and supports triggering', async () => {
  await act(async () => {
    root.render(
      <QueryClientProvider client={qc}>
        <MemoryRouter>
          <MaterialWorkspacePanel materialId={12} view="roadmap" />
        </MemoryRouter>
      </QueryClientProvider>,
    )
  })
  await settle()

  // Book-level distillation bar starts collapsed behind a compact toggle pill
  const togglePill = host.querySelector<HTMLButtonElement>('button[aria-expanded="false"]')
  expect(togglePill).not.toBeNull()
  await act(async () => { togglePill!.click() })
  await settle()

  // Book-level progress bar
  const bookBar = host.querySelector('[role="progressbar"][aria-label="本篇知识蒸馏进度"]')
  expect(bookBar).not.toBeNull()
  expect(bookBar?.getAttribute('aria-valuenow')).toBe('33')
  expect(host.textContent).toContain('1/3 节 · 33%')
  expect(host.textContent).toContain('再完成 2 章将自动合成全书总纲')

  // Chapter-level inline progress bars inside roadmap steps
  const ch102Bar = host.querySelector('[role="progressbar"][aria-label="「第一章 梯度下降」蒸馏进度"]')
  expect(ch102Bar?.getAttribute('aria-valuenow')).toBe('65')
  expect(host.textContent).toContain('正在蒸馏本章…')

  const triggerBookBtn = [...host.querySelectorAll<HTMLButtonElement>('button')].find(b =>
    b.textContent?.includes('补全其余分节'),
  )
  expect(triggerBookBtn).toBeDefined()
  await act(async () => { triggerBookBtn!.click() })
  await settle()
  expect(mocks.triggerMaterialDistillation).toHaveBeenCalledWith(12)
})

it('renders chapter distillation progress card with book summary inside ChapterFocusHero', async () => {
  await act(async () => {
    root.render(
      <QueryClientProvider client={qc}>
        <MemoryRouter>
          <ChapterFocusHero
            materialId={12}
            chapterId={103}
            busy={false}
            onStartMode={vi.fn()}
            onExit={vi.fn()}
          />
        </MemoryRouter>
      </QueryClientProvider>,
    )
  })
  await settle()

  const chCardBar = host.querySelector('[role="progressbar"][aria-label="本章知识蒸馏进度"]')
  expect(chCardBar?.getAttribute('aria-valuenow')).toBe('100')
  expect(host.textContent).toContain('已完成 · 4 个核心知识卡')
  expect(host.textContent).toContain('本篇进度：1/3 节')
})
