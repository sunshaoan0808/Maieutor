import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { MemoryRouter } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type {
  AgentBrief,
  AgentCoreProfile,
  AgentGoalContext,
  AgentMemoryCandidate,
  AgentProactiveRuntimeStatus,
  AgentRuntimeInfo,
} from '../../services/agentApi'
import type { CoachExperimentReport, NorthStarMetricsReport } from '../../services/analyticsApi'
import type { CoachNudge } from '../../services/coachApi'
import { TooltipProvider } from '../../ui'
import { AgentPage } from './AgentPage'

const mocks = vi.hoisted(() => ({
  getAgentBrief: vi.fn(),
  getAgentActionDraft: vi.fn(),
  executeAgentAction: vi.fn(),
  getAgentGoalContext: vi.fn(),
  getAgentStatus: vi.fn(),
  getAgentProactiveRuntimeStatus: vi.fn(),
  listAgentMemoryCandidates: vi.fn(),
  getAgentCoreProfile: vi.fn(),
  getWeeklyLearningReport: vi.fn(),
  cancelAgentJob: vi.fn(),
  prepareAgentKernel: vi.fn(),
  runPreparedAgentKernel: vi.fn(),
  streamAgentJobEvents: vi.fn(),
  listCoachNudges: vi.fn(),
  markCoachNudgeShown: vi.fn(),
  recordCoachNudgeFeedback: vi.fn(),
  startCoachNudgeAction: vi.fn(),
  getCoachNudgeReplay: vi.fn(),
  updateCoachPreferences: vi.fn(),
  getNorthStarMetrics: vi.fn(),
  getCoachExperimentReport: vi.fn(),
  findConceptAssociations: vi.fn(),
}))

vi.mock('../../app/shell/shellStore', () => ({ usePageChrome: () => undefined }))
vi.mock('../../sync/SyncEngine', () => ({ syncEngine: { syncAll: vi.fn().mockResolvedValue(undefined) } }))

vi.mock('../../services/agentApi', async () => {
  const actual = await vi.importActual<typeof import('../../services/agentApi')>('../../services/agentApi')
  return {
    ...actual,
    getAgentBrief: mocks.getAgentBrief,
    getAgentActionDraft: mocks.getAgentActionDraft,
    executeAgentAction: mocks.executeAgentAction,
    getAgentGoalContext: mocks.getAgentGoalContext,
    getAgentStatus: mocks.getAgentStatus,
    getAgentProactiveRuntimeStatus: mocks.getAgentProactiveRuntimeStatus,
    listAgentMemoryCandidates: mocks.listAgentMemoryCandidates,
    getAgentCoreProfile: mocks.getAgentCoreProfile,
    getWeeklyLearningReport: mocks.getWeeklyLearningReport,
    cancelAgentJob: mocks.cancelAgentJob,
    prepareAgentKernel: mocks.prepareAgentKernel,
    runPreparedAgentKernel: mocks.runPreparedAgentKernel,
    streamAgentJobEvents: mocks.streamAgentJobEvents,
  }
})

vi.mock('../../services/coachApi', async () => {
  const actual = await vi.importActual<typeof import('../../services/coachApi')>('../../services/coachApi')
  return {
    ...actual,
    listCoachNudges: mocks.listCoachNudges,
    markCoachNudgeShown: mocks.markCoachNudgeShown,
    recordCoachNudgeFeedback: mocks.recordCoachNudgeFeedback,
    startCoachNudgeAction: mocks.startCoachNudgeAction,
    getCoachNudgeReplay: mocks.getCoachNudgeReplay,
    updateCoachPreferences: mocks.updateCoachPreferences,
  }
})

vi.mock('../../services/analyticsApi', () => ({
  getNorthStarMetrics: mocks.getNorthStarMetrics,
  getCoachExperimentReport: mocks.getCoachExperimentReport,
}))

vi.mock('../../services/associationApi', () => ({
  findConceptAssociations: mocks.findConceptAssociations,
}))

const sampleBrief: AgentBrief = {
  date: '2026-11-29',
  generated_at: '2026-11-29T08:00:00Z',
  autonomy_level: 'coach',
  readiness_score: 72,
  risk_level: 'low',
  current_focus: '巩固贝叶斯定理',
  state_summary: '今日节奏稳定，可以先处理一条高优先级复习建议。',
  watch_signals: ['2 条到期复习待处理'],
  next_actions: [],
  context: {
    personalization: {
      summary_items: [{ id: 'p-1', text: '晚间专注效率较高', confidence: 0.85 }],
      preference_items: [],
      recent_feedback: [],
    },
  },
}

