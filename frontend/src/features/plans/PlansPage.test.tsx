import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { toast, TooltipProvider } from '../../ui'
import { setApiSessionUser } from '../../services/sessionScope'
import { ApiRequestError } from '../../services/apiClient'
import type { PeriodOverviewResponse } from '../../services/planApi'
import type { OfflineGoalTaskItem } from '../../hooks/useOfflineGoalTasks'
import { GoalWindows, PlansPage } from './PlansPage'

const mocks = vi.hoisted(() => ({
  getPeriodOverview: vi.fn(),
  getTodayPrimaryAction: vi.fn(),
  getCoachNudgeDraft: vi.fn(),
  confirmCoachNudgeDraft: vi.fn(),
  savePlan: vi.fn(),
  savePeriodPlan: vi.fn(),
  generatePeriodPlan: vi.fn(),
  generateDailyPlan: vi.fn(),
  updateGoalTask: vi.fn(),
  goalTasks: [] as OfflineGoalTaskItem[],
  triggerEditorChange: null as ((next: string) => void) | null,
}))

vi.mock('../../app/shell/shellStore', () => ({ usePageChrome: () => undefined }))
vi.mock('../../services/todayApi', () => ({ getTodayPrimaryAction: mocks.getTodayPrimaryAction }))
vi.mock('../../services/coachApi', () => ({
  getCoachNudgeDraft: mocks.getCoachNudgeDraft,
  confirmCoachNudgeDraft: mocks.confirmCoachNudgeDraft,
}))
vi.mock('../../services/planApi', async importOriginal => {
  const actual = await importOriginal<typeof import('../../services/planApi')>()
  return {
    ...actual,
    getPeriodOverview: mocks.getPeriodOverview,
    savePlan: mocks.savePlan,
    savePeriodPlan: mocks.savePeriodPlan,
    generatePeriodPlan: mocks.generatePeriodPlan,
  }
})
vi.mock('../../services/learningApi', async importOriginal => {
  const actual = await importOriginal<typeof import('../../services/learningApi')>()
  return {
    ...actual,
    generateDailyPlan: mocks.generateDailyPlan,
  }
})
vi.mock('../../hooks/useOfflineGoalTasks', () => ({
  useOfflineGoalTasks: () => ({
    goalTasks: mocks.goalTasks,
    updateGoalTask: mocks.updateGoalTask,
  }),
}))
vi.mock('../../sync/SyncEngine', () => ({
  syncEngine: { syncAll: vi.fn() },
}))
vi.mock('../learning/EvalDialog', () => ({
  EvalDialog: ({ open, task }: { open: boolean; task: OfflineGoalTaskItem | null }) =>
    open && task ? <div data-testid="eval-dialog">{task.title}</div> : null,
}))
vi.mock('../../ui/MarkdownLiveEditor', async () => {
  const React = await import('react')
  return {
    MarkdownLiveEditor: React.forwardRef(function MockEditor(
      { value, onChange, placeholder }: { value: string; onChange: (v: string) => void; placeholder?: string },
      ref: React.ForwardedRef<any>,
    ) {
      const [md, setMd] = React.useState(value)
      React.useEffect(() => setMd(value), [value])
      mocks.triggerEditorChange = (next: string) => {
        setMd(next)
        onChange(next)
      }
      React.useImperativeHandle(ref, () => ({
        setMarkdown: (next: string) => setMd(next),
      }))
      return (
        <pre data-mock-editor="true" data-placeholder={placeholder}>
          {md}
        </pre>
      )
    }),
  }
})

