import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, useLocation } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { TooltipProvider } from '../../ui'
import type { CoachNudge } from '../../services/coachApi'
import { TodayPage } from './TodayPage'

const mocks = vi.hoisted(() => ({
  getLearningFocus: vi.fn(),
  listCoachNudges: vi.fn(),
  markCoachNudgeShown: vi.fn(),
  getCoachPersonas: vi.fn(),
  listGoals: vi.fn(),
  updateGoalTask: vi.fn(),
  latestHandoff: vi.fn(),
  getAutoDailyHandoff: vi.fn(),
  updateHandoffNextStep: vi.fn(),
  getHandoffDraft: vi.fn(),
  getPlan: vi.fn(),
  savePlan: vi.fn(),
  getDailyStats: vi.fn(),
  listProjects: vi.fn(),
  getLearningRoadmap: vi.fn(),
  getReviewSummary: vi.fn(),
  getTodayPrimaryAction: vi.fn(),
  getTodayHighlights: vi.fn(),
  useTodayData: vi.fn(),
  askAbout: vi.fn(),
}))

vi.mock('../../services/reviewApi', () => ({
  getDueReviewCount: vi.fn(),
  getReviewSummary: mocks.getReviewSummary,
}))

vi.mock('../../services/coachApi', () => ({
  getLearningFocus: mocks.getLearningFocus,
  listCoachNudges: mocks.listCoachNudges,
  markCoachNudgeShown: mocks.markCoachNudgeShown,
  getCoachPersonas: mocks.getCoachPersonas,
  recordCoachNudgeFeedback: vi.fn(),
  startCoachNudgeAction: vi.fn(),
  getCoachNudgeDraft: vi.fn(),
  confirmCoachNudgeDraft: vi.fn(),
  isSilentPrepNudge: () => false,
}))

vi.mock('../../services/goalApi', () => ({
  listGoals: mocks.listGoals,
  updateGoalTask: mocks.updateGoalTask,
}))

vi.mock('../../services/learningHandoffApi', () => ({
  getAutoDailyHandoff: mocks.getAutoDailyHandoff,
  updateHandoffNextStep: mocks.updateHandoffNextStep,
  getHandoffDraft: mocks.getHandoffDraft,
  saveHandoff: vi.fn(),
}))

vi.mock('../../services/planApi', () => ({
  getPlan: mocks.getPlan,
  savePlan: mocks.savePlan,
}))

vi.mock('../../services/pomodoroApi', () => ({
  getDailyStats: mocks.getDailyStats,
}))

vi.mock('../../services/conversationApi', () => ({
  listProjects: mocks.listProjects,
}))

vi.mock('../../services/learningRoadmapApi', () => ({
  getLearningRoadmap: mocks.getLearningRoadmap,
}))

vi.mock('../../services/todayApi', () => ({
  getTodayPrimaryAction: mocks.getTodayPrimaryAction,
  getTodayHighlights: mocks.getTodayHighlights,
}))

vi.mock('./useTodayData', () => ({
  prioritizeDailyTasks: <T,>(items: T[]) => items,
  shouldOfferFocusTimer: () => false,
  useTodayData: mocks.useTodayData,
}))

vi.mock('../../stores/authStore', () => ({
  useAuthStore: (selector: (st: { user: { id: number; username: string } }) => unknown) =>
    selector({ user: { id: 1, username: '学习者' } }),
}))

vi.mock('../../app/shell/shellStore', () => ({
  usePageChrome: () => {},
  useShell: (selector: (st: { setAsideOpen: () => void }) => unknown) =>
    selector({ setAsideOpen: () => {} }),
}))

vi.mock('../companion/companionStore', () => ({
  useCompanion: (
    selector: (st: { setContext: () => void; askAbout: (topic: string) => void }) => unknown,
  ) => selector({ setContext: () => {}, askAbout: mocks.askAbout }),
}))

