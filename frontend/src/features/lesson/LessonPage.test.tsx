import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { TooltipProvider } from '../../ui'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { LessonBundleResponse, LessonDetail, LessonPack } from '../../services/lessonApi'
import { LessonPage } from './LessonPage'
import { useCompanion } from '../companion/companionStore'

const mocks = vi.hoisted(() => ({
  getLesson: vi.fn(),
  getLessonBundle: vi.fn(),
  generateLesson: vi.fn(),
  completeLesson: vi.fn(),
  startChapterQuiz: vi.fn(),
  saveChapterQuizAnswers: vi.fn(),
  submitChapterQuiz: vi.fn(),
  getChapterQuiz: vi.fn(),
  createNote: vi.fn(),
  generateChapterCards: vi.fn(),
  getChapterWrapup: vi.fn(),
  generateChapterWrapup: vi.fn(),
  listHighlights: vi.fn(),
  createHighlight: vi.fn(),
  deleteHighlight: vi.fn(),
  listAnnotations: vi.fn(),
  createAnnotation: vi.fn(),
  deleteAnnotation: vi.fn(),
  listBookmarks: vi.fn(),
  createBookmark: vi.fn(),
  deleteBookmark: vi.fn(),
  getReadingProgress: vi.fn(),
  saveReadingProgress: vi.fn(),
  getChapterH5P: vi.fn(),
  getH5P: vi.fn(),
  generateH5P: vi.fn(),
  uploadH5P: vi.fn(),
  deleteH5P: vi.fn(),
}))

vi.mock('../../services/lessonApi', () => ({
  getLesson: mocks.getLesson,
  getLessonBundle: mocks.getLessonBundle,
  generateLesson: mocks.generateLesson,
  completeLesson: mocks.completeLesson,
  generateChapterCards: mocks.generateChapterCards,
}))

vi.mock('../../services/wrapupApi', () => ({
  getChapterWrapup: mocks.getChapterWrapup,
  generateChapterWrapup: mocks.generateChapterWrapup,
}))

vi.mock('../../services/highlightApi', () => ({
  listHighlights: mocks.listHighlights,
  createHighlight: mocks.createHighlight,
  deleteHighlight: mocks.deleteHighlight,
}))

vi.mock('../../services/readerStateApi', () => ({
  listAnnotations: mocks.listAnnotations,
  createAnnotation: mocks.createAnnotation,
  deleteAnnotation: mocks.deleteAnnotation,
  listBookmarks: mocks.listBookmarks,
  createBookmark: mocks.createBookmark,
  deleteBookmark: mocks.deleteBookmark,
  getReadingProgress: mocks.getReadingProgress,
  saveReadingProgress: mocks.saveReadingProgress,
}))

vi.mock('../../services/chapterQuizApi', () => ({
  startChapterQuiz: mocks.startChapterQuiz,
  saveChapterQuizAnswers: mocks.saveChapterQuizAnswers,
  submitChapterQuiz: mocks.submitChapterQuiz,
  getChapterQuiz: mocks.getChapterQuiz,
}))

vi.mock('../../services/noteApi', () => ({
  createNote: mocks.createNote,
}))

vi.mock('../../features/h5p/h5pApi', () => ({
  getChapterH5P: mocks.getChapterH5P,
  getH5P: mocks.getH5P,
  generateH5P: mocks.generateH5P,
  uploadH5P: mocks.uploadH5P,
  deleteH5P: mocks.deleteH5P,
}))

vi.mock('../../app/shell/shellStore', () => ({
  usePageChrome: () => {},
}))

