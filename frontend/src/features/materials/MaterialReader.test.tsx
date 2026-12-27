import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { MemoryRouter, useLocation } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { TooltipProvider } from '@radix-ui/react-tooltip'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { MaterialChapter, MaterialItem } from '../../services/materialApi'
import { useShell } from '../../app/shell/shellStore'
import * as api from '../../services/apiClient'

const data = vi.hoisted(() => ({ materials: new Map<number, MaterialItem>(), lesson: null as unknown, chapters: [] as MaterialChapter[] }))
vi.mock('./useMaterials', () => ({
  useMaterialDetail: (id: number) => ({
    detail: {
      data: data.materials.get(id),
      isLoading: false,
      isError: false,
      refetch: vi.fn(async () => ({ data: data.materials.get(id), isError: false })),
    },
    chapters: { data: data.chapters, isLoading: false },
  }),
}))
vi.mock('@tanstack/react-query', async original => ({
  ...(await original<object>()), useQuery: ({ queryKey }: { queryKey: string[] }) => ({
    data: queryKey[0] === 'material-first-lesson' ? data.lesson : null,
  }),
}))
vi.mock('./PdfCanvasViewer', () => ({
  PdfCanvasViewer: ({ materialId, embedded }: { materialId: number; embedded?: boolean }) =>
    <div data-testid="pdf" data-embedded={embedded}>{materialId}</div>,
}))
vi.mock('../learning/PlanProposalSheet', () => ({ PlanProposalSheet: () => null }))
vi.mock('../learning/ChapterQuizDialog', () => ({ ChapterQuizDialog: () => null }))
vi.mock('../../ui/MarkdownLiveEditor', () => ({
  MarkdownLiveEditor: ({ value, onChange, placeholder }: { value: string; onChange: (v: string) => void; placeholder?: string }) => (
    <textarea
      data-testid="md-editor"
      value={value}
      placeholder={placeholder}
      onChange={e => onChange(e.target.value)}
    />
  ),
}))
import { MaterialReader } from './MaterialReader'

let root: Root
let host: HTMLDivElement
let scrolled: ReturnType<typeof vi.fn>
const callbacks = {
  onBack: vi.fn(), onRemove: vi.fn(), onRetryIndex: vi.fn(),
  onSetProjects: vi.fn(), onStartLearning: vi.fn(),
}
function material(id: number, file_type = 'pdf', content = ''): MaterialItem {
  return { id, title: `资料 ${id}`, file_type, content, content_revision: 'a'.repeat(64), content_status: content ? 'ready' : 'failed', created_at: '2026-11-01', updated_at: '2026-11-01' }
}
function CurrentRoute() {
  const location = useLocation()
  return <span data-route={location.pathname + location.search} />
}
const testQc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
async function show(
  item: MaterialItem,
  route = '/materials',
  extra?: Partial<Parameters<typeof MaterialReader>[0]>,
) {
  data.materials.set(item.id, item)
  await act(async () => root.render(
    <QueryClientProvider client={testQc}>
      <MemoryRouter initialEntries={[route]}>
        <CurrentRoute />
        <TooltipProvider>
          <MaterialReader material={item} projects={[]} semanticAvailable={false} {...callbacks} {...extra} />
        </TooltipProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  ))
}
function click(text: string) {
  const button = [...host.querySelectorAll('button')].find(el => el.textContent?.trim() === text)
  expect(button).toBeTruthy()
  button!.click()
}
beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  data.materials.clear()
  data.lesson = null
  data.chapters = []
  scrolled = vi.fn()
  vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} })
  vi.stubGlobal('requestAnimationFrame', (callback: FrameRequestCallback) => { callback(0); return 1 })
  vi.stubGlobal('cancelAnimationFrame', vi.fn())
  Object.defineProperty(HTMLElement.prototype, 'scrollIntoView', { configurable: true, value: scrolled })
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
})
afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
  vi.unstubAllGlobals()
})

it('opens scanned PDFs as originals without first presenting an empty-text error', async () => {
  await show(material(1))
  expect(host.querySelector('[data-testid="pdf"]')?.textContent).toBe('1')
  expect(host.querySelector('[data-testid="pdf"]')?.getAttribute('data-embedded')).toBe('true')
  expect(host.textContent).not.toContain('这份资料没有可显示的文字')
  expect(host.textContent).toContain('提取文本')
})

