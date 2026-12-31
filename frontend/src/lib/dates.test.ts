import { describe, expect, it, vi } from 'vitest'
import { addDays, dayDiff, deadlineLabel, dueLabel, epochDate, epochIso, formatFullDay, formatMonth, formatMonthDay, formatNumber, formatStamp, formatWeekday, fromLocalDay, localDay, minutesSince, parseServerTime, shortDate, toLocalDay } from './dates'
import { useLocaleStore } from '../i18n'

function inTimezone(zone: string, test: () => void) {
  vi.stubEnv('TZ', zone)
  try { test() }
  finally { vi.unstubAllEnvs() }
}

describe('date helpers', () => {
  it('preserves numeric timer epochs and their UTC serialization', () => {
    const milliseconds = Date.UTC(2026, 11, 7, 12, 34, 56, 789)
    expect(epochDate(milliseconds).getTime()).toBe(milliseconds)
    expect(epochIso(milliseconds)).toBe('2026-12-07T12:34:56.789Z')
  })

  it('renders complete dates by locale instead of translating Hanzi fragments', () => {
    useLocaleStore.getState().setLocale('zh-CN')
    expect(formatFullDay('2026-10-13')).toBe('10月13日 星期二')
    expect(formatMonth('2026-10')).toBe('2026年10月')
    try {
      useLocaleStore.getState().setLocale('en-US')
      expect(formatMonthDay('2026-10-13')).toBe('Oct 13')
      expect(formatWeekday('2026-10-13')).toBe('Tue')
      expect(formatFullDay('2026-10-13')).toBe('Tuesday, Oct 13')
      expect(formatMonth('2026-10')).toBe('October 2026')
      expect(formatNumber(12345)).toBe('12,345')
    } finally {
      useLocaleStore.getState().setLocale('zh-CN')
    }
  })

  it('uses Shanghai 07:30 on the correct calendar date', () => {
    inTimezone('Asia/Shanghai', () => {
      const instant = new Date('2026-10-12T23:30:00Z')
      expect(localDay(instant)).toBe('2026-10-13')
      expect(shortDate('2026-10-13')).toBe('10月13日')
    })
  })

  it('keeps pure dates stable in New York and crosses DST by calendar days', () => {
    inTimezone('America/New_York', () => {
      expect(localDay(new Date('2026-10-13T00:30:00Z'))).toBe('2026-10-12')
      expect(shortDate('2026-10-15')).toBe('10月15日')
      expect(addDays('2026-03-08', 1)).toBe('2026-03-09')
      expect(addDays('2026-11-01', -1)).toBe('2026-10-31')
    })
  })

  it('advances calendar days correctly across DST transitions', () => {
    expect(addDays('2026-03-07', 1)).toBe('2026-03-08')
    expect(addDays('2026-03-08', 1)).toBe('2026-03-09')
    expect(addDays('2026-11-01', -1)).toBe('2026-10-31')
    expect(toLocalDay('2026-10-13')).toBe('2026-10-13')
    expect(fromLocalDay('2026-10-13').getDate()).toBe(13)
  })

  it('keeps date-only values stable and rejects invalid dates', () => {
    expect(toLocalDay('2026-09-25')).toBe('2026-09-25')
    expect(toLocalDay('2026-02-30')).toBeNull()
    expect(dayDiff('2026-10-02', '2026-09-25')).toBe(7)
    expect(shortDate('2026-09-25')).toBe('9月25日')
  })

  it('treats timezone-less server timestamps as UTC', () => {
    expect(parseServerTime('2026-09-25T10:30:00')?.toISOString()).toBe('2026-09-25T10:30:00.000Z')
    expect(parseServerTime('2026-09-25 10:30:00')?.toISOString()).toBe('2026-09-25T10:30:00.000Z')
    expect(parseServerTime('2026-09-25T10:30:00Z')?.toISOString()).toBe('2026-09-25T10:30:00.000Z')
    expect(formatStamp(new Date(2026, 8, 25, 10, 30))).toBe('9月25日 10:30')
    expect(minutesSince('2026-09-25T10:00:00Z', Date.parse('2026-09-25T10:42:00Z'))).toBe(42)
  })

  it('describes task and deadline dates', () => {
    expect(dueLabel('2026-09-23', '2026-09-25')).toEqual({ text: '逾期 2 天', tone: 'overdue' })
    expect(dueLabel('2026-09-26', '2026-09-25')).toEqual({ text: '明天', tone: 'soon' })
    expect(dueLabel('2026-09-23', '2026-09-25', true)).toEqual({ text: '9月23日' })
    expect(deadlineLabel('2026-10-02', '2026-09-25')).toEqual({ text: '还剩 7 天', tone: undefined })
  })
})