const lesson: LessonPack = {
  objective: '能解释印刷工艺的关键参数。',
  key_points: ['刮刀角度决定锡膏量', '锡膏黏度影响脱模', '回流曲线决定焊点质量'],
  terms: [
    { term: '刮刀', definition: '用于印刷锡膏的金属刀片。', page: 2 },
    { term: '锡膏', definition: '焊接用的膏状焊料。', page: null },
    { term: '回流', definition: '加热熔化焊料的工序。', page: 3 },
  ],
  summary: '本章讲清了印刷与回流的关键控制点。',
  generated_at: '2026-12-11T00:00:00Z',
  provider_model: 'stub-model',
  mental_model: '印刷工艺的核心是刮刀角度与压力控制锡膏量，黏度与脱模速度决定成型质量，回流曲线则定焊点可靠性。',
  quick_checks: [
    { question: '为什么刮刀角度对锡膏量影响这么大？', answer: '刮刀角度越小，锡膏在钢网开口内的停留时间越长，带走的锡膏就越多。原文第 2 段指出角度从 60° 降到 45° 时锡膏量增加约 15%。' },
    { question: '锡膏黏度高了会发生什么？', answer: '黏度过高会导致脱模不良，锡膏拉丝甚至崩坏。原文第 3 段实验数据显示黏度超过 1200 Pa·s 时脱模缺陷率显著上升。' },
    { question: '回流曲线的峰值温度偏高会有什么后果？', answer: '峰值温度过高会导致元件热应力过大、焊点粗糙甚至虚焊。原文第 4 段建议峰值控制在 240–250°C 之间。' },
  ],
}

const detail: LessonDetail = {
  chapter: {
    id: 10,
    title: '第 2 章 印刷工艺',
    order_index: 1,
    content: '[第 1 页]\n印刷工艺正文。',
    page_count: 1,
  },
  lesson: null,
  neighbors: { prev: { id: 9, title: '第 1 章 总论' }, next: { id: 11, title: '第 3 章 回流' } },
  progress: { done: 1, total: 3, percent: 33, goal_title: 'SMT 工艺课', position: 2 },
  latest_attempt_id: null,
}

function bundleOf(
  lesson: LessonDetail,
  overrides: Partial<LessonBundleResponse> = {},
): LessonBundleResponse {
  return {
    lesson,
    wrapup: null,
    highlights: { items: [] },
    annotations: { items: [] },
    bookmarks: { items: [] },
    ...overrides,
  }
}

function setLesson(value: LessonDetail, overrides?: Partial<LessonBundleResponse>) {
  mocks.getLessonBundle.mockResolvedValue(bundleOf(value, overrides))
}

let root: Root
let host: HTMLDivElement
let qc: QueryClient

async function settle() {
  for (let i = 0; i < 4; i++) {
    await act(async () => {
      await new Promise(resolve => setTimeout(resolve, 0))
    })
  }
}

function renderPage() {
  return act(async () => {
    root.render(
      <TooltipProvider>
        <QueryClientProvider client={qc}>
          <MemoryRouter initialEntries={['/lesson/7/10']}>
          <Routes>
            <Route path="/lesson/:goalId/:chapterId" element={<LessonPage />} />
            <Route path="/anki" element={<div>记忆卡列表</div>} />
          </Routes>
        </MemoryRouter>
        </QueryClientProvider>
      </TooltipProvider>
    )
  })
}

function buttonWithText(text: string): HTMLButtonElement {
  const button = [...host.querySelectorAll('button')]
    .find(node => node.textContent?.includes(text))
  if (!button) throw new Error(`button not found: ${text}`)
  return button as HTMLButtonElement
}

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
  qc = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } })
  vi.clearAllMocks()
  setLesson(detail)
  mocks.getChapterWrapup.mockResolvedValue(null)
  mocks.listHighlights.mockResolvedValue({ items: [] })
  mocks.listAnnotations.mockResolvedValue({ items: [] })
  mocks.listBookmarks.mockResolvedValue({ items: [] })
  mocks.getReadingProgress.mockResolvedValue({
    material_id: 9,
    offset: 0,
    percent: 0,
    updated_at: '2026-12-13T00:00:00Z',
  })
  mocks.saveReadingProgress.mockResolvedValue({
    material_id: 9,
    offset: 0,
    percent: 0,
    updated_at: '2026-12-13T00:00:00Z',
  })
  // H5P mocks
  mocks.getChapterH5P.mockResolvedValue({ items: [] })
  mocks.getH5P.mockResolvedValue(null)
  mocks.generateH5P.mockResolvedValue({} as any)
  mocks.uploadH5P.mockResolvedValue({} as any)
  mocks.deleteH5P.mockResolvedValue({ ok: true })
})

