import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { RoadmapSetupPanel } from './RoadmapSetupPanel'
import type {
  LearningRoadmap,
  RoadmapDiagnostic,
  RoadmapDiagnosticAnswer,
  RoadmapDiagnosticQuestion,
  RoadmapDraft,
  RoadmapNode,
} from '../../services/learningRoadmapApi'

const api = vi.hoisted(() => ({
  start: vi.fn(),
  next: vi.fn(),
  submit: vi.fn(),
  complete: vi.fn(),
  draft: vi.fn(),
  confirm: vi.fn(),
  dismiss: vi.fn(),
}))

vi.mock('../../services/learningRoadmapApi', async importOriginal => {
  const actual = await importOriginal<typeof import('../../services/learningRoadmapApi')>()
  return {
    ...actual,
    startRoadmapDiagnostic: api.start,
    nextRoadmapDiagnosticQuestion: api.next,
    submitRoadmapDiagnosticAnswer: api.submit,
    completeRoadmapDiagnostic: api.complete,
    createRoadmapDraft: api.draft,
    confirmRoadmapDraft: api.confirm,
    dismissRoadmapDraft: api.dismiss,
  }
})

const node: RoadmapNode = {
  key: 'tool-calling',
  title: 'Tool Calling / Schema 校验',
  status: 'needs_diagnosis',
  status_label: '待诊断',
  required: true,
  why: '需要理解工具调用边界',
  status_reason: '缺少证据',
  assessment_criteria: '独立解释工具调用并写一个最小测试',
  action: { label: '去做诊断', path: '/' },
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

function roadmap(confirmed = false): LearningRoadmap {
  return {
    read_only: true,
    template_version: '2026-11-14-v1',
    generated_at: '2026-11-14T00:00:00Z',
    direction: {
      key: 'ai_application',
      title: 'AI 应用开发 / Agent / RAG',
      kind: 'curated_pilot',
      is_preview: !confirmed,
      reason: confirmed ? '已确认路线' : '只读候选',
    },
    goal: { id: 7, title: 'AI Agent 应用开发' },
    goal_options: [{ id: 7, title: 'AI Agent 应用开发', direction_key: 'ai_application' }],
    stages: [{
      key: 'agent',
      title: 'Agent Runtime',
      objective: '掌握工具调用',
      exit_criteria: '通过独立实操',
      status: 'needs_diagnosis',
      nodes: [node],
    }],
    summary: {
      required_total: 1,
      mastered: 0,
      with_direct_evidence: 0,
      current_stage_key: 'agent',
      next_node_key: 'tool-calling',
      mastered_definition: '跨天独立证据',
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

const run: RoadmapDiagnostic = {
  id: 11,
  goal_id: 7,
  goal_title: 'AI Agent 应用开发',
  conversation_id: null,
  status: 'active',
  direction_key: 'ai_application',
  coverage: {},
  progress: { answered: 0, asked: 0, total: 17 },
  revision: 1,
  prompt_version: 'roadmap-diagnostic-v1',
  started_at: '2026-11-14T00:00:00Z',
  finished_at: null,
}

const question: RoadmapDiagnosticQuestion = {
  done: false,
  node_key: 'diagnostic-architecture',
  stage_key: 'diagnostic',
  stage_title: '全领域能力摸底',
  node_title: '项目架构与 AI Coding 复盘',
  question: '请独立说明一条真实项目数据流。',
  rubric: '说明输入、状态、失败路径和测试',
  dimension: 'design',
  generated_by: 'validated_template',
}

const answered: RoadmapDiagnosticAnswer = {
  created: true,
  node_key: 'diagnostic-architecture',
  evaluation: {
    verdict: 'incorrect',
    score: 0,
    feedback: '已记录为当前不知道；这只是摸底结果。',
    reliability: 0.95,
    graded_by: 'explicit_unknown',
  },
  evidence_recorded: false,
  progress: { answered: 1, asked: 1, total: 17 },
}

function makeDraft(directionChanged = false): RoadmapDraft {
  return {
    id: 21,
    goal_id: 7,
    diagnostic_run_id: 11,
    base_version_id: directionChanged ? 3 : null,
    version: directionChanged ? 2 : 1,
    status: 'draft',
    direction_key: directionChanged ? 'english' : 'ai_application',
    target_level: null,
    template_version: '2026-11-14-v1',
    generation_reason: 'diagnostic',
    preview_hash: 'a'.repeat(64),
    content_hash: 'b'.repeat(64),
    ai_summary: '先补当前证据不足的节点，再进行独立验收。',
    auto_shift_unlocked: false,
    revision: 1,
    created_at: '2026-11-14T00:00:00Z',
    confirmed_at: null,
    route: {
      direction: {
        key: directionChanged ? 'english' : 'ai_application',
        title: directionChanged ? '英语学习与表达' : 'AI 应用开发 / Agent / RAG',
        kind: 'curated_pilot',
        is_preview: true,
        reason: '候选路线',
      },
      stages: [{
        key: 'stage-1',
        title: directionChanged ? '英语基础摸底' : '全领域能力摸底',
        objective: '摸底',
        exit_criteria: '至少一条独立回答',
        status: 'learning',
        nodes: [node],
      }],
      summary: roadmap().summary,
      limitations: [],
    },
    diff: {
      direction_changed: directionChanged,
      from_direction: directionChanged ? 'ai_application' : null,
      to_direction: directionChanged ? 'english' : 'ai_application',
      added_node_keys: ['tool-calling'],
      removed_node_keys: [],
      order_changed: false,
    },
  }
}

let host: HTMLDivElement
let root: Root

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  vi.clearAllMocks()
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
})

afterEach(() => {
  act(() => root.unmount())
  host.remove()
  document.querySelectorAll('[data-radix-portal]').forEach(node => node.remove())
})

async function render(value = roadmap(), onConfirmed = vi.fn()) {
  await act(async () => {
    root.render(
      <MemoryRouter>
        <RoadmapSetupPanel roadmap={value} onConfirmed={onConfirmed} />
      </MemoryRouter>,
    )
  })
  return onConfirmed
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
  })
}

