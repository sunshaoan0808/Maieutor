import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { AdaptivePlanPanel } from './AdaptivePlanPanel'
import type { AdaptivePlan, LearningAvailability } from '../../services/adaptiveLearningApi'
import type { LearningRoadmap, RoadmapNode } from '../../services/learningRoadmapApi'

const api = vi.hoisted(() => ({
  getAvailability: vi.fn(),
  updateAvailability: vi.fn(),
  setOverride: vi.fn(),
  getPlan: vi.fn(),
  confirmPlan: vi.fn(),
  addManual: vi.fn(),
}))

vi.mock('../../services/adaptiveLearningApi', async importOriginal => {
  const actual = await importOriginal<typeof import('../../services/adaptiveLearningApi')>()
  return {
    ...actual,
    getLearningAvailability: api.getAvailability,
    updateLearningAvailability: api.updateAvailability,
    setLearningDayOverride: api.setOverride,
    getAdaptivePlan: api.getPlan,
    confirmAdaptivePlan: api.confirmPlan,
    addManualStudyTime: api.addManual,
  }
})

const node: RoadmapNode = {
  key: 'tool-calling',
  title: 'Tool Calling',
  status: 'learning',
  status_label: '学习中',
  required: true,
  why: '需要练习',
  status_reason: '仍需证据',
  assessment_criteria: '独立实现',
  action: { label: '开始学习', path: '/agent' },
  suggested_prerequisites: [],
  confirmed_prerequisites: [],
  blocked: false,
  dependency_warning: false,
  review_due: false,
  concept_ids: [],
  dimensions: {},
  evidence: [],
  evidence_counts: { direct: 0, indirect_or_manual: 0, independent_high_confidence: 0 },
  task_count: 0,
}

function roadmap(confirmed = true): LearningRoadmap {
  return {
    read_only: true,
    template_version: '2026-11-14-v1',
    generated_at: '2026-11-14T00:00:00Z',
    direction: {
      key: 'ai_application',
      title: 'AI 应用开发 / Agent / RAG',
      kind: 'curated_pilot',
      is_preview: !confirmed,
      reason: confirmed ? '已确认路线' : '候选路线',
    },
    goal: { id: 7, title: 'AI Agent 应用开发' },
    goal_options: [],
    stages: [{
      key: 'agent',
      title: 'Agent',
      objective: '掌握 Agent',
      exit_criteria: '独立完成',
      status: 'learning',
      nodes: [node],
    }],
    summary: {
      required_total: 1,
      mastered: 0,
      with_direct_evidence: 0,
      current_stage_key: 'agent',
      next_node_key: 'tool-calling',
      mastered_definition: '跨天证据',
      progress_denominator: '必修节点',
    },
    limitations: [],
    confirmed,
    active_version: confirmed ? {
      id: 3,
      version: 1,
      direction_key: 'ai_application',
      confirmed_at: '2026-11-14T00:00:00Z',
      auto_shift_unlocked: false,
    } : null,
  }
}

function availability(mode: 'legacy' | 'adaptive' = 'legacy'): LearningAvailability {
  return {
    id: 2,
    goal_id: 7,
    time_zone: 'Asia/Shanghai',
    default_minutes: 120,
    weekday_minutes: {},
    auto_shift_unlocked: false,
    planning_mode: mode,
    revision: 2,
    persisted: true,
    last_auto_shift_at: null,
    date_overrides: [],
  }
}

function plan(actual = 60): AdaptivePlan {
  const afterActual = Math.max(0, 120 - actual)
  return {
    goal: { id: 7, title: 'AI Agent 应用开发', deadline: null },
    roadmap_version: { id: 3, version: 1, direction_key: 'ai_application' },
    availability: availability(),
    from: '2026-11-14',
    days: 7,
    preview_hash: 'a'.repeat(64),
    daily: Array.from({ length: 7 }, (_, index) => ({
      local_date: `2026-11-${String(14 + index).padStart(2, '0')}`,
      capacity_minutes: 120,
      actual_minutes: index === 0 ? actual : 0,
      available_after_actual_minutes: index === 0 ? afterActual : 120,
      remaining_capacity_minutes: index === 0 ? Math.max(0, afterActual - 30) : 120,
      planned_minutes: index === 0 ? 30 : 0,
      blocks: index === 0 ? [{
        kind: 'roadmap_task' as const,
        task_id: null,
        virtual_key: 'route:3:tool-calling',
        roadmap_node_key: 'tool-calling',
        title: 'Tool Calling',
        block_minutes: 30,
        estimated_remaining_minutes: 60,
        estimate_status: 'initial_estimate',
        estimate_source: 'roadmap_default_v1',
        planner_origin: 'roadmap',
        date_locked: false,
        movable: true,
      }] : [],
    })),
    time_summary: {
      daily: [],
      unknown_actual_records: 0,
      unassigned_minutes: 0,
    },
    review_due_count: 2,
    goal_review_due_count: 0,
    goal_due_reviews: [],
    review_time_estimated: false,
    estimate_model: {
      learn: {
        sample_count: 0,
        median_minutes: null,
        estimate_minutes: 60,
        estimate_source: 'roadmap_default_v1',
      },
    },
    next_action: {
      kind: 'roadmap_task',
      local_date: '2026-11-14',
      title: 'Tool Calling',
      roadmap_node_key: 'tool-calling',
      block_minutes: 30,
      task_id: null,
    },
    eta: {
      estimated_finish_date: '2026-11-20',
      reason: null,
      deadline_risk: false,
      deadline: null,
      basis: 'remaining_work_and_available_minutes',
    },
    changes: {
      create_tasks: [{ roadmap_node_key: 'tool-calling' }],
      move_tasks: [],
      unknown_estimate_tasks: [],
      unscheduled_after_horizon: [],
      external_tasks_not_moved: [],
      route_blocked_by: null,
    },
    today: {
      local_date: '2026-11-14',
      budget_minutes: 120,
      actual_minutes: actual,
      remaining_capacity_minutes: afterActual,
      unallocated_after_plan_minutes: Math.max(0, afterActual - 30),
    },
    limitations: [],
  }
}

