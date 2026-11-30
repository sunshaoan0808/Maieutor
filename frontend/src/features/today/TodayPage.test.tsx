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
  latestHandoff: vi.fn(),
  getHandoffDraft: vi.fn(),
  getDayProgress: vi.fn(),
  useTodayData: vi.fn(),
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
  updateGoalTask: vi.fn(),
}))

vi.mock('../../services/learningHandoffApi', () => ({
  latestHandoff: mocks.latestHandoff,
  getHandoffDraft: mocks.getHandoffDraft,
  saveHandoff: vi.fn(),
}))

vi.mock('../../services/dailyFeedbackApi', () => ({
  dayProgressKey: ['day-progress'],
  getDayProgress: mocks.getDayProgress,
  snoozeReviewReminder: vi.fn(),
}))

vi.mock('./JournalStrip', () => ({
  JournalStrip: () => null,
}))

vi.mock('./useTodayData', () => ({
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
  useCompanion: (selector: (st: { setContext: () => void }) => unknown) =>
    selector({ setContext: () => {} }),
}))

function buildTodayData(draftCards: Array<{ id: string; actionId: string; kind: '任务'; title: string; body: string; cites: number[]; response: unknown }> = []) {
  return {
    today: '2026-11-29',
    dashboard: { data: { today_study_minutes: 15, due_review_count: 1 }, isLoading: false, isError: false },
    ctx: { data: { active_goal: { id: 1, title: '数据库内核', progress: { pending_task_count: 2 } } }, isLoading: false, isError: false },
    brief: { data: null, isLoading: false, isError: false },
    tasks: { data: [], isLoading: false, isError: false },
    reviews: { data: [], isLoading: false, isError: false },
    week: { data: [], isLoading: false, isError: false },
    quote: { data: null },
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
  for (let i = 0; i < 4; i++) {
    await act(async () => {
      await new Promise(resolve => setTimeout(resolve, 0))
    })
  }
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
  mocks.listGoals.mockResolvedValue([{ id: 1, title: '数据库内核' }])
  mocks.latestHandoff.mockResolvedValue({ handoff: null })
  mocks.getHandoffDraft.mockResolvedValue(null)
  mocks.getDayProgress.mockResolvedValue({ has_activity: false, tasks_done: 0, tasks_total: 0, due_reviews: 0, tomorrow_reviews: 0 })
  mocks.useTodayData.mockReturnValue(buildTodayData())
})

afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
  qc.clear()
})

describe('TodayPage handoff & coach suggestion integration', () => {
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

    expect(host.textContent).toContain('查看上次交接')
    expect(host.textContent).toContain('结束今日学习')
    // No permanent handoff form/dialog before user clicks
    expect(document.querySelector('[role="dialog"]')).toBeNull()

    const readBtn = [...host.querySelectorAll('button')].find(btn => btn.textContent?.includes('查看上次交接'))!
    await act(async () => { readBtn.click() })
    await settle()

    expect(document.querySelector('[role="dialog"]')).not.toBeNull()
    expect(mocks.listGoals).toHaveBeenCalledWith('active')
  })

  it('mounts CoachSuggestion and folds legacy Drafts into a compact disclosure instead of stacking two proposal sections', async () => {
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
    // Legacy Drafts section title is NOT stacked directly; instead collapsed cleanly inside <details>
    expect(host.textContent).not.toContain('待你确认')
    expect(host.textContent).toContain('还有 1 条待确认学习草案')
  })

  it('places OneThing above DayProgressCard, avoids duplicate stats in Greeting, and unifies the goal/route pill', async () => {
    function RouteProbe() {
      const loc = useLocation()
      return <output data-testid="route">{loc.pathname}</output>
    }

    mocks.getDayProgress.mockResolvedValue({
      day: '2026-11-29',
      time_zone: 'Asia/Shanghai',
      focus_minutes: 25,
      pomodoros: 1,
      reviews: { done: 1, items: 1, remembered: 1 },
      evaluations: [],
      quizzes: [],
      mastery_changes: [],
      tasks_done: 1,
      tasks_total: 3,
      has_activity: true,
      due_reviews: 1,
      tomorrow_reviews: 2,
      goal_changes: [],
      streak: 1,
      tomorrow_task: null,
      completion_ready: false,
    })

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

    // OneThing appears before DayProgressCard in DOM order
    const oneThingHeading = host.querySelector('#next-title')!
    const progressSection = host.querySelector('section[aria-label="今天的进展"]')!
    expect(oneThingHeading).not.toBeNull()
    expect(progressSection).not.toBeNull()
    expect(Boolean(oneThingHeading.compareDocumentPosition(progressSection) & Node.DOCUMENT_POSITION_FOLLOWING)).toBe(true)

    // Greeting does not duplicate focus minutes or task completion counts shown by DayProgressCard
    const header = host.querySelector('header')!
    expect(header.textContent).not.toContain('今日专注')
    expect(header.textContent).not.toContain('今天完成')
    expect(progressSection.textContent).toContain('专注 25 分钟')
    expect(progressSection.textContent).toContain('完成 1 / 3 件任务')
    expect(progressSection.textContent).not.toContain('继续下面的下一件事')

    // Unified goal pill includes inline route action without separate square roadmap button
    expect(header.textContent).not.toContain('学习路线 · 查看下一步')
    const routeBtn = header.querySelector<HTMLButtonElement>('button[aria-label="查看学习路线"]')!
    expect(routeBtn).not.toBeNull()
    await act(async () => { routeBtn.click() })
    expect(host.querySelector('[data-testid="route"]')?.textContent).toBe('/roadmap')
  })

  it('shows a single lightweight roadmap pill when there is no active goal', async () => {
    const noGoalData = buildTodayData()
    noGoalData.ctx.data = { active_goal: null as never }
    mocks.useTodayData.mockReturnValue(noGoalData)

    await act(async () => {
      root.render(
        <MemoryRouter initialEntries={['/today']}>
          <QueryClientProvider client={qc}>
            <TooltipProvider>
              <TodayPage />
            </TooltipProvider>
          </QueryClientProvider>
        </MemoryRouter>,
      )
    })
    await settle()

    const header = host.querySelector('header')!
    expect(header.textContent).toContain('查看学习路线')
    expect(header.textContent).not.toContain('学习路线 · 查看下一步')
    expect(header.querySelectorAll('button')).toHaveLength(1)
  })
})