it('renders the lesson excerpt as Markdown and keeps chapter analysis out of the source view', async () => {
  const title = '上下文：让模型能力用于具体任务'
  const excerpt = `## ${title}\n设想一位**工程师**接手项目。\n\n- 查看 \`配置\`\n- 确认来源`
  data.lesson = { chapter_id: 7, chapter_title: title, excerpt,
    action: { kind: 'start_first_lesson', prompt_preview: '用通俗例子讲清核心概念并给一个关键判断问题。' } }
  data.chapters = [{
    id: 7, title, mastery_level: 0,
    ai_summary: { source: 'ai_unverified', key_points: ['Candidate explanation'], question_types: ['short_answer'] },
  }]
  await show(material(8, 'md', excerpt + '\n\n## 第二节\n原文继续。'))
  const preview = host.querySelector('header details')!
  await act(async () => preview.querySelector('summary')!.click())
  expect(preview.querySelector('h2')?.textContent).toBe(title)
  expect(preview.querySelector('p strong')?.textContent).toBe('工程师')
  expect(preview.querySelector('li code')?.textContent).toBe('配置')
  expect(preview.textContent).not.toContain('##')
  expect(preview.textContent).not.toContain('关键判断问题')
  expect(preview.querySelector('h2[id]')).toBeNull()
  expect(host.querySelectorAll('[data-material-prose-body="true"] h2[id]')).toHaveLength(2)
  expect(host.textContent).not.toContain('Candidate explanation')
  expect(host.textContent).not.toContain('short_answer')
  expect(host.textContent).not.toContain('AI 生成 · 未验证')
})

it('keeps a plain text chapter preview literal', async () => {
  const excerpt = '## 配置示例\n**原样保留**'
  data.lesson = { chapter_id: 5, chapter_title: '配置示例', excerpt, action: { kind: 'resume_chapter' } }
  await show(material(9, 'txt', excerpt))
  expect(host.querySelector('header details p')?.textContent).toBe(excerpt)
  expect(host.querySelector('header details h2')).toBeNull()
})

it('scopes explicit view choices to each material and defaults PDF/DOCX to original layout', async () => {
  await show(material(1))
  expect(host.querySelector('[data-testid="pdf"]')?.textContent).toBe('1')
  await act(async () => click('提取文本'))
  expect(host.textContent).toContain('这份资料没有可显示的文字')
  await show(material(2))
  expect(host.querySelector('[data-testid="pdf"]')?.textContent).toBe('2')
  await show(material(3, 'pdf', '可读的提取正文'))
  expect(host.querySelector('[data-testid="pdf"]')?.textContent).toBe('3')
  await act(async () => click('提取文本'))
  expect(host.textContent).toContain('可读的提取正文')
  await show(material(4, 'pdf', '另一份正文'))
  expect(host.querySelector('[data-testid="pdf"]')?.textContent).toBe('4')
})

it('reveals a long markdown outline target before scrolling and resets its chunk on source switch', async () => {
  const long = '# 第一章\n\n' + '正文内容。'.repeat(13_000) + '\n\n## 最后章节\n\n末尾独有正文'
  await show(material(1, 'md', long))
  expect(host.querySelector('h2')).toBeNull()
  await act(async () => click('最后章节'))
  expect(host.querySelector('h2')?.textContent).toBe('最后章节')
  expect(host.textContent).toContain('末尾独有正文')
  expect(scrolled).toHaveBeenCalled()
  await show(material(2, 'md', long))
  expect(host.querySelector('h2')).toBeNull()
  expect(host.textContent).toContain('继续显示')
})

it('keeps the full long title available while the heading is visually clamped', async () => {
  const item = { ...material(1), title: '很长的资料标题'.repeat(80) }
  await show(item)
  expect(host.querySelector('h1')?.getAttribute('title')).toBe(item.title)
})

it('keeps a preview read-only until an edit request can start from the complete document', async () => {
  const onSave = vi.fn()
  const item = material(91, 'md', '预览')
  await show({ ...item, content_revision: null }, '/materials', { onSave, initialEditing: true })
  expect(host.querySelector('[data-testid="md-editor"]')).toBeNull()
  await act(async () => { window.dispatchEvent(new KeyboardEvent('keydown', { key: 's', ctrlKey: true })) })
  expect(onSave).not.toHaveBeenCalled()
  await show({ ...item, content: '预览\n\n完整原文' }, '/materials', { onSave, initialEditing: true })
  expect(host.querySelector<HTMLTextAreaElement>('[data-testid="md-editor"]')?.value).toBe('预览\n\n完整原文')
})