let host: HTMLDivElement
let root: Root

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  vi.clearAllMocks()
  api.getAvailability.mockResolvedValue(availability())
  api.getPlan.mockResolvedValue(plan())
  api.confirmPlan.mockResolvedValue({
    status: 'confirmed',
    goal_id: 7,
    roadmap_version_id: 3,
    availability_revision: 3,
    planning_mode: 'adaptive',
    auto_shift_unlocked: true,
    created_tasks: [{ id: 9, title: 'Tool Calling', planned_date: '2026-11-14', roadmap_node_key: 'tool-calling', estimated_minutes: 60 }],
    moved_tasks: [],
    preview_hash: 'a'.repeat(64),
  })
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
})

afterEach(() => {
  act(() => root.unmount())
  host.remove()
  document.querySelectorAll('[data-radix-portal]').forEach(node => node.remove())
})

async function render(value = roadmap(true), onTasksChanged = vi.fn()) {
  await act(async () => {
    root.render(<AdaptivePlanPanel roadmap={value} onTasksChanged={onTasksChanged} />)
    await Promise.resolve()
    await Promise.resolve()
  })
  return onTasksChanged
}

function button(text: string) {
  const match = [...document.body.querySelectorAll('button')].find(item => item.textContent?.includes(text))
  expect(match, 'missing button: ' + text).toBeTruthy()
  return match as HTMLButtonElement
}

async function click(text: string) {
  await act(async () => {
    button(text).click()
    await Promise.resolve()
    await Promise.resolve()
  })
}

it('separates 120 minute budget, 60 actual minutes, and post-plan unallocated time', async () => {
  await render()
  const region = document.body.querySelector('[aria-label="自适应执行计划"]')
  expect(region).toBeTruthy()
  const text = region!.textContent || ''
  expect(text).toContain('今日学习时间')
  expect(text).toContain('下一项计划任务')
  expect(text).toContain('Tool Calling')
  expect(text).toContain('120')
  expect(text).toContain('60')
  expect(text).not.toContain('计划后未分配')
  expect(region!.querySelector('progress')?.getAttribute('value')).toBe('60')
  await click('查看 7 天计划')
  const expandedText = region!.textContent || ''
  expect(expandedText).toContain('剩余可用')
  expect(expandedText).toContain('计划后未分配')
  expect(expandedText).toContain('30')
  expect(expandedText).toContain('时间只影响排程')
  expect(api.confirmPlan).not.toHaveBeenCalled()
})

it('shows actual 240 minutes without mutating the displayed 120 minute baseline', async () => {
  api.getPlan.mockResolvedValue(plan(240))
  await render()
  const region = document.body.querySelector('[aria-label="自适应执行计划"]')
  const text = region!.textContent || ''
  expect(text).toContain('120')
  expect(text).toContain('240')
  await click('查看 7 天计划')
  const expandedText = region!.textContent || ''
  expect(expandedText).toContain('剩余可用0')
  expect(expandedText).toContain('不会因为学了 60/240 分钟就自动完成任务')
})

it('writes tasks only after explicit plan confirmation and separately opts into future auto-shifts', async () => {
  const onTasksChanged = vi.fn().mockResolvedValue(undefined)
  await render(roadmap(true), onTasksChanged)
  expect(api.confirmPlan).not.toHaveBeenCalled()
  expect(document.body.querySelector('[role="checkbox"]')).toBeNull()
  await click('查看 7 天计划')

  const check = document.body.querySelector('[role="checkbox"]') as HTMLElement
  expect(check).toBeTruthy()
  await act(async () => {
    check.click()
    await Promise.resolve()
  })
  await click('确认 7 天计划并启用')

  expect(api.confirmPlan).toHaveBeenCalledWith(7, {
    from: '2026-11-14',
    days: 7,
    preview_hash: 'a'.repeat(64),
    auto_shift_unlocked: true,
  })
  expect(onTasksChanged).toHaveBeenCalledTimes(1)
})

