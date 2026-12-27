import 'fake-indexeddb/auto'
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { MemoryRouter } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { TooltipProvider } from '@radix-ui/react-tooltip'
import { BookOpen } from 'lucide-react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { RightUtilityRail } from './RightUtilityRail'
import { SplitNotesWorkspace } from './SplitNotesWorkspace'
import { requestInsertBlockToNotes } from '../../lib/chatBlockDrag'
import { useChrome, useShell } from './shellStore'
import { useAuthStore } from '../../stores/authStore'
import { usePomodoroStore } from '../../stores/pomodoroStore'
import { localDay } from '../../lib/dates'
import { ApiRequestError } from '../../services/apiClient'

const mocks = vi.hoisted(() => ({
  listDailyTasks: vi.fn(),
  updateGoalTask: vi.fn(),
  getPlan: vi.fn(),
  savePlan: vi.fn(),
  createMaterial: vi.fn(),
  createNote: vi.fn(),
  uploadImage: vi.fn(),
  getDueReviewCount: vi.fn(),
  getDailyStats: vi.fn(),
  getLearningRoadmap: vi.fn(),
  getMasteryMap: vi.fn(),
  getCurrentStudySession: vi.fn(),
}))

vi.mock('../../ui/MarkdownLiveEditor', () => ({
  MarkdownLiveEditor: ({
    value,
    onChange,
    onUploadImage,
    placeholder,
  }: {
    value: string
    onChange: (next: string) => void
    onUploadImage?: (file: File) => Promise<{ url?: string; markdown?: string; alt?: string } | null>
    placeholder?: string
  }) => (
    <textarea
      aria-label="分栏笔记内容"
      placeholder={placeholder}
      value={value}
      onChange={e => onChange(e.target.value)}
      onPaste={async e => {
        const files = Array.from(e.clipboardData?.files ?? []).filter(f => f.type.startsWith('image/'))
        if (!files.length || !onUploadImage) return
        e.preventDefault()
        const res = await onUploadImage(files[0])
        if (res?.markdown || res?.url) {
          const md = res.markdown || `![${res.alt || 'image'}](${res.url})`
          onChange(value ? `${value}\n${md}` : md)
        }
      }}
    />
  ),
}))

vi.mock('../../services/goalApi', () => ({
  listDailyTasks: (...args: unknown[]) => mocks.listDailyTasks(...args),
  updateGoalTask: (...args: unknown[]) => mocks.updateGoalTask(...args),
}))
vi.mock('../../services/planApi', () => ({
  getPlan: (...args: unknown[]) => mocks.getPlan(...args),
  savePlan: (...args: unknown[]) => mocks.savePlan(...args),
}))
vi.mock('../../services/materialApi', () => ({
  createMaterial: (...args: unknown[]) => mocks.createMaterial(...args),
}))
vi.mock('../../services/noteApi', () => ({
  createNote: (...args: unknown[]) => mocks.createNote(...args),
}))
vi.mock('../../services/imageApi', () => ({
  uploadImage: (...args: unknown[]) => mocks.uploadImage(...args),
}))
vi.mock('../../services/reviewApi', () => ({
  getDueReviewCount: (...args: unknown[]) => mocks.getDueReviewCount(...args),
}))
vi.mock('../../services/pomodoroApi', () => ({
  getDailyStats: (...args: unknown[]) => mocks.getDailyStats(...args),
  startPomodoro: vi.fn(async () => ({ id: 99, session_id: null })),
  completePomodoro: vi.fn(async () => ({ id: 99 })),
}))
vi.mock('../../services/learningRoadmapApi', () => ({
  getLearningRoadmap: (...args: unknown[]) => mocks.getLearningRoadmap(...args),
}))
vi.mock('../../services/learningApi', () => ({
  getMasteryMap: (...args: unknown[]) => mocks.getMasteryMap(...args),
}))
vi.mock('../../services/studySessionApi', () => ({
  getCurrentStudySession: (...args: unknown[]) => mocks.getCurrentStudySession(...args),
}))

let host: HTMLDivElement
let root: Root
let client: QueryClient

async function settle() {
  await act(async () => {
    await new Promise(resolve => setTimeout(resolve, 15))
  })
}