it('switches markdown documents into edit mode and silently autosaves updated title and content without a manual Save button', async () => {
  const onSave = vi.fn().mockImplementation(async (m: MaterialItem, patch: { title?: string; content?: string }) => ({
    ...m,
    ...patch,
  }))
  const item = { ...material(10, 'md', '# 原标题\n\n初始正文'), title: '学习笔记' }
  await show(item, '/materials', { onSave })

  expect(host.textContent).toContain('阅读')
  expect(host.textContent).toContain('编辑')

  await act(async () => {
    click('编辑')
    await new Promise(r => setTimeout(r, 0))
  })

  // No manual Save or Discard button in silent autosave mode.
  expect([...host.querySelectorAll('button')].some(b => b.textContent?.trim() === '保存')).toBe(false)
  expect(host.querySelector('button[aria-label="放弃未保存的修改"]')).toBeNull()

  const titleInput = host.querySelector('input[aria-label="文档标题"]') as HTMLInputElement
  const editor = host.querySelector('[data-testid="md-editor"]') as HTMLTextAreaElement
  expect(titleInput).toBeTruthy()
  expect(editor).toBeTruthy()

  vi.useFakeTimers()
  await act(async () => {
    const setInputValue = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!
    setInputValue.call(titleInput, '更新后的笔记')
    titleInput.dispatchEvent(new Event('input', { bubbles: true }))
    const setTextareaValue = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')!.set!
    setTextareaValue.call(editor, '# 更新后的笔记\n\n新的正文内容')
    editor.dispatchEvent(new Event('input', { bubbles: true }))
  })

  expect(host.textContent).toContain('正在保存…')
  expect([...host.querySelectorAll('button')].some(b => b.textContent?.trim() === '保存')).toBe(false)

  await act(async () => {
    await vi.advanceTimersByTimeAsync(750)
  })
  vi.useRealTimers()

  expect(onSave).toHaveBeenCalledTimes(1)
  expect(onSave).toHaveBeenCalledWith(item, {
    expected_content_revision: item.content_revision,
    expected_title: item.title,
    title: '更新后的笔记',
    content: '# 更新后的笔记\n\n新的正文内容',
  })
  expect(host.textContent).toContain('已保存')

  // Subsequent edit flushes immediately via Ctrl+S without waiting 700ms.
  vi.useFakeTimers()
  await act(async () => {
    const setTextareaValue = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')!.set!
    setTextareaValue.call(editor, '# 更新后的笔记\n\n快捷键立刻保存')
    editor.dispatchEvent(new Event('input', { bubbles: true }))
  })
  await act(async () => {
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 's', ctrlKey: true, bubbles: true }))
  })
  vi.useRealTimers()

  expect(onSave).toHaveBeenCalledTimes(2)
  expect(onSave).toHaveBeenLastCalledWith(item, {
    expected_content_revision: item.content_revision,
    content: '# 更新后的笔记\n\n快捷键立刻保存',
  })

  // Switching to another material flushes trailing edit to the previous material and never overwrites the new material.
  vi.useFakeTimers()
  await act(async () => {
    const setTextareaValue = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')!.set!
    setTextareaValue.call(editor, '# 更新后的笔记\n\n切文档前未满700ms的编辑')
    editor.dispatchEvent(new Event('input', { bubbles: true }))
  })
  const nextItem = { ...material(20, 'md', '# 第二篇文档\n\n原文二'), title: '第二篇文档' }
  await show(nextItem, '/materials', { onSave })
  vi.useRealTimers()

  expect(onSave).toHaveBeenCalledTimes(3)
  expect(onSave).toHaveBeenLastCalledWith(item, {
    expected_content_revision: item.content_revision,
    content: '# 更新后的笔记\n\n切文档前未满700ms的编辑',
  })
  expect(host.textContent).toContain('第二篇文档')
  expect(host.textContent).not.toContain('切文档前未满700ms的编辑')
})