const sampleGoal: AgentGoalContext = {
  date: '2026-11-29',
  generated_at: '2026-11-29T08:00:00Z',
  active_goal: {
    id: 1,
    title: '概率论系统复习',
    progress: {
      pending_task_count: 1,
      completed_today_count: 1,
      overdue_task_count: 0,
      today_task_count: 2,
    },
  },
  today_focus: {
    id: 'focus-1',
    action_id: 'action-1',
    title: '完成贝叶斯条件概率例题',
    reason: '今天还有 2 条到期复习',
    estimated_minutes: 15,
    route: '/review',
    requires_confirmation: false,
  },
  supporting_context: {},
  risk_flags: {},
  evidence: [],
}

const sampleProactive: AgentProactiveRuntimeStatus = {
  preference: {
    review_reminder_enabled: false,
    review_reminder_time: '20:00',
    enabled: true,
    proactive_enabled: false,
    desktop_notifications_enabled: false,
    time_zone: 'Asia/Shanghai',
    time_zone_auto: true,
    max_nudges_per_day: 3,
    min_minutes_between_nudges: 60,
    allowed_channels: ['agent_panel'],
    disabled_skill_ids: [],
  },
  scheduler: {
    available: true,
    running: true,
    message: '后台复习检查器就绪',
  },
}

const sampleRuntime: AgentRuntimeInfo = {
  status: 'idle',
  agents: [],
  task_queue: [],
  execution_logs: [],
  profile_control_logs: [
    {
      id: 'log-1',
      operation: 'lock',
      operation_label: '已锁定',
      item_text: '晚间专注效率较高',
      created_at: '2026-11-29T08:00:00Z',
    },
  ],
}

const sampleCandidates: AgentMemoryCandidate[] = [
  {
    id: 101,
    memory_key: 'study_window',
    memory_value: '晚上 8 点后学习专注度更高',
    category: 'preference',
    confidence: 0.9,
  },
]

const sampleCoreProfile: AgentCoreProfile = {
  id: 1,
  memory_value: '偏爱短番茄钟配合错题回顾',
  updated_at: '2026-11-29T07:00:00Z',
  signals: [{ label: '专注节奏', value: '25 分钟' }],
}

const sampleNorth: NorthStarMetricsReport = {
  generated_at: '2026-11-29T08:00:00Z',
  period: { days: 28, time_zone: 'Asia/Shanghai', start_at: '2026-11-01', end_at: '2026-11-29' },
  metrics: {
    suggestion_execution_rate: { value: 68, completed_by_domain_event_count: 5, completed_by_user_confirmation_count: 2 },
    interruption_recovery_time: { value: 12, unrecovered_count: 1 },
    review_on_time_rate: { value: 84, denominator: 12 },
    weekly_effective_study_sessions: { value: 6 },
  },
  coverage: {},
}

const sampleExperiment: CoachExperimentReport = {
  enabled: true,
  experiment_id: 'coach-aa-v1',
  mode: 'aa_observation',
  policy_behavior_changed: false,
  assignment: {
    experiment_id: 'coach-aa-v1',
    assignment_version: 1,
    bucket: 12,
    variant: 'control',
    mode: 'aa_observation',
    policy_applied: false,
  },
  period: { days: 28, start_at: '2026-11-01', end_at: '2026-11-29', attribution_window_days: 7 },
  variants: [
    {
      variant: 'control',
      shown_count: 10,
      mature_exposure_count: 4,
      pending_attribution_count: 2,
      accepted_count: 3,
      started_count: 2,
      completed_count: 2,
      completed_by_domain_event_count: 2,
      abandoned_count: 0,
      dismissed_count: 1,
    },
  ],
  coverage: { instrumented_shown_count: 10, uninstrumented_shown_count: 0, ledger_event_count: 20 },
  decision_readiness: { ready: false, reason: 'collecting', minimum_mature_exposures_per_variant: 30 },
  disclaimer: 'A/A 观察中',
}