afterEach(async () => {
  await act(async () => root.unmount())
  qc.clear()
  host.remove()
  useCompanion.setState({ open: false, context: null })
})

describe('LessonPage', () => {
  it.each([42, null])('自测后只使用服务端确认的本课练习任务 %s', async practice_task_id => {
    setLesson({ ...detail, lesson, latest_attempt_id: 17, practice_task_id })
    mocks.getChapterQuiz.mockResolvedValue({ id: 17, status: 'completed', score: 95 })
    await renderPage()
    await settle()
    expect(host.textContent).toContain('上次得分')
    expect(host.textContent).toContain('自测成绩不计入独立练习')
    expect(host.textContent?.includes('去做任务独立练习')).toBe(practice_task_id != null)
    expect(host.querySelector('a[href^="/practice/"]')?.getAttribute('href') ?? null)
      .toBe(practice_task_id ? '/practice/42' : null)
  })

  it('首屏只发一次 bundle 请求，并预填 wrapup / marks 缓存，不再单独拉列表', async () => {
    const withMaterial: LessonDetail = {
      ...detail,
      lesson,
      chapter: {
        ...detail.chapter,
        material_id: 9,
        source_start: 0,
        material_length: 1000,
      },
    }
    setLesson(withMaterial, {
      highlights: {
        items: [{
          id: 1,
          quote: '印刷工艺正文。',
          start_offset: 0,
          end_offset: 7,
          color: 'yellow',
          chapter_id: 10,
          created_at: '2026-12-13T00:00:00Z',
        }],
      },
      annotations: { items: [] },
      bookmarks: { items: [] },
    })

    await renderPage()
    await settle()

    expect(mocks.getLessonBundle).toHaveBeenCalledTimes(1)
    expect(mocks.getLessonBundle).toHaveBeenCalledWith(10, 7)
    expect(mocks.getLesson).not.toHaveBeenCalled()
    expect(mocks.listHighlights).not.toHaveBeenCalled()
    expect(mocks.listAnnotations).not.toHaveBeenCalled()
    expect(mocks.listBookmarks).not.toHaveBeenCalled()
    expect(mocks.getChapterWrapup).not.toHaveBeenCalled()
    expect(qc.getQueryData(['lesson-wrapup', 10])).toBeNull()
    expect(qc.getQueryData(['lesson-marks', 'highlights', 9])).toEqual({
      items: [expect.objectContaining({ id: 1, quote: '印刷工艺正文。' })],
    })
  })

  it('bundle 的 wrapup 为 null 时页面仍正常渲染', async () => {
    setLesson({ ...detail, lesson }, { wrapup: null })

    await renderPage()
    await settle()

    expect(host.textContent).toContain('本课原文')
    expect(host.textContent).toContain(lesson.objective)
    expect(mocks.getChapterWrapup).not.toHaveBeenCalled()
  })

  it('lesson 内容、marks、进度仍正常渲染', async () => {
    const withMaterial: LessonDetail = {
      ...detail,
      lesson,
      chapter: {
        ...detail.chapter,
        material_id: 9,
        source_start: 0,
        material_length: 1000,
      },
    }
    setLesson(withMaterial, {
      highlights: {
        items: [{
          id: 1,
          quote: '印刷工艺正文。',
          start_offset: 0,
          end_offset: 7,
          color: 'yellow',
          chapter_id: 10,
          created_at: '2026-12-13T00:00:00Z',
        }],
      },
      annotations: {
        items: [{
          id: 2,
          quote: '印刷工艺正文。',
          start_offset: 0,
          end_offset: 7,
          body: '这里要记住。',
          color: 'yellow',
          created_at: '2026-12-13T00:00:00Z',
          updated_at: '2026-12-13T00:00:00Z',
        }],
      },
      bookmarks: {
        items: [{
          id: 3,
          offset: 0,
          percent: 0,
          quote: '印刷工艺正文。',
          created_at: '2026-12-13T00:00:00Z',
        }],
      },
    })

    await renderPage()
    await settle()

    expect(host.textContent).toContain('第 2/3 章')
    expect(host.textContent).toContain(lesson.objective)
    expect(host.textContent).toContain('印刷工艺正文。')

    await act(async () => buttonWithText('标记').click())
    await settle()

    expect(host.textContent).toContain('这里要记住。')
    expect(mocks.listHighlights).not.toHaveBeenCalled()
    expect(mocks.listAnnotations).not.toHaveBeenCalled()
    expect(mocks.listBookmarks).not.toHaveBeenCalled()
  })

  it('本课原文插图走灯箱：是 button 不是 a[target=_blank]，点开有底部关闭', async () => {
    setLesson({
      ...detail,
      chapter: { ...detail.chapter, content: '[第 1 页]\n图 2-1 印刷原理示意图\n正文。' },
      figures: [{ label: '2-1', url: '/api/materials/9/assets/pdf_images/p2_img1.png', caption: '印刷原理示意图' }],
    } as unknown as LessonDetail)
    await renderPage()
    await settle()
    expect(host.querySelector('a[target="_blank"]')).toBeNull()
    const figureBtn = host.querySelector('figure button') as HTMLButtonElement | null
    expect(figureBtn).not.toBeNull()
    await act(async () => figureBtn!.click())
    await settle()
    const dialog = document.querySelector('[role="dialog"][aria-modal="true"]')
    expect(dialog).not.toBeNull()
    const closePill = [...dialog!.querySelectorAll('button')].find(b => (b.textContent || '').includes('关闭'))
    expect(closePill).toBeTruthy()
    await act(async () => closePill!.click())
    await settle()
    expect(document.querySelector('[role="dialog"][aria-modal="true"]')).toBeNull()
  })

  it('制卡张数可选：默认 3 张，点 + 后按 4 张发请求', async () => {
    setLesson({ ...detail, lesson, existing_cards: 0 })
    mocks.generateChapterCards.mockResolvedValue({ created: 1, cards: [], available: 3 })
    await renderPage()
    await settle()

    const picker = host.querySelector('[class*="countPicker"]')
    expect(picker).not.toBeNull()
    expect(picker!.textContent).toContain('3 张')
    expect(picker!.textContent).toContain('最多 5 张')

    const plus = picker!.querySelector('button[aria-label="多一张"]') as HTMLButtonElement
    await act(async () => plus.click())
    await settle()
    expect(picker!.textContent).toContain('4 张')

    await act(async () => buttonWithText('生成记忆卡').click())
    await settle()
    expect(mocks.generateChapterCards).toHaveBeenCalledWith(10, 4)
  })

  it('offers generation when the chapter has no lesson pack', async () => {
    mocks.generateLesson.mockResolvedValue({ lesson, cached: false })

    await renderPage()
    await settle()

    expect(host.textContent).toContain('本课还没有讲解包')
    await act(async () => buttonWithText('生成本课讲解').click())
    await settle()

    expect(mocks.generateLesson).toHaveBeenCalledWith(10, false)
    expect(host.textContent).toContain(lesson.objective)
    expect(host.textContent).toContain('3 个要点')
    expect(host.textContent).toContain('刮刀角度决定锡膏量')
  })

  it('renders objective, key points and expandable terms', async () => {
    setLesson({ ...detail, lesson })

    await renderPage()
    await settle()

    expect(host.textContent).toContain(lesson.objective)
    expect(host.textContent).toContain('刮刀角度决定锡膏量')
    expect(host.textContent).toContain('关键术语')
    expect(host.textContent).toContain('用于印刷锡膏的金属刀片。')
    expect(host.textContent).toContain('第 2 页')
  })

  it('无讲解包时仍可完成本课，完成后出现下一课入口', async () => {
    setLesson({ ...detail, lesson: null })
    mocks.completeLesson.mockResolvedValue({
      next_chapter: { id: 11, title: '第 3 章 回流' },
      progress: { done: 2, total: 3, percent: 67, goal_title: 'SMT 工艺课', position: 2 },
      completed_task_ids: [],
    })

    await renderPage()
    await settle()

    expect(host.textContent).toContain('本课还没有讲解包')
    const completeButton = buttonWithText('完成本课')
    await act(async () => completeButton.click())
    await settle()

    expect(mocks.completeLesson).toHaveBeenCalledWith(10, 7)
    expect(host.textContent).toContain('下一课 · 第 3 章 回流')
  })

  it('completes the lesson and shows the wrap-up actions', async () => {
    setLesson({ ...detail, lesson })
    mocks.completeLesson.mockResolvedValue({
      next_chapter: null,
      progress: { done: 3, total: 3, percent: 100, goal_title: 'SMT 工艺课' },
      completed_task_ids: [],
    })

    await renderPage()
    await settle()

    await act(async () => buttonWithText('完成本课').click())
    await settle()

    expect(mocks.completeLesson).toHaveBeenCalledWith(10, 7)
    expect(host.textContent).toContain('这一课学完了')
    expect(host.textContent).toContain(lesson.summary)
    expect(host.textContent).toContain('存为笔记')
    expect(host.textContent).toContain('找教练复盘')
  })

  it('已完成过的课时刷新进来直接给结课回顾，不用再点一次完成', async () => {
    setLesson({ ...detail, lesson }, {
      wrapup: {
        id: 1,
        chapter_id: 10,
        diary_md: '我原来以为印刷只是刮一刀。',
        group_lines: [{ speaker: '温和前辈', text: '他这次总算把刮刀角度记住了。' }],
        next_hook: '下回先接住：黏度和脱模的关系。',
        degraded: false,
        created_at: '2026-12-13T00:00:00Z',
        updated_at: '2026-12-13T00:00:00Z',
      },
    })

    await renderPage()
    await settle()

    expect(mocks.completeLesson).not.toHaveBeenCalled()
    expect(host.textContent).toContain('这一课学完了')
    expect(host.textContent).toContain('重看课文')
    expect(host.textContent).toContain('我原来以为印刷只是刮一刀。')

    await act(async () => buttonWithText('重看课文').click())
    await settle()
    expect(host.textContent).toContain('本课原文')
    expect(host.textContent).toContain('回到结课回顾')
  })

  it('asks the coach in place with lesson context instead of navigating', async () => {
    setLesson({ ...detail, lesson })

    await renderPage()
    await settle()

    const fab = host.querySelector('button[aria-label="问教练"]') as HTMLButtonElement | null
    expect(fab).not.toBeNull()
    await act(async () => fab!.click())
    await settle()

    const state = useCompanion.getState()
    expect(state.open).toBe(true)
    expect(state.context).toContain('第 2 章 印刷工艺')
    expect(state.context).toContain('SMT 工艺课')
    // 仍在课时页，没有被导航走
    expect(host.textContent).toContain('本课自测')
  })

  it('sends a review prompt to the coach without leaving the lesson', async () => {
    setLesson({ ...detail, lesson })
    mocks.completeLesson.mockResolvedValue({
      next_chapter: null,
      progress: { done: 3, total: 3, percent: 100, goal_title: 'SMT 工艺课', position: 3 },
      completed_task_ids: [],
    })

    await renderPage()
    await settle()
    await act(async () => buttonWithText('完成本课').click())
    await settle()

    await act(async () => buttonWithText('找教练复盘').click())
    await settle()

    const state = useCompanion.getState()
    expect(state.open).toBe(true)
    expect(state.context).toContain('帮我复盘')
    expect(state.context).toContain('第 2 章 印刷工艺')
    expect(window.location.pathname).toBe('/')
  })

  it('shows existing memory cards and opens the cards page', async () => {
    setLesson({ ...detail, lesson, existing_cards: 4 })

    await renderPage()
    await settle()

    expect(host.textContent).toContain('查看记忆卡（4）')
    expect(host.textContent).not.toContain('生成记忆卡')

    await act(async () => buttonWithText('查看记忆卡').click())
    await settle()

    expect(host.textContent).toContain('记忆卡列表')
  })

  it('hides raw pdf image refs from the chapter body', async () => {
    setLesson({
      ...detail,
      chapter: {
        ...detail.chapter,
        content: '[第 1 页]\n正文一段。\n\n![](pdf_images/p70_img2.jpg)',
      },
      lesson,
      existing_cards: 1,
    })

    await renderPage()
    await settle()

    expect(host.textContent).toContain('正文一段。')
    expect(host.textContent).not.toContain('pdf_images')
  })

  it('shows the Chinese translation toggle on English chapters only', async () => {
    const originalFetch = globalThis.fetch
    const fetchSpy = vi.spyOn(globalThis, 'fetch').mockImplementation((input, init) => {
      if (String(input).includes('/translation')) {
        return Promise.resolve({
          ok: true,
          json: async () => ({ content: '[第 1 页]\n\n中文译文正文。', stale: false }),
        } as Response)
      }
      return originalFetch(input, init)
    })
    const English = 'The interfacial evolution of solder joints under thermal aging is discussed in detail. '.repeat(4)
    setLesson({
      ...detail,
      lesson,
      chapter: { ...detail.chapter, material_id: 24, content: `[第 1 页]\n${English}` },
    })

    await renderPage()
    await settle()

    const toggle = buttonWithText('中英对照')
    expect(toggle.getAttribute('aria-expanded')).toBe('false')
    await act(async () => toggle.click())
    await settle()

    expect(host.querySelector('[data-testid="material-translation-panel"]')).toBeNull()
    const inline = host.querySelector('[data-testid="inline-translation"]')
    expect(inline?.textContent).toContain('中文译文正文。')
    const englishBlock = host.querySelector('[data-material-prose-body="true"]')
    expect(englishBlock?.textContent).toContain('interfacial evolution')
    expect(englishBlock?.nextElementSibling).toBe(inline)
    fetchSpy.mockRestore()
  })

  it('正文段落末尾有问教练锚点：带本段最多 300 字和章节 id，标题/表格不挂', async () => {
    const longBody = '甲乙丙丁'.repeat(80)
    setLesson({
      ...detail,
      lesson,
      chapter: {
        ...detail.chapter,
        content: [
          '1.1 电子封装工程',
          '短段落正文。',
          longBody,
          '3.3 Total Damage Superposition........................................................... 40',
          '3.1 Metallographic Characterization (Pre-Pull Test)',
          'Fig 2. Low magnification SEM image of the pin soldered to the Alloy 52',
          'Impact of gold thickness on interfacial evolution and subsequent embrittlement',
          'Impact of gold thickness on interfacial evolution and subsequent embrittlement Rebecca Wheeling1,2, Paul Vianco2',
          'ABSTRACT',
          '| 列一 | 列二 |\n| --- | --- |',
        ].join('\n\n'),
      },
    })

    await renderPage()
    await settle()

    const anchors = [...host.querySelectorAll<HTMLButtonElement>('button[aria-label="就这一段问教练"]')]
    expect(anchors).toHaveLength(2)
    const shortAnchor = anchors[0]
    const longAnchor = anchors[1]

    await act(async () => shortAnchor.click())
    await settle()
    const state = useCompanion.getState()
    expect(state.open).toBe(true)
    expect(state.context).toContain('短段落正文。')
    expect(state.context).toContain('第 2 章 印刷工艺')
    expect(state.chapterId).toBe(10)

    await act(async () => longAnchor.click())
    await settle()
    const longState = useCompanion.getState()
    const sent = longState.context ?? ''
    const body = sent.slice(sent.indexOf('关于这段内容：') + '关于这段内容：'.length).split('\n（来源：')[0]
    expect(body).toBe(`${'甲乙丙丁'.repeat(75)}…`)
    expect(body.replace(/…$/, '')).toHaveLength(300)
    expect(sent).not.toContain(longBody)
    expect(longState.chapterId).toBe(10)
  })

  it('offers to generate memory cards when none are recorded', async () => {
    setLesson({ ...detail, lesson })

    await renderPage()
    await settle()

    expect(host.textContent).toContain('生成记忆卡')
    expect(host.textContent).not.toContain('查看记忆卡')
  })

  it('renders mental_model card after objective when present', async () => {
    setLesson({ ...detail, lesson })

    await renderPage()
    await settle()

    expect(host.textContent).toContain('一句话心智模型')
    expect(host.textContent).toContain('印刷工艺的核心是刮刀角度与压力控制锡膏量')
  })

  it('renders the key-information brief card at the top of the lesson side panel', async () => {
    setLesson({
      ...detail,
      lesson: { ...lesson, brief: '适用场景→温度循环；主因→ΔT；方案→C-M 忽略蠕变。' },
    })

    await renderPage()
    await settle()

    expect(host.textContent).toContain('关键信息速览')
    expect(host.textContent).toContain('适用场景→温度循环；主因→ΔT；方案→C-M 忽略蠕变。')
  })

  it('renders quick_checks card after key points with 3 items, questions visible, answers hidden', async () => {
    setLesson({ ...detail, lesson })

    await renderPage()
    await settle()

    expect(host.textContent).toContain('先答后揭晓')
    // Three questions should be visible
    expect(host.textContent).toContain('为什么刮刀角度对锡膏量影响这么大？')
    expect(host.textContent).toContain('锡膏黏度高了会发生什么？')
    expect(host.textContent).toContain('回流曲线的峰值温度偏高会有什么后果？')
    // Answers should be in DOM but hidden (not visible)
    const answerDivs = host.querySelectorAll('[id^="quick-check-answer-"]')
    expect(answerDivs.length).toBe(3)
    answerDivs.forEach(div => {
      expect((div as HTMLElement).hidden).toBe(true)
    })
  })

  it('reveals answer on click and hides again on second click', async () => {
    setLesson({ ...detail, lesson })

    await renderPage()
    await settle()

    const buttons = [...host.querySelectorAll<HTMLButtonElement>('button[aria-expanded]')].filter(btn =>
      btn.textContent?.includes('先想一想，揭晓答案')
    )
    expect(buttons.length).toBe(3)

    // Click first button to reveal
    await act(async () => buttons[0].click())
    await settle()
    expect(buttons[0].getAttribute('aria-expanded')).toBe('true')
    const answerDiv = host.querySelector('#quick-check-answer-0') as HTMLElement
    expect(answerDiv.hidden).toBe(false)
    expect(host.textContent).toContain('刮刀角度越小，锡膏在钢网开口内的停留时间越长')

    // Click again to hide
    await act(async () => buttons[0].click())
    await settle()
    expect(buttons[0].getAttribute('aria-expanded')).toBe('false')
    expect(answerDiv.hidden).toBe(true)
  })

  it('does not render mental_model or quick_checks cards for old lesson pack without fields', async () => {
    const oldLesson: LessonPack = {
      ...lesson,
      mental_model: undefined,
      quick_checks: undefined,
    }
    setLesson({ ...detail, lesson: oldLesson })

    await renderPage()
    await settle()

    expect(host.textContent).not.toContain('一句话心智模型')
    expect(host.textContent).not.toContain('先答后揭晓')
  })
})