it('shows an empty-document prompt with start editing action for blank markdown docs', async () => {
  const onSave = vi.fn().mockResolvedValue(undefined)
  const item: MaterialItem = {
    id: 11,
    title: '空白笔记',
    file_type: 'md',
    content_revision: 'b'.repeat(64),
    content: '',
    content_status: 'extracted',
    created_at: '2026-11-01',
    updated_at: '2026-11-01',
  }
  await show(item, '/materials', { onSave })

  expect(host.textContent).toContain('这篇文档还是空的')
  await act(async () => {
    click('开始编辑')
    await new Promise(r => setTimeout(r, 0))
  })

  expect(host.querySelector('[data-testid="md-editor"]')).toBeTruthy()
})

it('keeps one learning action, a quiz and a single combined overview', async () => {
  await show(material(12, 'md', '# 第一节\n\n内容'))

  const labels = [...host.querySelectorAll('button')].map(el => el.textContent?.trim() ?? '')
  expect(labels).toContain('开始学习')
  expect(labels).toContain('从资料出题')
  expect(labels).not.toContain('对话精读')
  expect(labels).not.toContain('写一篇读书笔记')
  expect(labels).toContain('导图与导读')
  expect(labels).not.toContain('AI 推荐学习路线')
  expect(labels).not.toContain('问教练')
  expect(labels).not.toContain('排学习计划')
  expect(labels).not.toContain('出题考我')
  expect(host.querySelector('button[aria-label="更多学习方式"]')).toBeNull()
})

it('starts the located lesson with its source, without creating a proposal or sending a question', async () => {
  data.lesson = {
    chapter_id: 19, chapter_title: '复制与日志', source_position: { page_start: 6 },
    excerpt: '状态机按相同顺序执行操作。', action: { kind: 'start_first_lesson', prompt_preview: '为什么顺序重要？' },
  }
  await show(material(12, 'md', '# 前言\n\n致谢'))
  expect(host.textContent).toContain('复制与日志 · 第 6 页')
  expect(host.textContent).toContain('状态机按相同顺序执行操作。')
  expect(host.querySelector('details')?.open).toBe(false)
  await act(async () => click('开始学习'))
  expect(host.querySelector('[data-route]')?.getAttribute('data-route')).toBe('/?material_id=12&chapter_id=19')
  expect(callbacks.onStartLearning).not.toHaveBeenCalled()
})

it('binds a newly uploaded text to its first chapter on click and ignores a late response after switching books', async () => {
  data.lesson = { chapter_id: null, action: { kind: 'start_first_lesson', prompt_preview: '读原文' } }
  let resolve!: (value: unknown) => void
  const pending = new Promise(r => { resolve = r })
  const start = vi.spyOn(api, 'apiFetch').mockReturnValueOnce(pending)
  try {
    await show(material(12, 'md', '# 异常的处理\n\n正文'))
    expect(start).not.toHaveBeenCalled()
    await act(async () => click('开始学习'))
    expect(start).toHaveBeenCalledWith('/api/materials/12/first-lesson/start', { method: 'POST' })
    await show(material(13, 'md', '另一份资料'))
    await act(async () => resolve({ chapter_id: 5, action: { kind: 'start_first_lesson' } }))
    expect(host.querySelector('[data-route]')?.getAttribute('data-route')).toBe('/materials')
  } finally {
    start.mockRestore()
  }
})

it('uses a segmented control for PDF reading mode toggle', async () => {
  await show(material(13, 'pdf', '可读文本'))

  const group = host.querySelector('[aria-label="PDF 阅读模式"]')
  expect(group).toBeTruthy()
  const buttons = [...group!.querySelectorAll('button')].map(el => el.textContent?.trim())
  expect(buttons).toEqual(['原件 PDF', '提取文本'])

  await act(async () => click('原件 PDF'))
  expect(host.querySelector('[data-testid="pdf"]')?.textContent).toBe('13')
})

