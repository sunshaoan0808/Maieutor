import { create } from 'zustand'
import { getDesktopBridge } from '../services/desktopBridge'

/*
 * Theme preference.
 *
 * `mode` keeps the persisted legacy values ('warm' = light) so existing users
 * keep their choice. The resolved theme is written to two attributes:
 *   data-mx-theme="light|dark"  → design tokens (design/tokens.css)
 *   data-theme="warm|dark"      → legacy screens still on index.css
 */
export type ThemeMode = 'system' | 'warm' | 'dark'
export type ResolvedTheme = 'warm' | 'dark'

export interface ThemeChangeOptions {
  animate?: boolean
  originEl?: HTMLElement | SVGElement | null
}

interface ThemeStore {
  mode: ThemeMode
  resolvedTheme: ResolvedTheme
  setMode: (mode: ThemeMode, options?: ThemeChangeOptions) => void
  toggle: (originEl?: HTMLElement | SVGElement | null) => void
  bgImage: string | null
  bgOpacity: number // 0.05 – 0.4
  setBgImage: (url: string | null) => void
  setBgOpacity: (v: number) => void
  resetToDefault: () => void
}

const MODE_KEY = 'theme_mode'
const DESKTOP_THEME_PREF_KEY = 'maieutor.themeMode'
const BG_IMAGE_KEY = 'bg_image'

function syncDesktopThemePreference(mode: ThemeMode): void {
  const bridge = getDesktopBridge()
  if (!bridge?.setPreference) return
  void bridge.setPreference(DESKTOP_THEME_PREF_KEY, mode).catch(() => {})
}
const BG_OPACITY_KEY = 'bg_opacity'
const WAVE_DURATION = 420
const MAX_RADIAL_WAVE_PIXELS = 3_800_000

function canRunRadialWave(): boolean {
  if (typeof window === 'undefined' || typeof document === 'undefined') return false
  const cores = typeof navigator !== 'undefined' ? navigator.hardwareConcurrency : undefined
  if (typeof cores === 'number' && cores > 0 && cores <= 4) return false
  const dpr = Math.min(window.devicePixelRatio || 1, 2)
  if (window.innerWidth * window.innerHeight * dpr * dpr > MAX_RADIAL_WAVE_PIXELS) return false
  if (document.querySelector('[role="dialog"]')) return false
  return true
}

function systemPrefersDark(): boolean {
  return typeof window !== 'undefined' && Boolean(window.matchMedia?.('(prefers-color-scheme: dark)').matches)
}

function resolve(mode: ThemeMode): ResolvedTheme {
  if (mode === 'system') return systemPrefersDark() ? 'dark' : 'warm'
  return mode
}

function storageGet(key: string): string | null {
  try {
    return localStorage.getItem(key)
  } catch {
    return null
  }
}

function storageSet(key: string, value: string): void {
  try {
    localStorage.setItem(key, value)
  } catch {
    /* ignore unavailable or quota-exceeded storage */
  }
}

function storageRemove(key: string): void {
  try {
    localStorage.removeItem(key)
  } catch {
    /* ignore unavailable storage */
  }
}

function readMode(): ThemeMode {
  const raw = storageGet(MODE_KEY)
  return raw === 'system' || raw === 'dark' || raw === 'warm' ? raw : 'warm'
}

function applyToDocument(theme: ResolvedTheme) {
  const root = document.documentElement
  const bg = theme === 'dark' ? '#131210' : '#F4F1EA'
  root.setAttribute('data-theme', theme)
  root.setAttribute('data-mx-theme', theme === 'dark' ? 'dark' : 'light')
  root.style.colorScheme = theme === 'dark' ? 'dark' : 'light'
  root.style.background = bg
  document.querySelectorAll<HTMLMetaElement>('meta[name="theme-color"]').forEach(meta => {
    meta.content = bg
  })
}

type ViewTransitionLike = {
  ready: Promise<void>
  finished: Promise<void>
  skipTransition?: () => void
}

let transitionSeq = 0
let activeTransitionCleanup: (() => void) | null = null

