import { afterEach, describe, expect, it } from 'vitest'
import { formatStamp, shortDate } from '../lib/dates'
import { tr, trf, useLocaleStore } from '.'

afterEach(() => {
  useLocaleStore.getState().setLocale('zh-CN')
  localStorage.removeItem('mx_locale')
})

describe('global locale', () => {
  it('defaults to Chinese and can switch UI text to English', () => {
    useLocaleStore.getState().setLocale('zh-CN')
    expect(tr('今天')).toBe('今天')
    expect(document.documentElement.lang).toBe('zh-CN')

    useLocaleStore.getState().setLocale('en-US')
    expect(tr('今天')).toBe('Today')
    expect(trf('还剩 {0} 天', [3])).toBe('3 days left')
    expect(document.documentElement.lang).toBe('en-US')
  })

  it('formats user-facing dates for the selected locale', () => {
    useLocaleStore.getState().setLocale('en-US')
    expect(shortDate('2026-09-25')).toBe('Sep 25')
    expect(formatStamp(new Date(2026, 8, 25, 10, 30))).toMatch(/Sep 25/)
  })
})
