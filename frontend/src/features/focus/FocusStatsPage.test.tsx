
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { MemoryRouter } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { useAuthStore } from '../../stores/authStore'
import { usePomodoroStore } from '../../stores/pomodoroStore'
import type { UserInfo } from '../../services/authApi'

const getFocusStudyEvidence = vi.hoisted(() => vi.fn())
const getFocusHistoryEvidence = vi.hoisted(() => vi.fn())
vi.mock('../../services/pomodoroApi', async (importOriginal) => ({
  ...await importOriginal<object>(),
  getFocusStudyEvidence,
  getFocusHistoryEvidence,
}))

import { FocusStatsPage } from './FocusStatsPage'

const sample = {
  time_zone: 'Asia/Shanghai',
  time_zone_source: 'coach_preference',
  window: { first_local_date: '2026-10-16', last_local_date: '2026-11-15', days: 31 },
  coverage: { truncated: false, excluded_record_count: 0 },
  records: [
    { included: true, local_date: '2026-11-15', task_name: 'Agent', task_id: null, outcome: 'completed', actual_minutes: 45, quality_flags: [] },
    { included: true, local_date: '2026-11-15', task_name: 'RAG', task_id: null, outcome: 'completed', actual_minutes: 15, quality_flags: [] },
    { included: true, local_date: '2026-11-13', task_name: 'RAG', task_id: null, outcome: 'completed', actual_minutes: 30, quality_flags: [] },
    { included: true, local_date: '2026-11-02', task_name: 'Agent', task_id: null, outcome: 'completed', actual_minutes: 50, quality_flags: [] },
  ],
}
let root: Root
let host: HTMLDivElement
let client: QueryClient
async function flush() { await act(async () => { await new Promise(resolve => setTimeout(resolve, 40)) }) }
beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} })
  getFocusStudyEvidence.mockReset().mockResolvedValue(sample)
  getFocusHistoryEvidence.mockReset().mockResolvedValue({
    ...sample,
    window: { first_local_date: '2025-07-01', last_local_date: '2026-11-15', days: 503 },
    records: [...sample.records, {
      included: true, local_date: '2025-07-01', local_hour: 21,
      task_name: '历史学习', task_id: null, outcome: 'completed', actual_minutes: 65, quality_flags: [],
    }],
  })
  useAuthStore.setState({ user: { id: 909 } as UserInfo })
  usePomodoroStore.setState({ records: [] })
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
})
afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
  client.clear()
  vi.unstubAllGlobals()
  useAuthStore.setState({ user: null })
})

it('shows today total and all task shares, then toggles week and month', async () => {
  await act(async () => {
    root.render(<QueryClientProvider client={client}><MemoryRouter><FocusStatsPage /></MemoryRouter></QueryClientProvider>)
  })
  await flush()
  expect(getFocusStudyEvidence).toHaveBeenCalledWith(31)
  expect(host.textContent).toContain('学习时长统计')
  expect(host.textContent).toContain('1 小时')
  expect(host.textContent).toContain('Agent')
  expect(host.textContent).toContain('75.0%')
  expect(host.textContent).toContain('25.0%')
  const radios = [...host.querySelectorAll<HTMLElement>('[role="radio"]')]
  const week = radios.find(el => el.textContent?.includes('本周'))
  const month = radios.find(el => el.textContent?.includes('本月'))
  expect(week).toBeTruthy()
  expect(month).toBeTruthy()
  await act(async () => { week!.click() })
  expect(host.textContent).toContain('1 小时 30 分钟')
  const historicalDay = host.querySelector<HTMLButtonElement>('button[aria-label^="2026-11-13:"]')
  expect(historicalDay).toBeTruthy()
  await act(async () => { historicalDay!.click() })
  expect(host.textContent).toContain('2026-11-13')
  expect(host.textContent).toContain('30 分钟')
  await act(async () => { month!.click() })
  expect(host.textContent).toContain('2 小时 20 分钟')
})