async function setTextarea(value: string) {
  const input = document.body.querySelector('textarea') as HTMLTextAreaElement
  expect(input).toBeTruthy()
  await act(async () => {
    const setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')?.set
    setter?.call(input, value)
    input.dispatchEvent(new Event('input', { bubbles: true }))
    input.dispatchEvent(new Event('change', { bubbles: true }))
  })
}

async function setDirection(value: string) {
  const select = document.body.querySelector('select[aria-label="这次要摸底的学习方向"]') as HTMLSelectElement
  expect(select).toBeTruthy()
  await act(async () => {
    const setter = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, 'value')?.set
    setter?.call(select, value)
    select.dispatchEvent(new Event('change', { bubbles: true }))
  })
}

it('runs a diagnostic, previews a conservative route and confirms only after explicit user action', async () => {
  api.start.mockResolvedValue(run)
  api.next.mockResolvedValue(question)
  api.submit.mockResolvedValue(answered)
  api.complete.mockResolvedValue({
    ...run,
    status: 'completed',
    progress: answered.progress,
    finished_at: '2026-11-14T00:10:00Z',
  })
  api.draft.mockResolvedValue(makeDraft(false))
  api.confirm.mockResolvedValue({ ...makeDraft(false), status: 'active' })
  const onConfirmed = vi.fn().mockResolvedValue(undefined)
  await render(roadmap(false), onConfirmed)

  await click('AI 摸底并确认路线')
  expect(document.body.textContent).toContain('默认保持当前方向')
  expect(api.start).not.toHaveBeenCalled()

  await click('开始摸底')
  expect(api.start).toHaveBeenCalledWith(7, 'ai_application')
  expect(document.body.textContent).toContain('请独立说明一条真实项目数据流')

  await setTextarea('不知道')
  await click('提交回答')
  expect(document.body.textContent).toContain('这只是摸底结果')
  expect(document.body.textContent).toContain('不能单次认证')

  await click('结束摸底并生成草案')
  expect(api.complete).toHaveBeenCalledWith(11)
  expect(api.draft).toHaveBeenCalledWith(expect.objectContaining({
    goal_id: 7,
    diagnostic_run_id: 11,
    direction_key: 'ai_application',
  }))
  expect(document.body.textContent).toContain('AI 路线说明')
  expect(document.body.textContent).toContain('查看节点与练习')
  expect(button('在画布中编辑').disabled).toBe(false)
  expect(document.body.textContent).toContain('学习方向不变')

  await click('确认并保存正式路线')
  expect(api.confirm).toHaveBeenCalledWith(21, expect.objectContaining({
    expected_revision: 1,
    preview_hash: 'a'.repeat(64),
    direction_change_acknowledged: false,
    auto_shift_unlocked: false,
  }))
  expect(onConfirmed).toHaveBeenCalledTimes(1)
})

it('requires a second acknowledgement when the user deliberately selects a new direction', async () => {
  api.start.mockResolvedValue({ ...run, direction_key: 'english' })
  api.next.mockResolvedValue(question)
  api.submit.mockResolvedValue(answered)
  api.complete.mockResolvedValue({
    ...run,
    direction_key: 'english',
    status: 'completed',
    progress: answered.progress,
    finished_at: '2026-11-14T00:10:00Z',
  })
  api.draft.mockResolvedValue(makeDraft(true))
  api.confirm.mockResolvedValue({ ...makeDraft(true), status: 'active' })
  await render(roadmap(true))

  await click('重新摸底 / 调整路线')
  await setDirection('english')
  expect(document.body.textContent).toContain('系统不会自动切换')
  await click('开始摸底')
  expect(api.start).toHaveBeenCalledWith(7, 'english')

  await setTextarea('不知道')
  await click('提交回答')
  await click('结束摸底并生成草案')
  expect(document.body.textContent).toContain('学习方向发生变化')

  const confirmButton = button('确认并保存正式路线')
  expect(confirmButton.disabled).toBe(true)

  const checks = [...document.body.querySelectorAll('[role="checkbox"]')] as HTMLElement[]
  expect(checks.length).toBeGreaterThanOrEqual(2)
  await act(async () => {
    checks[0].click()
    await Promise.resolve()
  })
  expect(button('确认并保存正式路线').disabled).toBe(false)
  await click('确认并保存正式路线')
  expect(api.confirm).toHaveBeenCalledWith(21, expect.objectContaining({
    direction_change_acknowledged: true,
  }))
})

it('shows confirmed route state without pretending that Stage B scheduling is already active', async () => {
  await render(roadmap(true))
  expect(button('重新摸底 / 调整路线')).toBeTruthy()
  await click('重新摸底 / 调整路线')
  expect(document.body.textContent).toContain('这次要摸底的学习方向')
  expect(document.body.textContent).not.toContain('已自动调整每日任务')
})
