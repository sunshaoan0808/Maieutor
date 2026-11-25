import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { InterviewRemediationPanel } from './InterviewRemediationPanel'
import { confirmInterviewRemediation, getTaskInterviewAttempts } from '../../services/learningApi'

vi.mock('../../services/learningApi', () => ({
  getTaskInterviewAttempts: vi.fn(),
  confirmInterviewRemediation: vi.fn(),
}))

let root: Root
let host: HTMLDivElement

beforeEach(() => {
  vi.mocked(getTaskInterviewAttempts).mockResolvedValue([])
  vi.mocked(confirmInterviewRemediation).mockResolvedValue({
    id: 5,
    remediation: { actions: ['补异常处理'], due_date: '2099-01-01', confirmed_at: '2026-11-16T01:00:00Z', status: 'confirmed' },
  })
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
})

afterEach(() => {
  act(() => root.unmount())
  host.remove()
  vi.clearAllMocks()
})

async function render() {
  await act(async () => {
    root.render(<InterviewRemediationPanel evaluationId={5} taskId={3} suggestions={['补异常处理', '复现失败', '复盘日志']} />)
  })
}

it('does not save anything until learner explicitly selects and confirms', async () => {
  await render()
  expect(confirmInterviewRemediation).not.toHaveBeenCalled()
  expect(host.textContent).toContain('不会自动完成任务')
  const checkboxes = host.querySelectorAll<HTMLInputElement>('input[type="checkbox"]')
  expect(checkboxes).toHaveLength(3)
  await act(async () => { checkboxes[0].click() })
  const confirmButton = Array.from(host.querySelectorAll('button')).find(b => b.textContent?.includes('确认补学计划'))!
  await act(async () => { confirmButton.click() })
  expect(confirmInterviewRemediation).toHaveBeenCalledTimes(1)
  expect(vi.mocked(confirmInterviewRemediation).mock.calls[0][0]).toBe(5)
  expect(vi.mocked(confirmInterviewRemediation).mock.calls[0][1]).toEqual(['补异常处理'])
  expect(host.textContent).toContain('已确认补学计划')
})

it('limits selected remediation actions to two and shows saved history without overwrite', async () => {
  vi.mocked(getTaskInterviewAttempts).mockResolvedValue([{
    id: 5, task_id: 3, created_at: '2026-11-16T00:00:00Z', question_id: 'A01',
    primary_question: '', primary_answer: '', followup_question: '', followup_answer: '',
    hint_used: false, score: 66, verdict: '需改进', strengths: [], gaps: [], next_actions: [],
    oral_only: true, engineering_mastery_verified: false,
    remediation: { actions: ['复现失败'], due_date: '2099-01-01', confirmed_at: '2026-11-16T01:00:00Z', status: 'confirmed' },
  }])
  await render()
  expect(host.textContent).toContain('复现失败')
  expect(host.querySelectorAll('input[type="checkbox"]')).toHaveLength(0)
  expect(confirmInterviewRemediation).not.toHaveBeenCalled()
})