it('restores all-time totals, history navigation and hour distribution', async () => {
  await act(async () => {
    root.render(<QueryClientProvider client={client}><MemoryRouter><FocusStatsPage /></MemoryRouter></QueryClientProvider>)
  })
  await flush()
  const radios = [...host.querySelectorAll<HTMLElement>('[role="radio"]')]
  const all = radios.find(el => el.textContent?.includes('全部'))
  expect(all).toBeTruthy()
  await act(async () => { all!.click() })
  await flush()
  expect(getFocusHistoryEvidence).toHaveBeenCalledWith()
  expect(host.textContent).toContain('全部历史实际专注时长')
  expect(host.textContent).toContain('学习日均时长')
  expect(host.textContent).toContain('历史学习')
  expect(host.textContent).toContain('学习时段分布')
  expect(host.textContent).toContain('最近31天趋势')
  const week = radios.find(el => el.textContent?.includes('本周'))
  await act(async () => { week!.click() })
  await act(async () => { host.querySelector<HTMLButtonElement>('button[aria-label="上一周期"]')!.click() })
  await flush()
  expect(getFocusHistoryEvidence).toHaveBeenCalledWith('2026-11-02', '2026-11-08')
})

it('reports API errors instead of misleading zero totals', async () => {
  getFocusStudyEvidence.mockRejectedValueOnce(new Error('upstream unavailable'))
  await act(async () => {
    root.render(<QueryClientProvider client={client}><MemoryRouter><FocusStatsPage /></MemoryRouter></QueryClientProvider>)
  })
  await flush()
  expect(host.textContent).toContain('统计加载失败')
  expect(host.textContent).not.toContain('任务时长占比')
})

it('renders donut chart, omits redundant metric cards, and filters by todo set', async () => {
  localStorage.setItem('mnemox_pomodoro_task_sets:user:909', JSON.stringify([
    { id: 'default', name: '独立待办', color: '#448866', createdAt: '' },
    { id: 'set-agent', name: '学习 Agent', color: '#226688', createdAt: '' },
  ]))
  localStorage.setItem('mnemox_pomodoro_focus_tasks:user:909', JSON.stringify([
    { id: 't-agent', title: 'Agent', minutes: 25, setId: 'set-agent', color: '#226688', completed: false, createdAt: '', updatedAt: '' },
  ]))
  try {
    await act(async () => {
      root.render(<QueryClientProvider client={client}><MemoryRouter><FocusStatsPage /></MemoryRouter></QueryClientProvider>)
    })
    await flush()

    expect(host.textContent).toContain('今天实际专注时长')
    expect(host.textContent).toContain('专注次数')
    expect(host.textContent).toContain('学习日均时长')
    expect(host.textContent).not.toContain('有记录的天数')
    expect(host.querySelector('svg[role="img"]')).toBeTruthy()

    const radios = [...host.querySelectorAll<HTMLElement>('[role="radio"]')]
    const week = radios.find(el => el.textContent?.includes('本周'))
    await act(async () => { week!.click() })
    expect(host.textContent).toContain('1 小时 30 分钟')

    const agentChip = [...host.querySelectorAll<HTMLButtonElement>('button')].find(b => b.textContent?.includes('学习 Agent'))
    expect(agentChip).toBeTruthy()
    await act(async () => { agentChip!.click() })
    expect(host.textContent).toContain('45 分钟')
    expect(host.textContent).not.toContain('RAG')

    const allSetsChip = [...host.querySelectorAll<HTMLButtonElement>('button')].find(b => b.textContent?.includes('全部待办集'))
    expect(allSetsChip).toBeTruthy()
    await act(async () => { allSetsChip!.click() })
    expect(host.textContent).toContain('1 小时 30 分钟')
    expect(host.textContent).toContain('按待办集')
  } finally {
    localStorage.removeItem('mnemox_pomodoro_task_sets:user:909')
    localStorage.removeItem('mnemox_pomodoro_focus_tasks:user:909')
  }
})
