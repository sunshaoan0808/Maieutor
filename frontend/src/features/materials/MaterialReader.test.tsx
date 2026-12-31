import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { MemoryRouter, useLocation } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { TooltipProvider } from '@radix-ui/react-tooltip'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { MaterialItem } from '../../services/materialApi'
import { useShell } from '../../app/shell/shellStore'
import { speechHighlightRange } from './MaterialReader'

const data = vi.hoisted(() => ({ materials: new Map<number, MaterialItem>() }))
const highlightApi = vi.hoisted(() => ({
  listHighlights: vi.fn(),
  createHighlight: vi.fn(),
  updateHighlight: vi.fn(),
  deleteHighlight: vi.fn(),
}))
const contentSearchApi = vi.hoisted(() => ({ searchMaterialContent: vi.fn() }))
const readerStateApi = vi.hoisted(() => ({
  listBookmarks: vi.fn(),
  createBookmark: vi.fn(),
  deleteBookmark: vi.fn(),
  listAnnotations: vi.fn(),
  createAnnotation: vi.fn(),
  updateAnnotation: vi.fn(),
  deleteAnnotation: vi.fn(),
  getReadingProgress: vi.fn(),
  saveReadingProgress: vi.fn(),
}))
const readingStatsApi = vi.hoisted(() => ({
  sendReadingHeartbeat: vi.fn(),
  fetchReadingStats: vi.fn(),
}))
vi.mock('../../services/highlightApi', () => highlightApi)
vi.mock('../../services/readerStateApi', () => readerStateApi)
vi.mock('../../services/readingStatsApi', () => readingStatsApi)
vi.mock('../../services/materialSearchApi', () => contentSearchApi)
vi.mock('./useMaterials', () => ({
  useMaterialDetail: (id: number) => ({
    detail: { data: data.materials.get(id), isLoading: false, isError: false },
    chapters: { data: [], isLoading: false },
  }),
}))
vi.mock('@tanstack/react-query', async original => ({
  ...(await original<object>()),
  useQuery: () => ({ data: null }),
  useQueryClient: () => ({ setQueryData: vi.fn(), invalidateQueries: vi.fn() }),
}))
vi.mock('./PdfCanvasViewer', () => ({
  PdfCanvasViewer: ({ materialId, embedded, targetPage }: { materialId: number; embedded?: boolean; targetPage?: number | null }) =>
    <div data-testid="pdf" data-embedded={embedded} data-page={targetPage ?? ''}>{materialId}</div>,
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
  return { id, title: `资料 ${id}`, file_type, content, content_status: content ? 'ready' : 'failed', created_at: '2026-11-01', updated_at: '2026-11-01' }
}
function LocationEcho() {
  const loc = useLocation()
  return <div data-testid="location-echo">{loc.pathname + loc.search}</div>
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
        <TooltipProvider>
          <MaterialReader material={item} projects={[]} semanticAvailable={false} {...callbacks} {...extra} />
          <LocationEcho />
        </TooltipProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  ))
}
function click(text: string) {
  const button = [...host.querySelectorAll('button')].find(
    el => el.textContent?.trim() === text || el.getAttribute('aria-label') === text,
  )
  expect(button).toBeTruthy()
  button!.click()
}
beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  data.materials.clear()
  highlightApi.listHighlights.mockReset().mockResolvedValue({ items: [] })
  highlightApi.createHighlight.mockReset()
  highlightApi.updateHighlight.mockReset()
  highlightApi.deleteHighlight.mockReset().mockResolvedValue(undefined)
  contentSearchApi.searchMaterialContent.mockReset()
  readerStateApi.listBookmarks.mockReset().mockResolvedValue({ items: [] })
  readerStateApi.listAnnotations.mockReset().mockResolvedValue({ items: [] })
  readerStateApi.getReadingProgress.mockReset().mockResolvedValue({
    material_id: 0, offset: 0, percent: 0, chapter_title: null, updated_at: null,
  })
  readerStateApi.saveReadingProgress.mockReset().mockResolvedValue(undefined)
  readerStateApi.createBookmark.mockReset()
  readerStateApi.deleteBookmark.mockReset().mockResolvedValue(undefined)
  readerStateApi.createAnnotation.mockReset()
  readerStateApi.updateAnnotation.mockReset()
  readerStateApi.deleteAnnotation.mockReset().mockResolvedValue(undefined)
  readingStatsApi.sendReadingHeartbeat.mockReset().mockResolvedValue({
    material_id: 0,
    duration_seconds: 0,
    started_at: '2026-12-16T08:00:00Z',
    ended_at: '2026-12-16T08:00:00Z',
  })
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