function withTransition(
  apply: () => void,
  options: { animate: boolean; originEl?: HTMLElement | SVGElement | null },
) {
  activeTransitionCleanup?.()
  const seq = ++transitionSeq

  const doc = document as Document & { startViewTransition?: (cb: () => void) => ViewTransitionLike }
  const root = document.documentElement
  const reduced = Boolean(window.matchMedia?.('(prefers-reduced-motion: reduce)').matches)

  if (!options.animate || !doc.startViewTransition || reduced || document.hidden) {
    apply()
    return
  }

  const originEl = options.originEl ?? null
  const rect = originEl?.getBoundingClientRect()

  if (!rect || (rect.width === 0 && rect.height === 0) || !canRunRadialWave()) {
    try {
      const vt = doc.startViewTransition(apply)
      const cancel = () => {
        if (activeTransitionCleanup === cancel) activeTransitionCleanup = null
        try {
          vt.skipTransition?.()
        } catch {
          /* ignore */
        }
      }
      activeTransitionCleanup = cancel
      vt.finished
        .catch(() => {})
        .finally(() => {
          if (transitionSeq === seq && activeTransitionCleanup === cancel) {
            activeTransitionCleanup = null
          }
        })
    } catch {
      apply()
    }
    return
  }

  const ox = rect.left + rect.width / 2
  const oy = rect.top + rect.height / 2
  const vw = window.innerWidth
  const vh = window.innerHeight
  const maxR = Math.max(Math.hypot(ox, oy), Math.hypot(vw - ox, oy), Math.hypot(ox, vh - oy), Math.hypot(vw - ox, vh - oy))
  const feather = Math.round(Math.min(260, Math.max(120, maxR * 0.22)))

  const vars: Record<string, string> = {
    '--mx-vt-ox': `${ox}px`,
    '--mx-vt-oy': `${oy}px`,
    '--mx-vt-f': `${feather}px`,
  }
  const anims: Animation[] = []
  const markEl = originEl instanceof HTMLElement && originEl.dataset.vtMark === '1' ? originEl : null
  let vt: ViewTransitionLike | null = null
  let raf1: number | null = null
  let raf2: number | null = null
  let cleaned = false

  const teardown = (force: boolean) => {
    if (cleaned) return
    if (!force && transitionSeq !== seq) return
    cleaned = true
    if (activeTransitionCleanup === cancel) activeTransitionCleanup = null
    if (raf1 !== null) {
      cancelAnimationFrame(raf1)
      raf1 = null
    }
    if (raf2 !== null) {
      cancelAnimationFrame(raf2)
      raf2 = null
    }
    for (const a of anims.splice(0)) a.cancel()
    if (force) {
      try {
        vt?.skipTransition?.()
      } catch {
        /* ignore */
      }
    }
    delete root.dataset.mxVt
    delete root.dataset.mxThemeSwap
    for (const k of Object.keys(vars)) root.style.removeProperty(k)
    if (markEl) markEl.style.viewTransitionName = ''
  }

  const cancel = () => teardown(true)
  activeTransitionCleanup = cancel

  root.dataset.mxVt = 'theme'
  root.dataset.mxThemeSwap = '1'
  raf1 = requestAnimationFrame(() => {
    raf1 = null
    if (cleaned || transitionSeq !== seq) return
    raf2 = requestAnimationFrame(() => {
      raf2 = null
      if (cleaned || transitionSeq !== seq) return
      delete root.dataset.mxThemeSwap
    })
  })
  for (const [k, v] of Object.entries(vars)) root.style.setProperty(k, v)
  if (markEl) markEl.style.viewTransitionName = 'mx-vt-mark'

  try {
    vt = doc.startViewTransition(() => {
      apply()
    })
  } catch {
    teardown(true)
    apply()
    return
  }

  const easing = 'cubic-bezier(0.3, 0.55, 0.18, 1)'
  const runAnim = (pseudo: string, keyframes: Keyframe[], opts: KeyframeAnimationOptions) => {
    try {
      anims.push(root.animate(keyframes, { fill: 'both', ...opts, pseudoElement: `::view-transition-${pseudo}` }))
    } catch {
      /* ignore browsers without pseudoElement WAAPI */
    }
  }

  vt.ready
    .then(() => {
      if (cleaned || transitionSeq !== seq) return
      runAnim('new(root)', [{ '--mx-vt-r': '0px' }, { '--mx-vt-r': `${maxR + feather}px` }], {
        duration: WAVE_DURATION,
        easing,
      })
    })
    .catch(() => {})

  vt.finished.catch(() => {}).finally(() => teardown(false))
}

const initialMode = readMode()
const initialOpacity = Number.parseFloat(storageGet(BG_OPACITY_KEY) || '0.15')

export const useThemeStore = create<ThemeStore>((set, get) => ({
  mode: initialMode,
  resolvedTheme: resolve(initialMode),
  bgImage: storageGet(BG_IMAGE_KEY) || null,
  bgOpacity: Number.isFinite(initialOpacity) ? Math.min(0.4, Math.max(0.05, initialOpacity)) : 0.15,

  setMode: (mode, options = {}) => {
    storageSet(MODE_KEY, mode)
    syncDesktopThemePreference(mode)
    const prevResolved = get().resolvedTheme
    const resolved = resolve(mode)
    const shouldAnimate = Boolean(options.animate) && resolved !== prevResolved
    withTransition(
      () => {
        applyToDocument(resolved)
        set({ mode, resolvedTheme: resolved })
      },
      { animate: shouldAnimate, originEl: options.originEl },
    )
  },

  toggle: originEl => {
    const next: ThemeMode = get().resolvedTheme === 'dark' ? 'warm' : 'dark'
    get().setMode(next, { animate: true, originEl })
  },

  setBgImage: url => {
    if (url) storageSet(BG_IMAGE_KEY, url)
    else storageRemove(BG_IMAGE_KEY)
    set({ bgImage: url })
  },

  setBgOpacity: v => {
    const clamped = Math.min(0.4, Math.max(0.05, v))
    storageSet(BG_OPACITY_KEY, String(clamped))
    set({ bgOpacity: clamped })
  },

  resetToDefault: () => {
    activeTransitionCleanup?.()
    storageRemove(MODE_KEY)
    syncDesktopThemePreference('warm')
    storageRemove(BG_IMAGE_KEY)
    storageRemove(BG_OPACITY_KEY)
    const resolved = resolve('warm')
    applyToDocument(resolved)
    set({ mode: 'warm', resolvedTheme: resolved, bgImage: null, bgOpacity: 0.15 })
  },
}))

applyToDocument(resolve(initialMode))

window.matchMedia?.('(prefers-color-scheme: dark)').addEventListener('change', () => {
  const { mode, setMode } = useThemeStore.getState()
  if (mode === 'system') setMode('system', { animate: true })
})

window.addEventListener('storage', event => {
  if (event.key !== MODE_KEY) return
  const next = readMode()
  const resolved = resolve(next)
  applyToDocument(resolved)
  useThemeStore.setState({ mode: next, resolvedTheme: resolved })
})
