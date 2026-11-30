import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { CoachPreferences } from '../../services/coachApi'
import type { UserNotification } from '../../services/notificationApi'
import { useCompanion } from '../companion/companionStore'
import { deliverReviewReminder } from './ReviewReminderDelivery'

const bridge = vi.hoisted(() => ({ isDesktopCoachNotificationAvailable: vi.fn(), showDesktopCoachNotification: vi.fn() }))
vi.mock('../../services/desktopCoach', () => bridge)
const notify = vi.fn()
const now = new Date('2026-10-15T12:05:00Z')
const item = { id: 4, kind: 'review', read: false, title: '2 reviews', body: 'Recall before bed',
  created_at: '2026-10-15T12:04:00Z' } as UserNotification
const preferences = { review_reminder_enabled: true, proactive_enabled: false, enabled: false,
  desktop_notifications_enabled: false, time_zone: 'Asia/Shanghai' } as CoachPreferences

beforeEach(() => {
  vi.clearAllMocks()
  localStorage.clear()
  useCompanion.setState({ userId: 1, enabled: true, open: false, speech: null, queue: [], said: [] })
  vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('visible')
  bridge.isDesktopCoachNotificationAvailable.mockReturnValue(false)
  class FakeNotification {
    static permission = 'granted'
    onclick: (() => void) | null = null
    constructor(title: string, options: unknown) { notify(title, options) }
    close() {}
  }
  vi.stubGlobal('Notification', FakeNotification)
})
afterEach(() => {
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

it('shows a foreground review from the orb even when desktop is permitted, just once', async () => {
  bridge.isDesktopCoachNotificationAvailable.mockReturnValue(true)
  const both = { ...preferences, desktop_notifications_enabled: true }
  expect(await deliverReviewReminder(item, 1, both, vi.fn(), now)).toBe(true)
  expect(useCompanion.getState().speech).toMatchObject({ kind: 'review', notificationId: 4, route: '/review' })
  vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('hidden')
  useCompanion.getState().hush()
  expect(await deliverReviewReminder(item, 1, both, vi.fn(), now)).toBe(false)
  expect(notify).not.toHaveBeenCalled()
  expect(bridge.showDesktopCoachNotification).not.toHaveBeenCalled()
})

it('needs no browser permission in foreground and leaves the bell when the orb is disabled', async () => {
  Object.defineProperty(Notification, 'permission', { value: 'default', configurable: true })
  useCompanion.setState({ enabled: false })
  expect(await deliverReviewReminder(item, 1, preferences, vi.fn(), now)).toBe(false)
  expect(useCompanion.getState().speech).toBeNull()
  useCompanion.setState({ enabled: true })
  expect(await deliverReviewReminder(item, 1, preferences, vi.fn(), now)).toBe(true)
  expect(bridge.showDesktopCoachNotification).not.toHaveBeenCalled()
  expect(notify).not.toHaveBeenCalled()
})

it('respects quiet hours, disabled reminders and stale notifications', async () => {
  expect(await deliverReviewReminder(item, 1, { ...preferences, quiet_hours_start: '20:00', quiet_hours_end: '08:00' }, vi.fn(), now)).toBe(false)
  expect(await deliverReviewReminder(item, 1, { ...preferences, review_reminder_enabled: false }, vi.fn(), now)).toBe(false)
  expect(await deliverReviewReminder({ ...item, created_at: '2026-10-14T12:04:00Z' }, 1, preferences, vi.fn(), now)).toBe(false)
  expect(useCompanion.getState().speech).toBeNull()
  expect(notify).not.toHaveBeenCalled()
})

it('retains background desktop delivery and avoids repeating it in the orb on return', async () => {
  vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('hidden')
  bridge.isDesktopCoachNotificationAvailable.mockReturnValue(true)
  bridge.showDesktopCoachNotification.mockResolvedValue(true)
  const both = { ...preferences, desktop_notifications_enabled: true }
  expect(await deliverReviewReminder(item, 1, both, vi.fn(), now)).toBe(true)
  expect(bridge.showDesktopCoachNotification).toHaveBeenCalledWith(expect.objectContaining({ route: '/review' }))
  vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('visible')
  expect(await deliverReviewReminder(item, 1, both, vi.fn(), now)).toBe(false)
  expect(useCompanion.getState().speech).toBeNull()
  expect(notify).not.toHaveBeenCalled()
})

it('uses the granted browser notification in background without prompting for access', async () => {
  vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('hidden')
  expect(await deliverReviewReminder(item, 1, preferences, vi.fn(), now)).toBe(true)
  expect(notify).toHaveBeenCalledTimes(1)
  Object.defineProperty(Notification, 'permission', { value: 'default', configurable: true })
  expect(await deliverReviewReminder({ ...item, id: 5 }, 1, preferences, vi.fn(), now)).toBe(false)
  expect(notify).toHaveBeenCalledTimes(1)
})

it('falls back to browser local timezone without throwing when time_zone is invalid', async () => {
  const localHour = String(now.getHours()).padStart(2, '0')
  const nextHour = String((now.getHours() + 1) % 24).padStart(2, '0')
  const quietInvalid = {
    ...preferences,
    time_zone: 'Invalid/Zone_Name',
    quiet_hours_start: `${localHour}:00`,
    quiet_hours_end: `${nextHour}:59`,
  }
  expect(await deliverReviewReminder(item, 1, quietInvalid, vi.fn(), now)).toBe(false)

  const awayStart = String((now.getHours() + 4) % 24).padStart(2, '0')
  const awayEnd = String((now.getHours() + 5) % 24).padStart(2, '0')
  const activeInvalid = {
    ...preferences,
    time_zone: 'Invalid/Zone_Name',
    quiet_hours_start: `${awayStart}:00`,
    quiet_hours_end: `${awayEnd}:00`,
  }
  expect(await deliverReviewReminder(item, 1, activeInvalid, vi.fn(), now)).toBe(true)
})
