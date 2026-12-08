import { describe, expect, it, vi } from 'vitest'
import { computeReleaseLength, createStreamTextSmoother } from './streamSmoother'

describe('streamSmoother', () => {
  it('drips burst chunks across animation frames and drains completely on flush', () => {
    const callbacks: FrameRequestCallback[] = []
    const origRaf = window.requestAnimationFrame
    const origCaf = window.cancelAnimationFrame
    window.requestAnimationFrame = vi.fn((cb: FrameRequestCallback) => {
      callbacks.push(cb)
      return callbacks.length
    })
    window.cancelAnimationFrame = vi.fn()

    try {
      const emitted: string[] = []
      const smoother = createStreamTextSmoother({
        immediate: false,
        onEmit: delta => emitted.push(delta),
      })

      const burst = '这是一段模拟上游一次性吐出来的较长文本内容，用来验证平滑逐帧输出效果。'
      smoother.push(burst)
      expect(emitted).toEqual([])
      expect(callbacks.length).toBe(1)

      // First frame releases only a small slice rather than the whole burst.
      callbacks.shift()!(16.67)
      expect(emitted.length).toBe(1)
      expect(emitted[0].length).toBeGreaterThan(0)
      expect(emitted[0].length).toBeLessThan(burst.length)

      // Flush drains everything remaining immediately.
      smoother.flush()
      expect(emitted.join('')).toBe(burst)
    } finally {
      window.requestAnimationFrame = origRaf
      window.cancelAnimationFrame = origCaf
    }
  })

  it('never splits UTF-16 surrogate pairs', () => {
    const text = '😀😁😂🤣😃😄'
    const take = computeReleaseLength(text, 16.67)
    expect(take % 2).toBe(0)
    expect(take).toBeGreaterThan(0)
  })
})