function buildTodayData(
  draftCards: Array<{ id: string; actionId: string; kind: '任务'; title: string; body: string; cites: number[]; response: unknown }> = [],
) {
  return {
    today: '2026-11-29',
    dashboard: { data: { today_study_minutes: 15, due_review_count: 1, due_card_count: 4 }, isLoading: false, isError: false },
    ctx: { data: { active_goal: { id: 1, title: '数据库内核', progress: { pending_task_count: 2 } } }, isLoading: false, isError: false },
    brief: { data: null, isLoading: false, isError: false },
    tasks: { data: [], isLoading: false, isError: false },
    reviews: { data: [], isLoading: false, isError: false },
    courses: {
      data: {
        courses: [{
          goal_id: 1,
          title: '数据库内核',
          material_id: 7,
          material_title: '数据库系统概念.pdf',
          status: 'active',
          progress: { done: 2, total: 5, percent: 40 },
          current_chapter: { id: 11, title: '第 3 章 索引', page_start: null },
          next_chapter: { id: 11, title: '第 3 章 索引', est_minutes: 25 },
          today_task_count: 0,
          deadline: null,
        }],
        primary_goal_id: 1,
      },
      isLoading: false,
      isError: false,
    },
    nextAction: {
      data: { kind: 'lesson', title: '继续第 3 章 索引', subtitle: '', target: '/materials/7', reason: '' },
      isLoading: false,
      isError: false,
    },
    week: { data: [], isLoading: false, isError: false },
    quote: { data: { content: '不要因为走得太慢而停下脚步。', author: '佚名', source_type: 'preset' } },
    candidates: { data: [] },
    sources: [],
    plan: {
      candidates: [
        { key: 'task-1', kind: 'task', title: '理解 InnoDB 二级索引', reason: '今天安排的核心内容', cta: '去完成', route: '/goals', cites: [] },
      ],
      extras: [],
      minimumDone: false,
      setup: null,
    },
    queue: [],
    draftCards,
    draftsLoading: false,
    memories: [],
    dailyLimit: 'auto',
    setDailyLimit: vi.fn(),
    loading: false,
    error: false,
    secondaryReady: true,
    criticalStates: { dashboard: 'ready', goals: 'ready', tasks: 'ready', reviews: 'ready' },
    recommendationsReady: true,
    queueKnownEmpty: true,
    tasksAllDone: false,
    reviewsDone: true,
    refetchAll: vi.fn(),
  }
}

let root: Root
let host: HTMLDivElement
let qc: QueryClient

async function settle() {
  for (let i = 0; i < 12; i++) {
    await act(async () => {
      await new Promise(resolve => setTimeout(resolve, 10))
    })
  }
}

