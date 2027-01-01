import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { MemoryRouter } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { TooltipProvider } from '@radix-ui/react-tooltip'
import { BookOpen } from 'lucide-react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { RightUtilityRail } from './RightUtilityRail'
import { useChrome, useShell } from './shellStore'
import { useAuthStore } from '../../stores/authStore'
import { usePomodoroStore } from '../../stores/pomodoroStore'
import { localDay } from '../../lib/dates'

const mocks = vi.hoisted(() => ({
  listDailyTasks: vi.fn(),
  updateGoalTask: vi.fn(),
  getPlan: vi.fn(),
  savePlan: vi.fn(),
  createMaterial: vi.fn(),
  getDueReviewCount: vi.fn(),
  getDailyStats: vi.fn(),
  getLearningRoadmap: vi.fn(),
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
vi.mock('../../services/reviewApi', () => ({
  getDueReviewCount: (...args: unknown[]) => mocks.getDueReviewCount(...args),
  getReviewSummary: vi.fn(async () => ({ cards_due: 0, wrong_due: 0, tasks_due: 0, total_due: 0, items: [] })),
}))
vi.mock('../../services/pomodoroApi', () => ({
  getDailyStats: (...args: unknown[]) => mocks.getDailyStats(...args),
  startPomodoro: vi.fn(async () => ({ id: 99, session_id: null })),
  completePomodoro: vi.fn(async () => ({ id: 99 })),
}))
vi.mock('../../services/learningRoadmapApi', () => ({
  getLearningRoadmap: (...args: unknown[]) => mocks.getLearningRoadmap(...args),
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

async function mount(ready = true) {
  await act(async () => {
    root.render(
      <MemoryRouter>
        <QueryClientProvider client={client}>
          <TooltipProvider>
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

  useAuthStore.setState({
    user: { id: 1, username: 'learner', email: 'l@example.com', is_active: true, created_at: '2026-09-01' },
    isAuthenticated: true,
    isLoading: false,
    offlineSession: false,
  })
  useShell.setState({
    asideOpen: false,
    quickNotePinned: false,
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

it('renders the 4 global tools and top contextual action for chrome.railAction or chrome.aside', async () => {
  await mount()

  expect(railButton('今日任务')).not.toBeNull()
  expect(railButton('随手笔记')).not.toBeNull()
  expect(railButton('学习进度')).not.toBeNull()
  expect(railButton('番茄钟')).not.toBeNull()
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

it('opens Quick Note, pins into a docked panel with right-rail obstruction, persists draft, and saves via createMaterial', async () => {
  await mount()

  await act(async () => { railButton('随手笔记')!.click() })
  const popover = host.querySelector('[role="dialog"][aria-label="随手笔记"]')!
  expect(popover).not.toBeNull()

  const titleInput = popover.querySelector<HTMLInputElement>('input[aria-label="笔记标题（可选）"]')!
  const bodyArea = popover.querySelector<HTMLTextAreaElement>('textarea[aria-label="随手笔记内容"]')!
  await act(async () => {
    setFieldValue(titleInput, '注意力机制速记')
    setFieldValue(bodyArea, 'Scaled dot-product attention 除以 sqrt(d_k)。')
  })

  // Draft is persisted to localStorage
  expect(JSON.parse(localStorage.getItem('mx_rail_quick_note') || '{}')).toEqual({
    title: '注意力机制速记',
    content: 'Scaled dot-product attention 除以 sqrt(d_k)。',
  })

  // Pin to docked persistent side panel
  await act(async () => { railButton('固定为侧栏')!.click() })
  expect(useShell.getState().quickNotePinned).toBe(true)
  expect(useShell.getState().rightRailCount).toBe(1)
  expect(host.querySelector('[data-testid="rail-docked-note"]')).not.toBeNull()
  expect(host.querySelector('[role="dialog"][aria-label="随手笔记"]')).toBeNull()

  // Save draft to materials library
  const saveBtn = [...host.querySelectorAll<HTMLButtonElement>('button')].find(b =>
    b.textContent?.includes('保存到资料库'),
  )!
  await act(async () => { saveBtn.click() })
  await settle()

  expect(mocks.createMaterial).toHaveBeenCalledWith({
    title: '注意力机制速记',
    content: 'Scaled dot-product attention 除以 sqrt(d_k)。',
    file_type: 'md',
  })
  expect(localStorage.getItem('mx_rail_quick_note')).toBeNull()

  // Unpinning releases obstruction
  await act(async () => { railButton('取消固定')!.click() })
  expect(useShell.getState().quickNotePinned).toBe(false)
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

it('opens Pomodoro mini-timer popover with countdown, presets, Start/Pause/Resume controls, and live progress ring', async () => {
  await mount()

  await act(async () => { railButton('番茄钟')!.click() })
  const dialog = host.querySelector('[role="dialog"][aria-label="番茄钟"]')!
  expect(dialog).not.toBeNull()
  expect(dialog.textContent).toContain('25:00')

  // Switch preset to 15 min
  const preset15 = [...dialog.querySelectorAll<HTMLButtonElement>('button')].find(b => b.textContent?.trim() === '15 分')!
  await act(async () => { preset15.click() })
  expect(dialog.textContent).toContain('15:00')

  // Start timer
  const startBtn = [...dialog.querySelectorAll<HTMLButtonElement>('button')].find(b => b.textContent?.includes('开始专注'))!
  await act(async () => { startBtn.click() })
  expect(usePomodoroStore.getState().isRunning).toBe(true)
  expect(usePomodoroStore.getState().duration).toBe(15)
  expect(railButton('番茄钟')?.getAttribute('data-running')).toBe('true')
  expect(railButton('番茄钟')?.querySelector('svg circle')).not.toBeNull()

  // Pause timer
  const pauseBtn = [...dialog.querySelectorAll<HTMLButtonElement>('button')].find(b => b.textContent?.includes('暂停'))!
  await act(async () => { pauseBtn.click() })
  expect(usePomodoroStore.getState().isPaused).toBe(true)

  // Resume button appears when paused
  const resumeBtn = [...dialog.querySelectorAll<HTMLButtonElement>('button')].find(b => b.textContent?.includes('继续'))!
  expect(resumeBtn).not.toBeNull()
})

it('focuses the task input on open, restores focus to its trigger on Escape, and ignores IME Escape', async () => {
  await mount()
  const trigger = railButton('今日任务')!
  await act(async () => { trigger.click() })
  const dialog = host.querySelector('[role="dialog"][aria-label="今日任务"]')!
  const input = dialog.querySelector<HTMLInputElement>('input[type="text"]')!
  expect(document.activeElement).toBe(input)

  // 输入法组词时的 Escape 只取消候选框，不应收起面板。
  input.dispatchEvent(new CompositionEvent('compositionstart', { bubbles: true }))
  await act(async () => { document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true })) })
  expect(host.querySelector('[role="dialog"][aria-label="今日任务"]')).not.toBeNull()
  input.dispatchEvent(new CompositionEvent('compositionend', { bubbles: true }))

  await act(async () => { document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true })) })
  expect(host.querySelector('[role="dialog"]')).toBeNull()
  expect(document.activeElement).toBe(trigger)

  // 键盘可达：打开后可用按钮关闭，并回到触发按钮。
  await act(async () => { trigger.click() })
  const close = host.querySelector<HTMLButtonElement>('[role="dialog"] button[aria-label="收起面板"]')!
  await act(async () => { close.click() })
  expect(host.querySelector('[role="dialog"]')).toBeNull()
  expect(document.activeElement).toBe(trigger)
})

it('auto-collapses the popover on outside pointerdown without stealing focus', async () => {
  await mount()
  await act(async () => { railButton('学习进度')!.click() })
  expect(host.querySelector('[role="dialog"][aria-label="学习进度"]')).not.toBeNull()
  const outside = document.createElement('button')
  document.body.append(outside)
  outside.focus()
  await act(async () => {
    outside.dispatchEvent(new PointerEvent('pointerdown', { bubbles: true }))
  })
  expect(host.querySelector('[role="dialog"]')).toBeNull()
  expect(document.activeElement).toBe(outside)
  outside.remove()
})
