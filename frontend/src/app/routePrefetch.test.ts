import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { createRoutePrefetcher } from './routePrefetch'

describe('routePrefetch', () => {
  beforeEach(() => {
    delete (window as { requestIdleCallback?: unknown }).requestIdleCallback
  })

  afterEach(() => {
    vi.restoreAllMocks()
    delete (window as { requestIdleCallback?: unknown }).requestIdleCallback
  })

  it('runs once, prefetches only the provided route loaders, and swallows failures', async () => {
    const calls: string[] = []
    const idle = vi.fn((cb: IdleRequestCallback) => {
      cb({ didTimeout: false, timeRemaining: () => 50 } as IdleDeadline)
      return 1
    })
    Object.defineProperty(window, 'requestIdleCallback', { configurable: true, value: idle })
    const prefetch = createRoutePrefetcher([
      () => {
        calls.push('today')
        return Promise.reject(new Error('today chunk failed'))
      },
      () => {
        calls.push('courses')
        return Promise.resolve({})
      },
      () => {
        calls.push('materials')
        throw new Error('materials chunk threw')
      },
      () => {
        calls.push('review')
        return Promise.resolve({})
      },
      () => {
        calls.push('coach')
        return Promise.resolve({})
      },
      () => {
        calls.push('lesson')
        return Promise.resolve({})
      },
    ])

    prefetch()
    prefetch()
    prefetch()

    expect(idle).toHaveBeenCalledOnce()
    expect(calls).toHaveLength(6)
    expect([...calls].sort()).toEqual([
      'coach', 'courses', 'lesson', 'materials', 'review', 'today',
    ])
  })

  it('falls back to setTimeout when requestIdleCallback is unavailable', async () => {
    const calls: string[] = []
    let scheduled: TimerHandler | undefined
    const timeoutSpy = vi.spyOn(window, 'setTimeout').mockImplementation(((handler: TimerHandler) => {
      scheduled = handler
      return 1
    }) as typeof window.setTimeout)
    const prefetch = createRoutePrefetcher([() => {
      calls.push('today')
      return Promise.resolve({})
    }])

    prefetch()
    prefetch()

    expect(timeoutSpy).toHaveBeenCalledOnce()
    expect(timeoutSpy).toHaveBeenCalledWith(expect.any(Function), 0)
    timeoutSpy.mockRestore()
    if (typeof scheduled === 'function') scheduled()
    await vi.waitFor(() => expect(calls).toEqual(['today']))
  })
})