function setInputValue(input: HTMLInputElement, value: string) {
  const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')?.set
  setter?.call(input, value)
  input.dispatchEvent(new Event('input', { bubbles: true }))
}

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  vi.clearAllMocks()
  qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
  mocks.getLearningFocus.mockResolvedValue(null)
  mocks.listCoachNudges.mockResolvedValue([])
  mocks.markCoachNudgeShown.mockResolvedValue({ id: 'cn_1', status: 'shown' })
  mocks.getCoachPersonas.mockResolvedValue([{ id: 'p1', name: '严格导师', active: true }])
  mocks.listGoals.mockResolvedValue([{ id: 1, title: '数据库内核', status: 'active' }])
  mocks.updateGoalTask.mockResolvedValue({ id: 1, status: 'completed' })
  mocks.latestHandoff.mockResolvedValue({ handoff: null })
  mocks.updateHandoffNextStep.mockResolvedValue({})
  mocks.getAutoDailyHandoff.mockResolvedValue({
    status: 'ready', is_today: true, generated_by: 'heuristic', study_date: '2026-11-29',
    scope_key: 'goal:1', version: 1, next_step_overridden: false, goal_id: 1,
    goal_title: '数据库内核', continue_route: '/coach',
    handoff: { stage: '索引练习', teaching_round: null, next_lesson: 'B+ 树页分裂', completed: ['复习了索引基础', '画了 B+ 树结构', '整理页分裂条件'], pending_verification: ['写一次范围扫描'], next_step: '继续学索引', evidence_refs: [] },
  })
  mocks.getHandoffDraft.mockResolvedValue(null)
  mocks.getPlan.mockResolvedValue({ date: '2026-11-29', content: '', version: 0 })
  mocks.savePlan.mockImplementation(async (date: string, content: string, version?: number) => ({
    date,
    content,
    version: (version ?? 0) + 1,
  }))
  mocks.getDailyStats.mockResolvedValue([
    { date: '2026-11-29', count: 2, completed_count: 2, total_minutes: 55 },
    { date: '2026-11-28', count: 1, completed_count: 1, total_minutes: 25 },
  ])
  mocks.listProjects.mockResolvedValue([
    { id: 10, name: 'LLM Agent 实战', color: '#4A7C59', is_archived: false, conversation_count: 3, material_ids: [1, 2] },
  ])
  mocks.getLearningRoadmap.mockResolvedValue({
    goal: { id: 1, title: '数据库内核' },
    summary: { required_total: 10, mastered: 4 },
  })
  mocks.getReviewSummary.mockResolvedValue({
    cards_due: 5,
    wrong_due: 3,
    tasks_due: 2,
    items: [
      { kind: 'card', id: 1, title: 'Card 1', due_at: '2026-11-29T10:00:00Z' },
      { kind: 'wrong', id: 2, title: 'Wrong 1', due_at: '2026-11-29T10:00:00Z' },
      { kind: 'task', id: 3, title: 'Task 1', due_at: '2026-11-29T10:00:00Z' },
    ],
  })
  mocks.getTodayPrimaryAction.mockResolvedValue({
    primary_action: {
      kind: 'continue_chapter',
      badge: '今日重点',
      title: '继续学习第 3 章 索引',
      handoff: '上次学到 B+ 树页分裂，今天继续',
      cta: '继续学习',
      route: '/lesson/1/11',
      estimated_minutes: 25,
    },
    counts: { due_retests: 0, due_reviews: 5, due_anki: 3, total_due: 8 },
  })
  mocks.getTodayHighlights.mockResolvedValue({ items: [], total: 0 })
  mocks.useTodayData.mockReturnValue(buildTodayData())
})

afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
  qc.clear()
})

