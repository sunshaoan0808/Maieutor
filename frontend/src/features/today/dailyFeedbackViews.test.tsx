import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { TooltipProvider } from '../../ui'
import { useLocaleStore } from '../../i18n'
import { DayCompleteDialog } from './DayCompleteDialog'
import { DayProgressCard } from './DayProgressCard'
import { ProgressTags } from './DayProgressDetails'
import type { DayProgress } from '../../services/dailyFeedbackApi'

const api = vi.hoisted(() => ({ getDayProgress: vi.fn(), snoozeReviewReminder: vi.fn() }))
vi.mock('../../services/dailyFeedbackApi', () => ({ ...api, dayProgressKey: ['day-progress'] }))
const progress: DayProgress = {
  day: '2026-10-15', time_zone: 'Asia/Shanghai', focus_minutes: 25, pomodoros: 1,
  reviews: { done: 1, items: 1, remembered: 1 }, evaluations: [], quizzes: [], mastery_changes: [],
  tasks_done: 2, tasks_total: 2, has_activity: true, due_reviews: 2, tomorrow_reviews: 3,
  goal_changes: [{ goal_id: 1, name: 'Vectors', before: 25, after: 50 }], streak: 2,
  tomorrow_task: null, completion_ready: true,
}
let root: Root
let host: HTMLDivElement
let client: QueryClient
const settle = async () => { await new Promise(resolve => setTimeout(resolve, 0)) }
const flushQueries = async () => { for (let i = 0; i < 4; i++) await act(async () => { await settle() }) }
const render = (node: React.ReactNode) => root.render(
  <QueryClientProvider client={client}><MemoryRouter><TooltipProvider>{node}</TooltipProvider></MemoryRouter></QueryClientProvider>,
)
beforeEach(() => {
  vi.clearAllMocks()
  ;(globalThis as unknown as { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true
  useLocaleStore.setState({ locale: 'zh-CN' })
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
})
afterEach(async () => { await act(async () => root.unmount()); client.clear(); host.remove() })

it.each([[null, '最近一次未评分'], [0, '最近一次 0 分']] as const)('keeps an unscored submission distinct from zero (%s)', async (score, expected) => {
  await act(async () => render(<ProgressTags progress={{ ...progress,
    evaluations: [{ id: 1, task_title: 'Vectors', verdict: null, score }],
  }} />))
  expect(host.textContent).toContain(expected)
})

it('completion feedback includes result, real change and the review next action', async () => {
  await act(async () => { render(<DayCompleteDialog progress={progress} onClose={vi.fn()} />); await settle() })
  for (const part of ['result', 'change', 'next']) expect(document.querySelector('[data-feedback="' + part + '"]')).not.toBeNull()
  expect(document.body.textContent).toContain('25% → 50%')
  expect(document.body.textContent).toContain('复习 2 项（约 3 分钟）')
})
it('persists remind-later before closing and leaves the dialog open on failure', async () => {
  const close = vi.fn()
  api.snoozeReviewReminder.mockRejectedValueOnce(new Error('offline')).mockResolvedValueOnce({ scheduled: true })
  await act(async () => { render(<DayCompleteDialog progress={progress} onClose={close} />); await settle() })
  const button = [...document.querySelectorAll('button')].find(button => button.textContent === '先休息，晚点提醒我')!
  await act(async () => { button.click(); await settle() })
  expect(close).not.toHaveBeenCalled()
  await act(async () => { button.click(); await settle() })
  expect(close).toHaveBeenCalledTimes(1)
})
it('shows tomorrow reviews when there are none due', async () => {
  await act(async () => { render(<DayCompleteDialog progress={{ ...progress, due_reviews: 0 }} onClose={vi.fn()} />); await settle() })
  expect(document.body.textContent).toContain('明天要复习 3 项')
  expect(document.body.textContent).toContain('今天就到这里')
})
it('falls back to yesterday only after a successful empty today', async () => {
  api.getDayProgress.mockImplementation((day: string) => Promise.resolve(
    day === 'today' ? { ...progress, has_activity: false } : { ...progress, day: '2026-10-14' },
  ))
  await act(async () => { render(<DayProgressCard nextTitle="Next chapter" />); await settle() })
  await flushQueries()
  expect(host.textContent).toContain('昨天的成果')
  expect(host.textContent).toContain('今天从这里接着：Next chapter')
})
it('failed progress reads show a retry instead of zero learning or yesterday', async () => {
  api.getDayProgress.mockRejectedValue(new Error('offline'))
  await act(async () => { render(<DayProgressCard nextTitle="Next chapter" />); await settle() })
  await flushQueries()
  expect(host.textContent).toContain('学习进展暂时没能更新')
  expect(api.getDayProgress).toHaveBeenCalledTimes(1)
  expect(host.textContent).not.toContain('昨天的成果')
})