function buildOverview(overrides?: Partial<PeriodOverviewResponse>): PeriodOverviewResponse {
  return {
    month: '2026-12',
    month_plan: {
      period_type: 'month',
      period_key: '2026-12',
      label: '2026年12月',
      start_date: '2026-12-01',
      end_date: '2026-12-31',
      content: '## 本月主线\n- [ ] 拿下分布式一致性\n- [x] 完成 Agent 基础篇',
      preview: '拿下分布式一致性',
      checklist_total: 2,
      checklist_done: 1,
      version: 2,
      updated_at: '2026-12-10T08:00:00Z',
    },
    recent_months: [
      {
        period_type: 'month',
        period_key: '2026-12',
        label: '2026年12月',
        start_date: '2026-12-01',
        end_date: '2026-12-31',
        content: '## 本月主线\n- [ ] 拿下分布式一致性\n- [x] 完成 Agent 基础篇',
        preview: '拿下分布式一致性',
        checklist_total: 2,
        checklist_done: 1,
        version: 2,
      },
      {
        period_type: 'month',
        period_key: '2026-11',
        label: '2026年11月',
        start_date: '2026-11-01',
        end_date: '2026-11-30',
        content: '- [x] 完成操作系统导论',
        preview: '完成操作系统导论',
        checklist_total: 1,
        checklist_done: 1,
        version: 3,
      },
    ],
    weeks: [
      {
        period_type: 'week',
        period_key: '2026-W49',
        week_number: 49,
        label: '2026年第49周 (11/30-12/06)',
        start_date: '2026-11-30',
        end_date: '2026-12-06',
        is_current_week: false,
        content: '- [x] 完成前置阅读',
        preview: '完成前置阅读',
        checklist_total: 1,
        checklist_done: 1,
        version: 1,
      },
      {
        period_type: 'week',
        period_key: '2026-W50',
        week_number: 50,
        label: '2026年第50周 (12/07-12/13)',
        start_date: '2026-12-07',
        end_date: '2026-12-13',
        is_current_week: true,
        content: '- [ ] 精读 Raft 论文核心章节\n- [ ] 优化 8 个 maieutor 项目 bug',
        preview: '精读 Raft 论文核心章节',
        checklist_total: 2,
        checklist_done: 0,
        version: 1,
      },
    ],
    days: [
      {
        date: '2026-12-11',
        content: '- [ ] 优化8个maieutor项目bug\n- [ ] 完成第二章agent的学习',
        version: 1,
        preview: '优化8个maieutor项目bug',
        checklist_total: 2,
        checklist_done: 0,
      },
    ],
    ...overrides,
  }
}

let host: HTMLDivElement
let root: Root
let client: QueryClient

const settle = () =>
  act(async () => {
    await new Promise(r => setTimeout(r, 0))
  })

async function mountPlans(initialUrl = '/plans?date=2026-12-11') {
  await act(async () => {
    root.render(
      <QueryClientProvider client={client}>
        <MemoryRouter initialEntries={[initialUrl]}>
          <TooltipProvider>
            <PlansPage />
          </TooltipProvider>
        </MemoryRouter>
      </QueryClientProvider>,
    )
  })
  await settle()
  await settle()
}

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  localStorage.clear()
  setApiSessionUser(12)
  mocks.goalTasks = []
  mocks.triggerEditorChange = null
  mocks.getPeriodOverview.mockReset().mockResolvedValue(buildOverview())
  mocks.getTodayPrimaryAction.mockReset().mockResolvedValue(null)
  mocks.savePlan.mockReset().mockImplementation(async (date: string, content: string, version: number) => ({
    date,
    content,
    version: version + 1,
  }))
  mocks.savePeriodPlan.mockReset().mockImplementation(
    async (periodType: 'month' | 'week', periodKey: string, content: string, version: number) => ({
      period_type: periodType,
      period_key: periodKey,
      label: periodKey,
      start_date: '2026-12-07',
      end_date: '2026-12-13',
      content,
      version: version + 1,
    }),
  )
  mocks.generatePeriodPlan.mockReset()
  mocks.generateDailyPlan.mockReset()
  mocks.updateGoalTask.mockReset().mockResolvedValue(undefined)
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
})

afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
  client.clear()
  vi.restoreAllMocks()
  vi.useRealTimers()
  setApiSessionUser(null)
})

it('shows only scoped next steps for unknown budgets and counts shared minutes once', async () => {
  const budget = {
    shared_free_minutes: null, allocated_minutes: null, next_step: '拆解日志',
    allocations: [{ goal_id: 1, goal_title: '系统', next_step: '拆解日志', allocated_minutes: null },
      { goal_id: 2, goal_title: '法语', next_step: '听写', allocated_minutes: null }],
  }
  await act(async () => root.render(<GoalWindows budget={budget} goalId={null} />))
  expect(host.textContent).toContain('听写')
  expect(host.textContent).not.toContain('分钟')
  await act(async () => root.render(<GoalWindows budget={{ ...budget, goal_id: 1, allocated_minutes: 15, shared_free_minutes: 30 }} goalId={1} />))
  expect(host.textContent).toContain('共享 30 分钟')
  expect(host.textContent).toContain('可另排 15 分钟')
  expect(host.textContent).not.toContain('听写')
})