describe('TodayPage redesigned cockpit', () => {
  it('mounts restrained LearningHandoff controls and opens the read dialog on demand', async () => {
    await act(async () => {
      root.render(
        <MemoryRouter>
          <QueryClientProvider client={qc}>
            <TooltipProvider>
              <TodayPage />
            </TooltipProvider>
          </QueryClientProvider>
        </MemoryRouter>,
      )
    })
    await settle()

    expect(host.textContent).toContain('查看详情')
    expect(host.textContent).not.toContain('结束今日学习')
    expect(document.querySelector('[role="dialog"]')).toBeNull()

    const readBtn = [...host.querySelectorAll('button')].find(btn => btn.textContent?.includes('查看详情'))!
    await act(async () => { readBtn.click() })
    await settle()

    expect(document.querySelector('[role="dialog"]')).not.toBeNull()
    expect(mocks.listGoals).toHaveBeenCalledWith('active')
  })

  it('mounts CoachSuggestion and folds legacy Drafts into a compact disclosure', async () => {
    const now = new Date()
    const activeNudge: CoachNudge = {
      id: 'cn_today_1',
      skill_id: 'learning_priority',
      status: 'pending',
      title: '今日重点建议',
      body: '先做两道聚簇索引检索题巩固记忆。',
      priority: 'medium',
      channel: 'agent_panel',
      requires_confirmation: false,
      suggested_action: { type: 'open_route', label: '去练习', route: '/review' },
      explainability: { proactive: { window_key: 'morning' } },
      created_at: now.toISOString(),
      expires_at: new Date(now.valueOf() + 3_600_000).toISOString(),
    } as CoachNudge
    mocks.listCoachNudges.mockResolvedValue([activeNudge])
    mocks.useTodayData.mockReturnValue(
      buildTodayData([
        {
          id: 'weakness_drill:补练索引',
          actionId: 'weakness_drill',
          kind: '任务',
          title: '补练索引回表',
          body: '预计 15 分钟。',
          cites: [],
          response: {},
        },
      ]),
    )

    await act(async () => {
      root.render(
        <MemoryRouter>
          <QueryClientProvider client={qc}>
            <TooltipProvider>
              <TodayPage />
            </TooltipProvider>
          </QueryClientProvider>
        </MemoryRouter>,
      )
    })
    await settle()

    expect(host.textContent).toContain('先做两道聚簇索引检索题巩固记忆')
    expect(host.textContent).not.toContain('待你确认')
    expect(host.textContent).toContain('还有 1 条待确认学习草案')
  })

  it('places the motivational quote at top without greeting, renders heatmap + project progress, and keeps one header button', async () => {
    function RouteProbe() {
      const loc = useLocation()
      return <output data-testid="route">{loc.pathname}</output>
    }

    await act(async () => {
      root.render(
        <MemoryRouter initialEntries={['/today']}>
          <QueryClientProvider client={qc}>
            <TooltipProvider>
              <TodayPage />
              <RouteProbe />
            </TooltipProvider>
          </QueryClientProvider>
        </MemoryRouter>,
      )
    })
    await settle()

    const header = host.querySelector('header')!
    expect(header.textContent).not.toMatch(/早上好|中午好|下午好|晚上好|夜深了/)
    expect(header.textContent).toContain('不要因为走得太慢而停下脚步')
    expect(header.querySelectorAll('button')).toHaveLength(1)
    const cardMetric = header.querySelector('a[href="/anki"]')
    expect(cardMetric).not.toBeNull()
    expect(cardMetric?.textContent).toContain('记忆卡')
    expect(cardMetric?.textContent).toContain('4 张')

    // No noisy task limit dropdown
    expect(host.querySelector('select[aria-label="今日路线任务上限"]')).toBeNull()

    // Heatmap intensity reflects daily minutes
    const todayCell = host.querySelector('[data-day="2026-11-29"]')
    const prevCell = host.querySelector('[data-day="2026-11-28"]')
    expect(todayCell?.getAttribute('data-level')).toBe('3')
    expect(prevCell?.getAttribute('data-level')).toBe('2')

    // Project progress lists active goal & project cleanly
    const projectSection = host.querySelector('section[aria-label="项目进度"]')!
    expect(projectSection.textContent).toContain('数据库内核')
    expect(projectSection.textContent).toContain('4/10')
    expect(projectSection.textContent).toContain('LLM Agent 实战')
    expect(projectSection.textContent).toContain('2 资料 · 3 对话')

    // Single header roadmap button navigates to /roadmap
    const routeBtn = header.querySelector<HTMLButtonElement>('button[aria-label="查看学习路线"]')!
    await act(async () => { routeBtn.click() })
    expect(host.querySelector('[data-testid="route"]')?.textContent).toBe('/roadmap')
  })

  it('adds and toggles inline today tasks and syncs directly with calendar plans', async () => {
    mocks.getPlan.mockResolvedValue({
      date: '2026-11-29',
      content: '- [ ] 精读上下文工程第2章\n',
      version: 2,
    })

    await act(async () => {
      root.render(
        <MemoryRouter>
          <QueryClientProvider client={qc}>
            <TooltipProvider>
              <TodayPage />
            </TooltipProvider>
          </QueryClientProvider>
        </MemoryRouter>,
      )
    })
    await settle()

    const input = host.querySelector<HTMLInputElement>('input[aria-label="新增今日任务"]')!
    const form = input.closest('form')!
    await act(async () => {
      setInputValue(input, '整理 B+ 树笔记')
    })
    await act(async () => {
      form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }))
    })
    await settle()

    expect(mocks.savePlan).toHaveBeenCalledWith(
      '2026-11-29',
      '- [ ] 精读上下文工程第2章\n\n- [ ] 整理 B+ 树笔记\n',
      2,
    )

    // Toggle existing task -> marks [x] in daily plan
    const toggleBtn = host.querySelector<HTMLButtonElement>('button[aria-label="标记完成：精读上下文工程第2章"]')!
    await act(async () => { toggleBtn.click() })
    await settle()

    expect(mocks.savePlan).toHaveBeenLastCalledWith(
      '2026-11-29',
      '- [x] 精读上下文工程第2章\n\n- [ ] 整理 B+ 树笔记\n',
      3,
    )
  })

  it('renders three review chips with separate links and counts from review summary', async () => {
    await act(async () => {
      root.render(
        <MemoryRouter>
          <QueryClientProvider client={qc}>
            <TooltipProvider>
              <TodayPage />
            </TooltipProvider>
          </QueryClientProvider>
        </MemoryRouter>,
      )
    })
    await settle()

    // Verify all three chips are rendered within the TodayTasksCard (role="list")
    const reviewList = host.querySelector('[role="list"][aria-label="到期复习"]')
    expect(reviewList).not.toBeNull()

    const ankiChip = reviewList?.querySelector('a[href="/anki"]')
    const wrongChip = reviewList?.querySelector('a[href="/wrong-questions"]')
    const reviewChip = reviewList?.querySelector('a[href="/review"]')

    expect(ankiChip).not.toBeNull()
    expect(ankiChip?.textContent).toContain('到期记忆卡 5 张')

    expect(wrongChip).not.toBeNull()
    expect(wrongChip?.textContent).toContain('错题 3 道')

    expect(reviewChip).not.toBeNull()
    expect(reviewChip?.textContent).toContain('复习任务 2 条')
  })

  it('does not render review chips when all counts are zero', async () => {
    mocks.getReviewSummary.mockResolvedValue({
      cards_due: 0,
      wrong_due: 0,
      tasks_due: 0,
      items: [],
    })

    await act(async () => {
      root.render(
        <MemoryRouter>
          <QueryClientProvider client={qc}>
            <TooltipProvider>
              <TodayPage />
            </TooltipProvider>
          </QueryClientProvider>
        </MemoryRouter>,
      )
    })
    await settle()

    // The chips container should not exist when all counts are zero
    const reviewList = host.querySelector('[role="list"][aria-label="到期复习"]')
    expect(reviewList).toBeNull()
  })

  it('uses the server learning day across Los Angeles midnight', async () => {
    const data = buildTodayData()
    Object.assign(data.dashboard, { data: { ...data.dashboard.data, today: '2026-03-07', time_zone: 'America/Los_Angeles' } })
    Object.assign(data.tasks, { data: ['07:30', '08:30'].map((hour, i) => ({
      id: 42 + i, goal_id: 1, chapter_id: 38 + i, chapter_title: `工艺${i}`,
      material_id: 7, title: '印刷', status: 'completed', completed_at: `2026-03-08T${hour}:00Z`,
    })) })
    mocks.useTodayData.mockReturnValue(data)
    await act(async () => {
      root.render(<MemoryRouter><QueryClientProvider client={qc}><TooltipProvider>
        <TodayPage />
      </TooltipProvider></QueryClientProvider></MemoryRouter>)
    })
    await settle()
    const chip = [...host.querySelectorAll('button')].find(el => el.textContent?.includes('复盘 ·'))
    expect(chip?.textContent).toContain('工艺0')
  })

  it('offers a coach review for a chapter finished today', async () => {
    const data = buildTodayData()
    ;(data as unknown as { tasks: unknown }).tasks = {
      data: [{
        id: 42,
        goal_id: 1,
        chapter_id: 38,
        chapter_title: '第 2 章 印刷工艺',
        material_id: 7,
        title: '学第 2 章',
        status: 'completed',
        completed_at: new Date().toISOString(),
      }],
      isLoading: false,
      isError: false,
    }
    mocks.useTodayData.mockReturnValue(data)
    mocks.getReviewSummary.mockResolvedValue({
      cards_due: 0,
      wrong_due: 0,
      tasks_due: 0,
      items: [],
    })

    await act(async () => {
      root.render(
        <MemoryRouter>
          <QueryClientProvider client={qc}>
            <TooltipProvider>
              <TodayPage />
            </TooltipProvider>
          </QueryClientProvider>
        </MemoryRouter>,
      )
    })
    await settle()

    const chip = [...host.querySelectorAll('button')]
      .find(node => node.textContent?.includes('复盘 ·')) as HTMLButtonElement | undefined
    expect(chip).toBeTruthy()
    expect(chip!.textContent).toContain('第 2 章 印刷工艺')

    await act(async () => chip!.click())
    await settle()

    expect(mocks.askAbout).toHaveBeenCalledTimes(1)
    const prompt = mocks.askAbout.mock.calls[0][0] as string
    expect(prompt).toContain('帮我复盘')
    expect(prompt).toContain('第 2 章 印刷工艺')
    expect(prompt).toContain('数据库系统概念.pdf')
  })

  it('invalidates only the today plan key after toggling a goal task', async () => {
    const data = buildTodayData()
    ;(data as unknown as { tasks: unknown }).tasks = {
      data: [{
        id: 99,
        goal_id: 1,
        title: '提交里程碑',
        status: 'pending',
        task_type: 'milestone',
        chapter_id: null,
        chapter_title: null,
      }],
      isLoading: false,
      isError: false,
    }
    mocks.useTodayData.mockReturnValue(data)

    await act(async () => {
      root.render(
        <MemoryRouter>
          <QueryClientProvider client={qc}>
            <TooltipProvider>
              <TodayPage />
            </TooltipProvider>
          </QueryClientProvider>
        </MemoryRouter>,
      )
    })
    await settle()

    const invalidateSpy = vi.spyOn(qc, 'invalidateQueries')
    const toggleBtn = host.querySelector<HTMLButtonElement>('button[aria-label="标记完成：提交里程碑"]')!
    await act(async () => { toggleBtn.click() })
    await settle()

    const queryKeys = invalidateSpy.mock.calls.map(([filters]) => filters?.queryKey)
    expect(queryKeys).toContainEqual(['goals', 'daily', '2026-11-29'])
    expect(queryKeys).toContainEqual(['learning', 'dashboard'])
    expect(queryKeys).toContainEqual(['agent', 'goal-context', 'active'])
    expect(queryKeys).not.toContainEqual(['plans'])
    expect(queryKeys.filter(key => key?.[0] === 'plans')).toEqual([
      ['plans', 'day', '2026-11-29'],
    ])
  })

  it('drops the review chip once the chapter was finished on an earlier day', async () => {
    const data = buildTodayData()
    ;(data as unknown as { tasks: unknown }).tasks = {
      data: [{
        id: 43,
        goal_id: 1,
        chapter_id: 38,
        chapter_title: '第 2 章 印刷工艺',
        material_id: 7,
        title: '学第 2 章',
        status: 'completed',
        completed_at: new Date(Date.now() - 3 * 24 * 3600_000).toISOString(),
      }],
      isLoading: false,
      isError: false,
    }
    mocks.useTodayData.mockReturnValue(data)
    mocks.getReviewSummary.mockResolvedValue({
      cards_due: 0,
      wrong_due: 0,
      tasks_due: 0,
      items: [],
    })

    await act(async () => {
      root.render(
        <MemoryRouter>
          <QueryClientProvider client={qc}>
            <TooltipProvider>
              <TodayPage />
            </TooltipProvider>
          </QueryClientProvider>
        </MemoryRouter>,
      )
    })
    await settle()

    const chip = [...host.querySelectorAll('button')]
      .find(node => node.textContent?.includes('复盘 ·'))
    expect(chip).toBeUndefined()
    expect(mocks.askAbout).not.toHaveBeenCalled()
  })

  it('renders only one primary CTA when course and primary_action both exist', async () => {
    await act(async () => {
      root.render(
        <MemoryRouter>
          <QueryClientProvider client={qc}>
            <TooltipProvider>
              <TodayPage />
            </TooltipProvider>
          </QueryClientProvider>
        </MemoryRouter>,
      )
    })
    await settle()

    // Should have exactly one primary CTA button with server-side CTA text
    // Filter out editorial variant buttons by checking className
    const primaryButtons = [...host.querySelectorAll('button')].filter(btn =>
      btn.textContent?.includes('继续学习') && !btn.className.includes('editorial')
    )
    // The primary CTA should use the server-side CTA text '继续学习' not the course CTA
    expect(primaryButtons.length).toBe(1)

    // Should not have a separate '今日主行动' heading (the second card is removed)
    const headings = host.querySelectorAll('h2')
    const primaryActionHeadings = [...headings].filter(h => h.textContent?.includes('今日主行动'))
    expect(primaryActionHeadings.length).toBe(0) // No separate heading for primary action

    // Course card should still show course title
    expect(host.textContent).toContain('数据库内核')
  })

  it('falls back to course CTA when primary_action is not available', async () => {
    // First render with primary_action to test that path works
    await act(async () => {
      root.render(
        <MemoryRouter>
          <QueryClientProvider client={qc}>
            <TooltipProvider>
              <TodayPage />
            </TooltipProvider>
          </QueryClientProvider>
        </MemoryRouter>,
      )
    })
    await settle()

    // Should show server CTA
    expect(host.textContent).toContain('继续学习')

    // Now test without primary_action - clear query cache and mock null
    qc.removeQueries({ queryKey: ['today', 'primary-action', 1] })
    mocks.getTodayPrimaryAction.mockResolvedValue({ primary_action: null as any, counts: { due_retests: 0, due_reviews: 0, due_anki: 0, total_due: 0 } })

    await act(async () => {
      root.render(
        <MemoryRouter>
          <QueryClientProvider client={qc}>
            <TooltipProvider>
              <TodayPage />
            </TooltipProvider>
          </QueryClientProvider>
        </MemoryRouter>,
      )
    })
    await settle()

    // Should render course card with local nextAction CTA
    expect(host.textContent).toContain('数据库内核')
    expect(host.textContent).toContain('继续学 · 25 分钟')
  })

  it('keeps a due retest actionable when the course request fails', async () => {
    const data = buildTodayData()
    Object.assign(data.courses, { isError: true, data: undefined })
    mocks.useTodayData.mockReturnValue(data)
    mocks.getTodayPrimaryAction.mockResolvedValue({
      primary_action: { kind: 'due_retest', badge: '到期', title: '换题验证', handoff: '尝试独立完成', cta: '开始独立复测', route: '/review' },
      counts: { due_retests: 1, due_reviews: 0, due_anki: 0, total_due: 1 },
    } as any)
    await act(async () => {
      root.render(<MemoryRouter><QueryClientProvider client={qc}><TooltipProvider>
        <TodayPage />
      </TooltipProvider></QueryClientProvider></MemoryRouter>)
    })
    await settle()
    expect([...host.querySelectorAll('button')].filter(el => el.textContent?.includes('开始独立复测'))).toHaveLength(1)
    expect(host.textContent).not.toContain('还没有课程')
  })

  it('shows primary action card when no course but primary_action exists', async () => {
    const data = buildTodayData()
    data.courses = { data: { courses: [], primary_goal_id: 1 }, isLoading: false, isError: false }
    mocks.useTodayData.mockReturnValue(data)
    mocks.getTodayPrimaryAction.mockResolvedValue({
      primary_action: {
        kind: 'first_material',
        badge: '今日重点',
        title: '继续学习第 3 章 索引',
        handoff: '上次学到 B+ 树页分裂，今天继续',
        cta: '继续学习',
        route: '/lesson/1/11',
        estimated_minutes: 25,
      },
      counts: { due_retests: 0, due_reviews: 5, due_anki: 3, total_due: 8 },
    } as any)

    await act(async () => {
      root.render(
        <MemoryRouter>
          <QueryClientProvider client={qc}>
            <TooltipProvider>
              <TodayPage />
            </TooltipProvider>
          </QueryClientProvider>
        </MemoryRouter>,
      )
    })
    await settle()

    // Should show primary action card with server values
    expect(host.textContent).toContain('今日主行动')
    expect(host.textContent).toContain('继续学习第 3 章 索引')
    expect(host.textContent).toContain('继续学习')
    // Should not show '还没有课程' empty state
    expect(host.textContent).not.toContain('还没有课程')
  })

  it('renders at most five today highlights after the main action and links to the reader', async () => {
    mocks.getTodayHighlights.mockResolvedValue({
      total: 7,
      items: Array.from({ length: 6 }, (_, i) => ({
        id: 100 + i,
        material_id: 7,
        material_title: 'SMT 教材',
        chapter_id: i === 0 ? 40 : null,
        quote: `高亮原文 ${i}`,
        color: 'amber',
        note: null,
        start_offset: i * 10,
        created_at: '2026-12-22T10:00:00Z',
      })),
    })

    await act(async () => {
      root.render(
        <MemoryRouter>
          <QueryClientProvider client={qc}>
            <TooltipProvider>
              <TodayPage />
            </TooltipProvider>
          </QueryClientProvider>
        </MemoryRouter>,
      )
    })
    await settle()

    const section = host.querySelector('section[aria-label="今日回顾"]')
    expect(section).not.toBeNull()
    const links = section!.querySelectorAll('a')
    expect(links).toHaveLength(5)
    expect(links[0].getAttribute('href')).toBe('/materials?id=7&chapter=40')
    expect(links[1].getAttribute('href')).toBe('/materials?id=7')
    expect(section!.textContent).toContain('高亮原文 0')
    expect(section!.textContent).toContain('SMT 教材')
    expect(section!.querySelector('button')).toBeNull()

    const tasksSection = host.querySelector('section[aria-label="今日任务"]')
    expect(tasksSection).not.toBeNull()
    expect(tasksSection!.compareDocumentPosition(section!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  })

  it('opens the today-other section by default and shows overdue tasks with a plan link', async () => {
    const data = buildTodayData()
    ;(data as unknown as { tasks: unknown }).tasks = {
      data: [],
      isLoading: false,
      isError: false,
    }
    ;(data as unknown as { goalTasks: unknown }).goalTasks = {
      data: [{
        id: 7,
        goal_id: 1,
        title: '补完索引作业',
        status: 'pending',
        task_type: 'learn',
        planned_date: '2026-11-27',
      }],
      isLoading: false,
      isError: false,
    }
    mocks.useTodayData.mockReturnValue(data)

    await act(async () => {
      root.render(
        <MemoryRouter>
          <QueryClientProvider client={qc}>
            <TooltipProvider>
              <TodayPage />
            </TooltipProvider>
          </QueryClientProvider>
        </MemoryRouter>,
      )
    })
    await settle()

    const other = [...host.querySelectorAll('details')]
      .find(node => node.querySelector('summary')?.textContent?.includes('今日其他'))
    expect(other?.hasAttribute('open')).toBe(true)
    expect(host.textContent).toContain('1 项逾期任务')
    const planBtn = [...host.querySelectorAll('button')].find(btn => btn.textContent?.includes('去课程计划'))!
    await act(async () => planBtn.click())
    await settle()
  })

  it('shows total due once and hides zero task review rows', async () => {
    mocks.getReviewSummary.mockResolvedValue({
      cards_due: 5,
      wrong_due: 3,
      tasks_due: 0,
      total_due: 8,
      items: [],
    })

    await act(async () => {
      root.render(
        <MemoryRouter>
          <QueryClientProvider client={qc}>
            <TooltipProvider>
              <TodayPage />
            </TooltipProvider>
          </QueryClientProvider>
        </MemoryRouter>,
      )
    })
    await settle()

    expect(host.textContent).toContain('共 8 项到期')
    expect(host.textContent).not.toContain('复习任务 0 条')
    expect(host.textContent).toContain('到期记忆卡 5 张')
    expect(host.textContent).toContain('错题 3 道')
  })

  it('does not render the today highlights block when empty', async () => {
    await act(async () => {
      root.render(
        <MemoryRouter>
          <QueryClientProvider client={qc}>
            <TooltipProvider>
              <TodayPage />
            </TooltipProvider>
          </QueryClientProvider>
        </MemoryRouter>,
      )
    })
    await settle()

    expect(host.querySelector('section[aria-label="今日回顾"]')).toBeNull()
  })
})