it('renders budget settings as an inline sub-view without a nested dialog and supports returning', async () => {
  await render()
  await click('设置学习时间')
  expect(document.body.querySelector('[role="dialog"]')).toBeNull()
  const subview = document.body.querySelector('section[aria-label="学习时间与临时覆盖"]')
  expect(subview).toBeTruthy()
  const override = subview!.querySelector('section[aria-label="临时覆盖某一天"]')!
  const manual = subview!.querySelector('section[aria-label="补记没有开计时器的实际学习时间"]')!
  expect(override).toBeTruthy()
  expect(manual).toBeTruthy()
  expect(override.querySelectorAll('input[type="date"]')).toHaveLength(1)
  expect(override.querySelectorAll('input[type="number"]')).toHaveLength(1)
  expect(manual.querySelectorAll('input[type="date"]')).toHaveLength(1)
  expect(manual.querySelectorAll('input[type="number"]')).toHaveLength(1)
  expect(manual.querySelector('input[placeholder="可选备注"]')).toBeTruthy()
  expect(override.querySelector('label')?.textContent).toContain('日期')
  expect(manual.querySelectorAll('label')).toHaveLength(3)
  expect(override.querySelectorAll('span')).toBeTruthy()
  expect(subview!.textContent).toContain('覆盖当天')
  expect(subview!.textContent).toContain('补记实际时间')
  expect(api.setOverride).not.toHaveBeenCalled()
  expect(api.addManual).not.toHaveBeenCalled()

  await click('返回执行节奏')
  expect(document.body.querySelector('section[aria-label="自适应执行计划"]')).toBeTruthy()
  expect(document.body.querySelector('section[aria-label="学习时间与临时覆盖"]')).toBeNull()
})

it('ignores stale refresh responses when switching goals mid-flight', async () => {
  let resolveGoal7Avail!: (v: LearningAvailability) => void
  let resolveGoal7Plan!: (v: AdaptivePlan) => void
  api.getAvailability.mockImplementation((goalId: number) => {
    if (goalId === 7) return new Promise<LearningAvailability>(resolve => { resolveGoal7Avail = resolve })
    return Promise.resolve({ ...availability(), goal_id: 8, default_minutes: 90 })
  })
  api.getPlan.mockImplementation((goalId: number) => {
    if (goalId === 7) return new Promise<AdaptivePlan>(resolve => { resolveGoal7Plan = resolve })
    const p8 = plan(45)
    p8.goal = { id: 8, title: '目标 B', deadline: null }
    p8.next_action = { ...p8.next_action!, title: '目标 B 的任务' }
    p8.today.budget_minutes = 90
    return Promise.resolve(p8)
  })

  await render(roadmap(true))
  const goal8Roadmap: LearningRoadmap = {
    ...roadmap(true),
    goal: { id: 8, title: '目标 B' },
    active_version: { ...roadmap(true).active_version!, id: 4 },
  }
  await render(goal8Roadmap)
  expect(host.textContent).toContain('目标 B 的任务')

  // Stale goal 7 resolves late: must not overwrite goal 8
  await act(async () => {
    resolveGoal7Avail(availability())
    const p7 = plan(15)
    p7.next_action = { ...p7.next_action!, title: '过期的目标 A 任务' }
    resolveGoal7Plan(p7)
    await Promise.resolve()
    await Promise.resolve()
  })
  expect(host.textContent).toContain('目标 B 的任务')
  expect(host.textContent).not.toContain('过期的目标 A 任务')
})

it('explains the missed-day task carryover before users confirm date changes', async () => {
  const draft = plan()
  draft.from = '2026-11-16'
  draft.changes.move_tasks = [
    { task_id: 41, from_date: '2026-11-15', to_date: '2026-11-16' },
    { task_id: 42, from_date: '2026-11-15', to_date: '2026-11-16' },
    { task_id: 43, from_date: '2026-11-16', to_date: '2026-11-17' },
  ]
  api.getPlan.mockResolvedValue(draft)
  await render()
  expect(document.body.textContent).toContain('2 项此前未完成的路线任务')
  expect(document.body.textContent).toContain('确认计划后才更新任务日期')
  expect(api.confirmPlan).not.toHaveBeenCalled()
})

it('does not call adaptive APIs before Stage A route confirmation', async () => {
  await render(roadmap(false))
  expect(document.body.textContent).toContain('先确认 Stage A 正式路线')
  expect(api.getAvailability).not.toHaveBeenCalled()
  expect(api.getPlan).not.toHaveBeenCalled()
})