function setFieldValue(el: HTMLInputElement | HTMLTextAreaElement, value: string) {
  const proto = el instanceof HTMLTextAreaElement ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype
  const setter = Object.getOwnPropertyDescriptor(proto, 'value')?.set
  setter?.call(el, value)
  el.dispatchEvent(new Event('input', { bubbles: true }))
}

function railButton(label: string): HTMLButtonElement | null {
  return host.querySelector<HTMLButtonElement>(`button[aria-label="${label}"]`)
}

async function mount(ready = true, initialEntry = '/') {
  await act(async () => {
    root.render(
      <MemoryRouter initialEntries={[initialEntry]}>
        <QueryClientProvider client={client}>
          <TooltipProvider>
            <SplitNotesWorkspace><div /></SplitNotesWorkspace>
            <RightUtilityRail ready={ready} />
          </TooltipProvider>
        </QueryClientProvider>
      </MemoryRouter>,
    )
  })
  await settle()
}

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  localStorage.clear()
  vi.clearAllMocks()

  const today = localDay()
  mocks.listDailyTasks.mockResolvedValue([
    { id: 11, goal_id: 1, title: '推导反向传播', status: 'pending', chapter_title: '第三章' },
    { id: 12, goal_id: 1, title: '复习矩阵求导', status: 'completed', chapter_title: '第一章' },
  ])
  mocks.updateGoalTask.mockResolvedValue({ id: 11, status: 'completed' })
  mocks.getPlan.mockResolvedValue({ date: today, content: '- [ ] 整理实验笔记', version: 2 })
  mocks.savePlan.mockImplementation(async (date: string, content: string, version?: number) => ({
    date,
    content,
    version: (version ?? 0) + 1,
  }))
  mocks.createMaterial.mockResolvedValue({ id: 77, title: '注意力机制速记', file_type: 'md' })
  mocks.createNote.mockResolvedValue({ id: 88, title: '注意力机制速记', content: 'Scaled dot-product attention 除以 sqrt(d_k)。', links: [] })
  mocks.uploadImage.mockResolvedValue({
    url: '/api/images/demo.png?token=1',
    raw_url: '/api/images/demo.png',
    filename: 'demo.png',
    original_name: 'diagram.png',
    markdown: '![diagram.png](/api/images/demo.png?token=1)',
  })
  mocks.getDueReviewCount.mockResolvedValue(4)
  mocks.getDailyStats.mockResolvedValue([
    { date: today, count: 2, completed_count: 2, total_minutes: 50 },
  ])
  mocks.getLearningRoadmap.mockResolvedValue({
    goal: { id: 1, title: '深度学习进阶' },
    direction: { key: 'ai_application', title: 'AI 应用' },
    stages: [
      {
        key: 's1',
        title: '基础',
        status: 'learning',
        nodes: [
          { key: 'n1', title: '梯度下降', status: 'mastered' },
          { key: 'n2', title: '注意力机制', status: 'learning' },
        ],
      },
    ],
    summary: { required_total: 2, mastered: 1 },
  })
  mocks.getMasteryMap.mockResolvedValue({
    materials: [
      {
        material_id: 42,
        material_title: 'Transformer 实战指南',
        average_mastery: 55,
        chapter_count: 2,
        chapters: [
          {
            chapter_id: 101,
            chapter_title: '第 1 章：注意力机制',
            mastery_level: 67,
            band: 'medium',
            mastery_projection: {
              chapter_id: 101,
              estimate: 67,
              reason: 'evidence_ok',
              coverage: 0.67,
              confidence: 0.7,
              observed_concepts: 2,
              total_concepts: 3,
              source_counts: { quiz: 1, review: 1, application: 0, explanation: 2 },
              model_version: 'v1',
              evidence_insufficient: false,
              as_of: '2026-12-17T00:00:00Z',
              concepts: [
                { id: 1, name: 'Scaled Dot-Product', ways: ['explanation', 'quiz'], attention: null, last_evidence_at: '2026-12-17T00:00:00Z' },
                { id: 2, name: 'Multi-Head Attention', ways: ['explanation'], attention: null, last_evidence_at: '2026-12-17T00:00:00Z' },
                { id: 3, name: '位置编码 RoPE', ways: [], attention: null, last_evidence_at: null },
              ],
            },
          },
          {
            chapter_id: 102,
            chapter_title: '第 2 章：前馈网络与残差',
            mastery_level: 30,
            band: 'weak',
            mastery_projection: {
              chapter_id: 102,
              estimate: 30,
              reason: 'evidence_ok',
              coverage: 0.5,
              confidence: 0.5,
              observed_concepts: 1,
              total_concepts: 2,
              source_counts: { quiz: 1, review: 0, application: 0, explanation: 0 },
              model_version: 'v1',
              evidence_insufficient: false,
              as_of: '2026-12-17T00:00:00Z',
              concepts: [
                { id: 4, name: 'LayerNorm', ways: ['quiz'], attention: 'missed', last_evidence_at: '2026-12-17T00:00:00Z' },
                { id: 5, name: 'SwiGLU', ways: [], attention: null, last_evidence_at: null },
              ],
            },
          },
        ],
      },
    ],
    weak_points: [],
  })
  mocks.getCurrentStudySession.mockResolvedValue({
    session: null,
    task: { id: 11, chapter_id: 101, title: '理解多头注意力' },
  })

  useAuthStore.setState({
    user: { id: 1, username: 'learner', email: 'l@example.com', is_active: true, created_at: '2026-09-01' },
    isAuthenticated: true,
    isLoading: false,
    offlineSession: false,
  })
  useShell.setState({
    asideOpen: false,
    splitNotesOpen: false,
    rightRailCount: 0,
  })
  useChrome.setState({}, true)
  usePomodoroStore.setState({
    isRunning: false,
    isPaused: false,
    remainingTime: 25 * 60,
    currentTask: '',
    duration: 25,
    focusDuration: 25,
    breakDuration: 5,
    timerMode: 'focus',
    needsOvertimeConfirm: false,
    records: [],
  })

  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
})

afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
  client.clear()
  localStorage.clear()
})

it('renders the 3 global tools without duplicate pomodoro and top contextual action for chrome.railAction or chrome.aside', async () => {
  await mount()

  expect(railButton('今日任务')).not.toBeNull()
  expect(railButton('分栏笔记')).not.toBeNull()
  expect(railButton('学习进度')).not.toBeNull()
  expect(railButton('番茄钟')).toBeNull()
  expect(railButton('对照原文')).toBeNull()
  expect(railButton('依据')).toBeNull()

  // Register page-contextual aside
  await act(async () => {
    useChrome.setState({ aside: <div>依据</div>, asideLabel: '依据' }, true)
  })
  const asideBtn = railButton('依据')!
  expect(asideBtn).not.toBeNull()
  await act(async () => { asideBtn.click() })
  expect(useShell.getState().asideOpen).toBe(true)

  // Register chrome.railAction (takes Cluster 1 slot)
  const onToggle = vi.fn()
  await act(async () => {
    useChrome.setState({
      railAction: {
        id: 'source-reader',
        label: '对照原文',
        icon: <BookOpen />,
        active: false,
        onToggle,
      },
    }, true)
  })
  const ctxBtn = railButton('对照原文')!
  expect(ctxBtn).not.toBeNull()
  expect(ctxBtn.getAttribute('aria-pressed')).toBe('false')
  await act(async () => { ctxBtn.click() })
  expect(onToggle).toHaveBeenCalledOnce()
})

it('opens Today Tasks popover, toggles a task, adds a new plan task, expands completed, and dismisses on Escape', async () => {
  await mount()

  // Pending count badge reflects 1 pending goal task + 1 pending plan task = 2
  expect(railButton('今日任务')?.textContent).toContain('2')

  await act(async () => { railButton('今日任务')!.click() })
  const dialog = host.querySelector('[role="dialog"][aria-label="今日任务"]')!
  expect(dialog).not.toBeNull()
  expect(dialog.textContent).toContain('已完成 1 / 3')
  expect(dialog.textContent).toContain('推导反向传播')
  expect(dialog.textContent).toContain('整理实验笔记')

  // Toggle pending goal task
  const taskCheckboxes = [...dialog.querySelectorAll<HTMLButtonElement>('button[role="checkbox"]')]
  const goalRow = taskCheckboxes.find(el => el.textContent?.includes('推导反向传播'))!
  await act(async () => { goalRow.click() })
  await settle()
  expect(mocks.updateGoalTask).toHaveBeenCalledWith(11, { status: 'completed' })

  // Quick-add a new plan task via form submit
  const input = dialog.querySelector<HTMLInputElement>('input[aria-label="添加今日待办"]')!
  await act(async () => { setFieldValue(input, '背诵 20 个词汇') })
  const form = input.closest('form')!
  await act(async () => {
    form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }))
  })
  await settle()
  expect(mocks.savePlan).toHaveBeenCalledWith(
    localDay(),
    expect.stringContaining('- [ ] 背诵 20 个词汇'),
    2,
  )

  // Expand collapsible completed section
  const completedToggle = [...dialog.querySelectorAll<HTMLButtonElement>('button')].find(b =>
    b.textContent?.includes('已完成 (1)'),
  )!
  expect(completedToggle).not.toBeNull()
  await act(async () => { completedToggle.click() })
  expect(dialog.textContent).toContain('复习矩阵求导')

  // Dismiss popover on Escape
  await act(async () => {
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }))
  })
  expect(host.querySelector('[role="dialog"][aria-label="今日任务"]')).toBeNull()
})

