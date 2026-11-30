import { afterEach, describe, expect, it, vi } from 'vitest'
import indexHtml from '../../index.html?raw'
import themeInit from '../../public/theme-init.js?raw'

function runThemeInit() {
  new Function(themeInit)()
}

function stubSystemDark(matches: boolean) {
  const matchMedia = vi.fn().mockReturnValue({ matches })
  vi.stubGlobal('matchMedia', matchMedia)
  return matchMedia
}

afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
  localStorage.clear()
  const root = document.documentElement
  root.removeAttribute('data-mx-theme')
  root.removeAttribute('data-theme')
  root.removeAttribute('style')
  root.lang = 'zh-CN'
})

describe('index.html', () => {
  it('has no inline scripts, which the CSP (script-src self) would block', () => {
    const doc = new DOMParser().parseFromString(indexHtml, 'text/html')
    const scripts = Array.from(doc.querySelectorAll('script'))

    expect(scripts.length).toBeGreaterThan(0)
    for (const script of scripts) {
      expect(script.getAttribute('src')).toBeTruthy()
      expect(script.textContent?.trim()).toBe('')
    }
  })

  it('loads the theme script synchronously from the head, before the app bundle', () => {
    const doc = new DOMParser().parseFromString(indexHtml, 'text/html')
    const themeScript = doc.head.querySelector('script[src="/theme-init.js"]')

    expect(themeScript).not.toBeNull()
    expect(themeScript?.hasAttribute('async')).toBe(false)
    expect(themeScript?.hasAttribute('defer')).toBe(false)
    expect(themeScript?.hasAttribute('type')).toBe(false)
  })
})

describe('theme-init.js', () => {
  it('uses the warm light theme and Chinese by default', () => {
    runThemeInit()

    const root = document.documentElement
    expect(root.getAttribute('data-mx-theme')).toBe('light')
    expect(root.getAttribute('data-theme')).toBe('warm')
    expect(root.style.colorScheme).toBe('light')
    expect(root.lang).toBe('zh-CN')
    expect(document.title).toBe('启问 Maieutor · AI 学习教练')
  })

  it('applies the saved dark theme and English locale', () => {
    localStorage.setItem('theme_mode', 'dark')
    localStorage.setItem('mx_locale', 'en-US')

    runThemeInit()

    const root = document.documentElement
    expect(root.getAttribute('data-mx-theme')).toBe('dark')
    expect(root.getAttribute('data-theme')).toBe('dark')
    expect(root.style.colorScheme).toBe('dark')
    expect(root.lang).toBe('en-US')
    expect(document.title).toBe('Maieutor · AI Learning Coach')
  })

  it('follows the system preference only in system mode', () => {
    localStorage.setItem('theme_mode', 'system')
    const matchMedia = stubSystemDark(true)

    runThemeInit()

    expect(matchMedia).toHaveBeenCalledWith('(prefers-color-scheme: dark)')
    expect(document.documentElement.getAttribute('data-mx-theme')).toBe('dark')

    document.documentElement.removeAttribute('data-mx-theme')
    localStorage.setItem('theme_mode', 'warm')
    runThemeInit()
    expect(document.documentElement.getAttribute('data-mx-theme')).toBe('light')
  })

  it('never throws when storage is unavailable', () => {
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new Error('storage denied')
    })

    expect(runThemeInit).not.toThrow()
  })
})