it('hides the routine ready status banner in favor of a quiet kicker dot, while showing ActionStrip for indexing and failed states', async () => {
  const readyItem: MaterialItem = {
    ...material(14, 'md', '# 标题\n\n正文内容'),
    retrieval_projection: {
      source_type: 'material',
      source_id: 14,
      backend: 'chroma',
      status: 'ready',
      operation: 'ingest',
      source_version: 1,
      indexed_version: 1,
      chunk_count: 8,
      vector_chunk_count: 8,
      attempt_count: 1,
    },
  }
  await show(readyItem, '/materials', { semanticAvailable: true })

  expect(host.querySelector('[role="status"]')).toBeNull()
  expect(host.textContent).not.toContain('8 个片段可按意思检索')
  const quietDot = host.querySelector('[aria-label*="已建立语义索引"]')
  expect(quietDot).toBeTruthy()

  const indexingItem: MaterialItem = {
    ...readyItem,
    id: 15,
    retrieval_projection: {
      source_type: 'material',
      source_id: 15,
      backend: 'chroma',
      status: 'indexing',
      operation: 'ingest',
      source_version: 1,
      indexed_version: null,
      chunk_count: 10,
      vector_chunk_count: 4,
      attempt_count: 1,
    },
  }
  await show(indexingItem, '/materials', { semanticAvailable: true })

  expect(host.querySelector('[role="status"]')).toBeTruthy()
  expect(host.textContent).toContain('正在建立索引 40%')
  expect(host.querySelector('[role="progressbar"][aria-label="语义索引进度"]')?.getAttribute('aria-valuenow')).toBe('40')

  const failedItem: MaterialItem = {
    ...readyItem,
    id: 16,
    retrieval_projection: {
      source_type: 'material',
      source_id: 16,
      backend: 'chroma',
      status: 'failed',
      operation: 'ingest',
      source_version: 1,
      indexed_version: null,
      chunk_count: 10,
      vector_chunk_count: 0,
      attempt_count: 2,
      last_error: '向量服务超时',
    },
  }
  await show(failedItem, '/materials', { semanticAvailable: true })

  expect(host.querySelector('[role="status"]')).toBeTruthy()
  expect(host.textContent).toContain('索引失败')
  expect(host.textContent).toContain('向量服务超时')
  expect([...host.querySelectorAll('button')].some(b => b.textContent?.trim() === '重试')).toBe(true)
})

it('supports inline click-to-rename on editable Markdown documents and preserves folder and .md suffix', async () => {
  const onSave = vi.fn().mockImplementation(async (item: MaterialItem, patch: { title?: string }) => ({
    ...item,
    title: patch.title ?? item.title,
  }))
  const item: MaterialItem = {
    ...material(17, 'md', '# 原始笔记\n\n正文内容'),
    title: 'Projects / 原始笔记.md',
  }
  await show(item, '/materials', { onSave })

  const renameTrigger = host.querySelector('button[aria-label="文档标题"]') as HTMLButtonElement | null
  expect(renameTrigger).toBeTruthy()
  expect(renameTrigger?.textContent?.trim()).toBe('原始笔记')

  await act(async () => {
    renameTrigger!.click()
  })

  const input = host.querySelector('input[aria-label="文档标题"]') as HTMLInputElement | null
  expect(input).toBeTruthy()

  await act(async () => {
    const setVal = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!
    setVal.call(input, '重命名后的笔记')
    input!.dispatchEvent(new Event('input', { bubbles: true }))
  })
  await act(async () => {
    input!.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }))
    await new Promise(r => setTimeout(r, 0))
  })

  expect(onSave).toHaveBeenCalledTimes(1)
  expect(onSave).toHaveBeenCalledWith(item, {
    title: 'Projects / 重命名后的笔记.md',
    expected_title: 'Projects / 原始笔记.md',
  })
})

it('shows a quiet saved pill in edit mode until the draft becomes dirty and registers right-rail obstruction for TOC', async () => {
  const onSave = vi.fn().mockResolvedValue(undefined)
  const item = material(18, 'md', '## 第一节\n\n内容一\n\n## 第二节\n\n内容二')
  await show(item, '/materials', { onSave })

  expect(useShell.getState().rightRailCount).toBe(1)

  await act(async () => {
    click('编辑')
    await new Promise(r => setTimeout(r, 0))
  })

  expect(useShell.getState().rightRailCount).toBe(0)
  expect(host.textContent).toContain('已保存')
  expect([...host.querySelectorAll('button')].some(b => b.textContent?.trim() === '保存')).toBe(false)
})