function makeNudge(overrides: Partial<CoachNudge> = {}): CoachNudge {
  return {
    id: 'nudge-1',
    skill_id: 'review_debt',
    channel: 'agent_panel',
    priority: 'high',
    title: '先处理 3 道到期复习题',
    body: '花 5 分钟完成最容易遗忘的概念复习。',
    suggested_action: { type: 'review', label: '去复习', route: '/review' },
    requires_confirmation: false,
    status: 'pending',
    ...overrides,
  }
}

function deferred<T>() {
  let resolve!: (value: T) => void
  let reject!: (reason?: unknown) => void
  const promise = new Promise<T>((res, rej) => {
    resolve = res
    reject = rej
  })
  return { promise, resolve, reject }
}

type ObserverRecord = {
  callback: IntersectionObserverCallback
  elements: Set<Element>
  disconnected: boolean
}

let observerRecords: ObserverRecord[] = []
const originalIntersectionObserver = globalThis.IntersectionObserver
const originalVisibilityDescriptor = Object.getOwnPropertyDescriptor(document, 'visibilityState')

function installMockIntersectionObserver() {
  observerRecords = []
  class MockIntersectionObserver implements IntersectionObserver {
    readonly root = null
    readonly rootMargin = '0px'
    readonly thresholds = [0.1]
    private record: ObserverRecord

    constructor(callback: IntersectionObserverCallback) {
      this.record = { callback, elements: new Set(), disconnected: false }
      observerRecords.push(this.record)
    }

    observe(target: Element) {
      this.record.elements.add(target)
    }

    unobserve(target: Element) {
      this.record.elements.delete(target)
    }

    disconnect() {
      this.record.disconnected = true
      this.record.elements.clear()
    }

    takeRecords(): IntersectionObserverEntry[] {
      return []
    }
  }
  vi.stubGlobal('IntersectionObserver', MockIntersectionObserver)
}

async function emitIntersection(nudgeId: string, isIntersecting: boolean) {
  const row = host.querySelector(`[data-nudge-id="${nudgeId}"]`)
  expect(row, `missing nudge row: ${nudgeId}`).toBeTruthy()
  const record = observerRecords.find(r => !r.disconnected && r.elements.has(row!))
  expect(record, `no active observer for nudge row: ${nudgeId}`).toBeTruthy()
  await act(async () => {
    record!.callback(
      [{ target: row!, isIntersecting, intersectionRatio: isIntersecting ? 1 : 0 } as IntersectionObserverEntry],
      {} as IntersectionObserver,
    )
    await Promise.resolve()
  })
}

function setVisibilityState(state: DocumentVisibilityState) {
  Object.defineProperty(document, 'visibilityState', {
    configurable: true,
    get: () => state,
  })
}

async function switchTabVisibility(state: DocumentVisibilityState) {
  setVisibilityState(state)
  await act(async () => {
    document.dispatchEvent(new Event('visibilitychange'))
    await Promise.resolve()
  })
}

let host: HTMLDivElement
let root: Root
let queryClient: QueryClient

async function flush() {
  await act(async () => {
    await new Promise(r => setTimeout(r, 0))
  })
}

async function renderPage() {
  queryClient = new QueryClient({
    defaultOptions: {
      queries: { retry: false, staleTime: 0 },
    },
  })
  await act(async () => {
    root.render(
      <QueryClientProvider client={queryClient}>
        <MemoryRouter>
          <TooltipProvider>
            <AgentPage />
          </TooltipProvider>
        </MemoryRouter>
      </QueryClientProvider>,
    )
  })
  await flush()
}

function findButton(label: string): HTMLButtonElement | undefined {
  return [...host.querySelectorAll('button')].find(b => b.textContent?.trim().includes(label))
}

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  vi.clearAllMocks()
  setVisibilityState('visible')
  installMockIntersectionObserver()

  mocks.getAgentBrief.mockResolvedValue(sampleBrief)
  mocks.getAgentGoalContext.mockResolvedValue(sampleGoal)
  mocks.getAgentProactiveRuntimeStatus.mockResolvedValue(sampleProactive)
  mocks.listCoachNudges.mockResolvedValue([])
  mocks.getAgentStatus.mockResolvedValue(sampleRuntime)
  mocks.listAgentMemoryCandidates.mockResolvedValue(sampleCandidates)
  mocks.getAgentCoreProfile.mockResolvedValue(sampleCoreProfile)
  mocks.getNorthStarMetrics.mockResolvedValue(sampleNorth)
  mocks.getCoachExperimentReport.mockResolvedValue(sampleExperiment)
  mocks.getWeeklyLearningReport.mockResolvedValue(null)
  mocks.cancelAgentJob.mockResolvedValue({ ok: true, changed: true })
  mocks.markCoachNudgeShown.mockImplementation(async (id: string) => makeNudge({ id, status: 'shown' }))
  mocks.recordCoachNudgeFeedback.mockResolvedValue({ ok: true, nudge_id: 'nudge-1', status: 'accepted' })

  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
})