it('renders PDF reflow GFM tables and KaTeX instead of leaking markdown syntax', async () => {
  const item = material(31, 'pdf', [
    '[第 13 页]',
    '',
    '[表格 1]',
    '| fatigue life cycle (FE model) |  | fatigue life cycle (test) |',
    '| --- | --- | --- |',
    '| 223 245 259 |  | 204 246 288 |',
    '',
    '公式 $E = mc^2$ 与展示式',
    '$$',
    '\\int_0^1 x^2 dx',
    '$$',
  ].join('\n'))
  await show(item)
  await act(async () => click('提取文本'))
  expect(host.querySelector('[data-pdf-blocks="true"] table')).toBeTruthy()
  expect(host.querySelectorAll('[data-pdf-blocks="true"] th')).toHaveLength(3)
  expect(host.querySelectorAll('[data-pdf-blocks="true"] td')).toHaveLength(3)
  expect(host.textContent).toContain('fatigue life cycle (FE model)')
  expect(host.textContent).toContain('223 245 259')
  expect(host.textContent).not.toContain('| --- |')
  expect(host.querySelectorAll('[data-pdf-blocks="true"] .katex').length).toBeGreaterThanOrEqual(2)
  expect(host.querySelector('[data-pdf-blocks="true"] .katex-display')).toBeTruthy()
  expect(host.textContent).not.toContain('$$')
})

it('renders inline emphasis in PDF reflow paragraphs instead of leaking markdown stars', async () => {
  await show(material(32, 'pdf', '[第 1 页]\n\n潮湿敏感等级见 **J-STD-020** 标准。'))
  await act(async () => click('提取文本'))
  const body = host.querySelector('[data-pdf-blocks="true"]')!
  expect(body.innerHTML).toContain('<strong>J-STD-020</strong>')
  expect(body.textContent).not.toContain('**')
})