it('keeps quick-add focus, failed drafts and the next edit while a save is in flight', async () => {
  await mount()
  const trigger = railButton('今日任务')!
  await act(async () => trigger.click())
  const input = host.querySelector<HTMLInputElement>('input[aria-label="添加今日待办"]')!
  const submit = () => input.form!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }))
  expect(document.activeElement).toBe(input)
  await act(async () => setFieldValue(input, '先复习错题'))
  await act(async () => {
    input.dispatchEvent(new CompositionEvent('compositionstart', { bubbles: true }))
    submit()
    input.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, isComposing: true }))
    input.dispatchEvent(new CompositionEvent('compositionend', { bubbles: true }))
  })
  expect(mocks.savePlan).not.toHaveBeenCalled()
  expect(input.isConnected).toBe(true)
  mocks.savePlan.mockRejectedValueOnce(new Error('请求失败'))
  await act(async () => { submit() })
  expect(input.value).toBe('先复习错题')

  let complete!: () => void
  mocks.savePlan.mockImplementationOnce((date: string, content: string) => new Promise(resolve => {
    complete = () => resolve({ date, content, version: 3 })
  }))
  await act(async () => { submit() })
  await act(async () => setFieldValue(input, '再整理笔记'))
  await act(async () => complete())
  expect(input.value).toBe('再整理笔记')
  expect(document.activeElement).toBe(input)
  await act(async () => { input.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true })) })
  expect(document.activeElement).toBe(trigger)
  await act(async () => { trigger.dispatchEvent(new KeyboardEvent('keydown', { key: 'End', bubbles: true })) })
  expect(document.activeElement).toBe(railButton('学习进度'))
})

it('refreshes a changed checklist instead of checking a different task at the old position', async () => {
  await mount()
  await act(async () => railButton('今日任务')!.click())
  mocks.savePlan.mockRejectedValueOnce(new ApiRequestError('conflict', { status: 409 }))
  mocks.getPlan.mockResolvedValueOnce({ date: localDay(), content: '- [ ] 新增任务\n- [ ] 整理实验笔记', version: 3 })
  const task = [...host.querySelectorAll<HTMLButtonElement>('button[role="checkbox"]')].find(el => el.textContent === '整理实验笔记')!
  await act(async () => task.click())
  await settle()
  expect(mocks.savePlan).toHaveBeenCalledTimes(1)
  expect(host.textContent).toContain('新增任务')
  expect(host.textContent).toContain('整理实验笔记')
})