it('removes redundant top date nav, probe/coach buttons, and empty task/memo card', async () => {
  await mountPlans('/plans?date=2026-12-11')

  const text = host.textContent || ''
  expect(text).not.toContain('2026-12-11')
  expect(text).not.toContain('明镜追问')
  expect(text).not.toContain('问教练')
  expect(text).not.toContain('要做的事')
  expect(text).not.toContain('这一天还没有任务')
  expect(text).not.toContain('来自目标的任务')
  expect(host.querySelector('input[placeholder*="写一条备忘"]')).toBeNull()

  // Still renders the single focused AI button and breathable live editor
  expect(text).toContain('AI 补充这一天')
  expect(host.querySelector('[data-mock-editor="true"]')?.textContent).toContain('优化8个maieutor项目bug')
})

it('switches across Monthly / Weekly / Daily segmented tabs and highlights active week row in calendar', async () => {
  await mountPlans('/plans?date=2026-12-11')

  const tabs = [...host.querySelectorAll<HTMLButtonElement>('[role="tab"]')]
  expect(tabs.map(t => t.textContent)).toEqual(['月计划', '周计划', '日计划'])

  // Switch to Weekly -> targets 2026-W50 and highlights that entire Monday-Sunday row
  await act(async () => {
    tabs[1].click()
  })
  await settle()

  expect(host.querySelector('h1')?.textContent).toBe('第 50 周')
  const activeWeekRow = host.querySelector('[data-week-key="2026-W50"]')
  expect(activeWeekRow?.getAttribute('data-week-active')).toBe('true')
  expect(host.querySelector('[data-week-key="2026-W49"]')?.getAttribute('data-week-active')).toBeNull()
  expect(host.querySelector('[data-mock-editor="true"]')?.textContent).toContain('精读 Raft 论文核心章节')

  // Switch to Monthly -> targets 2026-12 and lists recent months
  await act(async () => {
    tabs[0].click()
  })
  await settle()

  expect(host.querySelector('h1')?.textContent).toBe('2026年12月')
  expect(host.textContent).toContain('近期月份')
  expect(host.textContent).toContain('2026年11月')
  expect(host.querySelector('[data-mock-editor="true"]')?.textContent).toContain('拿下分布式一致性')

  // Clicking a calendar date cell jumps back to that day's Daily plan
  const dec11Cell = [...host.querySelectorAll<HTMLButtonElement>('[role="gridcell"]')].find(c =>
    c.getAttribute('aria-label')?.startsWith('2026-12-11'),
  )!
  await act(async () => {
    dec11Cell.click()
  })
  await settle()
  expect(tabs[2].getAttribute('aria-selected')).toBe('true')
})

it('shows collapsible upstream North Star context strip and supports jumping to Month / Week', async () => {
  await mountPlans('/plans?date=2026-12-11')

  // Day view shows Week 50 focus first
  const toggleBtn = host.querySelector<HTMLButtonElement>('button[aria-expanded]')!
  expect(toggleBtn.textContent).toContain('本周重点 · 第 50 周')
  expect(toggleBtn.getAttribute('aria-expanded')).toBe('false')

  // Expand to inspect full points
  await act(async () => {
    toggleBtn.click()
  })
  expect(toggleBtn.getAttribute('aria-expanded')).toBe('true')
  expect(host.textContent).toContain('精读 Raft 论文核心章节')

  // Jump straight to Week plan -> Week view displays Monthly North Star direction
  const weekJump = [...host.querySelectorAll<HTMLButtonElement>('section[aria-label="本周重点"] button')].find(
    b => b.textContent?.trim() === '本周',
  )!
  await act(async () => {
    weekJump.click()
  })
  await settle()

  expect(host.querySelector('h1')?.textContent).toBe('第 50 周')
  expect(host.textContent).toContain('本月方向 · 2026年12月')

  // Jump straight to Month plan
  const monthJump = [...host.querySelectorAll<HTMLButtonElement>('button')].find(b =>
    b.textContent?.includes('去月计划'),
  )!
  await act(async () => {
    monthJump.click()
  })
  await settle()
  expect(host.querySelector('h1')?.textContent).toBe('2026年12月')
})

