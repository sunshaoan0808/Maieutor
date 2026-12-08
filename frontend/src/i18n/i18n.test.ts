import { afterEach, describe, expect, it, vi } from 'vitest'
import { formatStamp, shortDate } from '../lib/dates'
import { tr, trf, useLocaleStore, ensureLocaleLoaded, registerEnCatalog } from '.'
import { setApiSessionUser } from '../services/sessionScope'
import { ALL_NAV, PAGE_DESTINATIONS, EXTRA_DESTINATIONS } from '../app/nav'
import localeSource from './index.ts?raw'

afterEach(() => {
  useLocaleStore.getState().setLocale('zh-CN')
  localStorage.removeItem('mx_locale')
  setApiSessionUser(null)
  vi.unstubAllGlobals()
})

describe('global locale', () => {
  it('never reloads or navigates the document as part of a locale change', () => {
    expect(localeSource).not.toMatch(/location\s*\.\s*(reload|assign|replace|href)/)
  })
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

  it('does not recursively substitute or translate user-provided interpolation values', () => {
    useLocaleStore.getState().setLocale('en-US')
    expect(trf('{0} / {1}', ['今天 {1}', 'draft'])).toBe('今天 {1} / draft')
    expect(trf('管理对话：{0}', ['今天'])).toBe('Manage conversation: 今天')
  })

  it('reads all module-level navigation labels in the current language', () => {
    const today = ALL_NAV[0]
    const review = PAGE_DESTINATIONS.find(entry => entry.path === '/review')!
    const extra = EXTRA_DESTINATIONS.find(entry => entry.path === '/agent')!
    expect(today.label).toBe('今天')
    useLocaleStore.getState().setLocale('en-US')
    expect(today.label).toBe('Today')
    expect(review.label).toBe('Due reviews')
    expect(extra.label).not.toBe('教练工作台')
    useLocaleStore.getState().setLocale('zh-CN')
    expect(today.label).toBe('今天')
  })

  it('switches immediately and reports HTTP sync failures without rolling back the UI', async () => {
    setApiSessionUser(42)
    const fetchMock = vi.fn().mockResolvedValue({ ok: false })
    vi.stubGlobal('fetch', fetchMock)
    useLocaleStore.getState().toggleLocale()
    expect(useLocaleStore.getState().locale).toBe('en-US')
    expect(localStorage.getItem('mx_locale')).toBe('en-US')
    await vi.waitFor(() => expect(useLocaleStore.getState().localeSyncFailed).toBe(true))
    expect(useLocaleStore.getState().locale).toBe('en-US')
    fetchMock.mockResolvedValue({ ok: true })
    useLocaleStore.getState().toggleLocale()
    await vi.waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2))
    expect(useLocaleStore.getState().localeSyncFailed).toBe(false)
  })

  it('serializes rapid preference writes and does not block rendering on a pending request', async () => {
    setApiSessionUser(42)
    let resolveFirst!: (response: { ok: boolean }) => void
    const fetchMock = vi.fn()
      .mockImplementationOnce(() => new Promise(resolve => { resolveFirst = resolve }))
      .mockResolvedValue({ ok: true })
    vi.stubGlobal('fetch', fetchMock)
    useLocaleStore.getState().toggleLocale()
    await vi.waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1))
    useLocaleStore.getState().toggleLocale()
    expect(useLocaleStore.getState().locale).toBe('zh-CN')
    expect(fetchMock).toHaveBeenCalledTimes(1)
    resolveFirst({ ok: true })
    await vi.waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2))
    expect(JSON.parse(fetchMock.mock.calls[1][1].body)).toEqual({ locale: 'zh-CN' })
  })

  it('lazily loads en-US catalog on demand and notifies subscribers when ready', async () => {
    registerEnCatalog(null)
    const beforeVersion = useLocaleStore.getState().catalogVersion
    useLocaleStore.getState().setLocale('en-US')
    await ensureLocaleLoaded('en-US')
    expect(useLocaleStore.getState().catalogVersion).toBeGreaterThan(beforeVersion)
    expect(tr('今天')).toBe('Today')
  })

  it('ignores failed preference writes from an invalidated login session', async () => {
    setApiSessionUser(42)
    let rejectFirst!: (error: Error) => void
    vi.stubGlobal('fetch', vi.fn(() => new Promise((_resolve, reject) => { rejectFirst = reject })))
    useLocaleStore.getState().toggleLocale()
    await vi.waitFor(() => expect(rejectFirst).toBeTypeOf('function'))
    setApiSessionUser(null)
    rejectFirst(new Error('session changed'))
    await Promise.resolve()
    await Promise.resolve()
    expect(useLocaleStore.getState().localeSyncFailed).toBe(false)
  })
})
