import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, useLocation } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { TooltipProvider } from '../../ui'
import type { CoachNudge } from '../../services/coachApi'
import { StudyHeatmap } from './StudyHeatmap'
import { TodayPage } from './TodayPage'

const mocks = vi.hoisted(() => ({
  getLearningFocus: vi.fn(),
  listCoachNudges: vi.fn(),
  listCoachInsights: vi.fn(),
  markCoachNudgeShown: vi.fn(),
  markCoachInsightShown: vi.fn(),
  respondToCoachInsight: vi.fn(),
  getCoachPersonas: vi.fn(),
  listGoals: vi.fn(),
  updateGoalTask: vi.fn(),
  latestHandoff: vi.fn(),
  getHandoffDraft: vi.fn(),
  getAutoDailyHandoff: vi.fn(),
  getPlan: vi.fn(),
  savePlan: vi.fn(),
  getDailyStats: vi.fn(),
  getTodayPrimaryAction: vi.fn(),
  listProjects: vi.fn(),
  getLearningRoadmap: vi.fn(),
  executeAgentAction: vi.fn(),
  recordAgentActionFeedback: vi.fn(),
  useTodayData: vi.fn(),
}))

vi.mock('../../services/coachApi', () => ({
  getLearningFocus: mocks.getLearningFocus,
  listCoachNudges: mocks.listCoachNudges,
  listCoachInsights: mocks.listCoachInsights,
  markCoachNudgeShown: mocks.markCoachNudgeShown,
  markCoachInsightShown: mocks.markCoachInsightShown,
  respondToCoachInsight: mocks.respondToCoachInsight,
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
  latestHandoff: mocks.latestHandoff,
  getHandoffDraft: mocks.getHandoffDraft,
  saveHandoff: vi.fn(),
}))

vi.mock('../../services/planApi', () => ({
  getPlan: mocks.getPlan,
  savePlan: mocks.savePlan,
}))

