import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { OutcomeRemediationActions } from './OutcomeRemediationActions'
import { createBoundedRemediation, getGoalOutcomePolicy } from '../../services/outcomeApi'

vi.mock('../../services/outcomeApi', () => ({
  createBoundedRemediation: vi.fn(),
  getGoalOutcomePolicy: vi.fn(),
}))

let root: Root
let host: HTMLDivElement
beforeEach(() => {
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
  vi.mocked(getGoalOutcomePolicy).mockResolvedValue({
    goal_id: 3, mode: 'source_based', source_material_id: null,
    daily_remediation_limit: 2, auto_schedule: false,
    retest_delay_days: 2, configured: true,
  })
  vi.mocked(createBoundedRemediation).mockResolvedValue({
    created: [{ id: 8, title: '补学：一', planned_date: '2026-11-19' }],
    existing: [], reason: 'scheduled', retest: null,
  })
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
  vi.clearAllMocks()
})

it('selects at most two real gap actions, schedules only after click', async () => {
  await act(async () => root.render(<OutcomeRemediationActions goalId={3} evaluationId={9}
    suggestions={['补学一', '补学二', '补学三']} />))
  expect(createBoundedRemediation).not.toHaveBeenCalled()
  expect(host.textContent).toContain('2 项补学任务')
  expect(host.textContent).toContain('安排一次复测')
  const checkboxes = host.querySelectorAll<HTMLInputElement>('input[type="checkbox"]')
  expect(checkboxes).toHaveLength(3)
  expect(checkboxes[0].checked).toBe(true)
  expect(checkboxes[1].checked).toBe(true)
  await act(async () => checkboxes[2].click())
  expect(host.querySelectorAll<HTMLInputElement>('input[type="checkbox"]:checked')).toHaveLength(2)
  await act(async () => checkboxes[0].click())
  await act(async () => checkboxes[2].click())
  const action = Array.from(host.querySelectorAll('button')).find(button => button.textContent?.includes('将选中项加入补学日程'))!
  await act(async () => action.click())
  expect(createBoundedRemediation).toHaveBeenCalledOnce()
  expect(createBoundedRemediation).toHaveBeenCalledWith(9, ['补学二', '补学三'])
  expect(host.textContent).toContain('2026-11-19')
})

it('shows an optional plan without requiring setup on unconfigured goals',async()=>{
  vi.mocked(getGoalOutcomePolicy).mockResolvedValue({...await getGoalOutcomePolicy(3),configured:false})
  await act(async()=>root.render(<OutcomeRemediationActions goalId={3} evaluationId={10} suggestions={['补学一']} />))
  expect(host.textContent).toContain('1 项补学任务')
  expect(host.textContent).not.toContain('请先')
  expect(createBoundedRemediation).not.toHaveBeenCalled()
})