it('renders Mermaid mindmap natively in MD document read mode and switches cleanly to inline live editor', async () => {
  const onSave = vi.fn().mockResolvedValue(undefined)
  const md = [
    '# 第 2 章 上下文工程',
    '',
    '## 知识框架',
    '',
    '```mermaid',
    'mindmap',
    '  root((上下文工程))',
    '    KV Cache',
    '    上下文压缩',
    '```',
    '',
    '## 小结',
    '',
    '> [!TIP] 学习建议',
    '> 先看导图再精读正文。',
  ].join('\n')
  await show(material(19, 'md', md), '/materials', { onSave })

  expect(host.querySelector('[data-variant="document"]')).toBeTruthy()
  expect(host.textContent).toContain('上下文工程')
  expect(host.textContent).toContain('KV Cache')
  expect(host.textContent).toContain('上下文压缩')
  expect(host.querySelector('aside[data-callout="tip"]')).toBeTruthy()
  expect(host.textContent).not.toContain('[!TIP]')

  // Switch to edit mode -> no duplicate preview tray above the live editor
  await act(async () => {
    click('编辑')
    await new Promise(r => setTimeout(r, 0))
  })
  expect(host.querySelector('[data-testid="md-editor"]')).toBeTruthy()
  expect(host.textContent).not.toContain('文档内图表与思维导图实时预览')
})

it('toggles both right-side outline TOC and knowledge mastery progress together and persists state', async () => {
  localStorage.removeItem('maieutor:reader-outline-open')
  data.chapters = [
    { id: 301, title: '第一章 上下文基础', mastery_level: 2, band: 'developing', mastery_projection: { observed_concepts: 2, total_concepts: 4, concepts: [] } } as unknown as MaterialChapter,
  ]
  const md = '# 第一章 上下文基础\n\n正文段落\n\n## 第二节 缓存设计\n\n更多说明\n'
  await show(material(31, 'md', md), '/materials')

  expect(host.querySelector('nav[aria-label="文档目录"]')).toBeTruthy()
  expect(host.querySelector('section[aria-label="知识点进展"]')).toBeTruthy()

  const collapseBtn = host.querySelector<HTMLButtonElement>('button[aria-label="收起目录与进展"]')!
  expect(collapseBtn).toBeTruthy()
  await act(async () => { collapseBtn.click() })

  expect(host.querySelector('nav[aria-label="文档目录"]')).toBeNull()
  expect(host.querySelector('section[aria-label="知识点进展"]')).toBeNull()
  expect(localStorage.getItem('maieutor:reader-outline-open')).toBe('0')

  const expandBtn = host.querySelector<HTMLButtonElement>('button[aria-label="展开目录与进展"]')!
  expect(expandBtn).toBeTruthy()
  await act(async () => { expandBtn.click() })
  expect(host.querySelector('nav[aria-label="文档目录"]')).toBeTruthy()
  expect(host.querySelector('section[aria-label="知识点进展"]')).toBeTruthy()
  expect(localStorage.getItem('maieutor:reader-outline-open')).toBe('1')
  localStorage.removeItem('maieutor:reader-outline-open')
})

it('shows empty-title error pill instead of saving spinner and still persists body content', async () => {
  const onSave = vi.fn().mockImplementation(async (item: MaterialItem, patch: { content?: string }) => ({
    ...item,
    content: patch.content ?? item.content,
    content_revision: 'b'.repeat(64),
  }))
  const item = material(41, 'md', '初始正文')
  await show(item, '/materials', { onSave })
  await act(async () => {
    click('编辑')
    await new Promise(r => setTimeout(r, 0))
  })
  const titleInput = host.querySelector('input[aria-label="文档标题"]') as HTMLInputElement
  const editor = host.querySelector('[data-testid="md-editor"]') as HTMLTextAreaElement

  vi.useFakeTimers()
  await act(async () => {
    const setInputValue = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!
    setInputValue.call(titleInput, '   ')
    titleInput.dispatchEvent(new Event('input', { bubbles: true }))
    const setTextareaValue = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')!.set!
    setTextareaValue.call(editor, '清空标题后继续写的正文')
    editor.dispatchEvent(new Event('input', { bubbles: true }))
  })
  expect(host.textContent).toContain('标题不能为空，未保存标题')
  expect(host.textContent).not.toContain('正在保存…')

  await act(async () => { await vi.advanceTimersByTimeAsync(750) })
  vi.useRealTimers()
  expect(onSave).toHaveBeenCalledTimes(1)
  expect(onSave).toHaveBeenCalledWith(item, {
    content: '清空标题后继续写的正文',
    expected_content_revision: item.content_revision,
  })
})

