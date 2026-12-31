import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { FolioIntro, FolioIntroHost } from './FolioIntro'
import {
  buildMaieutorCalligraphy,
  markWebFolioIntroSeen,
  requestReplayFolioIntro,
  shouldShowWebFolioIntro,
  WEB_INTRO_SEEN_KEY,
} from './maieutorCalligraphy'

describe('Maieutor FolioIntro & calligraphy', () => {
  let container: HTMLDivElement
  let root: Root | null = null

  beforeEach(() => {
    container = document.createElement('div')
    document.body.appendChild(container)
    localStorage.clear()
    delete window.mnemoxDesktop
    Object.defineProperty(window, 'matchMedia', {
      writable: true,
      configurable: true,
      value: vi.fn().mockImplementation((query: string) => ({
        matches: query === '(prefers-reduced-motion: reduce)',
        media: query,
        addEventListener: vi.fn(),
        removeEventListener: vi.fn(),
      })),
    })
  })

  afterEach(() => {
    if (root) {
      act(() => root?.unmount())
      root = null
    }
    container.remove()
    delete window.mnemoxDesktop
    vi.useRealTimers()
  })

  it('samples a continuous non-empty maieutor calligraphy path with positive length', () => {
    const path = buildMaieutorCalligraphy()
    expect(path.pts.length).toBeGreaterThan(200)
    expect(path.totalLen).toBeGreaterThan(800)
    expect(path.pts.every(pt => Number.isFinite(pt.x) && Number.isFinite(pt.y) && pt.p > 0)).toBe(true)
  })

  it('gates first-visit Web intro properly across routes, desktop bridge, and persistence', () => {
    // 课程优先 IA：/today 就是落地首页，不能再被开场动画挡一道
    expect(shouldShowWebFolioIntro('/')).toBe(false)
    expect(shouldShowWebFolioIntro('/today')).toBe(false)
    expect(shouldShowWebFolioIntro('/coach')).toBe(false)
    // 深链进来才播一次开场
    expect(shouldShowWebFolioIntro('/login')).toBe(true)
    expect(shouldShowWebFolioIntro('/lesson/1/38')).toBe(true)
    expect(shouldShowWebFolioIntro('/oauth/consent')).toBe(false)
    expect(shouldShowWebFolioIntro('/reset-password')).toBe(false)
    expect(shouldShowWebFolioIntro('/verify-email')).toBe(false)
    expect(shouldShowWebFolioIntro('/privacy')).toBe(false)

    // Desktop runtime handles its own native 0ms splash.
    window.mnemoxDesktop = {}
    expect(shouldShowWebFolioIntro('/lesson/1/38')).toBe(false)
    delete window.mnemoxDesktop

    // Persisted once seen, unless explicitly forced with ?intro=1.
    markWebFolioIntroSeen()
    expect(localStorage.getItem(WEB_INTRO_SEEN_KEY)).toBe('1')
    expect(shouldShowWebFolioIntro('/lesson/1/38')).toBe(false)
    expect(shouldShowWebFolioIntro('/lesson/1/38', '?intro=1')).toBe(true)
    expect(shouldShowWebFolioIntro('/lesson/1/38', '?intro=0')).toBe(false)
  })

  it('renders Maieutor branding (never mnemox) and dismisses on button click', () => {
    vi.useFakeTimers()
    const onDone = vi.fn()
    root = createRoot(container)
    act(() => {
      root?.render(<FolioIntro onDone={onDone} />)
    })

    expect(container.textContent).toContain('MAIEUTOR')
    expect(container.textContent).toContain('欢迎来到你的沉静学习舱')
    expect(container.textContent?.toLowerCase()).not.toContain('mnemox')

    const button = container.querySelector('button')
    expect(button?.textContent).toContain('翻开第一页')

    act(() => {
      button?.click()
    })
    act(() => {
      vi.advanceTimersByTime(350)
    })

    expect(localStorage.getItem(WEB_INTRO_SEEN_KEY)).toBe('1')
    expect(onDone).toHaveBeenCalledTimes(1)
  })

  it('supports on-demand replay via requestReplayFolioIntro even after seen', () => {
    markWebFolioIntroSeen()
    root = createRoot(container)
    act(() => {
      root?.render(
        <MemoryRouter initialEntries={['/today']}>
          <FolioIntroHost />
        </MemoryRouter>,
      )
    })

    expect(container.querySelector('[role="dialog"]')).toBeNull()

    act(() => {
      requestReplayFolioIntro()
    })

    expect(container.querySelector('[role="dialog"]')).not.toBeNull()
  })
})
