import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { GoalOutcomePanel } from './GoalOutcomePanel'
import { listMaterials } from '../../services/materialApi'
import {
  getGoalOutcomePolicy, getGoalOutcomeRetests, saveGoalOutcomePolicy,
  importTaskQuestions, submitOutcomeRetest, type GoalOutcomePolicy, type OutcomeRetest,
} from '../../services/outcomeApi'

vi.mock('../../services/materialApi', () => ({ listMaterials: vi.fn() }))

vi.mock('../../services/outcomeApi', () => ({
  getGoalOutcomePolicy: vi.fn(), getGoalOutcomeRetests: vi.fn(),
  importTaskQuestions: vi.fn(), saveGoalOutcomePolicy: vi.fn(), submitOutcomeRetest: vi.fn(), attachOutcomeRetestReview: vi.fn(),
}))

const base: GoalOutcomePolicy = {
  goal_id: 42, mode: 'goal_based', source_material_id: null,
  daily_remediation_limit: 2, auto_schedule: false, retest_delay_days: 2,
  configured: false,
}

let root: Root
let host: HTMLDivElement
beforeEach(() => {
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
  vi.mocked(getGoalOutcomePolicy).mockResolvedValue(base)
  vi.mocked(getGoalOutcomeRetests).mockResolvedValue([])
  vi.mocked(listMaterials).mockResolvedValue([{ id: 55, title: '数学真题 2026', created_at: '', updated_at: '' }])
  vi.mocked(saveGoalOutcomePolicy).mockImplementation(async (_id, input) => ({ ...base, ...input, configured: true }))
  vi.mocked(submitOutcomeRetest).mockResolvedValue({} as OutcomeRetest)
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
  vi.clearAllMocks()
})
async function render() {
  await act(async () => root.render(<GoalOutcomePanel goalId={42} />))
}

it('defaults to general goal assessment, never forces interview on all users', async () => {
  await render()
  expect(getGoalOutcomePolicy).toHaveBeenCalledWith(42)
  expect(host.textContent).toContain('按目标自行验收')
  expect(host.querySelector('select')).toBeNull()
  const toggle = host.querySelector<HTMLButtonElement>('button[aria-expanded="false"]')!
  await act(async () => toggle.click())
  const mode = host.querySelector<HTMLSelectElement>('select')!
  expect(mode.value).toBe('goal_based')
  const modeOptions = Array.from(mode.options).map(opt => opt.value)
  expect(modeOptions).toContain('interview')
  expect(modeOptions).toContain('past_exam')
  expect(modeOptions).toContain('practice')
  expect(host.textContent).toContain('面试题不是全平台默认标准')
})

it('stores per-goal mode and one remediation item a day only with user action', async () => {
  await render()
  await act(async () => host.querySelector<HTMLButtonElement>('button[aria-expanded="false"]')!.click())
  const selects = host.querySelectorAll('select')
  await act(async () => {
    selects[0].value = 'past_exam'
    selects[0].dispatchEvent(new Event('change', { bubbles: true }))
  })
  await act(async () => {
    selects[2].value = '1'
    selects[2].dispatchEvent(new Event('change', { bubbles: true }))
  })
  const auto = host.querySelector<HTMLInputElement>('input[type="checkbox"]')!
  await act(async () => auto.click())
  expect(saveGoalOutcomePolicy).not.toHaveBeenCalled()
  const save = Array.from(host.querySelectorAll('button')).find(node => node.textContent?.includes('保存本目标验收设置'))!
  await act(async () => save.click())
  expect(saveGoalOutcomePolicy).toHaveBeenCalledWith(42, expect.objectContaining({
    mode: 'past_exam', daily_remediation_limit: 1, auto_schedule: true,
  }))
})

