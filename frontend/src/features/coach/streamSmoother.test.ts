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

  it('paces a 120-char burst smoothly over many frames without dumping or splitting bold delimiters', () => {
    const burst = '这是一段模拟中转站一次性吐出的一百多字说明内容，用来验证流式节奏器不会在四帧之内把整个段落直接抽干而是持续匀速输出。'.repeat(2)
    const take = computeReleaseLength(burst, 16.67)
    expect(take).toBeGreaterThanOrEqual(2)
    expect(take).toBeLessThanOrEqual(10)

    // Never stop right in the middle of **
    const bold = 'abc**加粗内容**'
    const boldTake = computeReleaseLength(bold, 40)
    expect(bold.slice(0, boldTake).endsWith('*') && !bold.slice(0, boldTake).endsWith('**')).toBe(false)
  })
})