it('falls back to Monthly direction in Day view when Week plan is empty', async () => {
  const emptyWeekOverview = buildOverview({
    weeks: [
      {
        period_type: 'week',
        period_key: '2026-W50',
        week_number: 50,
        label: '2026年第50周 (12/07-12/13)',
        start_date: '2026-12-07',
        end_date: '2026-12-13',
        is_current_week: true,
        content: '',
        preview: '',
        checklist_total: 0,
        checklist_done: 0,
        version: 0,
      },
    ],
  })
  mocks.getPeriodOverview.mockResolvedValue(emptyWeekOverview)

  await mountPlans('/plans?date=2026-12-11')
  expect(host.textContent).toContain('本月方向 · 2026年12月')
})

it('invokes Month / Week / Day AI endpoints and shows dismissible habit_notes attribution banner', async () => {
  vi.useFakeTimers({ toFake: ['Date'] })
  vi.setSystemTime(new Date(2026, 11, 11, 10))
  const blankOverview = buildOverview({
    month_plan: {
      period_type: 'month',
      period_key: '2026-12',
      label: '2026年12月',
      start_date: '2026-12-01',
      end_date: '2026-12-31',
      content: '',
      preview: '',
      checklist_total: 0,
      checklist_done: 0,
      version: 0,
    },
    weeks: [
      {
        period_type: 'week',
        period_key: '2026-W50',
        week_number: 50,
        label: '2026年第50周 (12/07-12/13)',
        start_date: '2026-12-07',
        end_date: '2026-12-13',
        is_current_week: true,
        content: '',
        preview: '',
        checklist_total: 0,
        checklist_done: 0,
        version: 0,
      },
    ],
    days: [],
  })
  mocks.getPeriodOverview.mockResolvedValue(blankOverview)

  mocks.generatePeriodPlan.mockImplementation(async (periodType: 'month' | 'week', periodKey: string) => ({
    period_type: periodType,
    period_key: periodKey,
    label: periodKey,
    start_date: '2026-12-01',
    end_date: '2026-12-31',
    content: periodType === 'month' ? '- [ ] 夯实系统设计基础' : '- [ ] 周内完成 3 节精读',
    base_version: 0,
    saved: false,
    generator: 'llm',
    fallback_reason: null,
    context_sources: {
      has_month_plan: periodType === 'week',
      has_week_plan: false,
      has_goals: true,
      has_habits: true,
      has_due_reviews: false,
      habit_notes: ['按近期 25–40 分钟番茄节律拆解'],
    },
  }))

  mocks.generateDailyPlan.mockImplementation(async (date: string) => ({
    date,
    content: '- [ ] 复习 10 张到期卡片',
    item_count: 1,
    base_version: 0,
    saved: false,
    items: [],
    generator: 'rules',
    fallback_reason: 'no_api_key',
    context_sources: {
      has_month_plan: false,
      has_week_plan: false,
      has_goals: true,
      has_habits: false,
      has_due_reviews: true,
      habit_notes: [],
    },
  }))

  // 1. Month AI generation
  await mountPlans('/plans?scope=month&period=2026-12')
  const monthAiBtn = [...host.querySelectorAll<HTMLButtonElement>('button')].find(b =>
    b.textContent?.includes('AI 拟定本月计划'),
  )!
  await act(async () => {
    monthAiBtn.click()
  })
  await settle()

  expect(mocks.generatePeriodPlan).toHaveBeenCalledWith('month', '2026-12')
  expect(mocks.savePeriodPlan).toHaveBeenCalledWith('month', '2026-12', '- [ ] 夯实系统设计基础', 0, 'ai_apply')
  expect(host.querySelector('[data-mock-editor="true"]')?.textContent).toContain('夯实系统设计基础')
  expect(host.textContent).toContain('按近期 25–40 分钟番茄节律拆解')

  // Dismiss attribution banner
  const closeBannerBtn = host.querySelector<HTMLButtonElement>('button[aria-label="关闭生成依据提示"]')!
  await act(async () => {
    closeBannerBtn.click()
  })
  expect(host.textContent).not.toContain('按近期 25–40 分钟番茄节律拆解')

  // 2. Week AI generation
  const weekTab = [...host.querySelectorAll<HTMLButtonElement>('[role="tab"]')][1]
  await act(async () => {
    weekTab.click()
  })
  await settle()
  const weekAiBtn = [...host.querySelectorAll<HTMLButtonElement>('button')].find(b =>
    b.textContent?.includes('AI 排这一周'),
  )!
  await act(async () => {
    weekAiBtn.click()
  })
  await settle()
  expect(mocks.generatePeriodPlan).toHaveBeenCalledWith('week', '2026-W50')
  expect(mocks.savePeriodPlan).toHaveBeenCalledWith('week', '2026-W50', '- [ ] 周内完成 3 节精读', 0, 'ai_apply')
  expect(host.querySelector('[data-mock-editor="true"]')?.textContent).toContain('周内完成 3 节精读')

  // 3. Day AI generation (rules fallback)
  const dayTab = [...host.querySelectorAll<HTMLButtonElement>('[role="tab"]')][2]
  await act(async () => {
    dayTab.click()
  })
  await settle()
  const dayAiBtn = [...host.querySelectorAll<HTMLButtonElement>('button')].find(b =>
    b.textContent?.includes('AI 排这一天'),
  )!
  await act(async () => {
    dayAiBtn.click()
  })
  await settle()
  const now = new Date()
  const localToday = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}-${String(now.getDate()).padStart(2, '0')}`
  expect(mocks.generateDailyPlan).toHaveBeenCalledWith(localToday)
  expect(mocks.savePlan).toHaveBeenCalledWith(localToday, '- [ ] 复习 10 张到期卡片', 0)
  expect(host.textContent).toContain('已基于当前目标与到期项生成本地草案')
})

it('does not save or claim delivery for prose, duplicate-only or wrong-day drafts', async () => {
  const success = vi.spyOn(toast, 'success')
  const info = vi.spyOn(toast, 'info')
  const warn = vi.spyOn(toast, 'warning')
  await mountPlans()
  const ai = [...host.querySelectorAll('button')].find(b => b.textContent?.includes('AI 补充这一天'))!
  for (const response of [
    { date: '2026-12-11', content: '非常长的建议而没有任何清单'.repeat(10) },
    { date: '2026-12-11', content: '- [ ] 完成第二章agent的学习' },
    { date: '2026-12-10', content: '- [ ] 其他日期' },
    { date: '2026-12-11', content: '- [ ] 其他版本', base_version: 99 },
  ]) {
    mocks.generateDailyPlan.mockResolvedValueOnce(response)
    await act(async () => ai.click())
  }
  expect(mocks.savePlan).not.toHaveBeenCalled()
  expect(info).toHaveBeenCalledTimes(1)
  expect(warn).toHaveBeenCalledTimes(3)
  expect(success).not.toHaveBeenCalled()
  expect(host.querySelector('[data-generator]')).toBeNull()
})

it('holds success until the save reply and keeps the draft when the reply cannot prove persistence', async () => {
  const success = vi.spyOn(toast, 'success')
  mocks.generateDailyPlan.mockResolvedValue({ date: '2026-12-11', content: '- [ ] 新增练习', generator: 'llm' })
  let reply!: (response: unknown) => void
  mocks.savePlan.mockImplementationOnce(() => new Promise(resolve => { reply = resolve }))
  await mountPlans()
  const ai = [...host.querySelectorAll('button')].find(b => b.textContent?.includes('AI 补充这一天'))!
  await act(async () => ai.click())
  expect(success).not.toHaveBeenCalled()
  expect(host.querySelector('[data-generator]')).toBeNull()
  await act(async () => reply({ date: '2026-12-11', content: '保存缺项', version: 2 }))
  expect(host.querySelector('[data-state="error"]')).toBeTruthy()
  expect(host.querySelector('[data-mock-editor]')?.textContent).toContain('新增练习')
  expect(host.querySelector('[data-generator]')).toBeNull()
  expect(success).not.toHaveBeenCalled()
})

it('a rolling suggestion remains editable without a success toast on save failure', async () => {
  const success = vi.spyOn(toast, 'success')
  mocks.getTodayPrimaryAction.mockResolvedValue({ rolling_brief: { day: '精读一段课文' } })
  mocks.savePlan.mockRejectedValue(new Error('离线'))
  await mountPlans('/plans')
  await settle()
  const adopt = [...host.querySelectorAll('button')].find(b => b.textContent?.includes('采纳到正文'))!
  await act(async () => adopt.click())
  expect(mocks.savePlan).toHaveBeenCalledTimes(1)
  expect(host.querySelector('[data-state="error"]')).toBeTruthy()
  expect(host.querySelector('[data-mock-editor]')?.textContent).toContain('精读一段课文')
  expect(success).not.toHaveBeenCalled()
})

it('merges into edits made during generation and does not undo a later edit', async () => {
  const success = vi.spyOn(toast, 'success')
  let finish!: (response: unknown) => void
  mocks.generateDailyPlan.mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
  await mountPlans()
  const ai = [...host.querySelectorAll('button')].find(b => b.textContent?.includes('AI 补充这一天'))!
  await act(async () => ai.click())
  await act(async () => mocks.triggerEditorChange!('- [x] 读书\n手写备注'))
  await act(async () => finish({ date: '2026-12-11', content: '- [ ] 读书\n- [ ] 复盘\n- [ ] 复盘', generator: 'llm' }))
  expect(mocks.savePlan).toHaveBeenCalledWith('2026-12-11', '- [x] 读书\n- [ ] 复盘\n手写备注', 1)
  expect(success).toHaveBeenCalledWith('计划正文已保存，新增 1 项', expect.anything())
  await act(async () => mocks.triggerEditorChange!('后续编辑'))
  const undo = success.mock.calls[0][1]?.actions?.[0]
  expect(undo?.label).toBe('撤销')
  await act(async () => { undo?.onClick() })
  expect(host.querySelector('[data-mock-editor]')?.textContent).toBe('后续编辑')
})

it('reports no new tasks for a duplicate-only Coach confirmation', async () => {
  const success = vi.spyOn(toast, 'success')
  const info = vi.spyOn(toast, 'info')
  mocks.getCoachNudgeDraft.mockResolvedValue({ nudge: { title: '教练草案' }, draft: { items: [{ title: '复盘' }] } })
  mocks.confirmCoachNudgeDraft.mockResolvedValue({
    ok: true, result: { created: { items: [], skipped_items: [{ title: '复盘' }] } },
  })
  await mountPlans('/plans?date=2026-12-11&coach_nudge=n1&coach_attempt=a1')
  const confirm = [...host.querySelectorAll('button')].find(b => b.textContent?.includes('确认加入'))!
  await act(async () => confirm.click())
  expect(info).toHaveBeenCalledTimes(1)
  expect(success).not.toHaveBeenCalled()
})

it('autosaves period edits via savePeriodPlan and handles 409 conflict safely', async () => {
  mocks.savePeriodPlan.mockRejectedValueOnce(
    new ApiRequestError('计划已变化', {
      status: 409,
      detail: {
        message: '计划已变化',
        version: 5,
        current: {
          period_type: 'week',
          period_key: '2026-W50',
          label: '2026年第50周',
          start_date: '2026-12-07',
          end_date: '2026-12-13',
          content: '- [x] 服务器新版周重点',
          version: 5,
        },
      },
    }),
  )

  await mountPlans('/plans?scope=week&period=2026-W50')
  expect(mocks.triggerEditorChange).not.toBeNull()

  await act(async () => {
    mocks.triggerEditorChange!('- [ ] 我的本地周计划改动')
  })

  // Wait for automatic debounced save (no jittery dirty Save button needed)
  await act(async () => {
    await new Promise(resolve => setTimeout(resolve, 950))
  })
  await settle()

  expect(mocks.savePeriodPlan).toHaveBeenCalledWith('week', '2026-W50', '- [ ] 我的本地周计划改动', 1, 'manual')
  expect(host.textContent).toContain('服务器计划已更新，本机草稿仍保留')
  expect(host.querySelector<HTMLTextAreaElement>('textarea[aria-label="服务器最新计划"]')?.value).toBe(
    '- [x] 服务器新版周重点',
  )

  const mergeBtn = [...host.querySelectorAll<HTMLButtonElement>('button')].find(b =>
    b.textContent?.includes('保留两份并继续编辑'),
  )!
  await act(async () => {
    mergeBtn.click()
  })
  expect(host.querySelector('[data-mock-editor="true"]')?.textContent).toContain('服务器新版周重点')
  expect(host.querySelector('[data-mock-editor="true"]')?.textContent).toContain('我的本地周计划改动')
})

it('renders compact canonical goal tasks card in Day view when goal tasks exist and opens EvalDialog when required', async () => {
  mocks.goalTasks = [
    {
      _localId: 'task-1',
      _serverId: 101,
      goal_id: 1,
      title: '完成线性代数特征值推导',
      status: 'pending',
      planned_date: '2026-12-11',
      task_type: 'study',
    } as unknown as OfflineGoalTaskItem,
    {
      _localId: 'task-2',
      _serverId: 102,
      goal_id: 1,
      title: '复习今日错题卡',
      status: 'pending',
      planned_date: '2026-12-11',
      task_type: 'review',
    } as unknown as OfflineGoalTaskItem,
  ]

  await mountPlans('/plans?date=2026-12-11')

  expect(host.textContent).toContain('来自目标的任务')
  const taskBtns = [...host.querySelectorAll<HTMLButtonElement>('section[aria-labelledby="goal-tasks-title"] button')]
  expect(taskBtns).toHaveLength(2)

  // Clicking study task opens EvalDialog
  await act(async () => {
    taskBtns[0].click()
  })
  expect(host.querySelector('[data-testid="eval-dialog"]')?.textContent).toBe('完成线性代数特征值推导')

  // Clicking non-evaluated task directly toggles completion
  await act(async () => {
    taskBtns[1].click()
  })
  await settle()
  expect(mocks.updateGoalTask).toHaveBeenCalledWith('task-2', { status: 'completed' })
})

it('shows multi-item selective suggestion card, hides duplicate AI button, and auto-dismisses after adoption', async () => {
  localStorage.clear()
  mocks.getTodayPrimaryAction.mockResolvedValue({
    rolling_brief: {
      version: 'v-multi',
      day: '完成 Agent 核心循环推导',
      estimated_minutes: 25,
      budget: {
        goal_id: 1,
        goal_title: 'Agent 学习',
        allocated_minutes: 25,
        shared_free_minutes: 60,
        allocations: [
          { goal_id: 1, goal_title: 'Agent 学习', allocated_minutes: 25, next_step: '完成 Agent 核心循环推导' },
          { goal_id: 2, goal_title: 'RAG 实战', allocated_minutes: 35, next_step: '对比重排模型效果' },
        ],
      },
    },
  })

  await mountPlans('/plans')

  // No manual goal scope dropdown, and top-right AI button stays hidden while card is active
  expect(host.textContent).not.toContain('建议范围')
  expect(host.textContent).not.toContain('AI 补充这一天')
  expect(host.textContent).toContain('今日学习建议')
  expect(host.textContent).toContain('完成 Agent 核心循环推导')
  expect(host.textContent).toContain('对比重排模型效果（RAG 实战）')

  // Uncheck the second item -> button shows partial selection count
  const checkboxes = [...host.querySelectorAll<HTMLButtonElement>('[data-rolling-brief="active"] button[role="checkbox"], [data-rolling-brief="active"] input[type="checkbox"]')]
  expect(checkboxes.length).toBe(2)
  await act(async () => { checkboxes[1].click() })
  expect(host.textContent).toContain('采纳所选（1）到正文')

  // Adopt selected item -> saves only selected item, removes card, and reveals AI button
  const adoptBtn = [...host.querySelectorAll<HTMLButtonElement>('button')].find(b => b.textContent?.includes('采纳所选'))!
  await act(async () => { adoptBtn.click() })
  await settle()

  expect(mocks.savePlan).toHaveBeenCalled()
  const savedContent = String(mocks.savePlan.mock.calls.at(-1)?.[1] ?? '')
  expect(savedContent).toContain('- [ ] 完成 Agent 核心循环推导')
  expect(savedContent).not.toContain('对比重排模型效果')
  expect(host.querySelector('[data-rolling-brief="active"]')).toBeNull()
  expect(host.textContent).toContain('AI 补充这一天')
  expect(localStorage.getItem('maieutor:plan-brief-handled:anon')).toContain(':v-multi')
})