afterEach(() => {
  act(() => root.unmount())
  queryClient?.clear()
  host.remove()
  if (originalIntersectionObserver) {
    vi.stubGlobal('IntersectionObserver', originalIntersectionObserver)
  } else {
    vi.unstubAllGlobals()
  }
  if (originalVisibilityDescriptor) {
    Object.defineProperty(document, 'visibilityState', originalVisibilityDescriptor)
  } else {
    delete (document as { visibilityState?: DocumentVisibilityState }).visibilityState
  }
})

describe('AgentPage lazy query loading', () => {
  it('retries an ordinary planner draft by its preview ID without invoking Kernel or refreshing the model', async () => {
    const action = {
      id: 'llm_action_1', preview_id: 'planner-preview', title: '复习概率论', reason: '例题练习',
      route: '/goals', estimated_minutes: 20, action_type: 'practice', priority: 'medium',
    }
    mocks.getAgentBrief.mockImplementation(async enabled => enabled ? { ...sampleBrief, next_actions: [action] } : sampleBrief)
    mocks.getAgentActionDraft.mockResolvedValue({
      action, preview_id: action.preview_id, requires_confirmation: true,
      draft: { operation: 'create_task', title: '整理两道例题', goal_title: '概率论' },
    })
    mocks.executeAgentAction.mockResolvedValueOnce(null).mockResolvedValueOnce({
      status: 'created', preview_id: action.preview_id, idempotent: true, created_task: { id: 1 },
    })
    await renderPage()
    await act(async () => host.querySelector<HTMLElement>('[aria-label="高级规划"]')!.click())
    await flush()
    await act(async () => findButton('生成草案')!.click())
    expect(mocks.getAgentActionDraft).toHaveBeenCalledWith(action.id, true, action.preview_id)
    const confirm = () => [...document.querySelectorAll('button')].find(b => b.textContent?.includes('确认创建'))!
    expect(document.body.textContent).toContain('整理两道例题')
    await act(async () => confirm().click())
    await act(async () => confirm().click())
    expect(mocks.executeAgentAction.mock.calls).toEqual(Array(2).fill([action.id, true, action.preview_id]))
    expect(mocks.getAgentBrief.mock.calls.filter(([enabled]) => enabled)).toHaveLength(1)
  })

  it('only triggers the 4 eager queries on initial mount and on global refresh while sections stay collapsed', async () => {
    await renderPage()

    expect(mocks.getAgentBrief).toHaveBeenCalledTimes(1)
    expect(mocks.getAgentGoalContext).toHaveBeenCalledTimes(1)
    expect(mocks.listCoachNudges).toHaveBeenCalledTimes(1)
    expect(mocks.getAgentProactiveRuntimeStatus).toHaveBeenCalledTimes(1)

    expect(mocks.getAgentStatus).not.toHaveBeenCalled()
    expect(mocks.listAgentMemoryCandidates).not.toHaveBeenCalled()
    expect(mocks.getAgentCoreProfile).not.toHaveBeenCalled()
    expect(mocks.getNorthStarMetrics).not.toHaveBeenCalled()
    expect(mocks.getCoachExperimentReport).not.toHaveBeenCalled()
    expect(mocks.getWeeklyLearningReport).not.toHaveBeenCalled()

    // Collapsed panels clearly show unloaded hints rather than false "empty data" states.
    expect(host.textContent).toContain('展开后加载核心画像与待确认的长期记忆。')
    expect(host.textContent).toContain('展开后加载行为趋势与实验指标。')
    expect(host.textContent).not.toContain('没有待确认的记忆')
    expect(host.textContent).not.toContain('暂无足够的已记录学习事件')

    const refreshBtn = findButton('刷新感知')
    expect(refreshBtn).toBeTruthy()
    await act(async () => {
      refreshBtn!.click()
    })
    await flush()

    expect(mocks.getAgentBrief).toHaveBeenCalledTimes(2)
    expect(mocks.getAgentGoalContext).toHaveBeenCalledTimes(2)
    expect(mocks.listCoachNudges).toHaveBeenCalledTimes(2)
    expect(mocks.getAgentProactiveRuntimeStatus).toHaveBeenCalledTimes(2)

    expect(mocks.getAgentStatus).not.toHaveBeenCalled()
    expect(mocks.listAgentMemoryCandidates).not.toHaveBeenCalled()
    expect(mocks.getAgentCoreProfile).not.toHaveBeenCalled()
    expect(mocks.getNorthStarMetrics).not.toHaveBeenCalled()
    expect(mocks.getCoachExperimentReport).not.toHaveBeenCalled()
  })

  it('loads runtime when opening profile correction history disclosure and shows loading state first', async () => {
    const pendingRuntime = deferred<AgentRuntimeInfo>()
    mocks.getAgentStatus.mockReturnValueOnce(pendingRuntime.promise)

    await renderPage()
    expect(mocks.getAgentStatus).not.toHaveBeenCalled()

    const details = [...host.querySelectorAll('details')].find(d => d.textContent?.includes('画像修正记录'))
    expect(details).toBeTruthy()
    const summary = details!.querySelector('summary')
    expect(summary).toBeTruthy()

    await act(async () => {
      summary!.click()
    })
    await flush()

    expect(mocks.getAgentStatus).toHaveBeenCalledTimes(1)
    expect(details!.textContent).toContain('正在加载画像修正记录…')
    expect(details!.textContent).not.toContain('暂无画像修正记录')

    await act(async () => {
      pendingRuntime.resolve(sampleRuntime)
    })
    await flush()

    expect(details!.textContent).toContain('画像修正记录 · 1')
    expect(details!.textContent).toContain('晚间专注效率较高')
  })

  it('loads runtime when opening debug console and preserves activeJob without cancelling on close', async () => {
    const runningRuntime: AgentRuntimeInfo = {
      ...sampleRuntime,
      status: 'running',
      task_queue: [{ id: 'job-running-1', agent: 'kernel', status: 'running', summary: '分析中' }],
    }
    mocks.getAgentStatus.mockResolvedValue(runningRuntime)

    await renderPage()
    expect(mocks.getAgentStatus).not.toHaveBeenCalled()

    const debugBtn = findButton('调试')
    expect(debugBtn).toBeTruthy()
    await act(async () => {
      debugBtn!.click()
    })
    await flush()

    expect(mocks.getAgentStatus).toHaveBeenCalledTimes(1)
    expect(host.textContent).toContain('取消当前运行')

    const hideDebugBtn = findButton('隐藏调试')
    expect(hideDebugBtn).toBeTruthy()
    await act(async () => {
      hideDebugBtn!.click()
    })
    await flush()

    expect(mocks.cancelAgentJob).not.toHaveBeenCalled()
    expect(host.textContent).not.toContain('取消当前运行')

    const reopenBtn = findButton('调试')
    await act(async () => {
      reopenBtn!.click()
    })
    await flush()

    expect(host.textContent).toContain('取消当前运行')
  })

  it('loads memory review and behaviour metrics lazily when their respective sections expand', async () => {
    const pendingCandidates = deferred<AgentMemoryCandidate[]>()
    const pendingCore = deferred<AgentCoreProfile | null>()
    const pendingNorth = deferred<NorthStarMetricsReport | null>()
    const pendingExperiment = deferred<CoachExperimentReport | null>()

    mocks.listAgentMemoryCandidates.mockReturnValueOnce(pendingCandidates.promise)
    mocks.getAgentCoreProfile.mockReturnValueOnce(pendingCore.promise)
    mocks.getNorthStarMetrics.mockReturnValueOnce(pendingNorth.promise)
    mocks.getCoachExperimentReport.mockReturnValueOnce(pendingExperiment.promise)

    await renderPage()

    // Expand memory review
    const memoryToggle = findButton('长期记忆审核')
    expect(memoryToggle?.getAttribute('aria-expanded')).toBe('false')
    await act(async () => {
      memoryToggle!.click()
    })
    await flush()

    expect(memoryToggle?.getAttribute('aria-expanded')).toBe('true')
    expect(mocks.listAgentMemoryCandidates).toHaveBeenCalledTimes(1)
    expect(mocks.getAgentCoreProfile).toHaveBeenCalledTimes(1)
    expect(mocks.getNorthStarMetrics).not.toHaveBeenCalled()
    expect(mocks.getCoachExperimentReport).not.toHaveBeenCalled()
    expect(host.textContent).toContain('正在加载长期记忆…')

    await act(async () => {
      pendingCandidates.resolve(sampleCandidates)
      pendingCore.resolve(sampleCoreProfile)
    })
    await flush()

    expect(host.textContent).toContain('晚上 8 点后学习专注度更高')
    expect(host.textContent).toContain('待确认 1')

    // Expand behaviour metrics
    const metricsToggle = findButton('学习行为反馈')
    expect(metricsToggle?.getAttribute('aria-expanded')).toBe('false')
    await act(async () => {
      metricsToggle!.click()
    })
    await flush()

    expect(metricsToggle?.getAttribute('aria-expanded')).toBe('true')
    expect(mocks.getNorthStarMetrics).toHaveBeenCalledTimes(1)
    expect(mocks.getCoachExperimentReport).toHaveBeenCalledTimes(1)
    expect(host.textContent).toContain('正在加载行为与实验指标…')

    await act(async () => {
      pendingNorth.resolve(sampleNorth)
      pendingExperiment.resolve(sampleExperiment)
    })
    await flush()

    expect(host.textContent).toContain('68')
    expect(host.textContent).toContain('策略学习观察')
  })
})