it('toggles a single split panel, preserves local drafts, and saves notes or materials', async () => {
  localStorage.setItem('mx_rail_quick_note', JSON.stringify({ title: '旧草稿', content: '未保存内容' }))
  await mount()

  await act(async () => { railButton('分栏笔记')!.click() })
  // A cold lazy import can exceed the normal query settle interval.
  await act(async () => { await import('../../features/notes/SplitNotesPanel') })
  const panel = host.querySelector('[aria-label="分栏笔记工作区"]')!
  expect(panel).not.toBeNull()

  const titleInput = panel.querySelector<HTMLInputElement>('input[aria-label="笔记标题"]')!
  const bodyArea = panel.querySelector<HTMLTextAreaElement>('textarea[aria-label="分栏笔记内容"]')!
  expect(titleInput.value).toBe('旧草稿')
  expect(bodyArea.value).toBe('未保存内容')
  await act(async () => {
    setFieldValue(titleInput, '注意力机制速记')
    setFieldValue(bodyArea, 'Scaled dot-product attention 除以 sqrt(d_k)。')
  })

  // Draft is persisted to localStorage
  expect(JSON.parse(localStorage.getItem('mx_rail_quick_note') || '{}')).toEqual({
    title: '注意力机制速记',
    content: 'Scaled dot-product attention 除以 sqrt(d_k)。',
  })

  await act(async () => { railButton('分栏笔记')!.click() })
  expect(host.querySelector('[aria-label="分栏笔记工作区"]')).toBeNull()
  await act(async () => { railButton('分栏笔记')!.click() })
  await settle()
  expect(railButton('分栏笔记')!.getAttribute('aria-expanded')).toBe('true')
  expect(useShell.getState().rightRailCount).toBe(1)
  expect(host.querySelectorAll('[aria-label="分栏笔记工作区"]')).toHaveLength(1)
  expect(host.querySelector<HTMLTextAreaElement>('textarea')?.value).toBe('Scaled dot-product attention 除以 sqrt(d_k)。')

  // Save draft to Notes by default
  const saveNoteBtn = [...host.querySelectorAll<HTMLButtonElement>('button')].find(b =>
    b.textContent?.includes('保存到笔记'),
  )!
  await act(async () => { saveNoteBtn.click() })
  await settle()

  expect(mocks.createNote).toHaveBeenCalledWith({
    title: '注意力机制速记',
    content: 'Scaled dot-product attention 除以 sqrt(d_k)。',
    note_type: 'general',
    material_id: null,
    tags: ['分栏笔记'],
  })
  expect(localStorage.getItem('mx_rail_quick_note')).toBeNull()

  // Secondary action still supports saving directly to Materials
  const dockedTitle = host.querySelector<HTMLInputElement>('input[aria-label="笔记标题"]')!
  const dockedBody = host.querySelector<HTMLTextAreaElement>('textarea[aria-label="分栏笔记内容"]')!
  await act(async () => {
    setFieldValue(dockedTitle, '课堂资料摘录')
    setFieldValue(dockedBody, '![diagram](/api/images/demo.png)')
  })
  const saveMatBtn = [...host.querySelectorAll<HTMLButtonElement>('button')].find(b =>
    b.textContent?.includes('存为资料'),
  )!
  await act(async () => { saveMatBtn.click() })
  await settle()
  expect(mocks.createMaterial).toHaveBeenCalledWith({
    title: '课堂资料摘录',
    content: '![diagram](/api/images/demo.png)',
    file_type: 'md',
  })

  await act(async () => { railButton('收起分栏笔记')!.click() })
  expect(useShell.getState().splitNotesOpen).toBe(false)
  expect(useShell.getState().rightRailCount).toBe(0)
})

it('lazy-loads Learning Progress metrics only when the progress popover is opened', async () => {
  await mount()
  expect(mocks.getLearningRoadmap).not.toHaveBeenCalled()
  expect(mocks.getDueReviewCount).not.toHaveBeenCalled()

  await act(async () => { railButton('学习进度')!.click() })
  await settle()

  expect(mocks.getLearningRoadmap).toHaveBeenCalledWith('auto')
  expect(mocks.getDueReviewCount).toHaveBeenCalledOnce()
  const dialog = host.querySelector('[role="dialog"][aria-label="学习进度"]')!
  expect(dialog.textContent).toContain('深度学习进阶')
  expect(dialog.textContent).toContain('50%')
  expect(dialog.textContent).toContain('50 分钟 · 2 个番茄')
  expect(dialog.textContent).toContain('4 项待复习')
})

it('omits duplicate pomodoro timer popover on the right utility rail', async () => {
  await mount()

  expect(railButton('番茄钟')).toBeNull()
  expect(host.querySelector('[role="dialog"][aria-label="番茄钟"]')).toBeNull()
})