it('recovers an exhausted mapped retest from the server suggestion after CSV import', async () => {
  const missing: OutcomeRetest = {
    id: 4, goal_id: 42, task_id: 11, evaluation_id: 7, mode: 'past_exam',
    status: 'needs_question', due_date: '2000-01-01', question_id: null, question_text: null,
    source_ref: { flow: 'first_party_outcome_v1' }, mastery_status: 'source_required',
    missing_concepts: ['异常类型'],
    response_score: null, answer_without_hints: null, evidence_kind: null, evidence_quality: null,
  }
  vi.mocked(getGoalOutcomeRetests).mockResolvedValueOnce([missing]).mockResolvedValue([{
    ...missing, suggested_question: { question_id: 99, revision: 'v2', question_text: '同知识点的新题',
      question_type: 'fill_blank', options: null, has_answer_key: true },
  }])
  vi.mocked(importTaskQuestions).mockResolvedValue({ added: 2, duplicates: 0, first_question_id: 98 })
  await render()
  expect(host.textContent).toContain('复测缺题')
  expect(host.textContent).toContain('知识点为「异常类型」的可用变式')
  const input = host.querySelector<HTMLInputElement>('input[type=file]')!
  expect(input.closest('details')?.open).toBe(true)
  const csv = '题目,参考答案,知识点\n新题,答案,概念'
  Object.defineProperty(input, 'files', { value: [{ arrayBuffer: async () => new TextEncoder().encode(csv).buffer }] })
  await act(async () => { input.dispatchEvent(new Event('change', { bubbles: true })) })
  await act(async () => [...host.querySelectorAll('button')].find(b => b.textContent === '导入本目标题库')!.click())
  expect(importTaskQuestions).toHaveBeenCalledWith(11, csv)
  expect(getGoalOutcomeRetests).toHaveBeenCalledTimes(2)
  expect(host.textContent).toContain('同知识点的新题')
  expect(host.textContent).not.toContain('复测缺题')
  expect(host.querySelector('input[type=file]')).toBeNull()
})

it('uses a real due question and does not silently answer a past paper', async () => {
  const question: OutcomeRetest = {
    id: 4, goal_id: 42, task_id: 11, evaluation_id: 7,
    mode: 'past_exam', due_date: '2000-01-01', status: 'scheduled',
    question_id: 99, question_text: '2026 年的统计学真题是哪一个选项？',
    source_ref: { type: 'imported_question', question_id: 99 },
    response_score: null, answer_without_hints: null,
    evidence_kind: null, evidence_quality: null, mastery_status: 'retest_pending',
  }
  vi.mocked(getGoalOutcomeRetests).mockResolvedValue([question])
  await render()
  const record = host.querySelector('details')
  expect(record?.textContent).toContain(question.question_text)
  expect(record?.open).toBe(true)
  expect(host.textContent).toContain(question.question_text)
  const answer = Array.from(host.querySelectorAll('textarea')).find(node => node.placeholder.includes('先独立完成'))!
  await act(async () => {
    const nativeSetter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')?.set
    nativeSetter?.call(answer, 'B')
    answer.dispatchEvent(new Event('input', { bubbles: true }))
  })
  expect(host.textContent).not.toContain('本次没有使用提示')
  const submit = Array.from(host.querySelectorAll('button')).find(node => node.textContent?.includes('提交复测回答'))!
  await act(async () => submit.click())
  expect(submitOutcomeRetest).toHaveBeenCalledWith(4, 'B', undefined, undefined)
})

it('does not reopen a skipped record in management even when its due date has passed', async () => {
  vi.mocked(getGoalOutcomeRetests).mockResolvedValue([{
    id: 5, goal_id: 42, status: 'skipped', due_date: '2000-01-01', question_text: '已跳过的题目',
    readiness: { ready: true },
  } as unknown as OutcomeRetest])
  await render()
  expect(host.querySelector('details')?.open).toBe(false)
  expect(host.textContent).not.toContain('已跳过的题目')
  expect(host.querySelector('textarea')).toBeNull()
})

it.each([
  [null, 'retest_unscored', '未评分'],
  [0, 'ai_below_threshold', 'AI 评估未通过'],
  [79, 'ai_below_threshold', 'AI 评估未通过'],
  [80, 'provisional_needs_independent_evidence', '初步通过'],
] as const)('renders a pending AI evaluation of %s honestly', async (score, mastery_status, label) => {
  vi.mocked(getGoalOutcomeRetests).mockResolvedValue([{
    id: 5, goal_id: 42, task_id: 2, evaluation_id: 1, mode: 'practice', status: 'awaiting_review',
    due_date: '2000-01-01', question_id: null, question_text: '实践题', source_ref: null,
    response_score: score, answer_without_hints: null, evidence_kind: null, evidence_quality: 'ai_assessed', mastery_status,
  }])
  await render()
  expect(host.textContent).toContain(label)
  expect(host.textContent).not.toContain('独立复测通过')
  if (score !== 80) expect(host.textContent).not.toContain('初步通过')
  if (score != null) expect(host.textContent).toContain(`AI 建议分：${score}/100`)
  else expect(host.textContent).not.toContain('0/100')
  expect(host.textContent?.includes('关联 AI 评估')).toBe(score == null)
})
