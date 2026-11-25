import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { syncBrowserTimeZone } from './browserTimeZone'
import { getCoachPreferences, updateCoachPreferences } from './coachApi'

vi.mock('./coachApi', () => ({
  getCoachPreferences: vi.fn(),
  updateCoachPreferences: vi.fn(),
}))

beforeEach(() => {
  vi.mocked(getCoachPreferences).mockReset()
  vi.mocked(updateCoachPreferences).mockReset()
  vi.spyOn(Intl.DateTimeFormat.prototype, 'resolvedOptions')
    .mockReturnValue({ timeZone: 'America/Los_Angeles' } as Intl.ResolvedDateTimeFormatOptions)
})

afterEach(() => vi.restoreAllMocks())

it('automatically refreshes a changed browser time zone on repeated checks', async () => {
  vi.mocked(getCoachPreferences).mockResolvedValue({
    time_zone: 'Asia/Shanghai', time_zone_auto: true,
  } as Awaited<ReturnType<typeof getCoachPreferences>>)
  await syncBrowserTimeZone(100)
  await syncBrowserTimeZone(100)
  expect(updateCoachPreferences).toHaveBeenCalledTimes(2)
  expect(updateCoachPreferences).toHaveBeenCalledWith({
    time_zone: 'America/Los_Angeles', time_zone_auto: true,
  })
})

it('never overrides a manually configured time zone', async () => {
  vi.mocked(getCoachPreferences).mockResolvedValue({
    time_zone: 'Asia/Shanghai', time_zone_auto: false,
  } as Awaited<ReturnType<typeof getCoachPreferences>>)
  await syncBrowserTimeZone(100)
  expect(updateCoachPreferences).not.toHaveBeenCalled()
})

it('never overwrites a valid selected zone when browser reports generic UTC', async () => {
  vi.mocked(Intl.DateTimeFormat.prototype.resolvedOptions).mockReturnValue({
    timeZone: 'UTC',
  } as Intl.ResolvedDateTimeFormatOptions)
  await syncBrowserTimeZone(100)
  expect(getCoachPreferences).not.toHaveBeenCalled()
})