it('opens split notes for a snippet, uploads pasted images and links active material_id on save', async () => {
  await mount(true, '/materials?id=42')

  await act(async () => {
    requestInsertBlockToNotes({ kind: 'mindmap', markdown: '```mindmap\nroot((梯度下降))\n```', title: '梯度下降导图' })
  })
  await settle()
  const popover = host.querySelector('[aria-label="分栏笔记工作区"]')!
  expect(popover).not.toBeNull()
  const bodyArea = popover.querySelector<HTMLTextAreaElement>('textarea[aria-label="分栏笔记内容"]')!
  expect(bodyArea.value).toContain('```mindmap')

  // Simulate pasting an image file into the Markdown editor
  const imgFile = new File(['png-bytes'], 'diagram.png', { type: 'image/png' })
  await act(async () => {
    const pasteEvent = new Event('paste', { bubbles: true, cancelable: true }) as ClipboardEvent
    Object.defineProperty(pasteEvent, 'clipboardData', { value: { files: [imgFile] } })
    bodyArea.dispatchEvent(pasteEvent)
  })
  await settle()
  expect(mocks.uploadImage).toHaveBeenCalledWith(imgFile)
  expect(bodyArea.value).toContain('![diagram.png](/api/images/demo.png?token=1)')

  // Save to Notes automatically includes material_id: 42 from route context
  const saveNoteBtn = [...popover.querySelectorAll<HTMLButtonElement>('button')].find(b =>
    b.textContent?.includes('保存到笔记'),
  )!
  await act(async () => { saveNoteBtn.click() })
  await settle()
  expect(mocks.createNote).toHaveBeenCalledWith(expect.objectContaining({
    title: '梯度下降导图',
    material_id: 42,
    tags: ['分栏笔记'],
  }))
})

it('auto-collapses utility popovers on outside pointerdown while still supporting toggle and explicit close', async () => {
  await mount()

  // Open Today Tasks card and dismiss via outside pointerdown
  await act(async () => { railButton('今日任务')!.click() })
  await settle()
  expect(host.querySelector('[role="dialog"][aria-label="今日任务"]')).not.toBeNull()

  await act(async () => {
    document.body.dispatchEvent(new Event('pointerdown', { bubbles: true }))
  })
  expect(host.querySelector('[role="dialog"][aria-label="今日任务"]')).toBeNull()

  // Open Learning Progress card and dismiss via outside pointerdown
  await act(async () => { railButton('学习进度')!.click() })
  await settle()
  expect(host.querySelector('[role="dialog"][aria-label="学习进度"]')).not.toBeNull()

  await act(async () => {
    document.body.dispatchEvent(new Event('pointerdown', { bubbles: true }))
  })
  expect(host.querySelector('[role="dialog"][aria-label="学习进度"]')).toBeNull()

  // Open contextual railPanel and verify capture-phase dismissal works even when target stops propagation
  await act(async () => {
    useChrome.setState({
      railPanel: {
        id: 'chapter-outline',
        label: '章节目录',
        icon: <BookOpen />,
        render: close => <button type="button" onClick={close}>关闭目录</button>,
      },
    }, true)
  })
  await act(async () => { railButton('章节目录')!.click() })
  await settle()
  expect(host.querySelector('[role="dialog"][aria-label="章节目录"]')).not.toBeNull()

  const outsideStopper = document.createElement('button')
  const stopListener = vi.fn((e: Event) => e.stopPropagation())
  outsideStopper.addEventListener('pointerdown', stopListener)
  document.body.append(outsideStopper)
  try {
    const ev = new Event('pointerdown', { bubbles: true, cancelable: true })
    await act(async () => { outsideStopper.dispatchEvent(ev) })
    expect(ev.defaultPrevented).toBe(false)
    expect(stopListener).toHaveBeenCalledOnce()
    expect(host.querySelector('[role="dialog"][aria-label="章节目录"]')).toBeNull()
  } finally {
    outsideStopper.remove()
  }

  // Clicking the same rail button again still toggles closed cleanly (pointerdown inside rail must not double-toggle)
  await act(async () => { railButton('学习进度')!.click() })
  await settle()
  expect(host.querySelector('[role="dialog"][aria-label="学习进度"]')).not.toBeNull()

  const progressBtn = railButton('学习进度')!
  await act(async () => {
    progressBtn.dispatchEvent(new Event('pointerdown', { bubbles: true }))
    progressBtn.click()
  })
  expect(host.querySelector('[role="dialog"][aria-label="学习进度"]')).toBeNull()

  // Explicit close button closes Today Tasks and restores focus to the rail trigger
  await act(async () => { railButton('今日任务')!.click() })
  await settle()
  const tasksDialog = host.querySelector('[role="dialog"][aria-label="今日任务"]')!
  expect(tasksDialog).not.toBeNull()

  const closeBtn = tasksDialog.querySelector<HTMLButtonElement>('button[aria-label="收起面板"]')!
  expect(closeBtn).not.toBeNull()
  await act(async () => { closeBtn.click() })
  expect(host.querySelector('[role="dialog"][aria-label="今日任务"]')).toBeNull()
  expect(document.activeElement).toBe(railButton('今日任务'))
})

