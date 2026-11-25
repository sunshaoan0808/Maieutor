import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { DayCompletionFeedback } from './DayCompletionFeedback'
import { useCompanion } from '../companion/companionStore'

const api = vi.hoisted(() => ({ getDayProgress: vi.fn(), claimDayCompletion: vi.fn() }))
const auth = vi.hoisted(() => ({ user: { id: 1 } as { id: number } | null }))
const session = vi.hoisted(() => ({ assertActive: vi.fn() }))
vi.mock('../../services/dailyFeedbackApi', () => ({
  ...api, dayProgressKey: ['day-progress'], TASK_COMPLETED_EVENT: 'learning:task-completed',
}))
vi.mock('../../stores/authStore', () => ({ useAuthStore: (select: (state: typeof auth) => unknown) => select(auth) }))
vi.mock('../../services/sessionScope', () => ({ captureApiSession: () => session }))
vi.mock('../notifications/ReviewReminderDelivery', () => ({ ReviewReminderDelivery: () => null }))
vi.mock('./DayCompleteDialog', () => ({
  DayCompleteDialog: ({ progress }: { progress: unknown }) => progress ? <div data-testid="completion">Completed</div> : null,
}))

let root: Root
let host: HTMLDivElement
let client: QueryClient
const done = { day: '2026-10-15', tasks_total: 2, tasks_done: 2, completion_ready: true, due_reviews: 3 }
const speech = () => useCompanion.getState().speech
const summary = () => host.querySelector('[data-testid="completion"]')
const render = () => root.render(<QueryClientProvider client={client}><DayCompletionFeedback /></QueryClientProvider>)
const completed = () => window.dispatchEvent(new Event('learning:task-completed'))
const tick = async () => { await new Promise(resolve => setTimeout(resolve, 0)) }

beforeEach(async () => {
  vi.clearAllMocks()
  auth.user = { id: 1 }
  useCompanion.setState({ userId: 1, enabled: true, open: false, speech: null, queue: [], said: [] })
  session.assertActive.mockImplementation(() => {})
  api.getDayProgress.mockResolvedValue(done)
  api.claimDayCompletion.mockResolvedValue({ claimed: true, day: done.day, progress: done })
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  await act(async () => { render(); await tick() })
})
afterEach(async () => { await act(async () => root.unmount()); client.clear(); host.remove() })

it('never gets or claims completion merely on mount or refresh', () => {
  expect(api.getDayProgress).not.toHaveBeenCalled()
  expect(api.claimDayCompletion).not.toHaveBeenCalled()
})
it('prompts only the winning device and opens the summary on request', async () => {
  await act(async () => { completed(); await tick() })
  expect(api.claimDayCompletion).toHaveBeenCalledWith('2026-10-15')
  const message = speech()
  expect(message).toMatchObject({ kind: 'day_completion', actionLabel: '查看今日小结' })
  expect(summary()).toBeNull()
  if (message?.kind !== 'day_completion') throw new Error('Expected a day completion prompt')
  await act(async () => message.openSummary())
  expect(summary()).not.toBeNull()
})
it('does not display when the other device already claimed or counts are incomplete', async () => {
  api.claimDayCompletion.mockResolvedValue({ claimed: false, progress: null })
  await act(async () => { completed(); await tick() })
  expect(host.querySelector('[data-testid="completion"]')).toBeNull()
  api.getDayProgress.mockResolvedValue({ ...done, tasks_done: 1 })
  await act(async () => { completed(); await tick() })
  expect(api.claimDayCompletion).toHaveBeenCalledTimes(1)
})
it('does not retry a lost claim response on rerender', async () => {
  api.claimDayCompletion.mockRejectedValue(new Error('response lost'))
  await act(async () => { completed(); await tick(); render(); await tick() })
  expect(api.claimDayCompletion).toHaveBeenCalledTimes(1)
  expect(host.querySelector('[data-testid="completion"]')).toBeNull()
})
it('rechecks the final completion arriving while the first progress request is pending', async () => {
  let resolve!: (value: unknown) => void
  api.getDayProgress.mockReturnValueOnce(new Promise(r => { resolve = r })).mockResolvedValue(done)
  await act(async () => { completed(); completed(); resolve({ ...done, tasks_done: 1, completion_ready: false }); await tick() })
  expect(api.getDayProgress).toHaveBeenCalledTimes(2)
  expect(api.claimDayCompletion).toHaveBeenCalledTimes(1)
  expect(speech()).toMatchObject({ kind: 'day_completion' })
  expect(summary()).toBeNull()
})
it('waits for the active learning dialog to close before showing the speech bubble', async () => {
  const feedback = document.createElement('div')
  feedback.setAttribute('role', 'dialog')
  document.body.append(feedback)
  try {
    await act(async () => { completed(); await tick() })
    expect(api.claimDayCompletion).toHaveBeenCalledTimes(1)
    expect(speech()).toBeNull()
    await act(async () => { feedback.remove(); await tick() })
    expect(speech()).toMatchObject({ kind: 'day_completion' })
    expect(summary()).toBeNull()
  } finally { feedback.remove() }
})
it('does not display a late result after account change', async () => {
  let resolve!: (value: unknown) => void
  api.claimDayCompletion.mockReturnValue(new Promise(r => { resolve = r }))
  await act(async () => { completed(); await tick() })
  await act(async () => { auth.user = { id: 2 }; render(); await tick() })
  await act(async () => { resolve({ claimed: true, progress: done }); await tick() })
  expect(speech()).toBeNull()
  expect(summary()).toBeNull()
})
