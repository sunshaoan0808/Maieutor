import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { getGoalTask, updateGoalTask } from '../../services/goalApi'
import { type OutcomeRetest, getGoalOutcomeRetests, getTaskPractice, submitOutcomeRetest } from '../../services/outcomeApi'
import { DirectRetest, GoalOutcomePanel, RetestItem } from './GoalOutcomePanel'

vi.mock('../../stores/authStore', () => ({ useAuthStore: () => 7 }))
vi.mock('../../services/goalApi', () => ({ getGoalTask: vi.fn(), updateGoalTask: vi.fn() }))
vi.mock('../../services/materialApi', () => ({ listMaterials: async () => [] }))
vi.mock('../../services/outcomeApi', () => ({
  getGoalOutcomePolicy: async () => ({ goal_id: 42 }), getGoalOutcomeRetests: vi.fn(),
  getTaskPractice: vi.fn(), submitOutcomeRetest: vi.fn(),
}))
const task = { id: 11, goal_id: 42, title: '原题练习', sync_version: 8, status: 'pending' }
const passed: OutcomeRetest = {
  id: 4, goal_id: 42, task_id: 11, evaluation_id: 7, mode: 'past_exam', due_date: '2000-01-01',
  status: 'passed', question_id: 99, question_text: '复测题', response_text: '乙', response_score: 100,
  source_ref: { type: 'goal_question_bank', flow: 'first_party_outcome_v1', revision: 'r2', options: ['甲', '乙'] },
  answer_without_hints: true, evidence_kind: null, evidence_quality: 'answer_key', mastery_status: 'goal_assessment_verified',
  readiness: { ready: true, pending_remediation: 0, effective_due_date: '2000-01-01', reason: 'ready' },
}
let root: Root
let host: HTMLDivElement
let qc: QueryClient
beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  vi.resetAllMocks()
  host = document.createElement('div')
  root = createRoot(host)
  qc = new QueryClient()
  vi.mocked(getGoalTask).mockResolvedValue(task)
  vi.mocked(updateGoalTask).mockResolvedValue({ ...task, status: 'completed' })
})
afterEach(() => { act(() => root.unmount()); qc.clear() })
const button = (label = '完成原任务') => Array.from(host.querySelectorAll('button')).find(b => b.textContent === label)
async function flush() {
  await act(async () => { await new Promise(resolve => setTimeout(resolve, 10)) })
}
async function render(node = <RetestItem value={passed} onChange={vi.fn()} />) {
  await act(async () => root.render(<QueryClientProvider client={qc}><MemoryRouter>{node}</MemoryRouter></QueryClientProvider>))
  await flush()
}

it('offers explicit versioned completion after direct submission and refreshes related caches', async () => {
  const keys = [['today', 'goalTasks', 42], ['goals', 'daily', 'day'], ['learning-roadmap'], ['task-practice', 7, 11]]
  keys.forEach(key => qc.setQueryData(key, 'old'))
  vi.mocked(getTaskPractice).mockResolvedValue({
    task_title: task.title, goal_id: 42, questions: [], next_after_id: null, feedback: null,
    material_id: null, remediation_parent_id: null, latest_attempt: { evaluation_id: 7, output_text: '甲', score: 0,
      passed: false, hint_exposure: 'none', next_actions: [], source_ref: null },
    retest: { ...passed, status: 'scheduled', response_text: null, response_score: null },
  })
  vi.mocked(submitOutcomeRetest).mockResolvedValue(passed)
  await render(<DirectRetest taskId="11" params={new URLSearchParams('evaluation=7&retest_id=4')} />)
  expect(getGoalTask).not.toHaveBeenCalled()
  await act(async () => host.querySelector<HTMLInputElement>('input[value="乙"]')!.click())
  await act(async () => button('提交复测回答')!.click())
  await flush()
  expect(getGoalTask).toHaveBeenCalledWith(11)
  expect(updateGoalTask).not.toHaveBeenCalled()
  await act(async () => button()!.click())
  await flush()
  expect(updateGoalTask).toHaveBeenCalledWith(11, { status: 'completed' }, 8)
  expect(host.textContent).toContain('原任务已完成')
  expect(button()).toBeUndefined()
  keys.forEach(key => expect(qc.getQueryState(key)?.isInvalidated).toBe(true))
})

it.each<Partial<OutcomeRetest>>([{ status: 'failed' }, { status: 'awaiting_review' }, { source_ref: { type: 'imported_question' } }, { task_id: 0 }])('skips ineligible receipts %j', async patch => {
  await render(<RetestItem value={{ ...passed, ...patch }} onChange={vi.fn()} />)
  expect(getGoalTask).not.toHaveBeenCalled()
  expect(button()).toBeUndefined()
})

it('does not fetch every task in history', async () => {
  vi.mocked(getGoalOutcomeRetests).mockResolvedValue([passed, { ...passed, id: 5, task_id: 12 }])
  await render(<GoalOutcomePanel goalId={42} />)
  expect(host.textContent).toContain('复测记录')
  expect(getGoalTask).not.toHaveBeenCalled()
})

it.each([{ goal_id: 43 }, { id: 12 }, { sync_version: null }])('blocks invalid task %j', async patch => {
  vi.mocked(getGoalTask).mockResolvedValue({ ...task, ...patch })
  await render()
  expect(getGoalTask).toHaveBeenCalledWith(11)
  expect(button()).toBeUndefined()
})

it('shows completed status without submitting again', async () => {
  vi.mocked(getGoalTask).mockResolvedValue({ ...task, status: 'completed' })
  await render()
  expect(host.textContent).toContain('原任务已完成')
  expect(button()).toBeUndefined()
  expect(updateGoalTask).not.toHaveBeenCalled()
})

it('preserves a pilot refusal and retries explicitly with a fresh version', async () => {
  vi.mocked(getGoalTask).mockResolvedValueOnce({ ...task, pilot_gate: true }).mockResolvedValue({ ...task, sync_version: 9 })
  vi.mocked(updateGoalTask).mockRejectedValueOnce(new Error('仍需提交实践证据'))
  await render()
  expect(button()).toBeTruthy()
  await act(async () => button()!.click())
  await flush()
  expect(host.textContent).toContain('仍需提交实践证据')
  expect(host.textContent).not.toContain('原任务已完成')
  expect(updateGoalTask).toHaveBeenCalledTimes(1)
  await act(async () => button()!.click())
  await flush()
  expect(updateGoalTask).toHaveBeenLastCalledWith(11, { status: 'completed' }, 9)
})