it('jumps from a PDF reflow page marker to the original page in one click', async () => {
  await show(material(32, 'pdf', '[第 13 页]\n\n正文段落。'))
  await act(async () => click('提取文本'))
  expect(host.querySelector('[data-testid="pdf"]')).toBeNull()
  await act(async () => click('看第 13 页原页'))
  expect(host.querySelector('[data-testid="pdf"]')?.getAttribute('data-page')).toBe('13')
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

it('switches markdown documents into edit mode and invokes onSave with updated title and content', async () => {
  const onSave = vi.fn().mockResolvedValue(undefined)
  const item = { ...material(10, 'md', '# 原标题\n\n初始正文'), title: '学习笔记' }
  await show(item, '/materials', { onSave })

  expect(host.textContent).toContain('阅读')
  expect(host.textContent).toContain('编辑')

  await act(async () => {
    click('编辑')
    await new Promise(r => setTimeout(r, 0))
  })

  const titleInput = host.querySelector('input[aria-label="文档标题"]') as HTMLInputElement
  const editor = host.querySelector('[data-testid="md-editor"]') as HTMLTextAreaElement
  expect(titleInput).toBeTruthy()
  expect(editor).toBeTruthy()

  await act(async () => {
    const setInputValue = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!
    setInputValue.call(titleInput, '更新后的笔记')
    titleInput.dispatchEvent(new Event('input', { bubbles: true }))
    const setTextareaValue = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')!.set!
    setTextareaValue.call(editor, '# 更新后的笔记\n\n新的正文内容')
    editor.dispatchEvent(new Event('input', { bubbles: true }))
  })

  await act(async () => click('保存'))

  expect(onSave).toHaveBeenCalledTimes(1)
  expect(onSave).toHaveBeenCalledWith(item, {
    title: '更新后的笔记',
    content: '# 更新后的笔记\n\n新的正文内容',
  })
})

it('shows an empty-document prompt with start editing action for blank markdown docs', async () => {
  const onSave = vi.fn().mockResolvedValue(undefined)
  const item: MaterialItem = {
    id: 11,
    title: '空白笔记',
    file_type: 'md',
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

it('streamlines visible material actions to core learning and close-read buttons', async () => {
  await show(material(12, 'md', '# 第一节\n\n内容'))

  const labels = [...host.querySelectorAll('button')].map(el => el.textContent?.trim() ?? '')
  expect(labels).toContain('开始学这份资料')
  expect(labels).toContain('对话精读')
  expect(labels).not.toContain('问教练')
  expect(labels).not.toContain('排学习计划')
  expect(labels).not.toContain('出题考我')
  expect(host.querySelector('button[aria-label="更多学习方式"]')).toBeTruthy()
})

it('opens close reading in the coach reader for the selected material', async () => {
  await show(material(22, 'pdf', '电子元件焊点可靠性寿命预测模型研究进展'))

  await act(async () => click('对话精读'))

  expect(host.querySelector('[data-testid="location-echo"]')?.textContent).toBe('/coach?material_id=22&reader=1')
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
  expect(onSave).toHaveBeenCalledWith(item, { title: 'Projects / 重命名后的笔记.md' })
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

it('loads persisted highlights and cancels one when its mark is clicked', async () => {
  const text = '可读的提取正文'
  highlightApi.listHighlights.mockResolvedValue({
    items: [{
      id: 7,
      quote: text,
      start_offset: 0,
      end_offset: text.length,
      color: 'amber',
      note: null,
      chapter_id: null,
      created_at: '2026-11-01T00:00:00Z',
    }],
  })
  await show(material(20, 'pdf', text))
  await act(async () => click('提取文本'))
  await act(async () => { await Promise.resolve() })

  expect(highlightApi.listHighlights).toHaveBeenCalledWith(20)
  const mark = host.querySelector('mark[data-material-highlight-mark]')
  expect(mark?.textContent).toBe(text)

  await act(async () => {
    ;(mark as HTMLElement).click()
    await Promise.resolve()
  })

  expect(highlightApi.deleteHighlight).toHaveBeenCalledWith(7)
  expect(host.querySelector('mark[data-material-highlight-mark]')).toBeNull()
})

it('creates an amber highlight from a reading selection', async () => {
  const text = '可读的提取正文用于划词高亮测试'
  highlightApi.createHighlight.mockResolvedValue({
    id: 9,
    quote: '划词高亮',
    start_offset: 9,
    end_offset: 13,
    color: 'amber',
    note: null,
    chapter_id: null,
    created_at: '2026-11-01T00:00:00Z',
  })
  await show(material(21, 'pdf', text))
  await act(async () => click('提取文本'))

  const body = host.querySelector('[data-material-prose-body="true"]') as HTMLElement
  const textNode = body.firstChild as Text
  const range = document.createRange()
  range.setStart(textNode, 9)
  range.setEnd(textNode, 13)
  const rect = {
    top: 100, left: 100, width: 40, height: 16,
    bottom: 116, right: 140, x: 100, y: 100, toJSON: () => ({}),
  } as DOMRect
  Object.defineProperty(range, 'getBoundingClientRect', { value: () => rect })
  Object.defineProperty(range, 'getClientRects', { value: () => [rect] })
  const selection = window.getSelection()!
  selection.removeAllRanges()
  selection.addRange(range)

  await act(async () => {
    document.dispatchEvent(new MouseEvent('mouseup', { bubbles: true }))
    await Promise.resolve()
  })

  const button = [...document.querySelectorAll('button')]
    .find(el => el.textContent?.trim() === '高亮') as HTMLButtonElement | undefined
  expect(button).toBeTruthy()

  await act(async () => {
    button!.click()
    await Promise.resolve()
  })

  expect(highlightApi.createHighlight).toHaveBeenCalledTimes(1)
  const [materialId, payload] = highlightApi.createHighlight.mock.calls[0]
  expect(materialId).toBe(21)
  expect(payload).toMatchObject({
    quote: '划词高亮',
    start_offset: 9,
    end_offset: 13,
    color: 'amber',
  })
  expect(host.querySelector('mark[data-material-highlight-mark]')?.textContent).toBe('划词高亮')
})

it('opens the正文 search, lists hits and jumps to the matching text with a temporary highlight', async () => {
  contentSearchApi.searchMaterialContent.mockResolvedValue({
    query: '正文',
    total: 1,
    items: [{ index: 0, offset: 2, snippet: '示例<em>正文</em>内容', page_no: null }],
    truncated: false,
  })
  await show(material(30, 'txt', '示例正文内容'))

  await act(async () => click('搜正文'))

  const input = host.querySelector('input[aria-label="搜索正文关键词"]') as HTMLInputElement | null
  expect(input).toBeTruthy()
  await act(async () => {
    const setValue = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!
    setValue.call(input, '正文')
    input!.dispatchEvent(new Event('input', { bubbles: true }))
  })

  await act(async () => {
    const form = host.querySelector('form') as HTMLFormElement
    form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }))
    await Promise.resolve()
  })

  expect(contentSearchApi.searchMaterialContent).toHaveBeenCalledWith(30, '正文', { limit: 20, offset: 0 })
  const hit = host.querySelector('[data-material-search-result]') as HTMLButtonElement | null
  expect(hit).toBeTruthy()

  await act(async () => {
    hit!.click()
  })

  expect(host.querySelector('mark[data-material-search-hit]')?.textContent).toBe('正文')
  expect(scrolled).toHaveBeenCalled()
})

it('offers to resume from saved reading progress and dismisses the bar on continue', async () => {
  readerStateApi.getReadingProgress.mockResolvedValue({
    material_id: 40, offset: 40, percent: 43.7, chapter_title: '第 3 章', updated_at: '2026-12-11T00:00:00Z',
  })
  await show(material(40, 'md', '# 第一章\n\n' + '正文内容。'.repeat(80)))
  await act(async () => { await Promise.resolve() })

  expect(host.textContent).toContain('上次读到 44%')
  expect(host.textContent).toContain('第 3 章')

  await act(async () => click('继续'))
  expect(host.querySelector('[data-testid="resume-continue"]')).toBeNull()
})

it('saves a bookmark for the current position and opens the marks drawer', async () => {
  readerStateApi.createBookmark.mockResolvedValue({
    id: 5, offset: 0, percent: 0, label: null, created_at: '2026-12-11T00:00:00Z',
  })
  await show(material(41, 'md', '# 标题\n\n' + '正文内容。'.repeat(40)))

  const bookmarkButton = host.querySelector('[data-testid="reader-add-bookmark"]') as HTMLButtonElement
  expect(bookmarkButton).toBeTruthy()
  await act(async () => { bookmarkButton.click() })
  await act(async () => { await Promise.resolve() })

  expect(readerStateApi.createBookmark).toHaveBeenCalledTimes(1)
  expect(readerStateApi.createBookmark.mock.calls[0][0]).toBe(41)

  await act(async () => click('标记'))
  expect(host.querySelector('[role="dialog"]')).toBeTruthy()
  expect(host.textContent).toContain('书签')
})

it('resumes a saved PDF page and reopens 原件 mode without an extra click', async () => {
  readerStateApi.getReadingProgress.mockResolvedValue({
    material_id: 3, offset: 12, percent: 2.6, chapter_title: null, updated_at: null, mode: 'pdf',
  })
  await show(material(3, 'pdf', '可读的提取正文'))
  await act(async () => { await new Promise(r => setTimeout(r, 0)) })
  expect(host.querySelector('[data-testid="pdf"]')?.getAttribute('data-page')).toBe('12')
})

it('shows the spoken sentence in a status bar and tolerates a missing CSS Highlight API', async () => {
  const cancel = vi.fn()
  const speak = vi.fn()
  vi.stubGlobal('speechSynthesis', { cancel, speak, getVoices: () => [] })
  class FakeUtterance {
    text: string
    lang = ''
    rate = 1
    pitch = 1
    voice: unknown = null
    onend: (() => void) | null = null
    onerror: (() => void) | null = null
    onboundary: ((event: { charIndex?: number; name?: string }) => void) | null = null
    constructor(text: string) { this.text = text }
  }
  vi.stubGlobal('SpeechSynthesisUtterance', FakeUtterance)
  const originalInnerText = Object.getOwnPropertyDescriptor(HTMLElement.prototype, 'innerText')
  Object.defineProperty(HTMLElement.prototype, 'innerText', {
    configurable: true,
    get() { return (this as HTMLElement).textContent ?? '' },
  })
  try {
    await show(material(50, 'md', '# 标题\n\n第一句。第二句。第三句。'))
    await act(async () => click('朗读'))

    const utterance = speak.mock.calls[0][0] as FakeUtterance
    expect(utterance.text).toContain('第二句。')
    const charIndex = utterance.text.indexOf('第二句。')
    await act(async () => { utterance.onboundary?.({ charIndex, name: 'word' }) })

    const bar = host.querySelector('[data-testid="speech-bar"]')
    expect(bar).toBeTruthy()
    expect(bar?.getAttribute('role')).toBe('status')
    expect(bar?.textContent).toContain('正在朗读：第二句。')
  } finally {
    if (originalInnerText) Object.defineProperty(HTMLElement.prototype, 'innerText', originalInnerText)
    else delete (HTMLElement.prototype as { innerText?: unknown }).innerText
  }
})

it('finds a spoken sentence that markdown split across inline nodes', () => {
  const root = document.createElement('div')
  const body = document.createElement('div')
  body.setAttribute('data-material-prose-body', 'true')
  body.innerHTML = '<p>第一句。\n   <strong>第二</strong>句。第三句。</p>'
  root.appendChild(body)

  const across = speechHighlightRange(root, '第二句。')
  expect(across?.toString()).toBe('第二句。')

  const withNewline = speechHighlightRange(root, '第一句。 第二句。')
  expect(withNewline?.toString().replace(/\s+/g, ' ')).toBe('第一句。 第二句。')

  expect(speechHighlightRange(root, '根本没这句')).toBeNull()
})
