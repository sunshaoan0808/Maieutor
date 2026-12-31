import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

function deferred<T = void>() {
  let resolve!: (value: T | PromiseLike<T>) => void
  let reject!: (reason?: unknown) => void
  const promise = new Promise<T>((res, rej) => {
    resolve = res
    reject = rej
  })
  return { promise, resolve, reject }
}

describe('themeStore resilience & transition concurrency', () => {
  const originalHardwareConcurrency = Object.getOwnPropertyDescriptor(navigator, 'hardwareConcurrency')

  beforeEach(() => {
    vi.resetModules()
    Object.defineProperty(navigator, 'hardwareConcurrency', {
      configurable: true,
      value: 8,
    })
    delete document.documentElement.dataset.mxVt
    delete document.documentElement.dataset.mxThemeSwap
    document.documentElement.removeAttribute('data-mx-theme')
    document.documentElement.removeAttribute('data-theme')
  })

  afterEach(() => {
    vi.restoreAllMocks()
    Reflect.deleteProperty(document, 'startViewTransition')
    if (originalHardwareConcurrency) {
      Object.defineProperty(navigator, 'hardwareConcurrency', originalHardwareConcurrency)
    } else {
      Reflect.deleteProperty(navigator, 'hardwareConcurrency')
    }
  })

  it('survives SecurityError when localStorage throws on getItem/setItem/removeItem', async () => {
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new DOMException('blocked', 'SecurityError')
    })
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new DOMException('blocked', 'SecurityError')
    })
    vi.spyOn(Storage.prototype, 'removeItem').mockImplementation(() => {
      throw new DOMException('blocked', 'SecurityError')
    })

    const { useThemeStore } = await import('./themeStore')
    expect(useThemeStore.getState().mode).toBe('warm')
    expect(() => useThemeStore.getState().setMode('dark')).not.toThrow()
    expect(useThemeStore.getState().resolvedTheme).toBe('dark')
    expect(document.documentElement.getAttribute('data-mx-theme')).toBe('dark')
    expect(() => useThemeStore.getState().setBgImage('https://example.com/a.png')).not.toThrow()
    expect(() => useThemeStore.getState().setBgOpacity(0.25)).not.toThrow()
    expect(() => useThemeStore.getState().resetToDefault()).not.toThrow()
    expect(useThemeStore.getState().resolvedTheme).toBe('warm')
  })

  it('cleans up superseded transition and prevents old finished cleanup from deleting new data-mx-vt', async () => {
    const { useThemeStore } = await import('./themeStore')
    useThemeStore.getState().resetToDefault()

    const vt1Ready = deferred<void>()
    const vt1Finished = deferred<void>()
    const vt1Skip = vi.fn()
    const vt2Ready = deferred<void>()
    const vt2Finished = deferred<void>()
    const vt2Skip = vi.fn()
    let callCount = 0

    Object.defineProperty(document, 'startViewTransition', {
      configurable: true,
      value: vi.fn((cb: () => void) => {
        cb()
        callCount += 1
        return callCount === 1
          ? { ready: vt1Ready.promise, finished: vt1Finished.promise, skipTransition: vt1Skip }
          : { ready: vt2Ready.promise, finished: vt2Finished.promise, skipTransition: vt2Skip }
      }),
    })

    const origin = document.createElement('button')
    origin.getBoundingClientRect = () => ({
      left: 10,
      top: 10,
      width: 32,
      height: 32,
      right: 42,
      bottom: 42,
      x: 10,
      y: 10,
      toJSON: () => ({}),
    })

    // First toggle starts transition 1
    useThemeStore.getState().toggle(origin)
    expect(document.documentElement.dataset.mxVt).toBe('theme')
    expect(useThemeStore.getState().resolvedTheme).toBe('dark')

    // Rapid second toggle supersedes transition 1 before vt1 finishes
    useThemeStore.getState().toggle(origin)
    expect(vt1Skip).toHaveBeenCalledTimes(1)
    expect(document.documentElement.dataset.mxVt).toBe('theme')
    expect(useThemeStore.getState().resolvedTheme).toBe('warm')

    // Old transition finishing must NOT wipe the newer transition's data-mx-vt attribute
    vt1Finished.resolve()
    await Promise.resolve()
    await Promise.resolve()
    expect(document.documentElement.dataset.mxVt).toBe('theme')

    // Newer transition finishing cleans up data-mx-vt
    vt2Finished.resolve()
    await Promise.resolve()
    await Promise.resolve()
    expect(document.documentElement.dataset.mxVt).toBeUndefined()
  })
})