it('keeps Today Tasks popover open when interacting inside the popover, portaled menus, or during IME composition', async () => {
  await mount()

  await act(async () => { railButton('今日任务')!.click() })
  await settle()
  const tasksDialog = host.querySelector('[role="dialog"][aria-label="今日任务"]')!
  expect(tasksDialog).not.toBeNull()

  // Interacting with the task input inside the popover keeps it open
  const taskInput = tasksDialog.querySelector<HTMLInputElement>('input[aria-label="添加今日待办"]')!
  expect(taskInput).not.toBeNull()
  await act(async () => {
    taskInput.dispatchEvent(new Event('pointerdown', { bubbles: true }))
    taskInput.click()
  })
  expect(host.querySelector('[role="dialog"][aria-label="今日任务"]')).not.toBeNull()

  // Interacting with a task row inside the popover keeps it open
  const taskRow = tasksDialog.querySelector<HTMLButtonElement>('button[role="checkbox"]')!
  expect(taskRow).not.toBeNull()
  await act(async () => {
    taskRow.dispatchEvent(new Event('pointerdown', { bubbles: true }))
  })
  expect(host.querySelector('[role="dialog"][aria-label="今日任务"]')).not.toBeNull()

  // Interacting with portaled overlays/menus outside the popover keeps it open
  const portalSpecs: Array<[string, string]> = [
    ['data-radix-popper-content-wrapper', ''],
    ['role', 'menu'],
    ['role', 'listbox'],
    ['role', 'alertdialog'],
    ['data-mx-keep-rail-open', 'true'],
  ]
  for (const [attr, val] of portalSpecs) {
    const portal = document.createElement('div')
    portal.setAttribute(attr, val)
    const item = document.createElement('button')
    portal.append(item)
    document.body.append(portal)
    try {
      await act(async () => {
        item.dispatchEvent(new Event('pointerdown', { bubbles: true }))
      })
      expect(host.querySelector('[role="dialog"][aria-label="今日任务"]')).not.toBeNull()
    } finally {
      portal.remove()
    }
  }

  // Active IME composition protects the popover from outside pointerdown until composition ends
  await act(async () => {
    taskInput.dispatchEvent(new Event('compositionstart', { bubbles: true }))
    document.body.dispatchEvent(new Event('pointerdown', { bubbles: true }))
  })
  expect(host.querySelector('[role="dialog"][aria-label="今日任务"]')).not.toBeNull()

  await act(async () => {
    taskInput.dispatchEvent(new Event('compositionend', { bubbles: true }))
    document.body.dispatchEvent(new Event('pointerdown', { bubbles: true }))
  })
  expect(host.querySelector('[role="dialog"][aria-label="今日任务"]')).toBeNull()
})

it('dismisses Today Tasks on outside input click without stealing focus back to the rail button', async () => {
  await mount()

  const externalInput = document.createElement('input')
  externalInput.setAttribute('aria-label', '外部输入框')
  document.body.append(externalInput)

  try {
    const tasksTrigger = railButton('今日任务')!
    await act(async () => { tasksTrigger.click() })
    await settle()

    const tasksDialog = host.querySelector('[role="dialog"][aria-label="今日任务"]')!
    const taskInput = tasksDialog.querySelector<HTMLInputElement>('input[aria-label="添加今日待办"]')!
    expect(document.activeElement).toBe(taskInput)

    // Real pointerdown fires before focus moves to the external input; closing must NOT refocus the rail button
    const downEvent = new Event('pointerdown', { bubbles: true, cancelable: true })
    await act(async () => {
      externalInput.dispatchEvent(downEvent)
    })
    expect(downEvent.defaultPrevented).toBe(false)
    expect(host.querySelector('[role="dialog"][aria-label="今日任务"]')).toBeNull()
    expect(document.activeElement).not.toBe(tasksTrigger)

    // Focusing the external input directly during/after outside pointerdown preserves focus in the external input
    await act(async () => { tasksTrigger.click() })
    await settle()
    expect(host.querySelector('[role="dialog"][aria-label="今日任务"]')).not.toBeNull()

    await act(async () => {
      externalInput.focus()
      externalInput.dispatchEvent(new Event('pointerdown', { bubbles: true }))
    })
    expect(host.querySelector('[role="dialog"][aria-label="今日任务"]')).toBeNull()
    expect(document.activeElement).toBe(externalInput)
    expect(document.activeElement).not.toBe(tasksTrigger)

    // Keyboard Escape still restores focus to the rail trigger for accessibility
    await act(async () => { tasksTrigger.click() })
    await settle()
    await act(async () => {
      document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }))
    })
    expect(host.querySelector('[role="dialog"][aria-label="今日任务"]')).toBeNull()
    expect(document.activeElement).toBe(tasksTrigger)
  } finally {
    externalInput.remove()
  }
})

