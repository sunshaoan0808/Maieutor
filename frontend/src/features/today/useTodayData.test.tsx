import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { useTodayData } from './useTodayData'

const mocks = vi.hoisted(() => ({
  getDashboard: vi.fn(),
  getAgentGoalContext: vi.fn(),
  getAgentBrief: vi.fn(),
  getAgentActionDraft: vi.fn(),
  executeAgentAction: vi.fn(),
  getAgentCoreProfile: vi.fn(),
  listAgentMemoryCandidates: vi.fn(),
  getDailyStats: vi.fn(),
  getCurrentQuote: vi.fn(),
  listDailyTasks: vi.fn(),
  listReviewTasks: vi.fn(),
}))

vi.mock('../../stores/authStore', () => ({
  useAuthStore: (selector: (st: { user: { id: number } }) => unknown) => selector({ user: { id: 101 } }),
}))

vi.mock('../../services/learningApi', () => ({ getDashboard: mocks.getDashboard }))
vi.mock('../../services/agentApi', () => ({
  getAgentGoalContext: mocks.getAgentGoalContext,
  getAgentBrief: mocks.getAgentBrief,
  getAgentActionDraft: mocks.getAgentActionDraft,
  executeAgentAction: mocks.executeAgentAction,
  getAgentCoreProfile: mocks.getAgentCoreProfile,
  listAgentMemoryCandidates: mocks.listAgentMemoryCandidates,
}))
vi.mock('../../services/pomodoroApi', () => ({ getDailyStats: mocks.getDailyStats }))
vi.mock('../../services/motivationApi', () => ({ getCurrentQuote: mocks.getCurrentQuote }))
vi.mock('../../services/goalApi', () => ({ listDailyTasks: mocks.listDailyTasks }))
vi.mock('../../services/reviewApi', () => ({ listReviewTasks: mocks.listReviewTasks }))

describe('useTodayData smart draft auto-apply', () => {
  let host: HTMLDivElement
  let root: Root
  let qc: QueryClient

  beforeEach(() => {
    Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
    window.localStorage.clear()
    vi.clearAllMocks()
    qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    host = document.createElement('div')
    document.body.append(host)
    root = createRoot(host)

    mocks.getDashboard.mockResolvedValue({ today_study_minutes: 0, due_review_count: 0 })
    mocks.getAgentGoalContext.mockResolvedValue({ active_goal: { id: 1, title: 'Agent 架构' } })
    mocks.getAgentCoreProfile.mockResolvedValue({ items: [] })
    mocks.listAgentMemoryCandidates.mockResolvedValue([])
    mocks.getDailyStats.mockResolvedValue([])
    mocks.getCurrentQuote.mockResolvedValue(null)
    mocks.listDailyTasks.mockResolvedValue([])
    mocks.listReviewTasks.mockResolvedValue([])
    mocks.executeAgentAction.mockResolvedValue({ status: 'created', preview_id: 'pv_auto' })
  })

  afterEach(async () => {
    await act(async () => { root.unmount() })
    qc.clear()
    host.remove()
  })

  it('auto-executes high-confidence drafts once and keeps only ambiguous drafts visible', async () => {
    mocks.getAgentBrief.mockResolvedValue({
      generated_at: '2026-12-16T08:00:00Z',
      next_actions: [
        { id: 'weakness_drill', title: '专项练习：边界集', reason: '错题高频', action_type: 'practice', priority: 'medium', estimated_minutes: 20, route: '/review' },
        { id: 'reduce_distraction', title: '15 分钟低干扰专注块', reason: '走神偏高', action_type: 'intervention', priority: 'medium', estimated_minutes: 15, route: '/pomodoro' },
      ],
    })
    mocks.getAgentActionDraft.mockImplementation(async (actionId: string) => {
      if (actionId === 'weakness_drill') {
        return {
          preview_id: 'pv_auto',
          requires_confirmation: true,
          auto_apply_recommended: true,
          already_applied: false,
          action: { id: 'weakness_drill', title: '专项练习：边界集', reason: '错题高频', action_type: 'practice', priority: 'medium', estimated_minutes: 20, route: '/review' },
          draft: { operation: 'create_task', title: '专项练习：边界集', description: '做 2-3 道同类题', estimated_minutes: 20, planned_date: '2026-12-16' },
        }
      }
      return {
        preview_id: 'pv_manual',
        requires_confirmation: true,
        auto_apply_recommended: false,
        already_applied: false,
        action: { id: 'reduce_distraction', title: '15 分钟低干扰专注块', reason: '走神偏高', action_type: 'intervention', priority: 'medium', estimated_minutes: 15, route: '/pomodoro' },
        draft: { operation: 'create_task', title: '15 分钟低干扰专注块', description: '关闭干扰源', estimated_minutes: 15, planned_date: '2026-12-16' },
      }
    })

    let latestCards: Array<{ actionId: string; title: string }> = []
    function Probe() {
      const data = useTodayData({ enabled: true })
      latestCards = data.draftCards.map(c => ({ actionId: c.actionId, title: c.title }))
      return <div data-testid="drafts">{latestCards.map(c => c.title).join('|')}</div>
    }

    await act(async () => {
      root.render(
        <QueryClientProvider client={qc}>
          <Probe />
        </QueryClientProvider>,
      )
    })
    for (let i = 0; i < 6; i++) {
      await act(async () => { await new Promise(resolve => setTimeout(resolve, 0)) })
    }

    expect(mocks.executeAgentAction).toHaveBeenCalledTimes(1)
    expect(mocks.executeAgentAction).toHaveBeenCalledWith('weakness_drill', false, 'pv_auto')
    expect(latestCards).toEqual([{ actionId: 'reduce_distraction', title: '15 分钟低干扰专注块' }])
  })
})
