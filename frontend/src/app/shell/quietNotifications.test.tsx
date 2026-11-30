import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { toast } from '../../ui'
import type { CoachNudge } from '../../services/coachApi'
import { useCompanion } from '../../features/companion/companionStore'
import { accountAgeDays, shouldInterrupt, useCoachNudges } from './globalBehaviours'

const coach = vi.hoisted(() => ({
  getCoachPreferences: vi.fn(async () => ({ enabled: true, proactive_enabled: false, desktop_notifications_enabled: false })),
  markCoachNudgeShown: vi.fn(async () => null),
  evaluateCoach: vi.fn(), recordCoachNudgeFeedback: vi.fn(), startCoachNudgeAction: vi.fn(),
  isSilentPrepNudge: (nudge: CoachNudge | null | undefined) => Boolean(
    nudge && (nudge.channel === 'silent_prep' || nudge.explainability?.delivery_mode === 'silent_prep'),
  ),
}))
const intervention = vi.hoisted(() => ({ getDailyIntervention: vi.fn() }))
const auth = vi.hoisted(() => ({ user: { id: 1, created_at: '2026-01-01 08:00:00' } as { id: number; created_at: string } | null }))
vi.mock('../../services/coachApi', () => coach)
vi.mock('../../services/interventionApi', () => intervention)
vi.mock('../../stores/authStore', () => ({
  useAuthStore: (selector: (state: typeof auth) => unknown) => selector(auth),
}))

const DAY = 86_400_000
const NOW = Date.parse('2026-10-07T12:00:00Z')
let root: Root
let host: HTMLDivElement
let client: QueryClient
let present: (nudge: CoachNudge | null) => void

const nudge = (priority: string, id = 'cn_1') => ({
  id, title: '先做 10 分钟', body: '从最小的一步开始。', priority, channel: 'in_app_nudge',
  route: '/pomodoro', suggested_action: { label: '开始专注', route: '/pomodoro' }, explainability: null,
}) as unknown as CoachNudge

function Coach() {
  present = useCoachNudges(true).present
  return null
}

async function mount(node: React.ReactNode) {
  await act(async () => root.render(<QueryClientProvider client={client}><MemoryRouter>{node}</MemoryRouter></QueryClientProvider>))
}

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
  auth.user = { id: 1, created_at: '2026-01-01 08:00:00' }
  useCompanion.setState({ userId: 1, enabled: true, speech: null, queue: [], said: [] })
  coach.markCoachNudgeShown.mockClear()
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
  client.clear()
  vi.restoreAllMocks()
  vi.useRealTimers()
})

it('reads zone-less server times as UTC', () => {
  expect(accountAgeDays('2026-10-06 12:00:00', NOW)).toBe(1)
  expect(accountAgeDays('2026-10-06T12:00:00Z', NOW)).toBe(1)
  expect(accountAgeDays('2026-10-06T20:00:00+08:00', NOW)).toBe(1)
  expect(accountAgeDays('not a date', NOW)).toBeNull()
  expect(accountAgeDays(undefined, NOW)).toBeNull()
})

it('lets only important notifications interrupt, and gives a new account a quiet first week', () => {
  const old = new Date(NOW - 30 * DAY).toISOString()
  expect(shouldInterrupt('high', old, NOW)).toBe(true)
  expect(shouldInterrupt('normal', old, NOW)).toBe(false)
  expect(shouldInterrupt('medium', old, NOW)).toBe(false)
  expect(shouldInterrupt('high', new Date(NOW - 6.9 * DAY).toISOString(), NOW)).toBe(false)
  expect(shouldInterrupt('high', new Date(NOW - 7 * DAY).toISOString(), NOW)).toBe(true)
  expect(shouldInterrupt('high', undefined, NOW)).toBe(true)
})

it('keeps an ordinary coach nudge in the bell without a popup or a "shown" mark', async () => {
  const info = vi.spyOn(toast, 'info')
  const refresh = vi.spyOn(client, 'invalidateQueries')
  await mount(<Coach />)
  await act(async () => present(nudge('medium')))
  expect(info).not.toHaveBeenCalled()
  expect(coach.markCoachNudgeShown).not.toHaveBeenCalled()
  expect(refresh).toHaveBeenCalledWith({ queryKey: ['notifications'] })
})

it('lets the coach orb say an important nudge once instead of popping it up', async () => {
  const info = vi.spyOn(toast, 'info').mockReturnValue('t')
  useCompanion.setState({ enabled: true, speech: null, queue: [], said: [] })
  await mount(<Coach />)
  await act(async () => { present(nudge('high')); present(nudge('high')) })
  expect(info).not.toHaveBeenCalled()
  expect(useCompanion.getState().speech).toMatchObject({ nudgeId: 'cn_1', title: '先做 10 分钟', actionLabel: '开始专注', route: '/pomodoro' })
  expect(coach.markCoachNudgeShown).not.toHaveBeenCalled()
})

it('keeps the persisted reminder in the bell with the orb turned off', async () => {
  const info = vi.spyOn(toast, 'info')
  const refresh = vi.spyOn(client, 'invalidateQueries')
  useCompanion.setState({ enabled: false })
  await mount(<Coach />)
  await act(async () => present(nudge('high', 'cn_off')))
  expect(info).not.toHaveBeenCalled()
  expect(coach.markCoachNudgeShown).not.toHaveBeenCalled()
  expect(useCompanion.getState().speech).toBeNull()
  expect(refresh).toHaveBeenCalledWith({ queryKey: ['notifications'] })
})

it('keeps even an important nudge quiet during a new account’s first week', async () => {
  auth.user = { id: 1, created_at: new Date(Date.now() - 2 * DAY).toISOString() }
  const info = vi.spyOn(toast, 'info')
  await mount(<Coach />)
  await act(async () => present(nudge('high', 'cn_new')))
  expect(info).not.toHaveBeenCalled()
  expect(coach.markCoachNudgeShown).not.toHaveBeenCalled()
})

it('ignores silent_prep nudges completely even at high priority', async () => {
  const refresh = vi.spyOn(client, 'invalidateQueries')
  await mount(<Coach />)
  await act(async () => present({ ...nudge('high', 'cn_silent'), channel: 'silent_prep' }))
  expect(useCompanion.getState().speech).toBeNull()
  expect(coach.markCoachNudgeShown).not.toHaveBeenCalled()
  expect(refresh).not.toHaveBeenCalledWith({ queryKey: ['notifications'] })
})

it('browser focus and old reminder settings never schedule extra proactive cycles', async () => {
  vi.useFakeTimers()
  localStorage.setItem('intervention_enabled', 'true')
  await mount(<Coach />)
  await act(async () => {
    window.dispatchEvent(new Event('focus'))
    await vi.advanceTimersByTimeAsync(6 * 60 * 60_000)
  })
  expect(intervention.getDailyIntervention).not.toHaveBeenCalled()
  expect(coach.evaluateCoach).not.toHaveBeenCalled()
})