it('supports folder-grouped split note picker, folder-scoped note creation, and opening a note via split event', async () => {
  localStorage.setItem('maieutor:note-custom-folders:1', JSON.stringify(['Agent 目录']))
  const studyDb = await import('../../db/studyDb')
  const { openNoteInSplitPanel } = await import('../../features/notes/splitNoteEvents')
  await studyDb.openStudyDatabase({ id: 1, created_at: '2026-09-01' })
  await studyDb.db.notes.clear()
  try {
    await mount()
    await act(async () => { railButton('分栏笔记')!.click() })
    await act(async () => { await import('../../features/notes/SplitNotesPanel') })
    await settle()

    // Close button on SplitNotesPanel has mobileCloseBtn class (hidden on desktop)
    const panel = host.querySelector('[aria-label="分栏笔记工作区"]')!
    const panelCloseBtn = panel.querySelector<HTMLButtonElement>('button[aria-label="收起分栏笔记"]')
    expect(panelCloseBtn?.className).toContain('mobileCloseBtn')

    // Open note picker and create a note directly inside 'Agent 目录'
    const pickerBtn = panel.querySelector<HTMLButtonElement>('button[title="切换或搜索笔记"]')!
    await act(async () => { pickerBtn.click() })
    await settle()
    const addInFolderBtn = document.body.querySelector<HTMLButtonElement>('button[aria-label="在「Agent 目录」下新建笔记"]')!
    expect(addInFolderBtn).not.toBeNull()
    await act(async () => { addInFolderBtn.click() })
    await settle()

    const stored = await studyDb.db.notes.toArray()
    const created = stored.find(n => n.folder_path === 'Agent 目录')
    expect(created).toBeTruthy()

    // Close split notes via rail, then trigger openNoteInSplitPanel to open that note side-by-side
    await act(async () => { railButton('分栏笔记')!.click() })
    expect(useShell.getState().splitNotesOpen).toBe(false)
    await act(async () => { openNoteInSplitPanel(created!._localId) })
    await settle()
    expect(useShell.getState().splitNotesOpen).toBe(true)
  } finally {
    await studyDb.db.notes.clear().catch(() => {})
    studyDb.closeStudyDatabase()
    localStorage.removeItem('maieutor:note-custom-folders:1')
  }
})

it('renders per-chapter status card inside Learning Progress popover and switches chapters cleanly', async () => {
  await mount(true, '/materials?id=42&chapter=101')

  await act(async () => { railButton('学习进度')!.click() })
  await settle()

  const popover = host.querySelector('[role="dialog"][aria-label="学习进度"]')!
  expect(popover).not.toBeNull()
  expect(popover.querySelector('section[aria-label="本章学习进度"]')).not.toBeNull()
  expect(popover.textContent).toContain('Transformer 实战指南')
  expect(popover.textContent).toContain('第 1 章：注意力机制')
  expect(popover.textContent).toContain('已练 2 / 3 个核心知识点')
  expect(popover.textContent).toContain('Scaled Dot-Product')
  expect(popover.textContent).toContain('位置编码 RoPE')

  // Switch to Chapter 2 pill
  const ch2Tab = [...popover.querySelectorAll<HTMLButtonElement>('button')].find(b =>
    b.textContent?.includes('第2章'),
  )!
  expect(ch2Tab).toBeTruthy()
  await act(async () => { ch2Tab.click() })
  await settle()

  expect(popover.textContent).toContain('第 2 章：前馈网络与残差')
  expect(popover.textContent).toContain('LayerNorm')
  expect(popover.textContent).toContain('SwiGLU')
})