it('caches unsaved draft on 503 failure with restore controls (R3)', async () => {
  const { ApiRequestError } = await import('../../services/apiClient')
  const onSave = vi.fn().mockRejectedValue(new ApiRequestError('Service unavailable', { status: 503 }))
  const item = material(42, 'md', '旧正文')
  await show(item, '/materials', { onSave })
  await act(async () => {
    click('编辑')
    await new Promise(r => setTimeout(r, 0))
  })
  const editor = host.querySelector('[data-testid="md-editor"]') as HTMLTextAreaElement
  vi.useFakeTimers()
  await act(async () => {
    const setTextareaValue = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')!.set!
    setTextareaValue.call(editor, '网络503期间写的草稿')
    editor.dispatchEvent(new Event('input', { bubbles: true }))
  })
  await act(async () => { await vi.advanceTimersByTimeAsync(750) })
  vi.useRealTimers()
  expect(host.textContent).toContain('上次自动保存失败，已暂存你的未提交草稿。')
  expect(host.textContent).toContain('恢复未保存草稿')
})

it('shows conflict banner on 409 and exits edit mode with latest server content on reload (R3)', async () => {
  const { ApiRequestError } = await import('../../services/apiClient')
  const onSave409 = vi.fn().mockRejectedValue(new ApiRequestError('Conflict', { status: 409 }))
  const item409 = material(43, 'md', '本地旧文')
  await show(item409, '/materials', { onSave: onSave409 })
  await act(async () => {
    click('编辑')
    await new Promise(r => setTimeout(r, 0))
  })
  const editor409 = host.querySelector('[data-testid="md-editor"]') as HTMLTextAreaElement
  vi.useFakeTimers()
  await act(async () => {
    const setTextareaValue = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')!.set!
    setTextareaValue.call(editor409, '冲突本地改动')
    editor409.dispatchEvent(new Event('input', { bubbles: true }))
  })
  await act(async () => { await vi.advanceTimersByTimeAsync(750) })
  vi.useRealTimers()
  expect(host.textContent).toContain('加载最新版并退出编辑')

  data.materials.set(item409.id, { ...item409, content: '服务器最新版正文', content_revision: 'c'.repeat(64) })
  await act(async () => {
    click('加载最新版并退出编辑')
    await new Promise(r => setTimeout(r, 20))
  })
  expect(host.querySelector('[data-testid="md-editor"]')).toBeNull()
  expect(host.textContent).toContain('服务器最新版正文')
})

it('serializes switch-page saves so queued snapshot adopts latest revision without self-409 (R3)', async () => {
  let resolveFirst!: (val: MaterialItem) => void
  const rev2 = 'd'.repeat(64)
  const itemSerial = material(44, 'md', '初始')
  const serialSave = vi.fn()
    .mockImplementationOnce(() => new Promise<MaterialItem>(resolve => { resolveFirst = resolve }))
    .mockImplementationOnce(async (it: MaterialItem, patch: { content?: string }) => ({
      ...it,
      content: patch.content ?? it.content,
      content_revision: 'e'.repeat(64),
    }))
  await show(itemSerial, '/materials', { onSave: serialSave })
  await act(async () => {
    click('编辑')
    await new Promise(r => setTimeout(r, 0))
  })
  const editorSerial = host.querySelector('[data-testid="md-editor"]') as HTMLTextAreaElement
  vi.useFakeTimers()
  await act(async () => {
    const setVal = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')!.set!
    setVal.call(editorSerial, '第一段')
    editorSerial.dispatchEvent(new Event('input', { bubbles: true }))
  })
  await act(async () => { await vi.advanceTimersByTimeAsync(750) })
  expect(serialSave).toHaveBeenCalledTimes(1)
  await act(async () => {
    const setVal = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')!.set!
    setVal.call(editorSerial, '第一段\n第二段')
    editorSerial.dispatchEvent(new Event('input', { bubbles: true }))
  })
  vi.useRealTimers()
  // Switch to another material while save #1 is still in flight
  await show(material(45, 'md', '另一篇'), '/materials', { onSave: serialSave })
  expect(serialSave).toHaveBeenCalledTimes(1)
  await act(async () => {
    resolveFirst({ ...itemSerial, content: '第一段', content_revision: rev2 })
    await new Promise(r => setTimeout(r, 20))
  })
  expect(serialSave).toHaveBeenCalledTimes(2)
  expect(serialSave.mock.calls[1][1]).toEqual({
    content: '第一段\n第二段',
    expected_content_revision: rev2,
  })
})