vi.mock('../../services/todayApi', () => ({
  getTodayPrimaryAction: mocks.getTodayPrimaryAction,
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

vi.mock('../../services/agentApi', () => ({
  executeAgentAction: mocks.executeAgentAction,
  recordAgentActionFeedback: mocks.recordAgentActionFeedback,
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
  useCompanion: (selector: (st: { setContext: () => void }) => unknown) =>
    selector({ setContext: () => {} }),
}))

function buildTodayData(
  draftCards: Array<{ id: string; actionId: string; kind: '任务'; title: string; body: string; cites: number[]; response: unknown }> = [],
) {
  return {
    today: '2026-11-29',
    dashboard: { data: { today_study_minutes: 15, due_review_count: 1 }, isLoading: false, isError: false },
    ctx: { data: { active_goal: { id: 1, title: '数据库内核', progress: { pending_task_count: 2 } } }, isLoading: false, isError: false },
    brief: { data: null, isLoading: false, isError: false },
    tasks: { data: [], isLoading: false, isError: false },
    reviews: { data: [], isLoading: false, isError: false },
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
  mocks.listCoachInsights.mockResolvedValue(null)
  mocks.markCoachNudgeShown.mockResolvedValue({ id: 'cn_1', status: 'shown' })
  mocks.getCoachPersonas.mockResolvedValue([{ id: 'p1', name: '严格导师', active: true }])
  mocks.listGoals.mockResolvedValue([{ id: 1, title: '数据库内核', status: 'active' }])
  mocks.updateGoalTask.mockResolvedValue({ id: 1, status: 'completed' })
  mocks.latestHandoff.mockResolvedValue({ handoff: null })
  mocks.getHandoffDraft.mockResolvedValue(null)
  mocks.getAutoDailyHandoff.mockResolvedValue({
    status: 'ready',
    is_today: true,
    generated_by: 'ai',
    study_date: '2026-11-29',
    goal_id: 1,
    goal_title: '数据库内核',
    continue_route: '/conversations/12',
    handoff: {
      stage: 'B+ 树索引与聚簇查询',
      teaching_round: null,
      next_lesson: '回表成本与覆盖索引',
      completed: ['理解了聚簇索引与二级索引的叶子节点差异'],
      pending_verification: ['脱离笔记说明覆盖索引为何能避免回表'],
      next_step: '明天先口述一遍覆盖索引触发条件，再进入执行计划 EXPLAIN 实战。',
      evidence_refs: [{ kind: 'session', id: 8 }],
    },
  })
  mocks.getPlan.mockResolvedValue({ date: '2026-11-29', content: '', version: 0 })
  mocks.executeAgentAction.mockResolvedValue({ status: 'created', preview_id: 'pv_1' })
  mocks.recordAgentActionFeedback.mockResolvedValue({ ok: true })
  mocks.savePlan.mockImplementation(async (date: string, content: string, version?: number) => ({
    date,
    content,
    version: (version ?? 0) + 1,
  }))
  mocks.getDailyStats.mockResolvedValue([
    { date: '2026-11-29', count: 2, completed_count: 2, total_minutes: 55 },
    { date: '2026-11-28', count: 1, completed_count: 1, total_minutes: 25 },
  ])
  mocks.getTodayPrimaryAction.mockResolvedValue({
    primary_action: {
      kind: 'due_retest',
      badge: '到期脉络复测',
      title: '完成「反向传播」脉络+变式复测',
      handoff: '上次靠提示区分了梯度消失和梯度爆炸，今天做一道换情境变式题独立验证。',
      cta: '用 3 分钟完成复测',
      route: '/review?start=1',
      estimated_minutes: 3,
      meta: {},
    },
    counts: { due_retests: 0, due_reviews: 1, due_anki: 0, total_due: 1 },
  })
  mocks.listProjects.mockResolvedValue([
    { id: 10, name: 'LLM Agent 实战', color: '#4A7C59', is_archived: false, conversation_count: 3, material_ids: [1, 2] },
  ])
  mocks.getLearningRoadmap.mockResolvedValue({
    goal: { id: 1, title: '数据库内核' },
    summary: { required_total: 10, mastered: 4 },
  })
  mocks.useTodayData.mockReturnValue(buildTodayData())
})

afterEach(async () => {
  await act(async () => root.unmount())
  vi.unstubAllGlobals()
  sessionStorage.removeItem('mnemox.today.adjustment.1')
  host.remove()
  qc.clear()
})

describe('TodayPage redesigned cockpit', () => {
  it('renders single high-priority primary action card with auto handoff at the top', async () => {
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

    const hero = host.querySelector('section[aria-label="今日唯一主行动"]')
    expect(hero).not.toBeNull()
    expect(hero?.textContent).toContain('完成「反向传播」脉络+变式复测')
    expect(hero?.textContent).toContain('上次靠提示区分了梯度消失和梯度爆炸')
    expect(hero?.textContent).toContain('用 3 分钟完成复测')
  })

  it('does not render redundant LearningHandoff card on Today and keeps secondary summary concise', async () => {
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

    expect(host.querySelector('summary')?.textContent).toContain('待办 · 专注热力图 · 项目进度')
    expect(host.textContent).not.toContain('今日学习交接')
    expect(host.textContent).not.toContain('去和教练学一会')
  })

  it('keeps adjustment focus while fetching, locks the old route and dismisses nested evidence first', async () => {
    await act(async () => root.render(
      <MemoryRouter><QueryClientProvider client={qc}><TooltipProvider>
        <TodayPage />
      </TooltipProvider></QueryClientProvider></MemoryRouter>,
    ))
    await settle()
    const button = (name: string) => [...host.querySelectorAll('button')].find(b => b.textContent === name)!
    const adjust = button('调整')
    await act(async () => adjust.click())
    const panel = host.querySelector<HTMLElement>('#today-primary-adjust-panel')!
    expect(panel.inert).toBe(false)
    let finish!: (data: unknown) => void
    mocks.getTodayPrimaryAction.mockReturnValueOnce(new Promise(resolve => { finish = resolve }))
    const ten = button('只有 10 分钟')
    await act(async () => { ten.focus(); ten.click() })
    await settle()
    expect(document.activeElement).toBe(ten)
    expect(button('用 3 分钟完成复测').getAttribute('aria-busy')).toBe('true')
    await act(async () => { ten.click(); button('用 3 分钟完成复测').click() })
    expect(mocks.getTodayPrimaryAction).toHaveBeenCalledTimes(2)
    await act(async () => finish({ primary_action: { title: '短练', cta: '开始短练', route: '/review' } }))
    await settle()
    expect(button('开始短练').getAttribute('aria-busy')).not.toBe('true')
    expect(ten.getAttribute('aria-pressed')).toBe('true')
    expect([...host.querySelectorAll('button')].filter(b => b.textContent === '恢复默认')).toHaveLength(1)
    await act(async () => button('查看依据').click())
    const escape = () => new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true })
    await act(async () => { button('收起依据').dispatchEvent(escape()) })
    expect(document.activeElement).toBe(button('查看依据'))
    expect(host.querySelector<HTMLElement>('#today-primary-basis')!.inert).toBe(true)
    await act(async () => { document.activeElement?.dispatchEvent(escape()) })
    expect(document.activeElement).toBe(adjust)
    expect(adjust.getAttribute('aria-expanded')).toBe('false')
    expect(panel.inert).toBe(true)
    await act(async () => adjust.click())
    expect(panel.inert).toBe(false)
    expect(button('查看依据').getAttribute('aria-expanded')).toBe('false')
  })

  it('mounts CoachSuggestion and displays expanded Drafts that vanish cleanly after confirmation', async () => {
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
          id: 'reduce_distraction:15分钟专注块',
          actionId: 'reduce_distraction',
          kind: '任务',
          title: '15 分钟低干扰专注块',
          body: '先用短专注块恢复掌控感。',
          cites: [],
          response: { preview_id: 'pv_1' },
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
    expect(host.textContent).not.toContain('待确认学习草案')
    expect(host.textContent).toContain('15 分钟低干扰专注块')

    const confirmBtn = [...host.querySelectorAll('button')].find(btn => btn.textContent?.includes('确认写入'))!
    await act(async () => { confirmBtn.click() })
    await settle()

    expect(mocks.executeAgentAction).toHaveBeenCalledWith('reduce_distraction', false, 'pv_1')
    expect(host.textContent).not.toContain('15 分钟低干扰专注块')
    expect(host.textContent).not.toContain('都处理完了')
    expect(host.textContent).not.toContain('已确认')
  })

  it('vanishes immediately when dismissing a Draft with feedback recorded', async () => {
    mocks.useTodayData.mockReturnValue(
      buildTodayData([
        {
          id: 'maintain_rhythm:学习复盘',
          actionId: 'maintain_rhythm',
          kind: '任务',
          title: '10 分钟学习复盘',
          body: '记录今天最有效的学习方式。',
          cites: [],
          response: { preview_id: 'pv_2' },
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

    expect(host.textContent).toContain('10 分钟学习复盘')
    const dismissBtn = host.querySelector<HTMLButtonElement>('button[aria-label="不需要"]')!
    await act(async () => { dismissBtn.click() })
    await settle()

    expect(mocks.recordAgentActionFeedback).toHaveBeenCalledWith('maintain_rhythm', { outcome: 'dismissed' })
    expect(host.textContent).not.toContain('10 分钟学习复盘')
    expect(host.textContent).not.toContain('都处理完了')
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

  it('uses one heatmap tab stop, moving by day and week without entering future dates', async () => {
    vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} })
    await act(async () => root.render(
      <MemoryRouter><TooltipProvider>
        <StudyHeatmap days={[]} today="2026-12-02" />
      </TooltipProvider></MemoryRouter>,
    ))
    const tabStops = () => [...host.querySelectorAll<HTMLButtonElement>('[role="gridcell"][tabindex="0"]')]
    const move = async (key: string) => {
      await act(async () => {
        document.activeElement?.dispatchEvent(new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true }))
      })
      expect(tabStops()).toEqual([document.activeElement])
      return document.activeElement?.getAttribute('data-day')
    }
    expect(tabStops()[0].getAttribute('aria-current')).toBe('date')
    await act(async () => tabStops()[0].focus())
    expect(await move('ArrowRight')).toBe('2026-12-02')
    expect(await move('ArrowUp')).toBe('2026-11-25')
    expect(await move('ArrowLeft')).toBe('2026-11-24')
    expect(await move('ArrowDown')).toBe('2026-12-01')
    expect(await move('Home')).toBe('2026-11-30')
    expect(await move('End')).toBe('2026-12-02')
  })

  it('keeps each goal toggle locked until its own request settles, including out-of-order failures', async () => {
    mocks.useTodayData.mockReturnValue({
      ...buildTodayData(),
      tasks: { data: [
        { id: 11, task_type: 'review', title: '回顾索引', status: 'pending' },
        { id: 12, task_type: 'review', title: '回顾事务', status: 'pending' },
      ] },
    })
    let finish!: () => void
    mocks.updateGoalTask.mockReturnValueOnce(new Promise<void>(resolve => { finish = resolve }))
      .mockRejectedValueOnce(new Error('offline'))
    await act(async () => root.render(
      <MemoryRouter><QueryClientProvider client={qc}><TooltipProvider>
        <TodayPage />
      </TooltipProvider></QueryClientProvider></MemoryRouter>,
    ))
    await settle()
    await act(async () => host.querySelector('summary')!.click())
    const first = host.querySelector<HTMLButtonElement>('[aria-label="标记完成：回顾索引"]')!
    const second = host.querySelector<HTMLButtonElement>('[aria-label="标记完成：回顾事务"]')!
    await act(async () => { first.focus(); first.click() })
    expect(document.activeElement).toBe(first)
    await act(async () => second.click())
    expect(first.getAttribute('aria-busy')).toBe('true')
    expect(second.getAttribute('aria-busy')).toBe('false')
    await act(async () => first.click())
    expect(mocks.updateGoalTask).toHaveBeenCalledTimes(2)
    await act(async () => finish())
    await settle()
    expect(first.getAttribute('aria-busy')).toBe('false')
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
    mocks.savePlan.mockRejectedValueOnce(new Error('offline'))
    await act(async () => { form.requestSubmit() })
    expect(input.value).toBe('整理 B+ 树笔记')
    expect(input.readOnly).toBe(false)
    await act(async () => {
      form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }))
    })
    await settle()
    expect(input.value).toBe('')

    expect(mocks.savePlan).toHaveBeenCalledWith(
      '2026-11-29',
      '- [ ] 精读上下文工程第2章\n\n- [ ] 整理 B+ 树笔记\n',
      2,
    )

    // Toggle existing task -> marks [x] in daily plan
    const toggleBtn = host.querySelector<HTMLButtonElement>('button[aria-label="标记完成：精读上下文工程第2章"]')!
    const title = [...toggleBtn.querySelectorAll('span')].find(span => span.textContent === '精读上下文工程第2章')!
    await act(async () => { title.click() })
    await settle()

    expect(mocks.savePlan).toHaveBeenLastCalledWith(
      '2026-11-29',
      '- [x] 精读上下文工程第2章\n\n- [ ] 整理 B+ 树笔记\n',
      3,
    )
  })

  it('does not show redundant quick-practice button alongside Continue Studying when practice_route is present', async () => {
    mocks.getTodayPrimaryAction.mockResolvedValue({
      primary_action: {
        kind: 'next_roadmap_step',
        badge: '学习任务',
        title: '完成第二章Agent学习',
        handoff: '继续当前任务「完成第二章Agent学习」。',
        cta: '继续学习',
        route: '/conversations/42',
        estimated_minutes: 25,
        meta: {
          action_kind: 'continue_task',
          conversation_id: 42,
          practice_route: '/practice/9',
        },
      },
      counts: { due_retests: 0, due_reviews: 0, due_anki: 0, total_due: 0 },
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

    const hero = host.querySelector('section[aria-label="今日唯一主行动"]')!
    expect(hero.textContent).toContain('继续学习')
    expect(hero.textContent).not.toContain('任务短练')
  })

  it('navigates Continue Studying to task draft route without cross-course conversation while keeping Hero clean', async () => {
    const draftRoute = '/?ask=' + encodeURIComponent('继续学习任务「复习高数导数」')
    mocks.getTodayPrimaryAction.mockResolvedValue({
      primary_action: {
        kind: 'next_roadmap_step',
        badge: '学习任务',
        title: '复习高数导数',
        handoff: '继续当前任务「复习高数导数」。',
        cta: '继续学习',
        route: draftRoute,
        estimated_minutes: 25,
        meta: {
          action_kind: 'continue_task',
          practice_route: '/practice/17',
        },
      },
      counts: { due_retests: 0, due_reviews: 0, due_anki: 0, total_due: 0 },
    })

    function LocationProbe() {
      const location = useLocation()
      return <div data-testid="today-route">{location.pathname + location.search}</div>
    }

    await act(async () => {
      root.render(
        <MemoryRouter initialEntries={['/today']}>
          <QueryClientProvider client={qc}>
            <TooltipProvider>
              <TodayPage />
              <LocationProbe />
            </TooltipProvider>
          </QueryClientProvider>
        </MemoryRouter>,
      )
    })
    await settle()

    const hero = host.querySelector('section[aria-label="今日唯一主行动"]')!
    expect([...hero.querySelectorAll('button')].some(b => b.textContent?.includes('任务短练'))).toBe(false)

    const continueBtn = [...hero.querySelectorAll('button')].find(b => b.textContent?.includes('继续学习'))
    expect(continueBtn).toBeTruthy()
    await act(async () => {
      continueBtn!.click()
    })
    expect(host.querySelector('[data-testid="today-route"]')?.textContent).toBe(draftRoute)
  })
})