describe('CoachNudges accurate visibility exposure tracking', () => {
  it('does not mark offscreen, background-tab, or silent-prep pending nudges shown until actually visible in foreground', async () => {
    setVisibilityState('hidden')
    const visibleNudge = makeNudge({ id: 'nudge-normal', title: '普通待展示建议', status: 'pending' })
    const silentNudge = makeNudge({
      id: 'nudge-silent',
      title: '静默备课建议',
      status: 'pending',
      channel: 'silent_prep',
    })
    mocks.listCoachNudges.mockResolvedValue([visibleNudge, silentNudge])

    await renderPage()

    // Data arrived, but neither row has entered viewport and tab is hidden.
    expect(mocks.markCoachNudgeShown).not.toHaveBeenCalled()

    // Silent-prep nudge is never even observed.
    const silentRow = host.querySelector('[data-nudge-id="nudge-silent"]')
    expect(silentRow).toBeTruthy()
    expect(observerRecords.some(r => r.elements.has(silentRow!))).toBe(false)

    // Normal nudge is below the fold.
    await emitIntersection('nudge-normal', false)
    expect(mocks.markCoachNudgeShown).not.toHaveBeenCalled()

    // Normal nudge enters viewport while tab is still hidden -> still not shown.
    await emitIntersection('nudge-normal', true)
    expect(mocks.markCoachNudgeShown).not.toHaveBeenCalled()

    // User switches back to foreground tab -> triggers exposure mark precisely once.
    await switchTabVisibility('visible')
    await flush()

    expect(mocks.markCoachNudgeShown).toHaveBeenCalledTimes(1)
    expect(mocks.markCoachNudgeShown).toHaveBeenCalledWith('nudge-normal')
    expect(host.querySelector('[data-nudge-id="nudge-normal"]')?.textContent).toContain('已展示')

    // Subsequent visibility changes do not duplicate requests.
    await switchTabVisibility('hidden')
    await switchTabVisibility('visible')
    await flush()
    expect(mocks.markCoachNudgeShown).toHaveBeenCalledTimes(1)
  })

  it('retries on next visibility event after failure and does not block user actions', async () => {
    const nudge = makeNudge({ id: 'nudge-retry', title: '可重试建议', status: 'pending' })
    mocks.listCoachNudges.mockResolvedValue([nudge])
    mocks.markCoachNudgeShown.mockResolvedValueOnce(null).mockResolvedValueOnce(makeNudge({ id: 'nudge-retry', status: 'shown' }))

    await renderPage()

    await emitIntersection('nudge-retry', true)
    await flush()
    expect(mocks.markCoachNudgeShown).toHaveBeenCalledTimes(1)
    // Still pending after failure, so user can still interact or next visibility retries.
    expect(host.querySelector('[data-nudge-id="nudge-retry"]')?.textContent).toContain('待展示')

    // Scroll out and back in -> retries and succeeds.
    await emitIntersection('nudge-retry', false)
    await emitIntersection('nudge-retry', true)
    await flush()
    expect(mocks.markCoachNudgeShown).toHaveBeenCalledTimes(2)
    expect(host.querySelector('[data-nudge-id="nudge-retry"]')?.textContent).toContain('已展示')
  })

  it('never overwrites accepted status when a late shown response resolves and never blocks action on shown failure', async () => {
    let serverStatus: CoachNudge['status'] = 'pending'
    const lateShown = deferred<CoachNudge | null>()
    mocks.listCoachNudges.mockImplementation(async () => [makeNudge({ id: 'nudge-race', title: '并发采纳建议', status: serverStatus })])
    mocks.markCoachNudgeShown.mockReturnValueOnce(lateShown.promise)
    mocks.recordCoachNudgeFeedback.mockImplementation(async (id, body) => {
      serverStatus = body.outcome === 'accepted' ? 'accepted' : serverStatus
      return { ok: true, nudge_id: id, status: serverStatus }
    })

    await renderPage()

    // Row enters viewport -> shown request is now in flight.
    await emitIntersection('nudge-race', true)
    expect(mocks.markCoachNudgeShown).toHaveBeenCalledTimes(1)
    expect(mocks.markCoachNudgeShown).toHaveBeenCalledWith('nudge-race')

    // Duplicate intersection while in flight does not trigger another request.
    await emitIntersection('nudge-race', true)
    expect(mocks.markCoachNudgeShown).toHaveBeenCalledTimes(1)

    // Learner accepts immediately while shown request is still in flight.
    const acceptBtn = findButton('采纳建议')
    expect(acceptBtn).toBeTruthy()
    await act(async () => {
      acceptBtn!.click()
    })
    await flush()

    const row = host.querySelector('[data-nudge-id="nudge-race"]')
    expect(mocks.recordCoachNudgeFeedback).toHaveBeenCalledWith('nudge-race', { outcome: 'accepted' })
    expect(row?.textContent).toContain('已采纳')

    // Late shown response arrives -> must NOT downgrade accepted back to shown!
    await act(async () => {
      lateShown.resolve(makeNudge({ id: 'nudge-race', status: 'shown' }))
    })
    await flush()

    expect(row?.textContent).toContain('已采纳')
    expect(row?.textContent).not.toContain('已展示')
  })

  it('does not block learner actions even when markCoachNudgeShown rejects', async () => {
    let serverStatus: CoachNudge['status'] = 'pending'
    mocks.listCoachNudges.mockImplementation(async () => [makeNudge({ id: 'nudge-err', title: '曝光失败仍可采纳', status: serverStatus })])
    mocks.markCoachNudgeShown.mockRejectedValueOnce(new Error('network error'))
    mocks.recordCoachNudgeFeedback.mockImplementation(async (id, body) => {
      serverStatus = body.outcome === 'accepted' ? 'accepted' : serverStatus
      return { ok: true, nudge_id: id, status: serverStatus }
    })

    await renderPage()
    await emitIntersection('nudge-err', true)
    await flush()
    expect(mocks.markCoachNudgeShown).toHaveBeenCalledTimes(1)

    const acceptBtn = findButton('采纳建议')
    expect(acceptBtn).toBeTruthy()
    await act(async () => {
      acceptBtn!.click()
    })
    await flush()

    expect(mocks.recordCoachNudgeFeedback).toHaveBeenCalledWith('nudge-err', { outcome: 'accepted' })
    expect(host.querySelector('[data-nudge-id="nudge-err"]')?.textContent).toContain('已采纳')
  })

  it('falls back safely when IntersectionObserver is unavailable while still respecting document.visibilityState', async () => {
    vi.stubGlobal('IntersectionObserver', undefined)
    setVisibilityState('hidden')
    const nudge = makeNudge({ id: 'nudge-fallback', title: '降级环境建议', status: 'pending' })
    mocks.listCoachNudges.mockResolvedValue([nudge])

    await renderPage()
    expect(mocks.markCoachNudgeShown).not.toHaveBeenCalled()

    await switchTabVisibility('visible')
    await flush()
    expect(mocks.markCoachNudgeShown).toHaveBeenCalledTimes(1)
    expect(mocks.markCoachNudgeShown).toHaveBeenCalledWith('nudge-fallback')
  })
})
