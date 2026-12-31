import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { useTodayData } from './useTodayData'

const mocks = vi.hoisted(() => ({
  afterPaint: { ready: false },
  getDashboard: vi.fn(),
  getAgentActionDraft: vi.fn(),
  getAgentBrief: vi.fn(),
  getAgentCoreProfile: vi.fn(),
  getAgentGoalContext: vi.fn(),
  listAgentMemoryCandidates: vi.fn(),
  getDailyStats: vi.fn(),
  getCurrentQuote: vi.fn(),
  getCourses: vi.fn(),
  getNextAction: vi.fn(),
  listDailyTasks: vi.fn(),
  listGoalTasks: vi.fn(),
  listReviewTasks: vi.fn(),
}))

vi.mock('../../hooks/useAfterPaint', () => ({
  useAfterPaint: () => mocks.afterPaint.ready,
}))

vi.mock('../../services/learningApi', () => ({ getDashboard: mocks.getDashboard }))
vi.mock('../../services/agentApi', () => ({
  getAgentActionDraft: mocks.getAgentActionDraft,
  getAgentBrief: mocks.getAgentBrief,
  getAgentCoreProfile: mocks.getAgentCoreProfile,
  getAgentGoalContext: mocks.getAgentGoalContext,
  listAgentMemoryCandidates: mocks.listAgentMemoryCandidates,
}))
vi.mock('../../services/pomodoroApi', () => ({ getDailyStats: mocks.getDailyStats }))
vi.mock('../../services/motivationApi', () => ({ getCurrentQuote: mocks.getCurrentQuote }))
vi.mock('../../services/courseApi', () => ({
  getCourses: mocks.getCourses,
  getNextAction: mocks.getNextAction,
}))
vi.mock('../../services/goalApi', () => ({
  listDailyTasks: mocks.listDailyTasks,
  listGoalTasks: mocks.listGoalTasks,
}))
vi.mock('../../services/reviewApi', () => ({ listReviewTasks: mocks.listReviewTasks }))
vi.mock('../../stores/authStore', () => ({
  useAuthStore: (selector: (state: { user: { id: number } }) => unknown) => selector({ user: { id: 1 } }),
}))

function Harness({ tick }: { tick: number }) {
  const data = useTodayData()
  return <output data-testid="today-data">{`${tick}:${data.secondaryReady}:${data.draftCards.map(d => d.title).join('|')}`}</output>
}

let root: Root
let host: HTMLDivElement
let client: QueryClient

async function settle() {
  for (let i = 0; i < 8; i++) {
    await act(async () => {
      await new Promise(resolve => setTimeout(resolve, 10))
    })
  }
}

function render(tick: number) {
  return act(async () => {
    root.render(
      <QueryClientProvider client={client}>
        <Harness tick={tick} />
      </QueryClientProvider>,
    )
  })
}

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  vi.clearAllMocks()
  mocks.afterPaint.ready = false
  mocks.getDashboard.mockResolvedValue({ today_study_minutes: 0, due_review_count: 0 })
  mocks.listDailyTasks.mockResolvedValue([])
  mocks.listGoalTasks.mockResolvedValue([])
  mocks.listReviewTasks.mockResolvedValue([])
  mocks.getCourses.mockResolvedValue({ courses: [], primary_goal_id: null })
  mocks.getAgentGoalContext.mockResolvedValue({ active_goal: null })
  mocks.getAgentBrief.mockResolvedValue({ next_actions: [] })
  mocks.getAgentCoreProfile.mockResolvedValue(null)
  mocks.listAgentMemoryCandidates.mockResolvedValue([])
  mocks.getDailyStats.mockResolvedValue([])
  mocks.getCurrentQuote.mockResolvedValue(null)
  mocks.getNextAction.mockResolvedValue(null)
  mocks.getAgentActionDraft.mockResolvedValue(null)
  localStorage.clear()
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
})

afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
  client.clear()
})

describe('useTodayData request layering', () => {
  it('starts only the core first-screen reads and defers goal context until after paint', async () => {
    await render(0)
    await settle()

    expect(mocks.getDashboard).toHaveBeenCalled()
    expect(mocks.listDailyTasks).toHaveBeenCalled()
    expect(mocks.listReviewTasks).toHaveBeenCalled()
    expect(mocks.getCourses).toHaveBeenCalled()

    expect(mocks.getAgentGoalContext).not.toHaveBeenCalled()
    expect(mocks.getAgentBrief).not.toHaveBeenCalled()
    expect(mocks.getDailyStats).not.toHaveBeenCalled()
    expect(mocks.getNextAction).not.toHaveBeenCalled()

    mocks.afterPaint.ready = true
    await render(1)
    await settle()

    expect(mocks.getAgentGoalContext).toHaveBeenCalledTimes(1)
    expect(mocks.getAgentBrief).toHaveBeenCalledTimes(1)
  })

  it('does not refetch the same core keys when the page re-renders', async () => {
    await render(0)
    await settle()
    await render(1)
    await settle()

    expect(mocks.getDashboard).toHaveBeenCalledTimes(1)
    expect(mocks.listDailyTasks).toHaveBeenCalledTimes(1)
    expect(mocks.listReviewTasks).toHaveBeenCalledTimes(1)
    expect(mocks.getCourses).toHaveBeenCalledTimes(1)
  })

  it('drops a task draft whose normalized title matches an active task', async () => {
    mocks.afterPaint.ready = true
    mocks.listDailyTasks.mockResolvedValue([
      { id: 1, goal_id: 1, title: '  补练  索引  ', status: 'pending' },
    ])
    mocks.getAgentBrief.mockResolvedValue({
      next_actions: [{ id: 'weakness_drill', title: '薄弱点练习', reason: '薄弱点', route: '/wrong-questions' }],
    })
    mocks.getAgentActionDraft.mockResolvedValue({
      requires_confirmation: true,
      draft: {
        operation: 'create_task',
        title: '补练 索引',
        description: '针对索引薄弱点',
        estimated_minutes: 15,
        planned_date: '2026-12-27',
      },
    })
    await render(0)
    await settle()
    expect(host.textContent).toMatch(/:$/)
  })
})